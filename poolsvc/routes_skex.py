"""页面上传 .skex 入池（H，「退一步」）。只管理员。

请求体 {"file_b64", "passphrase", "confirm_overwrite"}。口令只在请求里：框架日志不记请求体，
审计只写条数和别名，本模块不存、不打印口令。同指纹的号已在池里时先回 409 overwrite_confirm，
页面提示「会覆盖令牌」，确认后带 confirm_overwrite 再发一次，覆盖会写审计。
"""
from __future__ import annotations

import base64
import binascii
import json

from . import audit, auth, crypto, db, skex
from .auth import ApiError

MAX_BODY = 2 * 1024 * 1024          # 约 1.5MB 的文件（base64 后）
OVERWRITE_PREFIX = "这些号已在池里，继续会覆盖它们的令牌："     # 页面靠这个开头认出需要确认
ATTEMPTS_PER_MIN = 5                # 每个管理员每分钟最多试几次（口令猜测要付 scrypt 的代价）


def register(app):
    app.route("POST", "/api/v1/admin/accounts/skex", upload, auth.ADMIN, max_body=MAX_BODY)


def _throttle(req) -> None:
    hits = req.app.services.setdefault("skex_attempts", {})
    who, now = req.identity.person_id, req.now
    recent = [t for t in hits.get(who, []) if t > now - 60]
    if len(recent) >= ATTEMPTS_PER_MIN:
        raise ApiError(429, "rate_limited", "试得太频繁，请稍后再试")
    hits[who] = recent + [now]


def _save(conn, key, item, now) -> str:
    """入池一个条目（写 accounts 老字段，令牌包整体加密）。返回 created 或 updated。"""
    version = 1
    if conn.execute("SELECT 1 FROM accounts WHERE id=?", (item["account_id"],)).fetchone():
        try:
            version = json.loads(db.read_account_token(conn, key, item["account_id"])).get("version", 0) + 1
        except (crypto.DecryptError, ValueError, AttributeError):
            version = 1
    cred = dict(item["credential"], version=version)
    created = db.upsert_account(conn, key, item["account_id"], item["alias"], json.dumps(cred), now=now)
    return "created" if created else "updated"


def upload(req):
    _throttle(req)
    body = req.json()
    password, confirm = body.get("passphrase"), body.get("confirm_overwrite") is True
    try:
        blob = base64.b64decode(body.get("file_b64") or "", validate=True)
    except (binascii.Error, ValueError, TypeError):
        blob = b""
    if not isinstance(password, str) or not password or len(password) > 256 or not blob:
        raise ApiError(400, "skex_failed", skex.MESSAGE)
    try:
        items = skex.accounts_of(skex.decrypt(blob, password))
    except skex.SkexUnsupported:
        raise ApiError(400, "credential_unsupported", skex.UNSUPPORTED_MESSAGE) from None
    except skex.SkexError:
        raise ApiError(400, "skex_failed", skex.MESSAGE) from None
    conn, now = req.conn, req.now
    with db.tx(conn):
        existing = [i["alias"] for i in items
                    if conn.execute("SELECT 1 FROM accounts WHERE id=?", (i["account_id"],)).fetchone()]
        if existing and not confirm:
            raise ApiError(409, "overwrite_confirm", OVERWRITE_PREFIX + "、".join(existing), {"aliases": existing})
        results = [{"alias": i["alias"], "result": _save(conn, req.app.key, i, now)} for i in items]
        audit.write(conn, req.identity.person_id, "account_skex_import", "",
                    after={"accounts": len(items), "overwritten": len(existing),
                           "aliases": [i["alias"] for i in items]}, now=now)
    return {"results": results}
