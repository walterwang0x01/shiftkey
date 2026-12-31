"""管理网页 A：静态文件、会话、总览数据、账号数据（接口约定 2 节第 25 到 27、31 条）。

静态页里不含任何数据，数据都走 /api/v1/web/*。响应里没有令牌、令牌密文、邮箱：
账号查询只选名单里的列，不选 token_cipher。
"""
from __future__ import annotations

import gzip
import json
import os
import secrets
from datetime import datetime, timezone

from . import (alerts as alerts_mod, auth, config, db, device_login, jobs_reports, local_login, report_trend, routes_lease,
               scheduler, token_mode)
from .auth import ApiError
from .http_app import bytes_response, json_response, rfc3339

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
DIST_DIR = os.path.join(WEB_DIR, "dist")      # Vite 打出来的页面，随仓库提交（部署用 git archive，机器上没有 node）
ONLINE_SECS = 2 * 3600          # 2 小时内续租过算在线（接口约定 8.2）
READING_STALE_SECS = 2 * 3600   # shortcut: 约定没写读数多久算过期，先取 2 小时，T00 定了再改
_ROLE_OUT = {"user": "member"}      # 库里叫 user，接口约定叫 member
_STATUS_OUT = {"relogin": "needs_relogin"}   # 库里叫 relogin，接口约定叫 needs_relogin
_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
          ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".ico": "image/x-icon", ".png": "image/png"}
_BASE_CSP = "default-src 'self'; frame-ancestors 'none'"
_STATIC_HEADERS = {"Content-Security-Policy": _BASE_CSP, "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer"}
NONCE_MARK = "__CSP_NONCE__"      # index.html 里的占位，每次请求换成新的随机值


def register(app):
    app.route("GET", "/", index, auth.PUBLIC)
    app.route("GET", "/web/{rest:path}", static, auth.PUBLIC)
    app.route("GET", "/api/v1/web/session", session, auth.WEB)
    app.route("GET", "/api/v1/web/overview", overview, auth.VIEWER)
    app.route("GET", "/api/v1/web/accounts", accounts, auth.VIEWER)


# ---------- 静态文件 ----------

def _path(rel: str) -> str:
    root = os.path.realpath(DIST_DIR)
    full = os.path.realpath(os.path.join(root, rel))
    if os.path.commonpath([root, full]) != root or not os.path.isfile(full):
        raise ApiError(404, "not_found", "没有这个文件")
    return full


def _read(rel: str) -> bytes:
    with open(_path(rel), "rb") as f:
        return f.read()


_GZIP_CACHE: dict = {}      # (路径, 修改时间, 大小) -> 压缩后的字节；文件换了键就变，旧的不会再被用到
_GZIP_MIN = 1024


def _gzipped(full: str, raw: bytes) -> bytes:
    st = os.stat(full)
    key = (full, st.st_mtime_ns, st.st_size)
    if key not in _GZIP_CACHE:
        if len(_GZIP_CACHE) > 64:       # shortcut: 文件只有十几个，满了就清空重来；真要缓存更多时换 LRU
            _GZIP_CACHE.clear()
        _GZIP_CACHE[key] = gzip.compress(raw, 6, mtime=0)
    return _GZIP_CACHE[key]


def _static(req, rel: str):
    ext = os.path.splitext(rel)[1].lower()
    if ext not in _TYPES:
        raise ApiError(404, "not_found", "没有这个文件")
    full = _path(rel)
    with open(full, "rb") as f:
        body = f.read()
    headers = dict(_STATIC_HEADERS)
    # 打包出来的 js 有 1 MB 多；服务端没有反向代理时由这里压缩（只压一次，之后读缓存）
    if len(body) >= _GZIP_MIN and "gzip" in (req.header("Accept-Encoding") or "").lower():
        body = _gzipped(full, body)
        headers["Content-Encoding"] = "gzip"
    headers["Vary"] = "Accept-Encoding"
    # Cache-Control: no-store 由 http_app 统一加在每个响应上，这里不再加；想让带哈希的 assets/ 长缓存要改 http_app
    return bytes_response(body, _TYPES[ext], headers=headers)


