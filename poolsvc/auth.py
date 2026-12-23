"""身份校验：设备令牌（库里只存哈希）、网页会话、角色检查、网页 CSRF。

路由登记时写 access，取值是下面五个常量：
  PUBLIC  无需登录
  DEVICE  只收设备令牌（任何有效设备，含管理员和查看者的设备）
  WEB     只收网页会话
  VIEWER  设备令牌或网页会话，角色 viewer 或 admin
  ADMIN   设备令牌或网页会话，角色 admin
校验失败抛 ApiError，错误码照接口约定第 1.5、9 节。令牌值永远不进日志和错误体。
"""
from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass

from . import crypto, db

PUBLIC, DEVICE, WEB, VIEWER, ADMIN = "public", "device", "web", "viewer", "admin"
ACCESS_KINDS = (PUBLIC, DEVICE, WEB, VIEWER, ADMIN)
SESSION_COOKIE = "pool_session"
CSRF_HEADER = "X-CSRF-Token"
_SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


class ApiError(Exception):
    """路由里抛它就返回 {"code","message","request_id","details"} 错误体。"""

    def __init__(self, status: int, code: str, message: str = "", details: dict | None = None):
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message or code
        self.details = details or {}


@dataclass
class Identity:
    kind: str                  # "device" 或 "web"
    person_id: str
    name: str
    role: str                  # admin / viewer / user
    device_id: str | None = None
    session_token: str | None = None   # 只在 web 时有，别写进任何输出

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def is_viewer(self) -> bool:
        return self.role in ("viewer", "admin")


def csrf_for(session_token: str) -> str:
    """网页会话对应的 CSRF 值（由会话令牌派生，不另存）。T05 的 /api/v1/web/session 返回它。"""
    return hashlib.sha256(b"pool-csrf:" + session_token.encode("utf-8")).hexdigest()


def create_web_session(conn, person_id: str, *, now: float, ttl: float) -> str:
    """建网页会话，返回会话令牌（只放进 Set-Cookie）。库里只存哈希。"""
    token = crypto.new_token()
    conn.execute("INSERT INTO web_sessions(token_hash, person_id, created_at, expires_at) VALUES(?,?,?,?)",
                 (crypto.hash_token(token), person_id, now, now + ttl))
    return token


def delete_web_session(conn, token: str) -> None:
    conn.execute("DELETE FROM web_sessions WHERE token_hash=?", (crypto.hash_token(token),))


def _bearer(req) -> str | None:
    value = req.header("Authorization")
    if value and value[:7].lower() == "bearer " and value[7:].strip():
        return value[7:].strip()
    return None


def _device_identity(req, token: str) -> Identity:
    dev = db.find_device_by_token(req.conn, token)
    if dev is None:
        raise ApiError(401, "token_invalid", "设备令牌无效，请重新 sk pool join")
    if dev["revoked"]:
        raise ApiError(401, "device_revoked", "这台设备已被吊销")
    if dev["person_status"] != "active":
        raise ApiError(403, "person_disabled", "这个人已停用")
    row = req.conn.execute("SELECT name FROM people WHERE id=?", (dev["person_id"],)).fetchone()
    return Identity("device", dev["person_id"], row[0] if row else "", dev["role"], device_id=dev["id"])


# 还在用生成的密码时，网页会话只能看会话信息和改密码
_MUST_CHANGE_OK = ("/api/v1/web/session", "/api/v1/web/password")


def _web_identity(req, token: str) -> Identity:
    row = req.conn.execute(
        "SELECT s.expires_at, p.id, p.name, p.status, p.role FROM web_sessions s "
        "JOIN people p ON p.id = s.person_id WHERE s.token_hash=?", (crypto.hash_token(token),)).fetchone()
    if row is None or row[0] <= req.now:
        raise ApiError(401, "session_expired", "网页登录已过期，请重新登录")
    if row[3] != "active":
        raise ApiError(403, "person_disabled", "这个人已停用")
    if req.method not in _SAFE_METHODS:
        got = req.header(CSRF_HEADER) or ""
        if not hmac.compare_digest(got, csrf_for(token)):
            raise ApiError(403, "forbidden", "缺少或错误的 CSRF 令牌")
    from . import local_login      # 放在函数里：local_login 也会引用 auth
    local = local_login.info_for_person(req.conn, row[1])
    if local and local["must_change"] and req.path not in _MUST_CHANGE_OK:
        raise ApiError(403, "password_change_required", "先改掉初始密码")
    return Identity("web", row[1], row[2], row[4], session_token=token)


def authenticate(req, access: str) -> Identity | None:
    """按 access 校验，返回 Identity（PUBLIC 返回 None）。"""
    if access == PUBLIC:
        return None
    bearer = _bearer(req)
    cookie = req.cookies.get(SESSION_COOKIE)
    if access == DEVICE:
        if not bearer:
            raise ApiError(401, "token_missing", "没有带设备令牌")
        return _device_identity(req, bearer)
    if access == WEB:
        if not cookie:
            raise ApiError(401, "token_missing", "没有网页登录")
        return _web_identity(req, cookie)
    if access not in (VIEWER, ADMIN):
        raise ValueError("未知 access: %r" % (access,))
    if bearer:
        who = _device_identity(req, bearer)
    elif cookie:
        who = _web_identity(req, cookie)
    else:
        raise ApiError(401, "token_missing", "没有带凭据")
    ok = who.is_admin if access == ADMIN else who.is_viewer
    if not ok:
        raise ApiError(403, "forbidden", "角色不够")
    return who
