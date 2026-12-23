"""管理网页「敏感参数」页的接口。只给管理员；读和改都要管理员，查看者也看不到。

GET  /api/v1/admin/sensitive  每项的状态。密钥类项只报 set，不返回值。
PUT  /api/v1/admin/sensitive  {"changes": {项名: 新值}, "clear": [项名]}，至少给一样。

改动写审计 sensitive_update / sensitive_clear，审计里只记「设没设」，不记值。
"""
from __future__ import annotations

from . import audit, auth, db, sensitive
from .auth import ApiError
from .http_app import rfc3339


def register(app):
    app.route("GET", "/api/v1/admin/sensitive", sensitive_get, auth.ADMIN)
    app.route("PUT", "/api/v1/admin/sensitive", sensitive_put, auth.ADMIN, max_body=16 * 1024)


def _items(app, conn) -> list:
    values = sensitive.stored(conn, app.key)
    base = sensitive.base_values(app)
    out = []
    for k in sensitive.KEYS:
        if k in values:
            source, value = "page", values[k]["value"]
            updated_at = rfc3339(values[k]["updated_at"])
        elif base[k]:
            source, value, updated_at = "startup", base[k], None
        else:
            source, value, updated_at = "none", "", None
        secret = k in sensitive.SECRET
        out.append({"key": k, "secret": secret, "set": source != "none", "source": source,
                    "value": None if secret else value, "updated_at": updated_at})
    return out


def sensitive_get(req):
    return {"items": _items(req.app, req.conn)}


def _invalid(msg):
    return ApiError(422, "invalid_config", msg)


def sensitive_put(req):
    body = req.json()
    changes = body.get("changes", {})
    clears = body.get("clear", [])
    if not isinstance(changes, dict) or not isinstance(clears, list):
        raise ApiError(400, "invalid_request", "changes 必须是对象，clear 必须是数组")
    if not changes and not clears:
        raise ApiError(400, "invalid_request", "changes 和 clear 至少给一样")
    new = {}
    for name, value in changes.items():
        try:
            new[name] = sensitive.check(name, value)
        except ValueError as e:
            raise _invalid(str(e))
    for name in clears:
        if name not in sensitive.KEYS:
            raise _invalid("%s 不是可配置的敏感参数" % name)
        if name in new:
            raise _invalid("%s 不能同时设置和清除" % name)
    app, conn, who, now = req.app, req.conn, req.identity, req.now
    with db.tx(conn):
        had = sensitive.stored(conn, app.key)
        for name, value in new.items():
            if name in had and had[name]["value"] == value:
                continue
            sensitive.put(conn, app.key, name, value, now=now, by=who.person_id)
            audit.write(conn, who.person_id, "sensitive_update", name,
                        {"set_on_page": name in had}, {"set_on_page": True}, now=now)
        for name in clears:
            if sensitive.clear(conn, name):
                audit.write(conn, who.person_id, "sensitive_clear", name,
                            {"set_on_page": True}, {"set_on_page": False}, now=now)
    sensitive.apply(app, conn)
    return {"items": _items(app, conn)}
