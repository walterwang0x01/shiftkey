"""设备自动切换设置的页面接口（逻辑在 device_settings.py）。

GET /api/v1/admin/device-settings            池默认值 + 每台设备的设置和下发状态（查看者可读）
PUT /api/v1/admin/device-settings/default    改池默认值（管理员）
PUT /api/v1/admin/devices/{id}/settings      改单台设备：{"mode":"default"} 或 {"mode":"own", 四项}（管理员）
改动写审计 pool_settings_set / device_settings_set。
"""
from __future__ import annotations

import json

from . import audit, auth, db
from .auth import ApiError
from .device_settings import BUILTIN, DEFAULT_KEY, _items, _loads, _row, clean, init, pool_default


def register(app):
    app.route("GET", "/api/v1/admin/device-settings", get_all, auth.VIEWER)
    app.route("PUT", "/api/v1/admin/device-settings/default", put_default, auth.ADMIN, max_body=2048)
    app.route("PUT", "/api/v1/admin/devices/{device_id}/settings", put_device, auth.ADMIN, max_body=2048)


def get_all(req):
    conn = req.conn
    init(conn)
    default = pool_default(conn)
    return {"pool_default": default or dict(BUILTIN), "pool_default_set": default is not None,
            "items": _items(conn)}


def put_default(req):
    try:
        new = clean(req.json())
    except ValueError as e:
        raise ApiError(400, "invalid_request", str(e))
    conn = req.conn
    init(conn)
    with db.tx(conn):
        old = pool_default(conn)
        conn.execute("INSERT INTO config(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (DEFAULT_KEY, json.dumps(new)))
        audit.write(conn, req.identity.person_id, "pool_settings_set", "pool", before=old, after=new, now=req.now)
    return {"pool_default": new}


def put_device(req):
    device_id = req.params["device_id"]
    body = req.json()
    mode = body.get("mode") if isinstance(body, dict) else None
    if mode not in ("default", "own"):
        raise ApiError(400, "invalid_request", "mode 要是 default 或 own")
    try:
        own = clean(body) if mode == "own" else None
    except ValueError as e:
        raise ApiError(400, "invalid_request", str(e))
    conn = req.conn
    init(conn)
    with db.tx(conn):
        if conn.execute("SELECT 1 FROM devices WHERE id=?", (device_id,)).fetchone() is None:
            raise ApiError(404, "not_found", "没有这台设备")
        r = _row(conn, device_id)
        before = {"mode": r[0] if r else "default", "settings": _loads(r[1]) if r and r[0] == "own" else None}
        conn.execute("INSERT INTO device_settings(device_id, mode, own) VALUES(?,?,?) ON CONFLICT(device_id) "
                     "DO UPDATE SET mode=excluded.mode, own=excluded.own",
                     (device_id, mode, json.dumps(own) if own else None))
        audit.write(conn, req.identity.person_id, "device_settings_set", device_id,
                    before=before, after={"mode": mode, "settings": own}, now=req.now)
    return {"device_id": device_id, "mode": mode, "settings": own}
