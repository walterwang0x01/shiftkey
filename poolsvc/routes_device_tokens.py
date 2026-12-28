"""设备令牌模式的账号接口：按号设模式、看哪些设备拿过完整令牌包，以及设备本机刷新后回传令牌包。

回传（POST /api/v1/leases/{lease_id}/credential）只收持有这个号有效租约的设备；号池只在新包的访问令牌过期时刻
比库里晚时才覆盖（device_tokens.accept_update），被拒不影响续租。令牌包只在请求体里，不进日志、审计、错误文字。
"""
from __future__ import annotations

from . import auth, db, device_tokens, routes_lease, scheduler, token_mode
from .auth import ApiError
from .http_app import rfc3339

MAX_DATA = 200000


def register(app):
    app.route("POST", "/api/v1/admin/accounts/{account_id}/token-mode", set_mode, auth.ADMIN, max_body=1024)
    app.route("GET", "/api/v1/admin/accounts/{account_id}/full-holders", full_holders, auth.VIEWER)
    app.route("POST", "/api/v1/leases/{lease_id}/credential", credential_update, auth.DEVICE, max_body=262144)


def _must_exist(conn, aid):
    if not conn.execute("SELECT 1 FROM accounts WHERE id=?", (aid,)).fetchone():
        raise ApiError(404, "not_found", "没有这个账号")


def set_mode(req):
    """账号页「令牌模式」：follow 跟随全局 / central / device。生效模式变了写审计 account_token_mode。"""
    mode = (req.json() if req.body else {}).get("mode")
    if not isinstance(mode, str) or mode not in token_mode.CHOICES:
        raise ApiError(400, "invalid_request", "mode 只能是 follow、central 或 device")
    conn, aid = req.conn, req.params["account_id"]
    with db.tx(conn):
        _must_exist(conn, aid)
        if db.account_removed(conn, aid):
            raise ApiError(409, "account_removed", "这个号已移出号池，要先恢复")
        return token_mode.set_override(conn, req.app.cfg, aid, token_mode.CHOICES[mode], req.identity.person_id,
                                       req.now)


def full_holders(req):
    """哪些设备拿过这个号的完整令牌包。held = 号池最后发给它的是完整包；has_lease = 现在还持有这个号的租约。"""
    conn, aid = req.conn, req.params["account_id"]
    _must_exist(conn, aid)
    grace = routes_lease._cfg(req)["lease_grace_secs"]
    items = device_tokens.holders(conn, aid, grace, req.now)
    for it in items:
        it["first_at"], it["last_at"] = rfc3339(it["first_at"]), rfc3339(it["last_at"])
    return {"items": items}


@routes_lease._mapped
def credential_update(req):
    lease_id = routes_lease._lease_id(req)
    cred = req.json().get("credential")
    if not isinstance(cred, dict) or cred.get("kind") != "full" or not isinstance(cred.get("data_b64"), str) \
            or not 1 <= len(cred["data_b64"]) <= MAX_DATA:
        raise ApiError(400, "invalid_request", "credential 必须是 {kind: full, data_b64}")
    who, conn = req.identity, req.conn
    cfg = routes_lease._cfg(req)
    with db.tx(conn):
        routes_lease._require_active(conn, who)
        row = scheduler.check_lease(conn, lease_id, who.person_id, cfg, now=req.now, device_id=who.device_id)
        return device_tokens.accept_update(conn, req.app, row["account_id"], who.device_id,
                                           {"data_b64": cred["data_b64"]}, req.now, who.person_id)
