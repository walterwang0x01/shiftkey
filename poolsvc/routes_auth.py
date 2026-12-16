"""登录路由（T05）：设备授权、飞书回调、网页登录和退出、/api/v1/me。

接口依据 api-contract.md 3.2 到 3.7。表用 db.py 里已有的 device_auth、web_sessions、people、devices：
- device_auth 一行 = 一次授权申请。device_code_hash 存轮询码的哈希；user_code 列放 OAuth 的 state
  （一次性随机串）；device_os='web' 的行是网页登录申请，其余是设备授权。
- 设备令牌只在轮询成功那一次生成并返回，库里只存哈希（devices.token_hash），轮询码用一次即失效。
飞书调用走 req.app.services["feishu"]（测试放替身）；缺了就按配置建 FeishuClient。
"""
from __future__ import annotations

import hmac
import html
import secrets
import urllib.parse

from . import audit, auth, config, crypto, db, roles
from .auth import ApiError
from .feishu_client import FeishuClient, FeishuError
from .http_app import Response, html_response, redirect, rfc3339, cookie_header

CONFIRM_COOKIE = "pool_confirm"      # 飞书回调发给本人浏览器，确认时必须带
CONFIRM_PATH = "/auth/device/confirm"
CONFIRM_MAX_TRIES = 3     # 设备短码最多输错几次，用完这次申请作废
POLL_TTL_SECS = 600
POLL_INTERVAL_SECS = 5
RENEW_INTERVAL_SECS = 600
AUTHORIZE_URL = "https://accounts.feishu.cn/open-apis/authen/v1/authorize"
CALLBACK_PATH = "/auth/feishu/callback"
OS_NAMES = ("darwin", "linux", "windows")
WEB = "web"       # device_auth.device_os 的特殊值，标记网页登录申请


def register(app):
    app.route("POST", "/auth/device/start", device_start, auth.PUBLIC)
    app.route("POST", "/auth/device/poll", device_poll, auth.PUBLIC)
    app.route("GET", CALLBACK_PATH, feishu_callback, auth.PUBLIC)
    app.route("POST", "/auth/device/confirm", device_confirm, auth.PUBLIC, max_body=1024)
    app.route("GET", "/auth/web/login", web_login, auth.PUBLIC)
    app.route("POST", "/auth/web/logout", web_logout, auth.WEB)
    app.route("GET", "/api/v1/me", me, auth.DEVICE)


# ---------- 公用 ----------

def _feishu(req):
    svc = req.app.services.get("feishu")
    if svc is not None:
        return svc
    cfg = req.app.cfg
    if not (cfg.feishu_app_id and cfg.feishu_app_secret and cfg.public_url):
        raise ApiError(503, "service_unavailable", "飞书登录还没配置")
    svc = FeishuClient(cfg.feishu_app_id, cfg.feishu_app_secret,
                       redirect_uri=cfg.public_url.rstrip("/") + CALLBACK_PATH)
    req.app.services["feishu"] = svc
    return svc


def _auth_url(req, state: str) -> str:
    cfg = req.app.cfg
    if not (cfg.feishu_app_id and cfg.public_url):
        raise ApiError(503, "service_unavailable", "飞书登录还没配置")
    q = urllib.parse.urlencode({"client_id": cfg.feishu_app_id, "state": state,
                                "redirect_uri": cfg.public_url.rstrip("/") + CALLBACK_PATH,
                                "response_type": "code"})
    return AUTHORIZE_URL + "?" + q


def _new_request(conn, *, name: str, os_name: str, now: float, confirm_code: str | None = None) -> tuple[str, str]:
    """建一条授权申请，返回 (轮询码, state)。同时顺手清掉过期行。
    confirm_code 是设备授权的 6 位短码，库里只存哈希；网页登录不用。"""
    conn.execute("DELETE FROM device_auth WHERE expires_at < ?", (now - 3600,))
    poll_code, state = crypto.new_token(), crypto.new_token()
    conn.execute("INSERT INTO device_auth(device_code_hash, user_code, status, device_name, device_os, "
                 "created_at, expires_at, confirm_hash) VALUES(?,?,?,?,?,?,?,?)",
                 (crypto.hash_token(poll_code), state, "pending", name, os_name, now, now + POLL_TTL_SECS,
                  crypto.hash_token(confirm_code) if confirm_code else None))
    return poll_code, state


