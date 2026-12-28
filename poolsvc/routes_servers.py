"""添加服务器（F）：一次性码、登记后待批准、服务器负责人、待转交。

流程：管理员生成码（10 分钟、只能用一次）-> 服务器 sk pool join --code -> 出现在「待批准」
-> 管理员批准 -> 服务器轮询时才拿到设备令牌（只发一次）。批准前、拒绝后、码过期或用过后都拿不到令牌。
管理员生成码即视为批准（默认）；生成时勾选「还要批准」才进待批准。管理员动作只收网页会话（带 CSRF）。待批准的申请不进 devices 表。
"""
from __future__ import annotations

import os
import re
import secrets

from . import audit, auth, crypto, db, device_login, device_settings, servers_db, token_mode
from .auth import ApiError
from .http_app import bytes_response, rfc3339

OS_NAMES = ("darwin", "linux", "windows")
POLL_INTERVAL_SECS = 5
DEFAULT_BRANCH = "feat/pool-loop-probe"      # 客户端分支，生成命令时可改
_BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]{1,100}$")
SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "install_client.sh")
HITS_PER_MIN = 10          # 同一来源（取代理头，没有就算同一个）每分钟登记次数
FAILS_PER_MIN = 30         # 全局每分钟失败次数，超了先锁
LOCK_SECS = 300


def register(app):
    servers_db.init_for_app(app)
    base = "/api/v1/admin/servers"
    app.route("POST", base + "/codes", create_code, auth.WEB, max_body=2048)
    app.route("GET", base + "/pending", pending, auth.WEB)
    app.route("POST", base + "/requests/{request_id}/approve", approve, auth.WEB)
    app.route("POST", base + "/requests/{request_id}/reject", reject, auth.WEB)
    app.route("GET", base, servers, auth.VIEWER)
    app.route("POST", base + "/{device_id}/transfer", transfer, auth.WEB, max_body=2048)
    app.route("GET", "/install-client.sh", install_script, auth.PUBLIC)
    app.route("POST", "/auth/server/register", register_server, auth.PUBLIC, max_body=2048)
    app.route("POST", "/auth/server/poll", poll, auth.PUBLIC, max_body=1024)


def _conn(req):
    servers_db.init(req.conn)
    return req.conn


def _admin(req):
    if not req.identity.is_admin:
        raise ApiError(403, "forbidden", "角色不够")


def _bad(msg):
    return ApiError(400, "invalid_request", msg)


def _name(value) -> str:
    if not isinstance(value, str) or not (1 <= len(value.strip()) <= 64):
        raise _bad("name 要 1 到 64 个字")
    return value.strip()


def _active_person(conn, person_id):
    row = conn.execute("SELECT id, name FROM people WHERE id=? AND status='active' AND id<>?",
                       (person_id if isinstance(person_id, str) else "", servers_db.POOL_PERSON)).fetchone()
    if row is None:
        raise _bad("负责人不存在或已停用")
    return row


# ---------- 管理员：生成码 ----------

def create_code(req):
    _admin(req)
    conn, now = _conn(req), req.now
    body = req.json()
    name = _name(body.get("name"))
    owner = _active_person(conn, body.get("owner_person_id"))
    branch = body.get("branch") or DEFAULT_BRANCH
    if not isinstance(branch, str) or not _BRANCH_RE.fullmatch(branch):
        raise _bad("branch 不合法")
    needs = body.get("needs_approval") is True
    code = servers_db.new_code()
    with db.tx(conn):
        conn.execute("INSERT INTO join_codes(code_hash, name, owner, created_by, created_at, expires_at, needs_approval) "
                     "VALUES (?,?,?,?,?,?,?)", (crypto.hash_token(servers_db.normalize_code(code)), name, owner[0],
                                                req.identity.person_id, now, now + servers_db.CODE_TTL_SECS, int(needs)))
        audit.write(conn, req.identity.person_id, "server_code_create", name,
                    after={"owner": owner[0], "needs_approval": needs}, now=now)
    url = req.app.cfg.public_url.rstrip("/") if req.app.cfg.public_url else ""
    # 有对外地址：一条命令装完（下载客户端、加入、常驻服务）；没有就只给加入命令
    cmd = ("curl -fsSL %s/install-client.sh | SHIFTKEY_JOIN_CODE=%s sh -s -- --url %s --branch %s" % (url, code, url, branch)
           if url else "SHIFTKEY_JOIN_CODE=%s sk pool join" % code)
    return 201, {"code": code, "command": cmd, "expires_in": servers_db.CODE_TTL_SECS,
                 "expires_at": rfc3339(now + servers_db.CODE_TTL_SECS), "needs_approval": needs}


# ---------- 服务器：安装脚本、用码登记、轮询 ----------

