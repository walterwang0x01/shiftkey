"""管理网页 A：静态文件、会话、总览数据、账号数据（接口约定 2 节第 25 到 27、31 条）。

静态页里不含任何数据，数据都走 /api/v1/web/*。响应里没有令牌、令牌密文、邮箱：
账号查询只选名单里的列，不选 token_cipher。
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from . import auth, config
from .auth import ApiError
from .http_app import bytes_response, json_response, rfc3339

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
PAGE_ORDER = ("overview", "accounts", "people", "audit", "reports")
ONLINE_SECS = 2 * 3600          # 2 小时内续租过算在线（接口约定 8.2）
READING_STALE_SECS = 2 * 3600   # shortcut: 约定没写读数多久算过期，先取 2 小时，T00 定了再改
_ROLE_OUT = {"user": "member"}      # 库里叫 user，接口约定叫 member
_STATUS_OUT = {"relogin": "needs_relogin"}   # 库里叫 relogin，接口约定叫 needs_relogin
_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
          ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".ico": "image/x-icon"}
_STATIC_HEADERS = {"Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'",
                   "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer"}


def register(app):
    app.route("GET", "/", index, auth.PUBLIC)
    app.route("GET", "/web/{rest:path}", static, auth.PUBLIC)
    app.route("GET", "/api/v1/web/session", session, auth.WEB)
    app.route("GET", "/api/v1/web/overview", overview, auth.VIEWER)
    app.route("GET", "/api/v1/web/accounts", accounts, auth.VIEWER)


# ---------- 静态文件 ----------

def page_names() -> list[str]:
    """web/pages/ 下有哪些页面，菜单按这个列。已知页面按固定顺序，其余按名字排在后面。"""
    d = os.path.join(WEB_DIR, "pages")
    names = [f[:-3] for f in os.listdir(d) if f.endswith(".js")] if os.path.isdir(d) else []
    return sorted(names, key=lambda n: (PAGE_ORDER.index(n) if n in PAGE_ORDER else len(PAGE_ORDER), n))


def _read(rel: str) -> bytes:
    root = os.path.realpath(WEB_DIR)
    full = os.path.realpath(os.path.join(root, rel))
    if os.path.commonpath([root, full]) != root or not os.path.isfile(full):
        raise ApiError(404, "not_found", "没有这个文件")
    with open(full, "rb") as f:
        return f.read()


def _static(rel: str):
    ext = os.path.splitext(rel)[1].lower()
    if ext not in _TYPES:
        raise ApiError(404, "not_found", "没有这个文件")
    return bytes_response(_read(rel), _TYPES[ext], headers=dict(_STATIC_HEADERS))


def index(req):
    html = _read("index.html").decode("utf-8").replace("__PAGES__", json.dumps(page_names()))
    return bytes_response(html.encode("utf-8"), _TYPES[".html"], headers=dict(_STATIC_HEADERS))


def static(req):
    return _static(req.params["rest"])


# ---------- 数据接口 ----------

def session(req):
    who = req.identity
    return {"person": {"person_id": who.person_id, "name": who.name, "role": _ROLE_OUT.get(who.role, who.role)},
            "csrf_token": auth.csrf_for(who.session_token)}


def _month_start(now: float) -> float:
    t = datetime.fromtimestamp(now, timezone.utc)
    return datetime(t.year, t.month, 1, tzinfo=timezone.utc).timestamp()


def overview(req):
    conn, now, cfg = req.conn, req.now, req.app.cfg
    stop_at = config.get(conn, cfg, "pool_stop_at")
    max_users = config.get(conn, cfg, "pool_max_users")
    available = stopped = relogin = 0
    for _id, status, used, leases in conn.execute(
            "SELECT a.id, a.status, a.used, (SELECT COUNT(*) FROM leases l WHERE l.account_id=a.id "
            "AND l.revoked_at IS NULL AND l.expires_at > ?) FROM accounts a", (now,)):
        if status == "relogin":
            relogin += 1
        elif status == "available":
            if used >= stop_at:
                stopped += 1
            elif leases < max_users:
                available += 1
    online = conn.execute("SELECT COUNT(*) FROM devices WHERE revoked=0 AND last_renew_at > ?",
                          (now - ONLINE_SECS,)).fetchone()[0]
    total = conn.execute("SELECT COALESCE(SUM(credit),0) FROM usage WHERE period_end >= ?",
                         (_month_start(now),)).fetchone()[0]
    alerts = [{"type": t, "target": tg, "triggered_at": rfc3339(ts)} for t, tg, ts in conn.execute(
        "SELECT type, target, created_at FROM alerts WHERE handled=0 ORDER BY created_at DESC, id DESC")]
    return {"available_accounts": available, "stopped_accounts": stopped, "needs_relogin_accounts": relogin,
            "online_devices": online, "month_usage_total": total, "open_alerts": alerts}


def _paging(req) -> tuple[int, str]:
    raw = req.query.get("limit", "100")
    if not raw.isdigit() or not 1 <= int(raw) <= 500:
        raise ApiError(400, "invalid_request", "limit 要在 1 到 500 之间")
    return int(raw), req.query.get("cursor", "")


def _ts(v):
    return rfc3339(v) if v is not None else None


def accounts(req):
    conn, now = req.conn, req.now
    limit, cursor = _paging(req)
    idle_line = now - config.get(conn, req.app.cfg, "idle_review_days") * 86400
    rows = conn.execute(
        "SELECT id, alias, tags, status, used, quota_limit, overage, reset_day, read_at, last_lease_at, "
        "created_at FROM accounts WHERE id > ? ORDER BY id LIMIT ?", (cursor, limit + 1)).fetchall()
    more = len(rows) > limit
    items = []
    for aid, alias, tags, status, used, qlimit, overage, reset, read_at, last_lease, created in rows[:limit]:
        users = {}
        for pid, pname, dname in conn.execute(
                "SELECT p.id, p.name, d.name FROM leases l JOIN people p ON p.id=l.person_id "
                "LEFT JOIN lease_devices ld ON ld.lease_id=l.id LEFT JOIN devices d ON d.id=ld.device_id "
                "WHERE l.account_id=? AND l.revoked_at IS NULL AND l.expires_at > ? ORDER BY l.id, d.name",
                (aid, now)):
            u = users.setdefault(pid, {"person_id": pid, "person_name": pname, "devices": []})
            if dname:
                u["devices"].append(dname)
        items.append({
            "account_id": aid, "alias": alias, "labels": json.loads(tags), "status": _STATUS_OUT.get(status, status),
            "used": used, "limit": qlimit, "overage": overage, "reset_at": reset, "reading_at": _ts(read_at),
            "reading_stale": read_at is None or read_at < now - READING_STALE_SECS,
            "last_borrowed_at": _ts(last_lease), "user_count": len(users), "users": list(users.values()),
            # shortcut: 复核名单由 T11 定，这里先按「闲置天数没人借」算，T06 的「保留」落库后再接
            "in_review": status != "disabled" and (last_lease if last_lease is not None else created) < idle_line,
        })
    return json_response({"items": items, "next_cursor": items[-1]["account_id"] if more else None})
