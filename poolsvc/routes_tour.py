"""第一次登录的页面引导：每个人关掉后记住（记在库里，换浏览器也不再弹）。

GET /api/v1/web/tour   {"done": 是否已关掉}
PUT /api/v1/web/tour   {"done": true|false}；false 用来重新打开引导
只存「这个人关过没有」一个布尔值，不记别的。
"""
from __future__ import annotations

from . import auth, db
from .auth import ApiError


def register(app):
    app.route("GET", "/api/v1/web/tour", tour_get, auth.WEB)
    app.route("PUT", "/api/v1/web/tour", tour_put, auth.WEB, max_body=256)


def _key(req) -> str:
    return "tour_done:" + req.identity.person_id


def tour_get(req):
    row = req.conn.execute("SELECT 1 FROM config WHERE key=?", (_key(req),)).fetchone()
    return {"done": row is not None}


def tour_put(req):
    done = req.json().get("done")
    if not isinstance(done, bool):
        raise ApiError(400, "invalid_request", "done 要是 true 或 false")
    with db.tx(req.conn):
        if done:
            req.conn.execute("INSERT INTO config(key, value) VALUES(?, '1') ON CONFLICT(key) DO NOTHING", (_key(req),))
        else:
            req.conn.execute("DELETE FROM config WHERE key=?", (_key(req),))
    return {"done": done}