def index(req):
    """页面入口。每次请求一个新的 nonce：写进 CSP 的 style-src，也写进 index.html 的 meta，antd 插样式时带上它。
    style-src 不放 'unsafe-inline'：页面里的 style 属性和别人注入的 <style> 进不来。"""
    nonce = secrets.token_urlsafe(18)
    html = _read("index.html").decode("utf-8").replace(NONCE_MARK, nonce)
    headers = dict(_STATIC_HEADERS)
    headers["Content-Security-Policy"] = "%s; style-src 'self' 'nonce-%s'" % (_BASE_CSP, nonce)
    return bytes_response(html.encode("utf-8"), _TYPES[".html"], headers=headers)


def static(req):
    return _static(req, req.params["rest"])


# ---------- 数据接口 ----------

def session(req):
    who = req.identity
    local = local_login.info_for_person(req.conn, who.person_id)
    return {"person": {"person_id": who.person_id, "name": who.name, "role": _ROLE_OUT.get(who.role, who.role)},
            "csrf_token": auth.csrf_for(who.session_token),
            "local_login": local is not None, "must_change_password": bool(local and local["must_change"])}


def _month_start(now: float) -> float:
    t = datetime.fromtimestamp(now, timezone.utc)
    return datetime(t.year, t.month, 1, tzinfo=timezone.utc).timestamp()


_ACCOUNT_ALERTS = (alerts_mod.ACCOUNT_STOP, alerts_mod.TOKEN_INVALID, alerts_mod.RECON_DIFF)
_DEVICE_ALERTS = (alerts_mod.DEVICE_OFFLINE, alerts_mod.DEVICE_INSTALL_FAILED)


def _alert_target(conn, typ: str, target: str) -> dict:
    """告警表「对象」列要显示的名字：号用别名，设备用设备名；号或设备已删掉时 target_name 为 None。
    只读别名和设备名，不碰邮箱和令牌。别名里万一带了邮箱，只留 @ 前面那段。"""
    removed = False
    if typ in _ACCOUNT_ALERTS:
        row = conn.execute("SELECT alias FROM accounts WHERE id=?", (target,)).fetchone()
        kind = "account"
        removed = db.account_removed(conn, target)       # 已移出的号：行还在，页面写「名字（已移出）」
    elif typ in _DEVICE_ALERTS:
        row = conn.execute("SELECT name FROM devices WHERE id=?", (target,)).fetchone()
        kind = "device"
    else:
        return {}
    name = (row[0] or "").split("@")[0] if row else ""
    out = {"target_kind": kind, "target_name": name or None}
    if removed:
        out["target_removed"] = True
    return out


def overview(req):
    conn, now, cfg = req.conn, req.now, req.app.cfg
    counts = alerts_mod.pool_counts(conn, cfg, now)       # 和调度、告警同一个口径
    available, stopped, relogin = counts["available"], counts["stopped"], counts["relogin"]
    online = conn.execute("SELECT COUNT(*) FROM devices WHERE revoked=0 AND last_renew_at > ?",
                          (now - ONLINE_SECS,)).fetchone()[0]
    total = conn.execute("SELECT COALESCE(SUM(credit),0) FROM usage WHERE period_end >= ?",
                         (_month_start(now),)).fetchone()[0]
    now_t = datetime.fromtimestamp(now, timezone.utc)
    snapshot = report_trend.snapshot_month_total(conn, now_t.year, now_t.month)    # 号上读到的额度合计；和报告页同一口径
    alerts = [{"type": t, "target": tg, "triggered_at": rfc3339(ts), **_alert_target(conn, t, tg)} for t, tg, ts in conn.execute(
        "SELECT type, target, created_at FROM alerts WHERE handled=0 ORDER BY created_at DESC, id DESC")]
    return {"available_accounts": available, "stopped_accounts": stopped, "needs_relogin_accounts": relogin,
            "online_devices": online, "month_usage_total": total, "month_usage_snapshot": snapshot, "open_alerts": alerts,
            "regions": _regions(conn, alerts_mod.sched_cfg(conn, cfg), now)}