def _page(status: int, title: str, text: str, code: str = "") -> Response:
    tail = "<p>%s</p>" % html.escape(code) if code else ""
    body = ("<!doctype html><meta charset=\"utf-8\"><title>%s</title><h1>%s</h1><p>%s</p>%s"
            % (html.escape(title), html.escape(title), html.escape(text), tail))
    return html_response(body, status)


# ---------- 设备授权 ----------

def device_start(req):
    body = req.json()
    name, os_name = body.get("device_name"), body.get("os")
    if not isinstance(name, str) or not (1 <= len(name) <= 64) or os_name not in OS_NAMES:
        raise ApiError(400, "invalid_request", "device_name 要 1 到 64 个字，os 是 darwin、linux 或 windows")
    confirm_code = "%06d" % secrets.randbelow(10 ** 6)
    poll_code, state = _new_request(req.conn, name=name, os_name=os_name, now=req.now, confirm_code=confirm_code)
    return {"auth_url": _auth_url(req, state), "poll_code": poll_code, "confirm_code": confirm_code,
            "expires_in": POLL_TTL_SECS, "interval": POLL_INTERVAL_SECS}


def _gone():
    return ApiError(410, "poll_expired", "轮询码已过期、已用过或不存在")


def device_poll(req):
    code = req.json().get("poll_code")
    if not isinstance(code, str) or not code:
        raise ApiError(400, "invalid_request", "缺少 poll_code")
    conn, now = req.conn, req.now
    h = crypto.hash_token(code)
    row = conn.execute("SELECT status, person_id, device_name, device_os, expires_at FROM device_auth "
                       "WHERE device_code_hash=? AND device_os<>?", (h, WEB)).fetchone()
    if row is None or row[4] <= now or row[0] == "used":
        raise _gone()
    status, person_id, dev_name, dev_os = row[0], row[1], row[2], row[3]
    if status in ("pending", "confirming"):       # confirming：本人已在飞书同意，还没输入设备短码
        return {"status": "pending"}
    if status == "denied":
        conn.execute("UPDATE device_auth SET status='used' WHERE device_code_hash=?", (h,))
        raise ApiError(403, "access_denied", "本人拒绝了授权")
    person = conn.execute("SELECT id, name, role, status FROM people WHERE id=?", (person_id,)).fetchone()
    if person is None:
        raise _gone()
    if person[3] != "active":
        conn.execute("UPDATE device_auth SET status='used' WHERE device_code_hash=?", (h,))
        raise ApiError(403, "person_disabled", "这个人已停用")
    token, device_id = crypto.new_token(), "d_" + secrets.token_hex(8)
    with db.tx(conn):
        # 先抢「用一次」：只有把 approved 改成 used 的那个请求能拿到令牌
        claimed = conn.execute("UPDATE device_auth SET status='used' WHERE device_code_hash=? "
                               "AND status='approved'", (h,)).rowcount
        if claimed != 1:
            raise _gone()
        db.add_device(conn, device_id, person_id, token, now=now, name=dev_name, os_name=dev_os)
        audit.write(conn, person_id, "device_register", device_id,
                    after={"name": dev_name, "os": dev_os}, now=now)
    return {"status": "done", "device_token": token, "device_id": device_id,
            "person": {"person_id": person[0], "name": person[1], "role": _api_role(person[2])}}


def _api_role(role: str) -> str:
    return "member" if role == "user" else role


# ---------- 飞书回调 ----------

def _feishu_facts(req, identity: dict):
    """向飞书查这个人是否停用、该是什么角色（只查，不写库，不在事务里等网络）。出错抛 FeishuError。"""
    svc, cfg = _feishu(req), req.app.cfg
    if svc.get_user(identity["open_id"]).get("disabled"):
        raise ApiError(403, "person_disabled", "这个人在飞书已停用")
    if not (cfg.feishu_admin_group and cfg.feishu_viewer_group):
        return None
    role = roles.get_role(svc, identity["open_id"], cfg.feishu_admin_group, cfg.feishu_viewer_group)
    return "user" if role == roles.NORMAL else role


