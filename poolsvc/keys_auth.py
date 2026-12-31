"""Key 专用设备令牌校验：与旧 auth.DEVICE 完全隔离的两张表。

- 路由登记用 auth.PUBLIC（跳过框架旧设备/网页令牌校验），由本模块校验 Bearer 专用令牌。
- 只在 key_devices 表里查 token_hash；旧 devices.token_hash 在这里查不到（401），
  反过来 Key 专用令牌也不在旧 devices 表，调旧接口同样 401。
- 总开关 keypool_enabled=0 时统一回 503 + Retry-After: 30，客户端可明确退避而不是当成普通 4xx。
"""
from __future__ import annotations

from . import auth, crypto, http_app, key_lease


def key_disabled_response() -> http_app.Response:
    return http_app.json_response(
        {"code": "keypool_disabled", "message": "Key 功能未启用", "details": {}},
        503, headers={"Retry-After": "30"})


def no_key_response(retry_after: int = 30) -> http_app.Response:
    return http_app.json_response(
        {"code": "no_key_available", "message": "暂无可用 Key", "details": {}},
        503, headers={"Retry-After": str(max(1, int(retry_after)))})


def require_key_device(req):
    """返回 key_devices 行字典；失败抛 ApiError（401 / 409 / 503）。"""
    cfg = req.app.cfg
    if not key_lease.enabled(req.conn, cfg):
        raise auth.ApiError(503, "keypool_disabled", "Key 功能未启用", {"retry_after_secs": 30})
    value = req.header("Authorization") or ""
    token = value[7:].strip() if value[:7].lower() == "bearer " and value[7:].strip() else ""
    if not token:
        raise auth.ApiError(401, "token_missing", "缺少 Key 专用令牌")
    row = req.conn.execute(
        "SELECT id, name, max_leases, revoked FROM key_devices WHERE token_hash=?",
        (crypto.hash_token(token),)).fetchone()
    if row is None:
        raise auth.ApiError(401, "token_invalid", "Key 专用令牌无效")
    if row[3]:
        raise auth.ApiError(401, "device_revoked", "该 Key 专用令牌已被吊销")
    return {"id": row[0], "name": row[1], "max_leases": row[2]}
