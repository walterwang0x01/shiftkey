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
import math
import secrets
import urllib.parse
from datetime import datetime, timedelta, timezone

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


# ---------- 确认页和结果页的外观（只管显示）----------
# CSP 不放行行内样式和脚本，所以样式、脚本都带每次请求不同的 nonce。语言看浏览器的 Accept-Language：
# 飞书回调的地址是固定的，带不了 ?lang；提交确认码时同一个浏览器发同样的头，不用往表单里加字段。
_BEIJING = timezone(timedelta(hours=8))
_T = {
    "zh": {"h1": "确认这是你自己的设备", "sub": "你刚在一台设备上运行了接入命令，输入那台设备终端里显示的 6 位码，确认是你本人。",
           "name": "设备名", "os": "系统", "at": "发起时间", "exp": "有效期", "tz": "（北京时间）", "left": "还剩 %d 分钟过期",
           "codelbl": "6 位确认码", "go": "确认", "hint": "不是你发起的？直接关掉本页，设备不会加入。",
           "next": "接下来会自动进行：", "steps": ("这台设备加入号池", "从号池借一个可用的号")},
    "en": {"h1": "Confirm this is your own device", "sub": "You just ran the join command on a device. Enter the 6-digit code shown in that device's terminal to confirm it is you.",
           "name": "Device", "os": "System", "at": "Started", "exp": "Valid for", "tz": "(Beijing time)", "left": "%d min left before it expires",
           "codelbl": "6-digit code", "go": "Confirm", "hint": "Not you? Just close this page. The device will not join.",
           "next": "What happens next:", "steps": ("This device joins the pool", "It borrows an account from the pool")},
}
_RERUN = ("请回到那台设备，重新运行 pool join。", "Go back to that device and run pool join again.")
# 结果页文字：(标题, 哪里错了, 该怎么做)
_MSG = {
    "ok": {"zh": ("授权完成", "已确认，回到终端，它会自动继续。", ""),
           "en": ("Authorized", "Confirmed. Go back to the terminal; it will continue by itself.", "")},
    "cb_invalid": {"zh": ("登录失败", "登录链接无效或已过期，请回到设备重新申请。", _RERUN[0]),
                   "en": ("Sign-in failed", "The sign-in link is invalid or has expired.", _RERUN[1])},
    "cb_denied": {"zh": ("已拒绝", "你没有同意授权。", "想接入的话，" + _RERUN[0]),
                  "en": ("Declined", "You did not approve the authorization.", "To join, " + _RERUN[1][0].lower() + _RERUN[1][1:])},
    "cb_disabled": {"zh": ("不能登录", "这个账号已停用。", "请联系号池管理员。"),
                    "en": ("Cannot sign in", "This account is disabled.", "Please contact the pool admin.")},
    "c_invalid": {"zh": ("确认失败", "确认链接无效或已过期，请回到设备重新申请。", _RERUN[0]),
                  "en": ("Confirmation failed", "The confirmation link is invalid or has expired.", _RERUN[1])},
    "c_expired": {"zh": ("确认失败", "这次申请已过期（10 分钟内有效）。", _RERUN[0]),
                  "en": ("Confirmation failed", "This request has expired (valid for 10 minutes).", _RERUN[1])},
    "c_used": {"zh": ("确认失败", "这次申请已经确认过，不能再用一次。", "回到终端看它是否已继续；要再接入一台，" + _RERUN[0]),
               "en": ("Confirmation failed", "This request was already confirmed and cannot be used twice.",
                      "Check the terminal. To add another device, " + _RERUN[1][0].lower() + _RERUN[1][1:])},
    "c_voided": {"zh": ("已作废", "确认码错误次数过多，这次申请已作废，请回到设备重新申请。", _RERUN[0]),
                 "en": ("Voided", "Too many wrong codes. This request is void.", _RERUN[1])},
}
_CSS = """*{box-sizing:border-box}:root{--bg:linear-gradient(160deg,#e6f0ff 0%,#f5f5f5 60%);--card:#fff;--text:rgba(0,0,0,.88);--mut:rgba(0,0,0,.45);--line:#d9d9d9;--pri:#1668dc;--pri2:#4096ff;--ebg:#fff2f0;--eln:#ffccc7;--etx:#cf1322;--gd:#52c41a}
@media(prefers-color-scheme:dark){:root{--bg:#000;--card:#141414;--text:rgba(255,255,255,.85);--mut:rgba(255,255,255,.45);--line:#424242;--pri2:#3c89e8;--ebg:#2a1215;--eln:#58181c;--etx:#ff7875;--gd:#73d13d}}
html{background:var(--bg);min-height:100%}body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;padding:16px;background:var(--bg);color:var(--text);font:14px/1.57 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei","Helvetica Neue",Arial,sans-serif}
main{width:100%;max-width:400px;background:var(--card);border-radius:8px;padding:32px;box-shadow:0 1px 2px rgba(0,0,0,.03),0 1px 6px -1px rgba(0,0,0,.02),0 2px 4px rgba(0,0,0,.02);text-align:center}
.logo,.icon{width:48px;height:48px;margin:0 auto 4px;border-radius:12px;color:#fff;font-weight:700;font-size:24px;display:flex;align-items:center;justify-content:center;background:var(--pri)}
.icon.good{background:var(--gd);border-radius:50%}.icon.bad{background:var(--etx);border-radius:50%}
h1{margin:12px 0 0;font-size:20px;font-weight:600;line-height:1.4}p{margin:8px 0}.mut{color:var(--mut)}
.banner{margin:16px 0 0;padding:8px 12px;border:1px solid var(--eln);border-radius:6px;background:var(--ebg);color:var(--etx);text-align:left}
dl{display:grid;grid-template-columns:auto 1fr;gap:4px 16px;margin:20px 0;padding:12px 16px;border:1px solid var(--line);border-radius:6px;text-align:left}
dt{color:var(--mut)}dd{margin:0;text-align:right;overflow-wrap:anywhere}
form{text-align:left}label{display:block;margin-bottom:8px}
input[name=code]{display:block;width:100%;height:56px;padding:0 11px;border:1px solid var(--line);border-radius:6px;background:transparent;color:var(--text);font:600 28px/1 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;letter-spacing:.35em;text-align:center}
input[name=code]:focus{outline:0;border-color:var(--pri);box-shadow:0 0 0 2px rgba(22,104,220,.2)}
button{display:block;width:100%;height:40px;margin-top:20px;border:1px solid var(--pri);border-radius:6px;background:var(--pri);color:#fff;font:inherit;letter-spacing:2px;cursor:pointer}button:hover{background:var(--pri2);border-color:var(--pri2)}
.hint,.code{color:var(--mut);font-size:12px;margin-top:20px}.code{font-family:ui-monospace,Menlo,monospace}.todo{font-weight:600}ol{display:inline-block;text-align:left;margin:4px 0;padding-left:20px}
@media(max-width:360px){main{padding:24px 16px}input[name=code]{font-size:24px;letter-spacing:.2em}}"""
# 输入时只留数字、最多 6 位；粘贴带空格的也行。关掉脚本也能提交：服务端的校验没有改。
_JS = "var c=document.getElementById('code');if(c){c.addEventListener('input',function(){var v=c.value.replace(/\\D/g,'').slice(0,6);if(v!==c.value)c.value=v})}"