def _upsert_person(req, conn, identity: dict, role) -> str:
    """按飞书身份建或更新人员，返回 person_id。本地已停用的拒绝。"""
    open_id, name = identity["open_id"], identity.get("name", "") or identity["open_id"]
    row = conn.execute("SELECT id, status, role FROM people WHERE feishu_id=?", (open_id,)).fetchone()
    if row is None:
        pid = "p_" + secrets.token_hex(8)
        db.add_person(conn, pid, name, now=req.now, feishu_id=open_id, role=role or "user")
        audit.write(conn, pid, "role_sync", pid, after={"name": name, "role": role or "user"}, now=req.now)
        return pid
    if row[1] != "active":
        raise ApiError(403, "person_disabled", "这个人已停用")
    new_role = role or row[2]
    conn.execute("UPDATE people SET name=?, role=? WHERE id=?", (name, new_role, row[0]))
    if new_role != row[2]:        # 只记角色变化，名字变化不记
        audit.write(conn, row[0], "role_sync", row[0], before={"role": row[2]}, after={"role": new_role},
                    now=req.now)
    return row[0]


def feishu_callback(req):
    state, code, err = req.query.get("state", ""), req.query.get("code", ""), req.query.get("error", "")
    conn, now = req.conn, req.now
    row = conn.execute("SELECT device_code_hash, device_os, expires_at FROM device_auth "
                       "WHERE user_code=? AND status='pending'", (state,)).fetchone() if state else None
    if row is None or row[2] <= now:
        return _page(400, "登录失败", "登录链接无效或已过期，请回到设备重新申请。", "invalid_state")
    key, is_web = row[0], row[1] == WEB
    if err or not code:
        conn.execute("UPDATE device_auth SET status='denied' WHERE device_code_hash=? AND status='pending'",
                     (key,))
        return _page(403, "已拒绝", "你没有同意授权。", "access_denied")
    try:
        identity = _feishu(req).login_with_code(code)
        role = _feishu_facts(req, identity)
        with db.tx(conn):
            person_id = _upsert_person(req, conn, identity, role)
            # state 只能用一次，并且这一行只绑给这个人：别的申请行不受影响
            # 设备授权这里只到「待本人确认短码」，不直接批准
            confirm_cookie = None if is_web else crypto.new_token()
            claimed = conn.execute("UPDATE device_auth SET status=?, person_id=?, confirm_cookie_hash=? "
                                   "WHERE device_code_hash=? AND status='pending'",
                                   ("used" if is_web else "confirming", person_id,
                                    crypto.hash_token(confirm_cookie) if confirm_cookie else None, key)).rowcount
            if claimed != 1:
                raise ApiError(400, "invalid_state", "登录链接已用过")
            token = auth.create_web_session(conn, person_id, now=now, ttl=req.app.cfg.web_session_secs) \
                if is_web else None
    except FeishuError:
        raise ApiError(502, "feishu_unavailable", "飞书暂时不可用，请稍后重试")
    except ApiError as e:
        if e.code == "invalid_state":
            return _page(400, "登录失败", "登录链接无效或已过期，请回到设备重新申请。", "invalid_state")
        if e.code == "person_disabled":
            return _page(403, "不能登录", "这个账号已停用。", "person_disabled")
        raise
    if is_web:
        return redirect("/", headers={"Set-Cookie": cookie_header(token, req.app.cfg.web_session_secs)})
    page = _confirm_page(conn, state)
    # 只有走完飞书登录的这个浏览器拿得到这个 Cookie；发起人没有它，提交确认码也不通过
    page.headers["Set-Cookie"] = "%s=%s; Path=%s; Max-Age=%d; Secure; HttpOnly; SameSite=Strict" % (
        CONFIRM_COOKIE, confirm_cookie, CONFIRM_PATH, max(1, int(row[2] - now)))
    return page


def _confirm_page(conn, state: str, status: int = 200, note: str = "") -> Response:
    """确认页：写出设备名和系统，要求输入设备上显示的 6 位短码。"""
    row = conn.execute("SELECT device_name, device_os FROM device_auth WHERE user_code=?", (state,)).fetchone()
    name, os_name = (row[0], row[1]) if row else ("", "")
    tail = "<p>%s</p>" % html.escape(note) if note else ""
    body = ("<!doctype html><meta charset=\"utf-8\"><title>确认设备</title><h1>确认这是你自己的设备</h1>"
            "<p>设备名：%s</p><p>系统：%s</p><p>请输入这台设备上显示的 6 位确认码。不是你自己发起的请求，请直接关闭本页。</p>%s"
            "<form method=\"post\" action=\"/auth/device/confirm\">"
            "<input type=\"hidden\" name=\"state\" value=\"%s\">"
            "<input name=\"code\" inputmode=\"numeric\" pattern=\"[0-9]{6}\" maxlength=\"6\" required autocomplete=\"off\">"
            "<button type=\"submit\">确认</button></form>"
            % (html.escape(name), html.escape(os_name), tail, html.escape(state)))
    return html_response(body, status)


