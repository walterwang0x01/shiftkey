"""设备登录待办（设备令牌模式 R1）：管理员在网页上让某台设备在本机登录一个号，设备领取、执行、回报。

状态：queued（等设备领取）-> waiting（设备报了网址和码，等授权）-> authorized（已授权，设备在本机核对）-> success；
任何进行中状态都可以变成 denied / expired / failed / cancelled（终态）。
截止：queued 10 分钟没领取、waiting 码过期后 60 秒、authorized 5 分钟没上报结果。
写路径（每个写这张表的事务开头）调 expire() 把到点的行落成终态；读路径一律用 effective() 现算，不写库，
所以没人写表时页面到点也能看到「过期」。
"""
from __future__ import annotations

import re

from . import audit, kiro_login, token_mode

ID_RE = re.compile(r"^dl_[0-9a-f]{24}$")
ACTIVE = ("queued", "waiting", "authorized")
FINAL = ("success", "denied", "expired", "failed", "cancelled")
QUEUED_SECS, CODE_GRACE_SECS, AUTHORIZED_SECS = 600, 60, 300
WHY_QUEUED = "设备没有在 10 分钟内领取"
WHY_CODE = "登录码已过期"
WHY_AUTHORIZED = "设备没有在 5 分钟内上报结果"
CAP = "device-login"
ONLINE_SECS = 2 * 3600          # 同 routes_web_a.ONLINE_SECS
_COLS = ("id", "device_id", "account_id", "result_account_id", "start_url", "region", "created_by", "session_hash",
         "status", "url", "code", "code_expires_at", "reason", "created_at", "claimed_at", "authorized_at",
         "finished_at", "cancelled_by", "result_lease_id")
SELECT = "SELECT " + ", ".join(_COLS) + " FROM device_logins"
# 进行中且没到截止（SQL 里和 effective 同口径）
LIVE_SQL = ("(status='queued' AND created_at + %d > ?1) OR (status='waiting' AND code_expires_at + %d > ?1) "
            "OR (status='authorized' AND authorized_at + %d > ?1)" % (QUEUED_SECS, CODE_GRACE_SECS, AUTHORIZED_SECS))


def row_of(r) -> dict | None:
    return None if r is None else dict(zip(_COLS, r))


def get(conn, login_id: str) -> dict | None:
    if not isinstance(login_id, str) or not ID_RE.fullmatch(login_id):
        return None
    return row_of(conn.execute(SELECT + " WHERE id=?", (login_id,)).fetchone())


def _deadline(row: dict):
    if row["status"] == "queued":
        return row["created_at"] + QUEUED_SECS, "expired", WHY_QUEUED
    if row["status"] == "waiting":
        return (row["code_expires_at"] or row["created_at"]) + CODE_GRACE_SECS, "expired", WHY_CODE
    if row["status"] == "authorized":
        return (row["authorized_at"] or row["created_at"]) + AUTHORIZED_SECS, "failed", WHY_AUTHORIZED
    return None, None, None


def effective(row: dict, now: float) -> tuple:
    """(状态, 原因, 截止时刻)：进行中且到了截止就当终态看（原因和 expire() 写的一样），截止为 None。不写库。"""
    deadline, final, why = _deadline(row)
    if deadline is None:
        return row["status"], row["reason"] or "", None
    if now >= deadline:
        return final, why, None
    return row["status"], row["reason"] or "", deadline


def expire(conn, now: float) -> None:
    """把到了截止的进行中待办落成终态（网址和码清掉）。调用方负责事务。"""
    for status, cond, final, why in (
            ("queued", "created_at + %d" % QUEUED_SECS, "expired", WHY_QUEUED),
            ("waiting", "COALESCE(code_expires_at, created_at) + %d" % CODE_GRACE_SECS, "expired", WHY_CODE),
            ("authorized", "COALESCE(authorized_at, created_at) + %d" % AUTHORIZED_SECS, "failed", WHY_AUTHORIZED)):
        conn.execute("UPDATE device_logins SET status=?, reason=?, finished_at=?, url=NULL, code=NULL "
                     "WHERE status=? AND %s <= ?" % cond, (final, why, now, status, now))


def mode_ok(conn, cfg, account_id) -> bool:
    """开关门槛：选了号时这个号的生效模式是 device；新号时全局是 device。"""
    if account_id:
        return token_mode.is_device(conn, cfg, account_id)
    return token_mode.global_mode(conn, cfg) == token_mode.DEVICE