def _lang(req) -> str:
    first = (req.header("Accept-Language") or "").split(",")[0].strip().lower()
    return "en" if first.startswith("en") else "zh"


def _shell(status: int, lang: str, title: str, inner: str) -> Response:
    nonce = secrets.token_urlsafe(18)
    body = ('<!doctype html><html lang="%s"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1"><title>%s</title>'
            '<style nonce="%s">%s</style></head><body><main>%s</main><script nonce="%s">%s</script></body></html>'
            % ("en" if lang == "en" else "zh-CN", html.escape(title), nonce, _CSS, inner, nonce, _JS))
    csp = "default-src 'self'; frame-ancestors 'none'; style-src 'nonce-%s'; script-src 'nonce-%s'" % (nonce, nonce)
    return html_response(body, status, headers={"Content-Security-Policy": csp, "X-Frame-Options": "DENY",
                                                "Referrer-Policy": "no-referrer"})


def _page(status: int, key: str, code: str = "", lang: str = "zh") -> Response:
    """结果页（成功或失败）。文字见 _MSG；code 是给人看的错误代号，和接口返回的 code 一致。"""
    ok = key == "ok"
    m = _MSG[key][lang]
    todo = "<p class=\"todo\">%s</p>" % html.escape(m[2]) if m[2] else ""
    tail = "<p class=\"code\">%s</p>" % html.escape(code) if code else ""
    nxt = ""
    if ok:
        nxt = "<p class=\"mut\">%s</p><ol>%s</ol>" % (_T[lang]["next"], "".join(
            "<li>%s</li>" % html.escape(x) for x in _T[lang]["steps"]))
    inner = ('<div class="icon %s" aria-hidden="true">%s</div><h1>%s</h1><p>%s</p>%s%s%s'
             % ("good" if ok else "bad", "&#10003;" if ok else "!", html.escape(m[0]), html.escape(m[1]), todo, nxt, tail))
    return _shell(status, lang, m[0], inner)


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
        return _page(400, "cb_invalid", "invalid_state", _lang(req))
    key, is_web = row[0], row[1] == WEB
    if err or not code:
        conn.execute("UPDATE device_auth SET status='denied' WHERE device_code_hash=? AND status='pending'",
                     (key,))
        return _page(403, "cb_denied", "access_denied", _lang(req))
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
            return _page(400, "cb_invalid", "invalid_state", _lang(req))
        if e.code == "person_disabled":
            return _page(403, "cb_disabled", "person_disabled", _lang(req))
        raise
    if is_web:
        return redirect("/", headers={"Set-Cookie": cookie_header(token, req.app.cfg.web_session_secs)})
    page = _confirm_page(conn, state, now=now, lang=_lang(req))
    # 只有走完飞书登录的这个浏览器拿得到这个 Cookie；发起人没有它，提交确认码也不通过
    page.headers["Set-Cookie"] = "%s=%s; Path=%s; Max-Age=%d; Secure; HttpOnly; SameSite=Strict" % (
        CONFIRM_COOKIE, confirm_cookie, CONFIRM_PATH, max(1, int(row[2] - now)))
    return page


