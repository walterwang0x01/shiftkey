"""设备自己的三件事：卸载时自我吊销、主机名变了自动改显示名、管理员手动改名。

POST /api/v1/device/leave                   设备卸载前告诉号池「我走了」：标成已吊销、收回它的租约、写审计（设备凭自己的令牌）
POST /api/v1/admin/devices/{id}/rename      管理员改显示名；改过的设备不再被主机名覆盖
sync_hostname(req)                          续借、借号、换号、上报时调：请求头 X-Device-Hostname 和库里的名字不同就更新（设备编号不变）
"""
from __future__ import annotations

import re
import urllib.parse

from . import audit, auth, db
from .auth import ApiError

HOST_HEADER = "X-Device-Hostname"
BUILD_HEADER = "X-Client-Build"
PENDING_HEADER = "X-Client-Pending-Build"      # 新程序已换到磁盘上、这个进程还没重启时才带
CAPS_HEADER = "X-Client-Caps"                  # 客户端能力（逗号分隔）；只有 Linux 上的 sk watch 带 device-login
_BUILD_RE = re.compile(r"^[0-9A-Za-z.-]{1,20}\+[0-9a-f]{12}$")
_CAPS_RE = re.compile(r"^[a-z0-9-]+(,[a-z0-9-]+)*$")
SEEN_EVERY_SECS = 60
MAX_NAME = 64
SELF_ACTOR_NOTE = "device_self_uninstall"


def register(app):
    app.route("POST", "/api/v1/device/leave", leave, auth.DEVICE, max_body=256)
    app.route("POST", "/api/v1/admin/devices/{device_id}/rename", rename, auth.ADMIN, max_body=1024)


def clean_name(raw) -> str:
    """只收可打印、不含控制字符的名字，最长 64 个字；不合格返回空串（调用方当作没带）。"""
    if not isinstance(raw, str):
        return ""
    name = raw.strip()
    if not name or len(name) > MAX_NAME or any(ord(c) < 32 or ord(c) == 127 for c in name):
        return ""
    return name


def sync_build(req) -> None:
    """设备自报客户端程序版本（请求头 X-Client-Build）。老客户端不带就什么都不改；格式不对也不改。
    同时记「待重启的版本」（X-Client-Pending-Build）：带了且格式对就记，不带或不对就清空。"""
    who = req.identity
    raw = req.header(BUILD_HEADER)
    if raw and who.device_id and _BUILD_RE.match(raw):
        pending = req.header(PENDING_HEADER) or ""
        pending = pending if _BUILD_RE.match(pending) else ""
        req.conn.execute("UPDATE devices SET client_build=?, client_pending_build=? WHERE id=? "
                         "AND (client_build<>? OR client_pending_build<>?)", (raw, pending, who.device_id, raw, pending))
    caps = req.header(CAPS_HEADER)
    if caps and who.device_id and len(caps) <= 64 and _CAPS_RE.match(caps):     # 不带或不合格：什么都不写
        req.conn.execute("UPDATE devices SET client_caps=?, seen_at=CASE WHEN seen_at IS NULL OR ? - seen_at > ? "
                         "THEN ? ELSE seen_at END WHERE id=?", (caps, req.now, SEEN_EVERY_SECS, req.now, who.device_id))


def sync_hostname(req) -> None:
    """设备自报主机名（请求头，百分号编码）。老客户端不带就什么都不改；管理员手动改过名的设备不覆盖。
    同时记下客户端程序版本（sync_build），所有调它的地方（借号、续借、换号、上报）都顺带更新。"""
    who = req.identity
    sync_build(req)
    raw = req.header(HOST_HEADER)
    if not raw or not who.device_id:
        return
    try:
        name = clean_name(urllib.parse.unquote(raw, errors="strict"))
    except UnicodeDecodeError:
        return
    if not name:
        return
    conn = req.conn
    row = conn.execute("SELECT name, name_manual FROM devices WHERE id=?", (who.device_id,)).fetchone()
    if row is None or row[1] or row[0] == name:
        return
    conn.execute("UPDATE devices SET name=? WHERE id=?", (name, who.device_id))
    audit.write(conn, who.person_id, "device_rename", who.device_id,
                {"name": row[0]}, {"name": name, "by": "hostname"}, now=req.now)


def leave(req):
    """设备卸载自己：吊销这台设备并收回租约。已经吊销的设备进不到这里（401 device_revoked），客户端当作成功。"""
    conn, who, now = req.conn, req.identity, req.now
    with db.tx(conn):
        lease_ids = [r[0] for r in conn.execute(
            "SELECT id FROM leases WHERE device_id = ? AND revoked_at IS NULL", (who.device_id,)).fetchall()]
        revoked = 0
        for lid in lease_ids:
            if db.revoke_lease(conn, lid, now=now, reason="revoked"):
                revoked += 1
                audit.write(conn, who.person_id, "lease_revoke", str(lid),
                            {"revoked": False}, {"revoked": True, "by": SELF_ACTOR_NOTE}, now=now)
        if db.mark_device_revoked(conn, who.device_id, who.person_id, now=now):
            audit.write(conn, who.person_id, "device_revoke", who.device_id,
                        {"revoked": False}, {"revoked": True, "revoked_leases": revoked, "by": SELF_ACTOR_NOTE}, now=now)
    return {"device_id": who.device_id, "revoked_leases": revoked}


def rename(req):
    """管理员手动改显示名，之后主机名不再覆盖它。"""
    conn, who, now = req.conn, req.identity, req.now
    device_id = req.params["device_id"]
    body = req.json()
    name = clean_name(body.get("name") if isinstance(body, dict) else None)
    if not name:
        raise ApiError(400, "invalid_request", "name 要 1 到 %d 个字，不能含控制字符" % MAX_NAME)
    with db.tx(conn):
        row = conn.execute("SELECT name FROM devices WHERE id=? AND deleted_at IS NULL", (device_id,)).fetchone()
        if row is None:
            raise ApiError(404, "not_found", "没有这台设备")
        conn.execute("UPDATE devices SET name=?, name_manual=1 WHERE id=?", (name, device_id))
        if row[0] != name:
            audit.write(conn, who.person_id, "device_rename", device_id,
                        {"name": row[0]}, {"name": name, "by": "admin"}, now=now)
    return {"device_id": device_id, "name": name}
