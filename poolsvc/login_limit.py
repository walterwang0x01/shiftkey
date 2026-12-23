"""账号密码登录限频：同一用户名连输 5 次锁 15 分钟；同一来源 IP 10 分钟内输错 20 次锁这个 IP 15 分钟。

锁住期间返回 429，提示不说用户名存不存在，密码对也不放行。成功登录清零该用户名的计数。
每次锁定写一条审计（login_locked），并发一条红色告警（alerts 表 type=login_locked）；同一对象一小时最多一条。
计数放在内存（和 routes_servers 的限频一样，重启清零）；shortcut: 重启后计数清零，多进程部署时要改放库里。
来源 IP 取代理头 X-Forwarded-For 的最后一项：只有号池放在会追加这个头的反向代理后面时才可靠，
直接对外时客户端可以自己写这个头，IP 限频不可靠；没有这个头就只按用户名限。
"""
from __future__ import annotations

from . import alerts, audit, local_login, notify
from .auth import ApiError

USER_FAILS, USER_WINDOW = 5, 15 * 60
IP_FAILS, IP_WINDOW = 20, 10 * 60
LOCK_SECS = 15 * 60
ALERT_GAP = 3600
LOGIN_LOCKED = "login_locked"
MESSAGE = "尝试太多，15 分钟后再试"


def locked_error() -> ApiError:
    return ApiError(429, "rate_limited", MESSAGE)


def client_ip(req) -> str:
    return (req.header("X-Forwarded-For") or "").split(",")[-1].strip()[:64]


def _state(app) -> dict:
    return app.services.setdefault("login_limiter", {"user": {}, "ip": {}})


def _slot(state: dict, kind: str, key: str) -> dict:
    return state[kind].setdefault(key, {"fails": [], "locked_until": 0.0})


def _keys(req, username: str) -> list:
    keys = [("user", (username or "").strip().lower()[:64])]
    ip = client_ip(req)
    if ip:
        keys.append(("ip", ip))
    return keys


def _db_unlocked(req, username: str) -> bool:
    """真有这个本地账号、库里已经没锁（例如服务器上跑了 reset-admin-password）：以库为准，内存里的锁作废。"""
    local_login.ensure_table(req.conn)
    row = req.conn.execute("SELECT locked_until FROM local_logins WHERE username=?", ((username or "").strip(),)).fetchone()
    return row is not None and not (row[0] and row[0] > req.now)


def check(req, username: str) -> None:
    """锁着就抛 429。要在校验密码之前调。"""
    state = _state(req.app)
    for kind, key in _keys(req, username):
        slot = state[kind].get(key)
        if slot and req.now < slot["locked_until"] and not (kind == "user" and _db_unlocked(req, username)):
            raise locked_error()


def succeeded(req, username: str) -> None:
    state = _state(req.app)
    state["user"].pop((username or "").strip().lower()[:64], None)


def failed(req, username: str) -> bool:
    """记一次输错。返回这次是否刚好锁上（调用方据此回 429）。要在事务外调（会发告警）。"""
    state, now, hit = _state(req.app), req.now, False
    for kind in state:      # 防止乱填用户名把内存撑大：清掉已解锁且窗口外的
        if len(state[kind]) > 1000:
            state[kind] = {k: v for k, v in state[kind].items()
                           if v["locked_until"] > now or (v["fails"] and v["fails"][-1] > now - USER_WINDOW)}
    for kind, key in _keys(req, username):
        limit, window = (USER_FAILS, USER_WINDOW) if kind == "user" else (IP_FAILS, IP_WINDOW)
        slot = _slot(state, kind, key)
        slot["fails"] = [t for t in slot["fails"] if t > now - window] + [now]
        if len(slot["fails"]) >= limit:
            slot["fails"], slot["locked_until"] = [], now + LOCK_SECS
            _announce(req, kind, key)
            hit = True
    return hit


def _announce(req, kind: str, key: str) -> None:
    conn, now = req.conn, req.now
    target = "%s:%s" % (kind, key)
    audit.write(conn, "system", LOGIN_LOCKED, target, after={"secs": LOCK_SECS}, now=now)
    if conn.execute("SELECT 1 FROM alerts WHERE type=? AND target=? AND created_at > ?",
                    (LOGIN_LOCKED, target, now - ALERT_GAP)).fetchone():
        return
    conn.execute("INSERT INTO alerts(type, target, created_at) VALUES (?,?,?)", (LOGIN_LOCKED, target, now))
    text = "登录被锁定：%s 连续输错太多次，已锁 %d 分钟" % ("用户名 " + key if kind == "user" else "来源 " + key, LOCK_SECS // 60)
    who = ("用户名 " + key, "Username " + key) if kind == "user" else ("来源 " + key, "Source " + key)
    mins = LOCK_SECS // 60
    cells = [("**%s**" % who[0], "**%s**" % who[1]), ("连续输错太多次", "Too many wrong passwords"),
             ("<font color='red'>已锁 %d 分钟</font>" % mins, "<font color='red'>Locked for %d min</font>" % mins)]
    fix = ("看审计页有没有人在猜密码；是自己输错就等 %d 分钟" % mins, "Check the Audit log for password guessing; if it was you, wait %d minutes" % mins)
    card = notify.card_v2(("登录被锁定", "Login locked"), notify.RED,
                          [notify.row(cells)] + alerts._footer(req.app, "audit", now, fix))
    if notify.send_card(req.app, "[号池告警] " + text, card):
        conn.execute("UPDATE alerts SET sent=1 WHERE type=? AND target=? AND created_at=?", (LOGIN_LOCKED, target, now))
