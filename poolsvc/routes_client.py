"""客户端自动升级（设备凭自己的令牌）：

GET  /api/v1/client/latest           号池现在要求的客户端版本、程序包路径、sha256
GET  /api/v1/client/package/{fp}     程序包（tar.gz），只给当前版本
POST /api/v1/client/upgrade-report   升级结果：成功写审计；失败写审计、记在设备上，告警任务发卡片
"""
from __future__ import annotations

import re

from . import audit, auth, client_package, db, routes_device_self
from .auth import ApiError
from .http_app import bytes_response

_BUILD_RE = re.compile(r"^[0-9A-Za-z.-]{1,20}\+[0-9a-f]{12}$")


def register(app):
    app.route("GET", "/api/v1/client/latest", latest, auth.DEVICE)
    app.route("GET", "/api/v1/client/package/{fp}", package, auth.DEVICE)
    app.route("POST", "/api/v1/client/upgrade-report", report, auth.DEVICE, max_body=2048)


def latest(req):
    with db.tx(req.conn):
        routes_device_self.sync_build(req)
    pkg = client_package.latest(req.app)
    return client_package.public_view(pkg) if pkg else {"available": False}


def package(req):
    pkg = client_package.latest(req.app)
    if pkg is None or req.params["fp"] != pkg["fp"]:
        raise ApiError(404, "not_found", "没有这个版本的程序包")
    return bytes_response(pkg["data"], "application/gzip")


def _build(value) -> str:
    return value if isinstance(value, str) and _BUILD_RE.match(value) else ""


def report(req):
    body = req.json()
    result = body.get("result")
    if result not in ("ok", "failed"):
        raise ApiError(400, "invalid_request", "result 只能是 ok 或 failed")
    frm, to = _build(body.get("from")), _build(body.get("to"))
    why = body.get("why") if isinstance(body.get("why"), str) else ""
    why = "".join(c for c in why if c.isprintable())[:200]
    conn, who, now = req.conn, req.identity, req.now
    with db.tx(conn):
        routes_device_self.sync_build(req)
        if result == "ok":
            conn.execute("UPDATE devices SET upgrade_fail_at=NULL, upgrade_fail_reason='' WHERE id=?", (who.device_id,))
            audit.write(conn, who.person_id, "client_upgrade", who.device_id, {"build": frm}, {"build": to}, now=now)
        else:
            conn.execute("UPDATE devices SET upgrade_fail_at=?, upgrade_fail_reason=? WHERE id=?",
                         (now, why, who.device_id))
            audit.write(conn, who.person_id, "client_upgrade_failed", who.device_id, {"build": frm},
                        {"build": to, "why": why}, now=now)
    return {"ok": True}