def device_confirm(req):
    """本人在确认页输入设备短码。对上才批准；错满 3 次这次申请作废。"""
    try:
        form = urllib.parse.parse_qs(req.body.decode("utf-8"), keep_blank_values=True)
    except UnicodeDecodeError:
        form = {}
    state, code = (form.get("state") or [""])[0], (form.get("code") or [""])[0]
    conn, now = req.conn, req.now
    bad = _page(400, "确认失败", "确认链接无效或已过期，请回到设备重新申请。", "invalid_state")
    if not state:
        return bad
    with db.tx(conn):
        row = conn.execute("SELECT device_code_hash, confirm_hash, confirm_tries, expires_at, confirm_cookie_hash "
                           "FROM device_auth WHERE user_code=? AND status='confirming' AND device_os<>?",
                           (state, WEB)).fetchone()
        if row is None or row[3] <= now or not row[1] or not row[4]:
            return bad
        key, want, tries = row[0], row[1], row[2]
        cookie_ok = hmac.compare_digest(crypto.hash_token(req.cookies.get(CONFIRM_COOKIE, "")), row[4])
        code_ok = hmac.compare_digest(crypto.hash_token(code), want)
        if cookie_ok and code_ok:
            conn.execute("UPDATE device_auth SET status='approved' WHERE device_code_hash=?", (key,))
            ok = True
        else:
            tries += 1
            conn.execute("UPDATE device_auth SET confirm_tries=?, status=? WHERE device_code_hash=?",
                         (tries, "denied" if tries >= CONFIRM_MAX_TRIES else "confirming", key))
            ok = False
    if ok:
        return _page(200, "授权完成", "可以回到设备了。")
    if tries >= CONFIRM_MAX_TRIES:
        return _page(403, "已作废", "确认码错误次数过多，这次申请已作废，请回到设备重新申请。", "access_denied")
    return _confirm_page(conn, state, 400, "确认码不对，还能再试 %d 次。" % (CONFIRM_MAX_TRIES - tries))


# ---------- 网页登录、退出 ----------

def web_login(req):
    _poll, state = _new_request(req.conn, name="web", os_name=WEB, now=req.now)
    return redirect(_auth_url(req, state))


def web_logout(req):
    auth.delete_web_session(req.conn, req.identity.session_token)
    return Response(204, b"", "text/plain; charset=utf-8", {"Set-Cookie": cookie_header("", 0)})


# ---------- /api/v1/me ----------

def me(req):
    who, conn, cfg = req.identity, req.conn, req.app.cfg
    dev = conn.execute("SELECT name, os FROM devices WHERE id=?", (who.device_id,)).fetchone() or ("", "")
    switch_at, stop_at = config.get(conn, cfg, "pool_switch_at"), config.get(conn, cfg, "pool_stop_at")
    grace = config.get(conn, cfg, "grace_secs")
    lease = None
    row = conn.execute("SELECT l.id, l.account_id, a.alias, l.expires_at FROM leases l "
                       "JOIN accounts a ON a.id = l.account_id WHERE l.person_id=? AND l.revoked_at IS NULL "
                       "AND l.expires_at > ? ORDER BY l.id DESC LIMIT 1", (who.person_id, req.now)).fetchone()
    if row:
        lease = {"lease_id": str(row[0]), "account_id": row[1], "alias": row[2],
                 "expires_at": rfc3339(row[3]), "grace_until": rfc3339(row[3] + grace),
                 "renew_interval_secs": RENEW_INTERVAL_SECS, "switch_at": switch_at, "stop_at": stop_at}
    return {"person": {"person_id": who.person_id, "name": who.name, "role": _api_role(who.role)},
            "device": {"device_id": who.device_id, "name": dev[0], "os": dev[1]},
            "server_time": rfc3339(req.now), "active_lease": lease}
