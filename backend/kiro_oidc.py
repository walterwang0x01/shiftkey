"""Kiro 设备码登录（G）：直接调 AWS SSO OIDC，不装 kiro-cli。号池服务端（poolsvc/kiro_login.py 加载本文件）
和客户端设备令牌模式（pool_login）共用这一份。只用标准库，不 import backend 或 poolsvc 的任何模块。

流程：注册客户端 -> 发起设备授权（得到登录网址和代码）-> 轮询取令牌 -> 查 Kiro 配置、邮箱、各区域额度
-> 拼成客户端装得上的令牌包（和 .skex 里一个账号同形）。格式依据见 records/t47-g-spike.md。
网络调用都走可替换的 post(url, headers, body) -> (状态码, 文字)，测试不联网。令牌只在返回值里，不写日志。
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import ssl
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

SCOPES = ["codewhisperer:completions", "codewhisperer:analysis", "codewhisperer:conversations",
          "codewhisperer:transformations", "codewhisperer:taskassist"]
DEFAULT_START_URL = "https://view.awsapps.com/start"
DEFAULT_REGION = "us-east-1"
REGIONS = ("us-east-1", "eu-central-1")                   # kiro-cli 也只在这两处找 Kiro 配置
_HOSTS = {"us-east-1": "https://management.us-east-1.kiro.dev/", "eu-central-1": "https://management.eu-central-1.kiro.dev/"}
_SVC = "com.amazon.aws.codewhisperer.runtime.AmazonCodeWhispererService"
_MODELS_SVC = "KiroControlPlaneBearerService"           # ListAvailableModels 的 target 服务名和别的接口不一样
MODELS_PAGES = 10
POOL_UA = "ShiftKey-pool/1.0"
CLIENT_UA = "ShiftKey-client/1.0"
_REGION_RE = re.compile(r"^[a-z]{2}(?:-[a-z]+)+-\d{1,2}$")
_ARN_RE = re.compile(r"^arn:aws:codewhisperer:([a-z]{2}(?:-[a-z]+)+-\d{1,2}):\d{12}:profile/[A-Za-z0-9]{1,64}$")
_URL_RE = re.compile(r"^https://[A-Za-z0-9.-]+(/[A-Za-z0-9._~/#?=&%-]*)?$")
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")
GRANT = "urn:ietf:params:oauth:grant-type:device_code"
MAX_EXPIRES = 900


class LoginError(Exception):
    """kind：denied 本人拒绝 / expired 码过期 / failed 其他。文字固定，不带 AWS 回包。"""

    def __init__(self, kind, text="登录没有成功，请重新开始"):
        super().__init__(text)
        self.kind, self.text = kind, text


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None


def http_post(url, headers, body, timeout=15):
    req = urllib.request.Request(url, data=body, method="POST", headers=headers)
    opener = urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status, r.read(1_000_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read(1_000_000).decode("utf-8", "replace")
    except (urllib.error.URLError, OSError, ValueError):
        raise LoginError("failed", "连不上 AWS，请稍后重试") from None


def _json(text):
    try:
        data = json.loads(text or "")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _oidc(region, path, body, post, *, ua=POOL_UA):
    status, text = post("https://oidc.%s.amazonaws.com%s" % (region, path),
                        {"Content-Type": "application/json", "User-Agent": ua}, json.dumps(body).encode("utf-8"))
    return status, _json(text)


def check_params(start_url, region):
    """登录地址和区域只收规整的值，防被拿去请求别的主机。"""
    if not isinstance(start_url, str) or len(start_url) > 200 or not _URL_RE.fullmatch(start_url):
        raise LoginError("failed", "登录地址不合法")
    if not isinstance(region, str) or not _REGION_RE.fullmatch(region):
        raise LoginError("failed", "区域不合法")


def start(start_url=DEFAULT_START_URL, region=DEFAULT_REGION, post=http_post, *, ua=POOL_UA,
          client_name="ShiftKey pool") -> dict:
    """发起一次登录。返回的会话里有客户端密钥和设备码，只能留在内存。"""
    check_params(start_url, region)
    st, reg = _oidc(region, "/client/register", {"clientName": client_name, "clientType": "public",
                                                 "scopes": SCOPES}, post, ua=ua)
    if st != 200 or not reg.get("clientId") or not reg.get("clientSecret"):
        raise LoginError("failed")
    st, dev = _oidc(region, "/device_authorization", {"clientId": reg["clientId"], "clientSecret": reg["clientSecret"],
                                                      "startUrl": start_url}, post, ua=ua)
    url, code = dev.get("verificationUriComplete") or dev.get("verificationUri"), dev.get("userCode")
    if st != 200 or not dev.get("deviceCode") or not isinstance(url, str) or not url.startswith("https://") \
            or not isinstance(code, str):
        raise LoginError("failed")
    return {"region": region, "start_url": start_url, "client_id": reg["clientId"], "client_secret": reg["clientSecret"],
            "client_secret_expires_at": reg.get("clientSecretExpiresAt"), "device_code": dev["deviceCode"],
            "url": url, "code": code, "interval": max(1, min(int(dev.get("interval") or 5), 30)),
            "expires_in": max(1, min(int(dev.get("expiresIn") or 600), MAX_EXPIRES))}


def poll(sess: dict, post=http_post, now=None, *, ua=POOL_UA):
    """轮询一次。还在等返回 None；拿到令牌返回 {access_token, refresh_token, expires_at}。"""
    st, body = _oidc(sess["region"], "/token", {"clientId": sess["client_id"], "clientSecret": sess["client_secret"],
                                                "deviceCode": sess["device_code"], "grantType": GRANT}, post, ua=ua)
    if st == 200 and body.get("accessToken") and body.get("refreshToken"):
        exp = max(60, min(int(body.get("expiresIn") or 3600), 86400))
        return {"access_token": body["accessToken"], "refresh_token": body["refreshToken"],
                "expires_at": (now or time.time()) + exp}
    err = body.get("error")
    if err in ("authorization_pending", "slow_down"):
        return None
    if err == "access_denied":
        raise LoginError("denied", "你在登录页拒绝了授权")
    if err == "expired_token":
        raise LoginError("expired", "登录码已过期，请重新开始")
    raise LoginError("failed")


# ---------- 登录后：Kiro 配置、邮箱、额度 ----------

def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) and 0 <= f <= 1_000_000 else None


def _kiro_raw(access, target, body, region, post, *, ua=POOL_UA):
    """target 写全（服务名.动作）。返回 (状态码, JSON)。"""
    st, text = post(_HOSTS[region], {"Authorization": "Bearer " + access, "Content-Type": "application/x-amz-json-1.0",
                                     "X-Amz-Target": target, "User-Agent": ua}, json.dumps(body).encode())
    return st, _json(text)


def _kiro(access, target, body, region, post, *, ua=POOL_UA):
    return _kiro_raw(access, _SVC + "." + target, body, region, post, ua=ua)


def list_models(access, arn, region, post=http_post, *, origin="AI_EDITOR", ua=POOL_UA):
    """这个配置（ARN）在 region 下能用的模型 ID 列表（翻页，最多 MODELS_PAGES 页，去重）。
    读不到（非 200、回包不认识、没给列表）返回 None，不猜。模型 ID 只收字母数字和 . _ -，最长 80。"""
    if region not in _HOSTS or not isinstance(arn, str) or not _ARN_RE.match(arn):
        return None
    ids, nxt = [], None
    for _ in range(MODELS_PAGES):
        body = {"origin": origin, "profileArn": arn}
        if nxt:
            body["nextToken"] = nxt
        st, data = _kiro_raw(access, _MODELS_SVC + ".ListAvailableModels", body, region, post, ua=ua)
        models = data.get("models")
        if st != 200 or not isinstance(models, list):
            return None
        for m in models:
            mid = (m.get("modelId") or m.get("model_id")) if isinstance(m, dict) else None
            if isinstance(mid, str) and 0 < len(mid) <= 80 and _MODEL_RE.fullmatch(mid) and mid not in ids:
                ids.append(mid)
        nxt = data.get("nextToken")
        if not isinstance(nxt, str) or not nxt:
            break
    return ids


_SECRET_RE = re.compile(r"[\w.+-]+@[\w.-]+|eyJ[\w.-]+|[A-Za-z0-9_+/=-]{24,}")


def _why(st, body) -> str:
    """Kiro 报错的一句话：状态码 + 错误类型 + 消息前 200 字；邮箱和像令牌的长串抹掉。"""
    typ = str(body.get("__type") or body.get("code") or "").rsplit("#", 1)[-1][:80]
    msg = str(body.get("message") or body.get("Message") or "")[:200]
    return _SECRET_RE.sub("***", " ".join(x for x in (str(st), typ, msg) if x))


def profiles_and_usage(access, post=http_post, regions=REGIONS, diag=None, *, ua=POOL_UA) -> list[dict]:
    """每个 Kiro 配置：{arn, name, region, email, used, limit, overage, resets}。读不到额度的留空，不猜。
    regions 默认两处都查；定时读额度（jobs_quota）只查号上已有格的区域。
    diag 给列表就往里记每次调用的结果：{region, step: profiles|usage, ok, why}（登录页用来分原因）。"""
    out = []
    diag = [] if diag is None else diag
    for region in regions:
        st, body = _kiro(access, "ListAvailableProfiles", {}, region, post, ua=ua)
        found = st == 200 and bool(body.get("profiles"))
        diag.append({"region": region, "step": "profiles", "ok": found,
                     "why": "找到配置" if found else _why(st, body) if st != 200 else "200 返回了空列表"})
        for p in body.get("profiles") or [] if st == 200 else []:
            arn = p.get("arn") if isinstance(p, dict) else None
            if not isinstance(arn, str) or not _ARN_RE.match(arn) or any(o["arn"] == arn for o in out):
                continue
            item = {"arn": arn, "name": str(p.get("profileName") or "")[:100], "region": _ARN_RE.match(arn).group(1),
                    "email": "", "used": None, "limit": None, "overage": None, "resets": None}
            st2, usage = _kiro(access, "GetUsageLimits", {"origin": "AI_EDITOR", "profileArn": arn,
                                                          "isEmailRequired": True}, item["region"], post, ua=ua)
            if st2 == 200:
                _fill(item, usage)
            diag.append({"region": item["region"], "step": "usage", "ok": st2 == 200,
                         "why": "ok" if st2 == 200 else _why(st2, usage)})
            out.append(item)
    return out


def _fill(item, usage):
    email = (usage.get("userInfo") or {}).get("email") if isinstance(usage.get("userInfo"), dict) else ""
    if isinstance(email, str) and "@" in email and len(email) <= 254 and email.isprintable() and " " not in email:
        item["email"] = email
    pools = [b for b in usage.get("usageBreakdownList") or [] if isinstance(b, dict)]
    pool = next((b for b in pools if b.get("resourceType") == "CREDIT"), None)
    if pool:
        used = _num(pool.get("currentUsageWithPrecision", pool.get("currentUsage")))
        limit = _num(pool.get("usageLimitWithPrecision", pool.get("usageLimit")))
        if used is not None and limit and limit > 0:
            item["used"], item["limit"] = used, limit
            item["overage"] = _num(pool.get("currentOverages")) or max(0.0, used - limit)
            try:        # 重置日：同设备上报的写法（UTC 日期）
                item["resets"] = datetime.fromtimestamp(float(usage.get("nextDateReset")), tz=timezone.utc).strftime("%Y-%m-%d")
            except (TypeError, ValueError, OverflowError, OSError):
                pass


# ---------- 拼令牌包 ----------

def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _time(seconds):
    return datetime.fromtimestamp(seconds, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _state_row(key: str, value: str) -> str:
    return "%s\thex:%s\n" % (key, value.encode().hex().upper())


def state_tsv(region: str, start_url: str, arn: str, name: str = "") -> str:
    """登录库 state 表里和身份有关的四行，写法同 kiro-cli 3.x 自己存的：值是 JSON（区域、登录地址是带引号的字符串，
    配置是 {"arn","profile_name"}）。少了 auth.idc.* 两行、或配置只存裸 ARN，kiro-cli 3.x 在 Linux 上 whoami 读不到邮箱
    （推断，见 t63 记录），ShiftKey 切号后的核对就报「读不到登录信息」。"""
    return "".join(_state_row(k, v) for k, v in (
        ("api.codewhisperer.profile", json.dumps({"arn": arn, "profile_name": name or "KiroProfile"}, separators=(",", ":"))),
        ("auth.idc.region", json.dumps(region)),
        ("auth.idc.start-url", json.dumps(start_url)),
        ("desktop.auth-watcher.logged-in", "false")))


def build_files(sess: dict, tokens: dict, profile: dict) -> dict:
    """令牌包里一个账号的文件（值是 base64）。格式同 backend 的账号备份。"""
    tok = json.dumps({"access_token": tokens["access_token"], "expires_at": _time(tokens["expires_at"]),
                      "oauth_flow": "DeviceCode", "refresh_token": tokens["refresh_token"], "region": sess["region"],
                      "scopes": SCOPES, "start_url": sess["start_url"]}, separators=(",", ":"))
    dev = json.dumps({"client_id": sess["client_id"], "client_secret": sess["client_secret"],
                      "client_secret_expires_at": sess["client_secret_expires_at"], "oauth_flow": "DeviceCode",
                      "region": sess["region"], "scopes": SCOPES}, separators=(",", ":"))
    head = json.dumps({"accountType": "IamIdentityCenter", "startUrl": sess["start_url"], "region": sess["region"],
                       "email": profile["email"]}, separators=(",", ":"))
    kv = "kirocli:odic:token\t%s\nkirocli:odic:device-registration\t%s\n" % (
        tok.encode().hex().upper(), dev.encode().hex().upper())
    return {"token.hex": _b64(tok.encode().hex()), "devreg.hex": _b64(dev.encode().hex()), "auth_kv.tsv": _b64(kv),
            "state.tsv": _b64(state_tsv(sess["region"], sess["start_url"], profile["arn"], profile["name"])),
            "whoami.json": _b64("%s\n\nProfile:\n%s\n%s\n" % (head, profile["name"] or "KiroProfile", profile["arn"]))}


def credential_of(alias: str, files: dict) -> dict:
    raw = json.dumps({"v": 1, "accounts": {alias: files}}, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return {"kind": "full", "data_b64": base64.b64encode(raw).decode("ascii")}


def account_id_of(email: str, start_url: str) -> str:
    """账号编号，算法同 poolsvc/skex.py 的 account_id_of（两边必须一致）。"""
    return "acc_" + hashlib.sha256(("%s\n%s" % (email.strip().lower(), start_url.strip().rstrip("/").lower()))
                                   .encode("utf-8")).hexdigest()[:16]


def alias_of(email: str) -> str:
    """默认别名：邮箱 @ 前面那段，规则同 routes_kiro_login._alias。"""
    return re.sub(r"[^A-Za-z0-9._-]", "-", email.partition("@")[0])[:40].strip("-.") or "account"


def account_id(sess: dict, email: str) -> str:
    return account_id_of(email, sess["start_url"])
