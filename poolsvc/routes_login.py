"""用户名密码登录的页面和接口（local_login.py 是存取和校验）。

GET  /login                 登录页：配了飞书时最上面是蓝色主按钮「用飞书登录」（/auth/web/login，原流程不变），下面是「或」分隔线，再下面是
                            用户名密码表单（「登录」为白底次按钮）；没配飞书只有表单，「登录」是主按钮；
                            ?lang=en 出英文页面（只改页面文字，不存 cookie）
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

from . import audit, auth, crypto, db, local_login, login_limit, routes_web_a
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

# 登录页文字。语言只由地址里的 ?lang=en 决定：不写 cookie，也不用 localStorage；刷新或换地址就回到中文。
# 出错提示是服务端给的中文原话，不翻译（出错逻辑不动）。
_TEXT = {
    "zh": {"title": "登录 · ShiftKey 号池", "h1": "ShiftKey 号池管理", "sub": "管理号池、设备和额度", "user": "用户名",
           "pw": "密码", "go": "登录", "or": "或", "feishu": "用飞书登录", "lang": "English", "theme": "切换亮色/暗色"},
    "en": {"title": "Sign in · ShiftKey Pool", "h1": "ShiftKey Pool Admin", "sub": "Manage accounts, devices and quota",
           "user": "Username", "pw": "Password", "go": "Sign in", "or": "or", "feishu": "Sign in with Feishu",
           "lang": "中文", "theme": "Switch light/dark"},
}
# 输入框左边的小图标（内联 SVG，不是样式属性，CSP 放行）
_ICON_USER = ('<svg class="ic" viewBox="0 0 1024 1024" width="14" height="14" fill="currentColor" aria-hidden="true">'
              '<path d="M858.5 763.6a374 374 0 00-80.6-119.5 375.6 375.6 0 00-119.5-80.6c-.4-.2-.8-.3-1.2-.5C719.5 518 760 444.7 760 362c0-137-111-248-248-248S264 225 264 362c0 82.7 40.5 156 102.8 201.1-.4.2-.8.3-1.2.5-44.8 18.9-85 46-119.5 80.6a375.6 375.6 0 00-80.6 119.5A371.7 371.7 0 00136 901.8a8 8 0 008 8.2h60a8 8 0 008-7.8c2-77.2 33-149.5 87.8-204.3 56.7-56.7 132-87.9 212.2-87.9s155.5 31.2 212.2 87.9C779 752.7 810 825 812 902.2a8 8 0 008 7.8h60a8 8 0 008-8.2c-1-47.8-10.9-94.3-29.5-138.2zM512 534c-45.9 0-89.1-17.9-121.6-50.4S340 407.9 340 362c0-45.9 17.9-89.1 50.4-121.6S466.1 190 512 190s89.1 17.9 121.6 50.4S684 316.1 684 362c0 45.9-17.9 89.1-50.4 121.6S557.9 534 512 534z"/></svg>')
_ICON_LOCK = ('<svg class="ic" viewBox="0 0 1024 1024" width="14" height="14" fill="currentColor" aria-hidden="true">'
              '<path d="M832 464h-68V240c0-70.7-57.3-128-128-128H388c-70.7 0-128 57.3-128 128v224h-68c-17.7 0-32 14.3-32 32v384c0 17.7 14.3 32 32 32h640c17.7 0 32-14.3 32-32V496c0-17.7-14.3-32-32-32zM332 240c0-30.9 25.1-56 56-56h248c30.9 0 56 25.1 56 56v224H332V240zm460 600H232V536h560v304zM484 701v53c0 4.4 3.6 8 8 8h40c4.4 0 8-3.6 8-8v-53a48.01 48.01 0 10-56 0z"/></svg>')


def _form_page(req, status: int = 200, error: str = "", username: str = "") -> Response:
    token = crypto.new_token()
    cfg = req.app.cfg
    lang = "en" if req.query.get("lang") == "en" else "zh"
    tx = _TEXT[lang]
    other = "zh" if lang == "en" else "en"
    suffix = "?lang=en" if lang == "en" else ""
    # 配了飞书：飞书主按钮在最上面，下面「或」分隔线，再下面是表单（「登录」变白底次按钮）；没配飞书只有表单
    has_feishu = bool(cfg.feishu_app_id and cfg.public_url)
    feishu = ('<a class="btn sec" href="/auth/web/login" data-testid="login-feishu-link">%s</a>'
              '<div class="or"><span>%s</span></div>' % (tx["feishu"], tx["or"]) if has_feishu else "")
    err = '<div class="banner red" data-testid="login-error">%s</div>' % html.escape(error) if error else ""
    body = """<!doctype html>