def install_script(req):
    """一键安装脚本。里面没有密钥和码，码由命令行参数带进来。"""
    with open(SCRIPT, "rb") as f:
        return bytes_response(f.read(), "text/x-shellscript; charset=utf-8")


def _limiter(app) -> dict:
    return app.services.setdefault("server_register_limiter", {"hits": {}, "fails": [], "locked_until": 0.0})


def _throttle(req, key: str) -> None:
    """登记接口限速：同来源每分钟次数；全局失败太多先锁一段时间。"""
    lim, now = _limiter(req.app), req.now
    if now < lim["locked_until"]:
        raise ApiError(429, "rate_limited", "尝试太多，稍后再试")
    hits = [t for t in lim["hits"].get(key, []) if t > now - 60]
    if len(hits) >= HITS_PER_MIN:
        raise ApiError(429, "rate_limited", "尝试太多，稍后再试")
    hits.append(now)
    lim["hits"] = {k: v for k, v in lim["hits"].items() if v and v[-1] > now - 60}
    lim["hits"][key] = hits


def _note_failure(req) -> None:
    lim, now = _limiter(req.app), req.now
    lim["fails"] = [t for t in lim["fails"] if t > now - 60] + [now]
    if len(lim["fails"]) >= FAILS_PER_MIN and now >= lim["locked_until"]:
        lim["locked_until"] = now + LOCK_SECS
        audit.write(req.conn, "system:servers", "server_register_locked", "", after={"secs": LOCK_SECS}, now=now)


def _invalid_code():
    return ApiError(400, "invalid_code", "码无效、已过期或已用过")


def register_server(req):
    conn, now = _conn(req), req.now
    _throttle(req, (req.header("X-Forwarded-For") or "").split(",")[0].strip()[:64])   # shortcut: 没有对端地址，只能取代理头
    body = req.json()
    code, os_name = body.get("code"), body.get("os")
    if not isinstance(code, str) or not (1 <= len(code) <= 64) or os_name not in OS_NAMES:
        raise _bad("code、device_name、os 不合法")
    reported = _name(body.get("device_name"))
    poll_code = crypto.new_token()
    h = crypto.hash_token(servers_db.normalize_code(code))
    try:
        with db.tx(conn):
            if conn.execute("SELECT COUNT(*) FROM server_requests WHERE status='pending' AND expires_at > ?",
                            (now,)).fetchone()[0] >= servers_db.MAX_PENDING:
                raise ApiError(429, "too_many_pending", "待批准的设备太多，请先处理")
            # 一条 UPDATE 判断：同一个码并发使用，只有一个请求的 rowcount 是 1
            if conn.execute("UPDATE join_codes SET used=1 WHERE code_hash=? AND used=0 AND expires_at>?",
                            (h, now)).rowcount != 1:
                raise _invalid_code()
            row = conn.execute("SELECT id, name, owner, needs_approval FROM join_codes WHERE code_hash=?", (h,)).fetchone()
            status = "pending" if row[3] else "approved"     # 默认：管理员生成码就是批准
            conn.execute("INSERT INTO server_requests(poll_hash, code_id, name, owner, reported_name, reported_os, "
                         "status, created_at, expires_at) VALUES (?,?,?,?,?,?,?,?,?)",
                         (crypto.hash_token(poll_code), row[0], row[1], row[2], reported, os_name, status, now,
                          now + servers_db.REQUEST_TTL_SECS))
            audit.write(conn, "server:" + row[1], "server_register", row[1],
                        after={"owner": row[2], "status": status}, now=now)
    except ApiError as e:
        if e.code == "invalid_code":
            _note_failure(req)
        raise
    return {"poll_code": poll_code, "expires_in": servers_db.REQUEST_TTL_SECS, "interval": POLL_INTERVAL_SECS}


def poll(req):
    conn, now = _conn(req), req.now
    code = req.json().get("poll_code")
    if not isinstance(code, str) or not code:
        raise _bad("缺少 poll_code")
    row = conn.execute("SELECT id, status, name, reported_os, owner, expires_at FROM server_requests "
                       "WHERE poll_hash=?", (crypto.hash_token(code),)).fetchone()
    if row is None or row[5] <= now or row[1] == "used":
        raise ApiError(410, "poll_expired", "轮询码已过期、已用过或不存在")
    if row[1] == "pending":
        return {"status": "pending"}
    if row[1] == "denied":
        raise ApiError(403, "access_denied", "管理员拒绝了这台服务器")
    token, device_id = crypto.new_token(), "d_" + secrets.token_hex(8)
    with db.tx(conn):
        # 先抢「用一次」：只有把 approved 改成 used 的那个请求能拿到令牌
        if conn.execute("UPDATE server_requests SET status='used' WHERE id=? AND status='approved'",
                        (row[0],)).rowcount != 1:
            raise ApiError(410, "poll_expired", "轮询码已过期、已用过或不存在")
        pool = servers_db.ensure_pool_person(conn, now)
        db.add_device(conn, device_id, pool, token, now=now, name=row[2], os_name=row[3])
        active = conn.execute("SELECT 1 FROM people WHERE id=? AND status='active'", (row[4],)).fetchone()
        conn.execute("INSERT INTO server_meta(device_id, owner, status) VALUES (?,?,?)",
                     (device_id, row[4], "active" if active else "pending_transfer"))
        audit.write(conn, pool, "device_register", device_id, after={"name": row[2], "owner": row[4]}, now=now)
    return {"status": "done", "device_token": token, "device_id": device_id,
            "person": {"person_id": pool, "name": pool, "role": "member"}}


