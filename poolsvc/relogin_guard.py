"""设备报「号登录失效」时，号池先自己验一次再说话；同一台设备连续装号失败就暂停给它借新号。

验证（verify_account）：用库里的长期令牌刷新一次，再用新的访问令牌调 ListAvailableProfiles / GetUsageLimits。
  ok       刷新成功，且至少一次 Kiro 接口调用成功：号没问题，问题在设备本机。
  dead     AWS 明确说长期令牌不能用了（RefreshError permanent）：号才算真失效。
  unknown  连不上、AWS 5xx、刷新成功但 Kiro 接口都没成功：证明不了号坏，不标需重新登录。
联网都在数据库事务外面；AWS 换了新的长期令牌就写回（比对读的时候的密文，期间被换过就放弃写回）。

设备装号失败（record_device_failure）：devices 表记 install_fail_count / install_fail_at / install_fail_reason。
连续 MAX_FAILS 次后 BLOCK_SECS 内不再借新号给它（blocked）；这段时间内告警表里有一条 device_install_failed。
设备有一次不带 login_error 的续租（说明装上了）就清零。
暂停到时间自动解除（BLOCK_SECS）；管理员也可以在人员页点「解除暂停」（routes_admin.unpause_device）提前解除。
"""
from __future__ import annotations

import json
import logging
import re

from . import account_lock, audit, db, kiro_login, short_token, token_mode

log = logging.getLogger("poolsvc")
MAX_FAILS = 2           # 连续装号失败几次后暂停
BLOCK_SECS = 3600       # 暂停多久
RECOVER_EVERY_SECS = 600
RECOVER_RETRY_SECS = 3600       # 验过确认失效（dead）的号，隔多久再验
RECOVER_RETRY_UNKNOWN_SECS = 600   # 没验出结论（unknown：连不上、Kiro 没回）的号，隔多久再验
RECOVER_MAX_PER_RUN = 5
USE_AS_IS_SECS = 600            # 访问令牌还有这么久就直接用，不刷新长期令牌
ACTOR = "system:relogin-guard"


def verify_account(app, conn, aid: str, now: float, *, require_refresh: bool = False):
    """号池自己验这个号。require_refresh=True 时必须实际刷新长期令牌后才可恢复。
    返回 (verdict, why)：verdict 是 ok / dead / unknown，why 是一句话，不含令牌和邮箱。
    不开事务；只在刷新拿到新令牌包时开一个短事务写回。
    设备令牌模式的号：号池不用它的长期令牌联网，直接返回 unknown。"""
    if token_mode.is_device(conn, app.cfg, aid):
        return "unknown", "设备令牌模式：号池不联网验证"
    try:
        with account_lock.of(app.cfg.data_dir, aid):
            try:
                text, cipher = db.read_account_token_with_cipher(conn, app.key, aid)
                stored = json.loads(text)
            except Exception as e:
                log.warning("relogin_guard: cannot read account=%s type=%s", aid, type(e).__name__)
                return "unknown", "读不出令牌包"
            exp = short_token.access_expiry(stored)
            if not require_refresh and exp is not None and exp - now > USE_AS_IS_SECS:
                new = stored
            else:
                try:
                    new = short_token.refresh(stored, app.services.get("oidc_post") or kiro_login.http_post, now)
                except short_token.RefreshError as e:
                    return ("dead" if e.permanent else "unknown"), str(e)
                with db.tx(conn):
                    written = db.write_account_token(conn, app.key, aid, json.dumps(new), now=now, expect_cipher=cipher)
                if not written:
                    return "unknown", "刷新期间令牌被换过"
    except account_lock.LockTimeout:
        return "unknown", "号正在刷新"
    try:
        access = short_token._parse(new)[3]["access_token"]
    except Exception:
        return "unknown", "刷新后读不出访问令牌"
    regions = [s["region"] for s in db.slots_of(conn, aid) if s["region"]] or list(kiro_login.REGIONS)
    diag = []
    try:
        kiro_login.profiles_and_usage(access, app.services.get("kiro_login_post") or kiro_login.http_post,
                                      regions, diag)
    except Exception as e:
        log.warning("relogin_guard: kiro call failed account=%s type=%s", aid, type(e).__name__)
        return "unknown", "调 Kiro 接口出错"
    if any(d["ok"] for d in diag):
        return "ok", "刷新成功，Kiro 接口可用"
    # 每个区域、每一步的状态码和错误类型（_why 已抹掉邮箱和令牌；消息正文不带）
    parts = ["%s/%s %s" % (d["region"], d["step"], _code_of(str(d["why"]))) for d in diag]
    return "unknown", ("刷新成功，但 Kiro 接口都没成功：" + "；".join(parts))[:400]


def _code_of(why: str) -> str:
    """kiro_login._why 的「状态码 错误类型 消息」里只留状态码和像 AccessDeniedException 的错误类型。"""
    head = why.split(" ")[:2]
    return " ".join(head[:1] + [w for w in head[1:] if re.fullmatch(r"[A-Z][A-Za-z0-9]{2,79}", w)])


def blocked(conn, device_id, now: float) -> bool:
    if not device_id:
        return False
    row = conn.execute("SELECT install_fail_count, install_fail_at FROM devices WHERE id=?", (device_id,)).fetchone()
    return bool(row and row[0] >= MAX_FAILS and row[1] is not None and now - row[1] < BLOCK_SECS)


def record_device_failure(conn, device_id, actor: str, account_id: str, now: float, why: str) -> int:
    """记一次这台设备装号失败，返回现在连续几次。写审计（只记号编号和原因，不记令牌、邮箱）。
    暂停期满后的第一次失败从 MAX_FAILS-1 起算：再失败一次就马上又暂停。"""
    if not device_id:
        return 0
    row = conn.execute("SELECT install_fail_count, install_fail_at FROM devices WHERE id=?", (device_id,)).fetchone()
    if row is None:
        return 0
    count, at = row
    if count >= MAX_FAILS and at is not None and now - at >= BLOCK_SECS:
        count = MAX_FAILS - 1
    count += 1
    conn.execute("UPDATE devices SET install_fail_count=?, install_fail_at=?, install_fail_reason=? WHERE id=?",
                 (count, now, (why or "")[:200], device_id))
    audit.write(conn, actor, "device_install_failed", device_id, before={"count": row[0]},
                after={"count": count, "account": account_id, "why": (why or "")[:200]}, now=now)
    return count


def clear_device_failure(conn, device_id) -> None:
    if device_id:
        conn.execute("UPDATE devices SET install_fail_count=0 WHERE id=? AND install_fail_count>0", (device_id,))
