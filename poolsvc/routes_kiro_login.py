"""页面加号（G）：号池服务端走 Kiro 设备码登录。只管理员。

start 得到登录网址和代码 -> 管理员在浏览器登录 -> poll 到「就绪」后页面看到别名、打码的邮箱和各区域额度
-> confirm 入池（写 accounts 老字段，令牌包整体加密）。
令牌和客户端密钥只在服务端内存，浏览器拿不到；会话绑定发起的管理员；同一时间只有 1 个进行中的登录；
登录码过期（最长 15 分钟）或就绪后 10 分钟没确认就作废；账号编号由服务端用邮箱和登录地址自己算。
shortcut: 会话放进程内存，服务重启就作废（要重新登录一次），多进程部署时要改成放库里。
"""
from __future__ import annotations

import functools
import re
import threading

from . import audit, auth, db, kiro_login
from .auth import ApiError
from .routes_skex import OVERWRITE_PREFIX, _save

READY_TTL_SECS = 600
_LOCK = threading.Lock()      # 登录会话只有一份，读改写串行


def _locked(fn):
    @functools.wraps(fn)
    def run(req):
        with _LOCK:
            return fn(req)
    return run


def register(app):
    base = "/api/v1/admin/accounts/login"
    app.route("POST", base + "/start", _locked(start), auth.ADMIN, max_body=2048)
    app.route("POST", base + "/poll", _locked(poll), auth.ADMIN, max_body=1024)
    app.route("POST", base + "/confirm", _locked(confirm), auth.ADMIN, max_body=2048)
    app.route("POST", base + "/cancel", _locked(cancel), auth.ADMIN, max_body=1024)


def _post(req):
    return req.app.services.get("kiro_login_post") or kiro_login.http_post


def _current(req):
    """进行中的登录；过期的当场清掉。"""
    cur = req.app.services.get("kiro_login")
    if cur is not None and req.now >= cur["expires"]:
        req.app.services.pop("kiro_login", None)
        return None
    return cur


def _mine(req):
    cur = _current(req)
    if cur is None:
        raise ApiError(404, "login_not_found", "没有进行中的登录，请重新开始")
    if cur["admin"] != req.identity.person_id:
        raise ApiError(403, "forbidden", "这次登录是另一位管理员发起的")
    return cur


def _fail(req, e):
    req.app.services.pop("kiro_login", None)
    raise ApiError(400 if e.kind != "failed" else 502, "login_" + e.kind, e.text) from None


def _mask(email: str) -> str:
    name, _, domain = email.partition("@")
    return name[:1] + "***@" + domain


def _alias(email: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "-", email.partition("@")[0])[:40].strip("-.") or "account"


def start(req):
    body = req.json() if req.body else {}
    url, region = body.get("start_url") or kiro_login.DEFAULT_START_URL, body.get("region") or kiro_login.DEFAULT_REGION
    if _current(req) is not None:
        raise ApiError(409, "login_busy", "已经有一个登录在进行，先完成或取消它")
    try:
        sess = kiro_login.start(url, region, _post(req))
    except kiro_login.LoginError as e:
        raise ApiError(400 if e.text.endswith("不合法") else 502, "login_failed", e.text) from None
    req.app.services["kiro_login"] = {"admin": req.identity.person_id, "sess": sess, "state": "waiting",
                                      "expires": req.now + sess["expires_in"], "last_poll": 0.0}
    return {"url": sess["url"], "code": sess["code"], "expires_in": sess["expires_in"], "interval": sess["interval"]}


def poll(req):
    cur = _mine(req)
    if cur["state"] == "ready":
        return _ready_view(cur)
    if req.now - cur["last_poll"] < cur["sess"]["interval"]:
        return {"status": "pending"}
    cur["last_poll"] = req.now
    try:
        tokens = kiro_login.poll(cur["sess"], _post(req), now=req.now)
        if tokens is None:
            return {"status": "pending"}
        profiles = kiro_login.profiles_and_usage(tokens["access_token"], _post(req))
    except kiro_login.LoginError as e:
        _fail(req, e)
    emails = [p["email"] for p in profiles if p["email"]]
    if not profiles or not emails:
        _fail(req, kiro_login.LoginError("failed", "这个账号没有开通 Kiro，或读不到邮箱"))
    cur.update(state="ready", tokens=tokens, profiles=profiles, email=emails[0], expires=req.now + READY_TTL_SECS)
    return _ready_view(cur)


def _ready_view(cur):
    return {"status": "ready", "alias": _alias(cur["email"]), "email_masked": _mask(cur["email"]),
            "regions": [{"region": p["region"], "name": p["name"], "used": p["used"], "limit": p["limit"],
                         "overage": p["overage"]} for p in cur["profiles"]]}


def confirm(req):
    cur = _mine(req)
    if cur["state"] != "ready":
        raise ApiError(409, "login_not_ready", "还没登录完成")
    body = req.json() if req.body else {}
    alias = body.get("alias") or _alias(cur["email"])
    if not isinstance(alias, str) or not (1 <= len(alias) <= 64) or "@" in alias:
        raise ApiError(400, "invalid_request", "别名要 1 到 64 个字，不能是邮箱")
    sess, profile = cur["sess"], cur["profiles"][0]
    aid = kiro_login.account_id(sess, cur["email"])
    files = kiro_login.build_files(sess, cur["tokens"], dict(profile, email=cur["email"]))
    item = {"account_id": aid, "alias": alias, "credential": kiro_login.credential_of(alias, files)}
    conn, now = req.conn, req.now
    with db.tx(conn):
        exists = conn.execute("SELECT 1 FROM accounts WHERE id=?", (aid,)).fetchone() is not None
        if exists and body.get("confirm_overwrite") is not True:
            raise ApiError(409, "overwrite_confirm", OVERWRITE_PREFIX + alias, {"aliases": [alias]})
        result = _save(conn, req.app.key, item, now)
        for p in cur["profiles"]:       # 额度按区域分槽记（核心线的槽模型），一个区域一行
            if p["used"] is not None:
                db.update_account_usage(conn, aid, used=p["used"], quota_limit=p["limit"], overage=p["overage"] or 0,
                                        reset_day=None, read_at=now, region=p["region"])
        audit.write(conn, req.identity.person_id, "account_login_import", aid,
                    after={"alias": alias, "result": result}, now=now)
    req.app.services.pop("kiro_login", None)
    return {"account_id": aid, "alias": alias, "result": result}


def cancel(req):
    _mine(req)
    req.app.services.pop("kiro_login", None)
    return {"status": "cancelled"}
