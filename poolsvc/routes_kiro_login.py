"""页面加号（G）：号池服务端走 Kiro 设备码登录。只管理员。

start 得到登录网址和代码 -> 管理员在浏览器登录 -> poll 到「就绪」后页面看到别名、打码的邮箱和各区域额度
-> confirm 入池（写 accounts 老字段，令牌包整体加密）。
令牌和客户端密钥只在服务端内存，浏览器拿不到；会话绑定发起的管理员；同一时间只有 1 个进行中的登录；
登录码过期（最长 15 分钟）或就绪后 10 分钟没确认就作废；账号编号由服务端用邮箱和登录地址自己算。
shortcut: 会话放进程内存，服务重启就作废（要重新登录一次），多进程部署时要改成放库里。
"""
from __future__ import annotations

import base64
import functools
import json
import logging
import re
import threading

from . import audit, auth, crypto, db, device_tokens, kiro_login
from .auth import ApiError
from .routes_skex import OVERWRITE_PREFIX, _save

log = logging.getLogger(__name__)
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
    app.route("GET", base + "/options", options, auth.ADMIN)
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


def _no_email_text(diag, profiles) -> str:
    """入池失败的原因：三种分开说，带 Kiro 原始回复；同一句写进服务端日志。"""
    if not profiles:
        per = "；".join("%s：%s" % (d["region"], d["why"]) for d in diag if d["step"] == "profiles")
        text = ("这个号在 us-east-1 和 eu-central-1 都没有 Kiro 配置。常见原因：登录地址选错了（这个号不属于这个公司登录），"
                "或者还没给它分配 Kiro 订阅。Kiro 回复：" + per)
    else:
        bad = [d for d in diag if d["step"] == "usage" and not d["ok"]]
        if bad:
            text = "找到了 Kiro 配置，但读额度时 Kiro 报错：" + "；".join("%s %s" % (d["region"], d["why"]) for d in bad)
        else:
            text = "读到了额度，但 Kiro 没有返回这个号的邮箱，没法入池"
    log.warning("page_login: add refused: %s", text)
    return text


def _mask(email: str) -> str:
    name, _, domain = email.partition("@")
    return name[:1] + "***@" + domain


def _alias(email: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "-", email.partition("@")[0])[:40].strip("-.") or "account"


def _login_of(stored: dict):
    """令牌包 -> (登录地址, 区域)，只读 whoami.json 头一行；读不出返回 None。"""
    try:
        accounts = json.loads(base64.b64decode(stored["data_b64"]))["accounts"]
        files = next(iter(accounts.values()))
        head = json.loads(base64.b64decode(files["whoami.json"]).decode("utf-8").splitlines()[0])
        url = head.get("startUrl") or head.get("start_url")
        return (url, head.get("region") or kiro_login.DEFAULT_REGION) if isinstance(url, str) and url else None
    except (KeyError, ValueError, TypeError, StopIteration, IndexError, AttributeError):
        return None


def options(req):
    """池里号用过的登录地址和区域（去重，用得多的在前）。只给地址、区域、个数，不含令牌和邮箱。"""
    conn, count = req.conn, {}
    for (aid,) in conn.execute("SELECT id FROM accounts WHERE length(token_cipher) > 0").fetchall():
        try:
            found = _login_of(json.loads(db.read_account_token(conn, req.app.key, aid)))
        except (ValueError, crypto.DecryptError):     # 坏密文跳过，不让一个号拖垮下拉
            continue
        if found:
            count[found] = count.get(found, 0) + 1
    items = [{"start_url": u, "region": r, "count": n} for (u, r), n in count.items()]
    items.sort(key=lambda x: (-x["count"], x["start_url"]))
    return {"items": items, "default": {"start_url": kiro_login.DEFAULT_START_URL, "region": kiro_login.DEFAULT_REGION}}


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
        diag = []
        profiles = kiro_login.profiles_and_usage(tokens["access_token"], _post(req), diag=diag)
    except kiro_login.LoginError as e:
        _fail(req, e)
    emails = [p["email"] for p in profiles if p["email"]]
    if not emails:
        _fail(req, kiro_login.LoginError("failed", _no_email_text(diag, profiles)))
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
    expect = body.get("expect_account_id")      # 恢复 / 重新登录：页面带上要登回的那个号
    if expect is not None and not isinstance(expect, str):
        raise ApiError(400, "invalid_request", "expect_account_id 必须是字符串")
    sess, profile = cur["sess"], cur["profiles"][0]
    aid = kiro_login.account_id(sess, cur["email"])
    files = kiro_login.build_files(sess, cur["tokens"], dict(profile, email=cur["email"]))
    item = {"account_id": aid, "alias": alias, "credential": kiro_login.credential_of(alias, files)}
    conn, now = req.conn, req.now
    with db.tx(conn):
        if expect is not None and expect != aid:      # 登的不是这个号：不覆盖、不入池。文字不带邮箱
            row = conn.execute("SELECT alias FROM accounts WHERE id=?", (expect,)).fetchone()
            raise ApiError(409, "account_mismatch", "你登录的是另一个号，不是 %s。请换回这个号登录" % (row[0] if row else expect))
        exists = conn.execute("SELECT 1 FROM accounts WHERE id=?", (aid,)).fetchone() is not None
        if exists and expect is None and body.get("confirm_overwrite") is not True:
            raise ApiError(409, "overwrite_confirm", OVERWRITE_PREFIX + alias, {"aliases": [alias]})
        was_removed = exists and db.account_removed(conn, aid)
        result = _save(conn, req.app.key, item, now)
        device_tokens.clear_failures(conn, aid)     # 重新登录入池：设备令牌模式的失效报告作废
        device_tokens.clear_recovery(conn, aid)     # 自动恢复的冷却期也作废
        for p in cur["profiles"]:       # 额度按区域分槽记（核心线的槽模型），一个区域一行
            if p["used"] is not None:
                db.update_account_usage(conn, aid, used=p["used"], quota_limit=p["limit"], overage=p["overage"] or 0,
                                        reset_day=None, read_at=now, region=p["region"])
        audit.write(conn, req.identity.person_id, "account_login_import", aid,
                    after={"alias": alias, "result": result}, now=now)
        if was_removed:         # 移出后用同一个号登回来：令牌重新入库，状态回到可借，历史和标签都还在
            audit.write(conn, req.identity.person_id, "account_restore", aid,
                        before={"removed": True}, after={"removed": False, "alias": alias}, now=now)
    req.app.services.pop("kiro_login", None)
    return {"account_id": aid, "alias": alias, "result": result}


def cancel(req):
    _mine(req)
    req.app.services.pop("kiro_login", None)
    return {"status": "cancelled"}