def _confirm_page(conn, state: str, status: int = 200, note: str = "", now: float = 0.0,
                  lang: str = "zh") -> Response:
    """确认页：写出设备名、系统、发起时间和剩余时间，要求输入设备上显示的 6 位短码。只管显示，不改状态。"""
    row = conn.execute("SELECT device_name, device_os, created_at, expires_at FROM device_auth WHERE user_code=?",
                       (state,)).fetchone()
    name, os_name, created, expires = row if row else ("", "", 0.0, 0.0)
    t = _T[lang]
    started = datetime.fromtimestamp(created, _BEIJING).strftime("%Y-%m-%d %H:%M") + " " + t["tz"] if row else ""
    left = t["left"] % max(1, math.ceil((expires - now) / 60)) if row and now else ""
    err = "<div class=\"banner\" role=\"alert\">%s</div>" % html.escape(note) if note else ""
    inner = (
        '<div class="logo" aria-hidden="true">S</div><h1>%s</h1><p class="mut">%s</p>%s'
        '<dl><dt>%s</dt><dd>%s</dd><dt>%s</dt><dd>%s</dd><dt>%s</dt><dd>%s</dd><dt>%s</dt><dd>%s</dd></dl>'
        '<form method="post" action="/auth/device/confirm">'
        '<input type="hidden" name="state" value="%s">'
        '<label for="code">%s</label>'
        '<input id="code" name="code" inputmode="numeric" pattern="[0-9]{6}" maxlength="6" required '
        'autocomplete="off" autofocus placeholder="000000">'
        '<button type="submit">%s</button></form><p class="hint">%s</p>'
        % (t["h1"], t["sub"], err, t["name"], html.escape(name), t["os"], html.escape(os_name), t["at"],
           html.escape(started), t["exp"], html.escape(left), html.escape(state), t["codelbl"], t["go"], t["hint"]))
    return _shell(status, lang, t["h1"], inner)


def _bad_reason(conn, state: str, now: float) -> str:
    """确认被拒时只读一下这条申请，决定页面写哪种原因。不改库，不影响是否通过。"""
    row = conn.execute("SELECT status, expires_at FROM device_auth WHERE user_code=?", (state,)).fetchone()
    if row is None:
        return "c_invalid"
    if row[0] in ("approved", "used"):
        return "c_used"
    if row[0] == "denied":
        return "c_voided"
    return "c_expired" if row[1] <= now else "c_invalid"


def device_confirm(req):
    """本人在确认页输入设备短码。对上才批准；错满 3 次这次申请作废。"""
    try:
        form = urllib.parse.parse_qs(req.body.decode("utf-8"), keep_blank_values=True)
    except UnicodeDecodeError:
        form = {}
    state, code = (form.get("state") or [""])[0], (form.get("code") or [""])[0]
    conn, now = req.conn, req.now
    lang = _lang(req)
    if not state:
        return _page(400, "c_invalid", "invalid_state", lang)
    with db.tx(conn):
        row = conn.execute("SELECT device_code_hash, confirm_hash, confirm_tries, expires_at, confirm_cookie_hash "
                           "FROM device_auth WHERE user_code=? AND status='confirming' AND device_os<>?",
                           (state, WEB)).fetchone()
        if row is None or row[3] <= now or not row[1] or not row[4]:
            return _page(400, _bad_reason(conn, state, now), "invalid_state", lang)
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
        return _page(200, "ok", "", lang)
    if tries >= CONFIRM_MAX_TRIES:
        return _page(403, "c_voided", "access_denied", lang)
    left = CONFIRM_MAX_TRIES - tries
    note = ("确认码不对，还能再试 %d 次。如果码没输错，请确认你在完成飞书登录的同一个浏览器里打开本页。" % left if lang == "zh" else
            "Wrong code. You can try %d more time(s). If the code is right, make sure you opened this page in the same "
            "browser where you signed in with Feishu." % left)
    return _confirm_page(conn, state, 400, note, now, lang)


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