# ---------- 管理员：待批准、批准、拒绝 ----------

def pending(req):
    _admin(req)
    conn = _conn(req)
    rows = conn.execute("SELECT r.id, r.name, r.owner, p.name, r.reported_name, r.reported_os, r.created_at "
                        "FROM server_requests r LEFT JOIN people p ON p.id = r.owner "
                        "WHERE r.status='pending' AND r.expires_at > ? ORDER BY r.id", (req.now,)).fetchall()
    return {"items": [{"request_id": str(r[0]), "name": r[1], "owner_person_id": r[2], "owner_name": r[3],
                       "reported_name": r[4], "reported_os": r[5], "requested_at": rfc3339(r[6])} for r in rows]}


def _decide(req, new_status, action):
    _admin(req)
    conn, now = _conn(req), req.now
    rid = req.params["request_id"]
    with db.tx(conn):
        row = conn.execute("SELECT r.id, r.name, r.owner, r.reported_name, c.created_by FROM server_requests r "
                           "JOIN join_codes c ON c.id = r.code_id WHERE r.id=? AND r.status='pending' "
                           "AND r.expires_at > ?", (int(rid) if rid.isdigit() else -1, now)).fetchone()
        if row is None:
            raise ApiError(404, "not_found", "没有这个待批准的申请")
        if new_status == "approved" and not conn.execute(
                "SELECT 1 FROM people WHERE id=? AND status='active'", (row[2],)).fetchone():
            raise ApiError(409, "owner_disabled", "负责人已停用，先拒绝这个申请")
        conn.execute("UPDATE server_requests SET status=? WHERE id=?", (new_status, row[0]))
        audit.write(conn, req.identity.person_id, action, row[1],
                    after={"owner": row[2], "reported_name": row[3], "code_created_by": row[4]}, now=now)
    return {"request_id": str(row[0]), "status": new_status}


def approve(req):
    return _decide(req, "approved", "server_approve")


def reject(req):
    return _decide(req, "denied", "server_reject")


# ---------- 服务器列表、转交 ----------

def servers(req):
    conn = _conn(req)
    modes_on = token_mode.in_use(conn, req.app.cfg)       # 全 central 时不多带「在这台机器上登录」三项（和以前一样）
    rows = conn.execute("SELECT d.id, d.name, d.os, d.revoked, m.status, m.owner, p.name, d.last_renew_at "
                        "FROM server_meta m JOIN devices d ON d.id = m.device_id "
                        "LEFT JOIN people p ON p.id = m.owner ORDER BY d.id").fetchall()
    return {"items": [{"device_id": r[0], "name": r[1], "os": r[2], "revoked": bool(r[3]), "status": r[4],
                       "owner_person_id": r[5], "owner_name": r[6],
                       "last_renew_at": rfc3339(r[7]) if r[7] else None,
                       **device_settings.device_view(conn, r[0], req.now),
                       **(device_login.device_fields(conn, r[0], req.now) if modes_on else {})} for r in rows]}


def transfer(req):
    _admin(req)
    conn, now = _conn(req), req.now
    device_id = req.params["device_id"]
    owner = _active_person(conn, req.json().get("owner_person_id"))
    with db.tx(conn):
        row = conn.execute("SELECT m.owner, d.revoked FROM server_meta m JOIN devices d ON d.id = m.device_id "
                           "WHERE m.device_id=?", (device_id,)).fetchone()
        if row is None:
            raise ApiError(404, "not_found", "没有这台服务器")
        if row[1]:
            raise ApiError(409, "device_revoked", "这台服务器已吊销")
        conn.execute("UPDATE server_meta SET owner=?, status='active' WHERE device_id=?", (owner[0], device_id))
        audit.write(conn, req.identity.person_id, "server_transfer", device_id,
                    before={"owner": row[0]}, after={"owner": owner[0]}, now=now)
    return {"device_id": device_id, "owner_person_id": owner[0], "status": "active"}
