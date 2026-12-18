"""设备自动切换设置：池默认值、单台覆盖、设备上报、续租下发。

四项设置和单机版 backend/settings.py 一一对应：
  auto_switch 自动切换（开/关）  threshold 阈值 %（10 到 99）
  amount 固定用量线（空 或 1 到 1000000，对应 threshold_amount）  manual_gate 手动切换门禁（开/关，对应 manual_switch_gate）

下发走续租响应：设备续租时带 settings_version（上次收到并写入的版本），服务器算出这台设备该用的设置，
版本不同才在响应里放 settings。没设过池默认值、设备也没单独设置时什么都不下发，旧客户端和没设过的设备行为不变。
设备也可以在续租里带 device_settings（自己当前的四项），页面据此显示「设备现在是什么」。
"""
from __future__ import annotations

import hashlib
import json

from . import audit, auth, db
from .auth import ApiError
from .http_app import rfc3339

KEYS = ("auto_switch", "threshold", "amount", "manual_gate")
DEFAULT_KEY = "device_default_settings"      # config 表里存池默认值（JSON）
BUILTIN = {"auto_switch": False, "threshold": 95, "amount": None, "manual_gate": False}   # 同 backend/settings.py 默认值

_SQL = """
CREATE TABLE IF NOT EXISTS device_settings (
  device_id TEXT PRIMARY KEY REFERENCES devices(id),
  mode TEXT NOT NULL DEFAULT 'default',      -- default 跟随池默认值 / own 单独设置
  own TEXT,                                  -- mode=own 时的四项（JSON）
  reported TEXT,                             -- 设备自己报的四项（JSON）
  reported_at REAL,
  applied_version TEXT,                      -- 设备回报已写入的版本
  applied_at REAL
);
"""


def register(app):
    app.route("GET", "/api/v1/admin/device-settings", get_all, auth.VIEWER)
    app.route("PUT", "/api/v1/admin/device-settings/default", put_default, auth.ADMIN, max_body=2048)
    app.route("PUT", "/api/v1/admin/devices/{device_id}/settings", put_device, auth.ADMIN, max_body=2048)


def init(conn) -> None:
    conn.execute(_SQL)     # 单条语句：executescript 会提前提交调用方的事务


def _is_int(v, lo, hi) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


def clean(raw) -> dict:
    """校验四项，规则同 backend/settings.py。缺项或不合格抛 ValueError（说明写明哪一项）。"""
    if not isinstance(raw, dict):
        raise ValueError("要给一个对象")
    out = {}
    if not isinstance(raw.get("auto_switch"), bool):
        raise ValueError("auto_switch 要是 true 或 false")
    out["auto_switch"] = raw["auto_switch"]
    if not _is_int(raw.get("threshold"), 10, 99):
        raise ValueError("threshold 要是 10 到 99 的整数")
    out["threshold"] = raw["threshold"]
    amount = raw.get("amount")
    if amount is not None and not _is_int(amount, 1, 1000000):
        raise ValueError("amount 要是空，或 1 到 1000000 的整数")
    out["amount"] = amount
    if not isinstance(raw.get("manual_gate"), bool):
        raise ValueError("manual_gate 要是 true 或 false")
    out["manual_gate"] = raw["manual_gate"]
    return out


def version_of(settings: dict) -> str:
    """设置内容的短指纹。设备原样带回，服务器比一比就知道设备拿到的是不是最新的。"""
    return hashlib.sha1(json.dumps({k: settings[k] for k in KEYS}, sort_keys=True).encode()).hexdigest()[:10]


def pool_default(conn):
    """管理员设过的池默认值；没设过返回 None。"""
    row = conn.execute("SELECT value FROM config WHERE key=?", (DEFAULT_KEY,)).fetchone()
    return clean(json.loads(row[0])) if row else None


def _row(conn, device_id: str):
    init(conn)
    return conn.execute("SELECT mode, own, reported, reported_at, applied_version, applied_at "
                        "FROM device_settings WHERE device_id=?", (device_id,)).fetchone()


def effective(conn, device_id: str):
    """这台设备该用的设置：单独设置 > 池默认值 > None（什么都没设过，不下发）。"""
    row = _row(conn, device_id)
    if row is not None and row[0] == "own" and row[1]:
        return clean(json.loads(row[1]))
    return pool_default(conn)


def _loads(text):
    try:
        return clean(json.loads(text)) if text else None
    except (ValueError, TypeError):
        return None


def on_renew(conn, device_id: str, body: dict, *, now: float):
    """续租时调用：记下设备自报的设置和已写入的版本，返回要放进响应的 settings（没有就 None）。
    设备带的字段不合格就当没带，不影响续租。"""
    init(conn)
    eff = effective(conn, device_id)
    reported = None
    if isinstance(body.get("device_settings"), dict):
        try:
            reported = clean(body["device_settings"])
        except ValueError:
            reported = None
    got = body.get("settings_version")
    got = got if isinstance(got, str) and len(got) <= 32 else None
    cur = version_of(eff) if eff else None
    conn.execute("INSERT INTO device_settings(device_id) VALUES(?) ON CONFLICT(device_id) DO NOTHING", (device_id,))
    if reported is not None:
        conn.execute("UPDATE device_settings SET reported=?, reported_at=? WHERE device_id=?",
                     (json.dumps(reported), now, device_id))
    if cur is not None and got == cur:
        conn.execute("UPDATE device_settings SET applied_version=?, applied_at=? "
                     "WHERE device_id=? AND (applied_version IS NOT ?)", (cur, now, device_id, cur))
    if eff is None or got == cur:
        return None
    return dict(eff, version=cur)


def _items(conn):
    default = pool_default(conn)
    rows = conn.execute("SELECT d.id, d.name, d.os, d.revoked, p.name FROM devices d "
                        "JOIN people p ON p.id = d.person_id ORDER BY d.id").fetchall()
    items = []
    for did, name, dos, revoked, pname in rows:
        r = _row(conn, did)
        own = _loads(r[1]) if r and r[0] == "own" else None
        mode = "own" if own else "default"
        eff = own or default
        applied = bool(eff and r and r[4] == version_of(eff))
        items.append({"device_id": did, "name": name, "os": dos, "person_name": pname, "revoked": bool(revoked),
                      "mode": mode, "settings": eff, "reported": _loads(r[2]) if r else None,
                      "reported_at": rfc3339(r[3]) if r and r[3] else None,
                      "applied_at": rfc3339(r[5]) if applied and r[5] else None,
                      "pending": bool(eff and not applied)})
    return items


def device_view(conn, device_id: str, now: float) -> dict:
    """页面给每台设备带的两样：现在借的号和区域（lease），自动切换设置（settings）。"""
    lease = conn.execute(
        "SELECT l.account_id, a.alias, l.region FROM leases l JOIN accounts a ON a.id = l.account_id "
        "WHERE l.device_id=? AND l.revoked_at IS NULL AND l.expires_at > ? ORDER BY l.id DESC LIMIT 1",
        (device_id, now)).fetchone()
    r = _row(conn, device_id)
    own = _loads(r[1]) if r and r[0] == "own" else None
    eff = own or pool_default(conn)
    return {"lease": {"account_id": lease[0], "alias": lease[1], "region": lease[2] or ""} if lease else None,
            "settings": {"mode": "own" if own else "default", **(eff or BUILTIN),
                         "configured": eff is not None, "reported": _loads(r[2]) if r else None}}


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