def _regions(conn, sc: dict, now: float) -> list:
    """每个区域一行：可借格数、总格数、已用合计、上限合计、超额合计。一个号在一个区域算一格，和借号同一份规则。"""
    out = {}
    for aid in [r[0] for r in conn.execute("SELECT a.id FROM accounts a WHERE NOT " + db.REMOVED_SQL + " ORDER BY a.id")]:
        acct = scheduler._account(conn, aid)       # 已移出的号不算格、不算额度（和报告页的号池总额度同一条规则）
        for sl in db.slots_of(conn, aid):
            row = out.setdefault(sl["region"], {"region": sl["region"], "available_slots": 0, "total_slots": 0,
                                                "used_sum": 0.0, "limit_sum": 0.0, "overage_sum": 0.0, "overage_slots": []})
            row["total_slots"] += 1
            row["available_slots"] += 1 if scheduler.lend_state(conn, acct, sl["region"], sc, now=now)[0] else 0
            if acct["status"] != "relogin":
                row["used_sum"] += sl["used"]
                row["limit_sum"] += sl["limit"]
                row["overage_sum"] += sl["overage"]
            if sl["overage"] > 0:       # 超额是哪个号：只带别名（邮箱只留 @ 前面）和超额数
                row["overage_slots"].append({"alias": (acct["alias"] or "").split("@")[0] or None, "overage": sl["overage"]})
    return sorted(out.values(), key=lambda r: (r["region"] == "", r["region"]))


def _paging(req) -> tuple[int, str]:
    raw = req.query.get("limit", "100")
    if not raw.isdigit() or not 1 <= int(raw) <= 500:
        raise ApiError(400, "invalid_request", "limit 要在 1 到 500 之间")
    return int(raw), req.query.get("cursor", "")


def _ts(v):
    return rfc3339(v) if v is not None else None


def _slot_users(conn, aid: str, region, now: float) -> dict:
    """谁在用：有效租约的人和设备。region 为 None 时不分区域。"""
    sql = ("SELECT p.id, p.name, d.name FROM leases l JOIN people p ON p.id=l.person_id "
           "LEFT JOIN devices d ON d.id=l.device_id "
           "WHERE l.account_id=? AND l.revoked_at IS NULL AND l.expires_at > ?")
    args = [aid, now]
    if region is not None:
        sql += " AND l.region=?"
        args.append(region)
    users = {}
    for pid, pname, dname in conn.execute(sql + " ORDER BY l.id, d.name", args):
        u = users.setdefault(pid, {"person_id": pid, "person_name": pname, "devices": []})
        if dname:
            u["devices"].append(dname)
    return users


def _device_count(conn, aid: str, region, now: float) -> int:
    """在用设备数 = 有效租约条数（一台设备一条）。region 为 None 时是整个号。"""
    sql = "SELECT COUNT(*) FROM leases WHERE account_id=? AND revoked_at IS NULL AND expires_at > ?"
    args = [aid, now]
    if region is not None:
        sql += " AND region=?"
        args.append(region)
    return conn.execute(sql, args).fetchone()[0]


# 最近一次租约怎么结束的。数据里没记原因（老数据）就写 unknown，不猜
_END_STATE = {"released": "released", "switched": "switched", "revoked": "revoked",
              "account_removed": "account_removed", "account_paused": "account_paused", "install_failed": "install_failed", "expired": "expired"}


def _last_lease(conn, aid: str, now: float) -> dict:
    """这个号最近一条租约：state = active / released / switched / revoked / install_failed / expired / unknown / none。"""
    r = conn.execute("SELECT l.created_at, l.expires_at, l.revoked_at, l.end_reason, d.name FROM leases l "
                     "LEFT JOIN devices d ON d.id = l.device_id WHERE l.account_id=? ORDER BY l.id DESC LIMIT 1",
                     (aid,)).fetchone()
    if r is None:
        return {"state": "none", "ended_at": None, "device": None}
    created, exp, revoked_at, reason, dname = r
    if revoked_at is not None:
        return {"state": _END_STATE.get(reason, "unknown"), "ended_at": _ts(revoked_at), "device": dname}
    if exp > now:
        return {"state": "active", "ended_at": None, "device": dname}
    return {"state": "expired", "ended_at": _ts(exp), "device": dname}