<html lang="%(htmllang)s"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>%(title)s</title><link rel="stylesheet" href="/web/login.css">
<link rel="icon" type="image/svg+xml" href="/web/favicon.svg"><link rel="icon" type="image/png" sizes="32x32" href="/web/favicon-32.png">
<link rel="apple-touch-icon" href="/web/apple-touch-icon.png"></head>
<body class="login-body">
<input type="checkbox" id="flip-theme" class="flip" aria-label="%(theme)s">
<div class="top">
<a class="lang" href="/login%(otherq)s" data-testid="login-lang">%(langname)s</a>
<label class="theme" for="flip-theme" title="%(theme)s"><span class="knob"></span></label>
</div>
<main class="login-box">
<div class="logo">S</div>
<h1>%(h1)s</h1>
<p class="mut">%(sub)s</p>
%(err)s
%(feishu)s
<form method="post" action="/login%(suffix)s" data-testid="login-form">
<input type="hidden" name="form_token" value="%(token)s">
<label><span class="lbl">%(user)s</span><span class="field">%(iuser)s<input name="username" autocomplete="username" required value="%(username)s" data-testid="login-username"></span></label>
<label><span class="lbl">%(pw)s</span><span class="field">%(ilock)s<input name="password" type="password" autocomplete="current-password" required data-testid="login-password"></span></label>
<button type="submit" class="btn %(gocls)s" data-testid="login-submit">%(go)s</button>
</form>
</main></body></html>""" % {
        "htmllang": "en" if lang == "en" else "zh-CN", "title": tx["title"], "theme": tx["theme"],
        "otherq": "" if other == "zh" else "?lang=en", "langname": tx["lang"], "h1": tx["h1"], "sub": tx["sub"],
        "err": err, "suffix": suffix, "token": html.escape(token, quote=True), "user": tx["user"], "pw": tx["pw"],
        "iuser": _ICON_USER, "ilock": _ICON_LOCK, "username": html.escape(username, quote=True), "go": tx["go"], "feishu": feishu,
        "gocls": "ghost" if has_feishu else "sec"}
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
    try:
        login_limit.check(req, username)
    except ApiError as e:
        return _form_page(req, 429, e.message, username)
    err = None
    with db.tx(conn):
        try:
            person_id, _ = local_login.authenticate(conn, username, form.get("password", ""), now=now)
        except local_login.LoginError as e:
            err = e      # 输错次数要留在库里，所以不在事务里抛
        else:
            token = auth.create_web_session(conn, person_id, now=now, ttl=req.app.cfg.web_session_secs)
            audit.write(conn, person_id, "password_login", person_id, now=now)
    if err is not None:
        if err.code == "person_disabled":
            return _form_page(req, 403, err.message, username)
        if login_limit.failed(req, username) or err.code == "locked":
            return _form_page(req, 429, login_limit.MESSAGE, username)
        return _form_page(req, 401, err.message, username)
    login_limit.succeeded(req, username)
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
    info = local_login.info_for_person(conn, who.person_id)
    name = info["username"] if info else who.person_id
    login_limit.check(req, name)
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
        if err.code in ("wrong_password", "locked") and (login_limit.failed(req, name) or err.code == "locked"):
            raise login_limit.locked_error()
        raise err
    login_limit.succeeded(req, name)
    local_login.drop_initial_file(req.app.cfg.data_dir)
    return {"changed": True, "other_sessions_ended": kicked}
