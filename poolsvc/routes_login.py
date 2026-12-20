"""用户名密码登录的页面和接口（local_login.py 是存取和校验）。

GET  /login                 登录页：配了飞书时「用飞书登录」是主按钮，用户名密码表单在下面；没配飞书只有表单（/auth/web/login，原流程不变）
POST /login                 表单提交。成功建网页会话跳回 /；失败回登录页，不区分「没这个人」和「密码错」
GET  /api/v1/web/password   自己有没有本地账号、要不要改密码
PUT  /api/v1/web/password   改自己的密码 {"current_password", "new_password"}；成功后踢掉自己的其他网页会话

登录表单防跨站：GET /login 发一个一次性 Cookie（只在 /login 路径），表单里带同一个值，两边对上才收。
密码、哈希都不进日志、审计和返回值。
"""
from __future__ import annotations

import hmac
import html
import urllib.parse

from . import audit, auth, crypto, db, local_login, routes_web_a
from .auth import ApiError
from .http_app import Response, cookie_header, html_response, redirect

FORM_COOKIE = "pool_login_form"
FORM_TTL = 600


def register(app):
    app.route("GET", "/login", login_page, auth.PUBLIC)
    app.route("POST", "/login", login_submit, auth.PUBLIC, max_body=4096)
    app.route("GET", "/api/v1/web/password", password_info, auth.WEB)
    app.route("PUT", "/api/v1/web/password", password_change, auth.WEB, max_body=4096)


# ---------- 登录页 ----------

def _form_page(req, status: int = 200, error: str = "", username: str = "") -> Response:
    token = crypto.new_token()
    cfg = req.app.cfg
    # 配了飞书：飞书是主按钮，账号密码放下面做次要样式；没配飞书只显示表单
    feishu = ('<a class="btn blue big" href="/auth/web/login" data-testid="login-feishu-link">用飞书登录</a>'
              '<div class="or">或用账号密码</div>' if cfg.feishu_app_id and cfg.public_url else "")
    err = '<div class="banner red" data-testid="login-error">%s</div>' % html.escape(error) if error else ""
    body = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>登录 - ShiftKey 账号池</title><link rel="stylesheet" href="/web/login.css"></head>
<body class="login-body"><main class="login-box">
<div class="logo">SK</div>
<h1>ShiftKey 账号池</h1>
<p class="mut">登录后管理号池里的账号、人员和设备</p>
%s%s
<form method="post" action="/login" data-testid="login-form">
<input type="hidden" name="form_token" value="%s">
<label>用户名<input name="username" autocomplete="username" required value="%s" data-testid="login-username"></label>
<label>密码<input name="password" type="password" autocomplete="current-password" required data-testid="login-password"></label>
<button type="submit" class="btn sec" data-testid="login-submit">登录</button>
</form>
</main></body></html>""" % (feishu, err, html.escape(token, quote=True), html.escape(username, quote=True))
    resp = html_response(body, status, headers={**routes_web_a._STATIC_HEADERS, "Cache-Control": "no-store"})
    resp.headers["Set-Cookie"] = "%s=%s; Path=/login; Max-Age=%d; Secure; HttpOnly; SameSite=Strict" % (
        FORM_COOKIE, token, FORM_TTL)
    return resp


def login_page(req):
    return _form_page(req)


def _form(req) -> dict:
    ctype = (req.header("Content-Type") or "").split(";")[0].strip().lower()
    if ctype != "application/x-www-form-urlencoded":
        raise ApiError(415, "unsupported_media_type", "登录表单要用 application/x-www-form-urlencoded")
    try:
        data = urllib.parse.parse_qs(req.body.decode("utf-8"), keep_blank_values=True, max_num_fields=10)
    except (UnicodeDecodeError, ValueError):
        raise ApiError(400, "invalid_request", "表单格式不对")
    return {k: v[0] for k, v in data.items()}


def login_submit(req):
    form = _form(req)
    username = form.get("username", "")[:64]
    cookie = req.cookies.get(FORM_COOKIE, "")
    if not cookie or not hmac.compare_digest(cookie, form.get("form_token", "")):
        return _form_page(req, 403, "登录页已过期，请重新输入。", username)
    conn, now = req.conn, req.now
    err = None
    with db.tx(conn):
        try:
            person_id, _ = local_login.authenticate(conn, username, form.get("password", ""), now=now)
        except local_login.LoginError as e:
            err = e      # 输错次数要留在库里，所以不在事务里抛
            if e.code == "locked":
                audit.write(conn, "system", "password_locked", username.strip(), now=now)
        else:
            token = auth.create_web_session(conn, person_id, now=now, ttl=req.app.cfg.web_session_secs)
            audit.write(conn, person_id, "password_login", person_id, now=now)
    if err is not None:
        return _form_page(req, 403 if err.code == "person_disabled" else 401, err.message, username)
    return redirect("/", headers={"Set-Cookie": cookie_header(token, req.app.cfg.web_session_secs)})


# ---------- 改密码 ----------

def password_info(req):
    info = local_login.info_for_person(req.conn, req.identity.person_id)
    if info is None:
        return {"local_login": False, "username": None, "must_change": False}
    return {"local_login": True, "username": info["username"], "must_change": info["must_change"]}


def password_change(req):
    body = req.json()
    current, new = body.get("current_password"), body.get("new_password")
    if not isinstance(current, str) or not isinstance(new, str):
        raise ApiError(400, "invalid_request", "current_password 和 new_password 都要给字符串")
    conn, who, now = req.conn, req.identity, req.now
    err = None
    with db.tx(conn):
        try:
            local_login.change_password(conn, who.person_id, current, new, now=now)
        except local_login.LoginError as e:
            err = ApiError(400 if e.code == "no_local_login" else 403, e.code, e.message)
        except ValueError as e:
            err = ApiError(422, "invalid_password", str(e))
        else:
            kicked = conn.execute("DELETE FROM web_sessions WHERE person_id=? AND token_hash<>?",
                                  (who.person_id, crypto.hash_token(who.session_token))).rowcount
            audit.write(conn, who.person_id, "password_change", who.person_id,
                        after={"other_sessions_ended": kicked}, now=now)
    if err is not None:
        raise err
    local_login.drop_initial_file(req.app.cfg.data_dir)
    return {"changed": True, "other_sessions_ended": kicked}