def _reading_json(sl, now: float, status: str = "available") -> dict:
    """一份读数（一个槽）的页面字段。relogin 的最后读数仅供排查，不能当作当前额度。"""
    sl = sl or {"used": 0.0, "limit": 0.0, "overage": 0.0, "reset_day": None, "read_at": None}
    stale = status == "relogin" or sl["read_at"] is None or sl["read_at"] < now - READING_STALE_SECS
    state = "relogin_stale" if status == "relogin" else ("stale" if stale else "ok")
    return {"used": sl["used"], "limit": sl["limit"], "overage": sl["overage"], "reset_at": sl["reset_day"],
            "reading_at": _ts(sl["read_at"]), "reading_stale": stale, "reading_state": state}


def _lend_json(conn, acct: dict, region: str, cfg: dict, now: float) -> dict:
    """能不能借、为什么不借：和借号同一个 scheduler.lend_state，sk list 也读这几个字段。"""
    ok, why = scheduler.lend_state(conn, acct, region, cfg, now=now)
    # stop_at 是硬上限，能不能借看 switch_at（lend_state 用 scheduler.lend_line = 换号线）。
    # stop_at 的值和接口都不变；发给设备的租约 stop_at 也仍是硬上限（scheduler._view）。
    sw, st = scheduler.lines(acct, db.slot_for(conn, acct["id"], region), cfg)
    return {"lendable": ok, "why": why, "block_reason": why, "why_text": scheduler.why_text(why, cfg), "switch_at": sw, "stop_at": st,
            "max_devices": int(cfg["pool_max_users"])}


def accounts(req):
    conn, now = req.conn, req.now
    cfg = routes_lease._cfg(req)
    limit, cursor = _paging(req)
    in_review = {r["account_id"] for r in jobs_reports.review_list(conn, req.app.cfg, now)}
    rows = conn.execute(
        "SELECT %s FROM accounts WHERE id > ? ORDER BY id LIMIT ?" % scheduler.ACCOUNT_COLS,
        (cursor, limit + 1)).fetchall()
    more = len(rows) > limit
    items = []
    modes_on = token_mode.in_use(conn, req.app.cfg)
    for row in rows[:limit]:
        acct = scheduler._acct_row(row)
        aid, alias, tags, status, last_lease = row[:5]
        users = _slot_users(conn, aid, None, now)
        slots = []
        for sl in db.slots_of(conn, aid):       # 一个区域一行；区域为空的写「区域未读到」
            su = _slot_users(conn, aid, sl["region"], now)
            slots.append(dict(_reading_json(sl, now, status), region=sl["region"], region_known=bool(sl["region"]),
                              models=db._clean_models_json(sl.get("models_json")) or [],
                              models_at=_ts(sl.get("models_at")),
                              device_count=_device_count(conn, aid, sl["region"], now),
                              users=list(su.values()), **_lend_json(conn, acct, sl["region"], cfg, now)))
        item = {"account_id": aid, "alias": alias, "labels": json.loads(tags),
                "status": _STATUS_OUT.get(status, status), "removed": db.account_removed(conn, aid)}
        item.update(_reading_json(db.slot_for(conn, aid, ""), now, status))   # 顶层是账号级读数（老字段，sk list 用）
        item.update({
            "last_borrowed_at": _ts(last_lease), "last_lease": _last_lease(conn, aid, now), "user_count": len(users), "users": list(users.values()),
            "device_count": _device_count(conn, aid, None, now), "allow_overage": acct["allow_overage"],
            "dedicated": acct["dedicated"],     # 专用：只借给指定了它的设备
            "slots": slots,
            "in_review": aid in in_review,      # 规则只此一份，在 T11 的 review_list（含 T06 的「保留」）
        })
        if modes_on:        # 用过令牌模式设置才带（全 central、没设过覆盖值时响应和以前一样）
            item.update({"token_mode": token_mode.override(conn, aid),          # 覆盖值；null = 跟随全局
                         "token_mode_effective": token_mode.effective(conn, req.app.cfg, aid),
                         "login_busy": device_login.account_busy(conn, aid, now)})      # 有进行中的设备上登录
        item.update(_lend_json(conn, acct, "", cfg, now))
        items.append(item)
    return json_response({"items": items, "next_cursor": items[-1]["account_id"] if more else None})