def active_for_device(conn, cfg, device_id, now: float) -> dict | None:
    """这台设备进行中、没到截止、过了模式门槛的待办（最多一条）。不写库。"""
    if not device_id:
        return None
    row = row_of(conn.execute(SELECT + " WHERE device_id=?2 AND (" + LIVE_SQL + ") ORDER BY created_at DESC LIMIT 1",
                              (now, device_id)).fetchone())
    if row is None or not mode_ok(conn, cfg, row["account_id"]):
        return None
    return row


def task_of(conn, row: dict) -> dict:
    """续租 / device/status 里下发的 login_task（没有网址和码，那是设备自己产生的）。"""
    alias = None
    if row["account_id"]:
        r = conn.execute("SELECT alias FROM accounts WHERE id=?", (row["account_id"],)).fetchone()
        alias = r[0] if r else None
    return {"login_id": row["id"], "status": row["status"], "start_url": row["start_url"], "region": row["region"],
            "expect_account_id": row["account_id"], "alias": alias}


def busy(conn, device_id, now: float) -> bool:
    return conn.execute("SELECT 1 FROM device_logins WHERE device_id=?2 AND (" + LIVE_SQL + ") LIMIT 1",
                        (now, device_id)).fetchone() is not None


def account_busy(conn, account_id, now: float) -> bool:
    return conn.execute("SELECT 1 FROM device_logins WHERE (account_id=?2 OR result_account_id=?2) AND (" + LIVE_SQL
                        + ") LIMIT 1", (now, account_id)).fetchone() is not None


def ready(conn, device_id, now: float) -> tuple:
    """这台设备能不能被选来在本机登录：(能, 原因代号)。原因按 revoked、old_client、offline、busy 的顺序取第一个。"""
    r = conn.execute("SELECT revoked, deleted_at, client_caps, last_renew_at, seen_at FROM devices WHERE id=?",
                     (device_id,)).fetchone()
    if r is None or r[0] or r[1] is not None:
        return False, "revoked"
    if CAP not in (r[2] or "").split(","):
        return False, "old_client"
    if max(r[3] or 0, r[4] or 0) < now - ONLINE_SECS:
        return False, "offline"
    if busy(conn, device_id, now):
        return False, "busy"
    return True, None


def _finish(conn, row: dict, status: str, reason: str, now: float, *, by=None) -> None:
    conn.execute("UPDATE device_logins SET status=?, reason=?, finished_at=?, url=NULL, code=NULL, "
                 "cancelled_by=COALESCE(?, cancelled_by) WHERE id=?", (status, reason[:200], now, by, row["id"]))


def cancel(conn, row: dict, now: float, actor: str, reason: str) -> None:
    """取消一条进行中的待办，写审计 device_login_cancel。调用方负责事务、先 expire()。"""
    _finish(conn, row, "cancelled", reason, now, by=actor)
    audit.write(conn, actor, "device_login_cancel", row["id"], {"status": row["status"]},
                {"status": "cancelled", "device": row["device_id"], "account": row["account_id"]
                 or row["result_account_id"], "why": reason}, now=now)


def cancel_for_account(conn, account_id: str, now: float, actor: str, reason: str = "号已移出号池") -> int:
    """号被移出、删除或切回 central：这个号上进行中的待办全部取消。"""
    expire(conn, now)
    rows = [row_of(r) for r in conn.execute(SELECT + " WHERE (account_id=? OR result_account_id=?) AND status IN "
                                            "('queued','waiting','authorized')", (account_id, account_id))]
    for row in rows:
        cancel(conn, row, now, actor, reason)
    return len(rows)


def cancel_new_account(conn, now: float, actor: str, reason: str) -> int:
    """全局切回 central：「新号」待办（只有全局 device 时才能进行）也取消。"""
    expire(conn, now)
    rows = [row_of(r) for r in conn.execute(SELECT + " WHERE account_id IS NULL AND status IN "
                                            "('queued','waiting','authorized')")]
    for row in rows:
        cancel(conn, row, now, actor, reason)
    return len(rows)


def clean_reason(text) -> str:
    """设备报的原因：字符串截到 200 字，抹掉邮箱和像令牌的串；不是字符串当空。"""
    if not isinstance(text, str):
        return ""
    return kiro_login._SECRET_RE.sub("***", text[:200])


def device_fields(conn, device_id, now: float) -> dict:
    """人员页、服务器页每台设备多的三项：能不能在本机登录、不能的原因代号、进行中的待办 {login_id, status}。"""
    ok, why = ready(conn, device_id, now)
    row = row_of(conn.execute(SELECT + " WHERE device_id=?2 AND (" + LIVE_SQL + ") ORDER BY created_at DESC LIMIT 1",
                              (now, device_id)).fetchone())
    return {"device_login_ready": ok, "device_login_why": why,
            "device_login": {"login_id": row["id"], "status": row["status"]} if row else None}
