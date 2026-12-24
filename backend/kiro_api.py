"""直接调 Kiro 的接口：列出账号能用的 Kiro 区域、读额度、访问令牌过期时换一个新的。

用的接口和 Kiro Crew 自己读额度时一样（kiro_crew/dashboard/handlers/kiro_usage_api.py、
kiro_crew/auth/refresh.py）。不开 kiro-cli，不碰 kiro-cli 的数据库。

读别的账号不用 kiro-cli 的 /usage，原因有两个：
1. 那要另开一个单独的 HOME。kiro-cli chat 在新 HOME 里会把约 800 MB 的运行文件
   （bun、node、kas）再解压一遍，每读一格都要来一次。
2. 组织管理的 KIRO POWER 账号，/usage 的文字最多显示到额度上限，超出的部分看不到。

安全：
- 网址写死在下面的表里，不从备份或回包里拼。
- TLS 校验打开；不跟随跳转，令牌不会被带到别的网站。
- 令牌不写日志、不放进错误说明、不回给页面。
- 回包最多读 1 MB。
"""
from __future__ import annotations

import http.client
import json
import math
import re
import ssl
import urllib.error
import urllib.request
from datetime import datetime, timezone

import i18n
import profile_picker

# 每个账号在这两个区域里找 Kiro 配置（kiro-cli 自己也是查这两处）
REGIONS = ("us-east-1", "eu-central-1")
_HOSTS = {
    "us-east-1": "https://management.us-east-1.kiro.dev/",
    "eu-central-1": "https://management.eu-central-1.kiro.dev/",
    "eu-west-1": "https://management.eu-central-1.kiro.dev/",
}
_SVC = "com.amazon.aws.codewhisperer.runtime.AmazonCodeWhispererService"
_LIST = _SVC + ".ListAvailableProfiles"
_USAGE = _SVC + ".GetUsageLimits"
_USER_AGENT = "ShiftKey/1.0.0 (+https://github.com/walterwang0x01/shiftkey)"
_OIDC_USER_AGENT = "ShiftKey/1.0.0 (+https://github.com/walterwang0x01/shiftkey)"
_IDC_REGION_RE = re.compile(r"^[a-z]{2}(?:-[a-z]+)+-\d{1,2}$")
_AUTH_400 = ("AccessDeniedException", "UnauthorizedException")

TIMEOUT = 15
MAX_BODY = 1_000_000
MAX_PAGES = 20
MAX_CREDITS = 1_000_000.0

def relogin_msg():
    """登录过期的统一提示，按后台语言出。"""
    return i18n.t("kiro_api.relogin")


def offline_msg():
    """连不上的统一提示，按后台语言出。"""
    return i18n.t("kiro_api.offline")


class ApiError(Exception):
    """kind：auth = 登录不能用了，要重新登录；network = 连不上，过一会再试；other = 其他。"""

    def __init__(self, kind, msg, reason=None):
        super().__init__(msg)
        self.kind = kind
        self.msg = msg
        self.reason = reason


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _read(fp):
    data = fp.read(MAX_BODY + 1)
    if len(data) > MAX_BODY:
        return ""
    return data.decode("utf-8", "replace")


def http_post(url, headers, body, timeout=TIMEOUT):
    """真的发一次 POST。返回 (状态码, 回包文字)。连不上抛 ApiError(network)。"""
    req = urllib.request.Request(url, data=body, method="POST", headers=headers)
    opener = urllib.request.build_opener(
        _NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    try:
        with opener.open(req, timeout=timeout) as resp:
            return getattr(resp, "status", 200) or 200, _read(resp)
    except urllib.error.HTTPError as e:
        try:
            text = _read(e)
        except Exception:
            text = ""
        return e.code, text
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError, ValueError):
        raise ApiError("network", offline_msg()) from None


def _json(text):
    try:
        data = json.loads(text or "")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def is_auth_refusal(status, text):
    """回包是不是在说「这个令牌不认」：401，或者 __type 是 AccessDenied / Unauthorized 的 400。

    403 不算：那是登录没问题、但没有权限。"""
    if status == 401:
        return True
    if status != 400:
        return False
    kind = _json(text).get("__type")
    return isinstance(kind, str) and kind.rsplit("#", 1)[-1] in _AUTH_400


def _check(status, text, what):
    if status == 200:
        return
    if is_auth_refusal(status, text):
        raise ApiError("auth", relogin_msg())
    if status == 403:
        raise ApiError("other", i18n.t("kiro_api.forbidden", what=what))
    if status == 429 or status >= 500:
        raise ApiError("network", i18n.t("kiro_api.failed_retry", what=what, status=status))
    raise ApiError("other", i18n.t("kiro_api.failed", what=what, status=status))


def _headers(access_token, target):
    return {"Authorization": f"Bearer {access_token}", "Content-Type": "application/x-amz-json-1.0",
            "X-Amz-Target": target, "User-Agent": _USER_AGENT}


def _refresh_auth_error(text):
    """刷新令牌被拒时只认明确的错误码；别把不认识的回包当成具体原因。
    令牌被拒（token_rejected）仍用原来那句「登录已过期，要重新登录这个账号」。"""
    error = _json(text).get("error")
    error = error if isinstance(error, str) else None      # {"error": ["x"]} 这类回包按不认识处理，不抛 TypeError
    known = {
        "invalid_grant": ("token_rejected", "kiro_api.relogin"),
        "expired_token": ("token_rejected", "kiro_api.relogin"),
        "access_denied": ("account_revoked", "kiro_api.refresh_account_revoked"),
        "invalid_client": ("client_invalid", "kiro_api.refresh_client_invalid"),
        "unauthorized_client": ("client_invalid", "kiro_api.refresh_client_invalid"),
    }.get(error)
    if known:
        reason, key = known
        return ApiError("auth", i18n.t(key), reason=reason)
    return ApiError("auth", relogin_msg())


def refresh(idc_region, client_id, client_secret, refresh_token, post=http_post):
    """用刷新令牌换一个新的访问令牌。返回 {"access_token", "expires_in", "refresh_token"}。

    AWS 没给新的刷新令牌时 refresh_token 是 None（2026-11-26 实测这家公司的刷新令牌不会变）。
    """
    if not _IDC_REGION_RE.match(idc_region or ""):
        raise ApiError("other", i18n.t("kiro_api.bad_backup_region"))
    if not (client_id and client_secret and refresh_token):
        raise ApiError("auth", i18n.t("kiro_api.missing_backup_info", next=relogin_msg()))
    body = json.dumps({"clientId": client_id, "clientSecret": client_secret,
                       "grantType": "refresh_token", "refreshToken": refresh_token}).encode("utf-8")
    status, text = post(f"https://oidc.{idc_region}.amazonaws.com/token",
                        {"Content-Type": "application/x-amz-json-1.1",
                         "User-Agent": _OIDC_USER_AGENT}, body)
    if status in (400, 401, 403):
        raise _refresh_auth_error(text)
    if status != 200:
        raise ApiError("network" if status == 429 or status >= 500 else "other",
                       i18n.t("kiro_api.refresh_failed", status=status))
    data = _json(text)
    access = data.get("accessToken")
    if not isinstance(access, str) or not access:
        raise ApiError("other", i18n.t("kiro_api.refresh_no_token"))
    try:
        expires_in = int(data.get("expiresIn"))
    except (TypeError, ValueError):
        expires_in = 3600
    new_refresh = data.get("refreshToken")
    return {"access_token": access, "expires_in": max(60, min(expires_in, 86400)),
            "refresh_token": new_refresh if isinstance(new_refresh, str) and new_refresh else None}


def list_profiles(access_token, region, post=http_post):
    """这个账号在 region 有哪些 Kiro 配置。返回 [{"arn", "name", "region"}]，没有就是 []。"""
    host = _HOSTS.get(region)
    if not host:
        raise ApiError("other", i18n.t("kiro_api.unknown_region"))
    out, seen, request = [], set(), {}
    for _ in range(MAX_PAGES):
        status, text = post(host, _headers(access_token, _LIST), json.dumps(request).encode("utf-8"))
        _check(status, text, i18n.t("kiro_api.what_list"))
        body = _json(text)
        profiles = body.get("profiles")
        if not isinstance(profiles, list):
            raise ApiError("other", i18n.t("kiro_api.list_bad_shape"))
        for p in profiles:
            if not isinstance(p, dict):
                continue
            arn = p.get("arn") or p.get("profileArn")
            if not isinstance(arn, str) or not profile_picker.ARN_RE.match(arn):
                continue
            if any(o["arn"] == arn for o in out):
                continue
            name = p.get("profileName") or ""
            out.append({"arn": arn, "name": name[:100] if isinstance(name, str) else "",
                        "region": profile_picker.region_of(arn)})
        nxt = body.get("nextToken")
        if not isinstance(nxt, str) or not nxt or nxt in seen:
            return out
        seen.add(nxt)
        request = {"nextToken": nxt}
    return out


def _num(value):
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f) or f < 0 or f > MAX_CREDITS:
        return None
    return f


def map_usage(data):
    """GetUsageLimits 的回包 -> 读数。认不出额度就返回 None，绝不猜。"""
    if not isinstance(data, dict):
        return None
    pools = [b for b in data.get("usageBreakdownList") or [] if isinstance(b, dict)]
    # 只认 CREDIT 那一项；老回包没写类型时才认第一项没类型的
    pool = next((b for b in pools if b.get("resourceType") == "CREDIT"), None) \
        or next((b for b in pools if not b.get("resourceType")), None)
    if not pool:
        return None
    used = _num(pool.get("currentUsageWithPrecision"))
    if used is None:
        used = _num(pool.get("currentUsage"))
    limit = _num(pool.get("usageLimitWithPrecision"))
    if limit is None:
        limit = _num(pool.get("usageLimit"))
    if used is None or limit is None or limit <= 0:
        return None
    over = _num(pool.get("currentOverages"))
    sub = data.get("subscriptionInfo") if isinstance(data.get("subscriptionInfo"), dict) else {}
    plan = sub.get("subscriptionTitle") or sub.get("type") or ""
    # 超出额度后还能不能接着用（接着用的部分另外收钱）：ENABLED / DISABLED
    conf = data.get("overageConfiguration") if isinstance(data.get("overageConfiguration"), dict) else {}
    status = conf.get("overageStatus")
    resets = ""
    try:
        resets = datetime.fromtimestamp(float(data.get("nextDateReset")),
                                        tz=timezone.utc).strftime("%Y-%m-%d")
    except (TypeError, ValueError, OverflowError, OSError):
        pass
    return {"used": used, "limit": limit, "remaining": max(0.0, limit - used),
            "percentage": round(used / limit * 100, 2), "resets": resets,
            "plan": plan[:100] if isinstance(plan, str) else "",
            "overage": status.lower()[:20] if isinstance(status, str) else "",
            "overage_used": over if over is not None else max(0.0, used - limit)}


def _email(data):
    info = data.get("userInfo") if isinstance(data, dict) else None
    email = info.get("email") if isinstance(info, dict) else None
    if (isinstance(email, str) and "@" in email and len(email) <= 254 and email.isprintable()
            and not any(ch.isspace() for ch in email)):
        return email
    return ""


def get_usage(access_token, arn, post=http_post, want_email=True):
    """读这个账号在 arn 这个 Kiro 配置下的额度。返回 (读数, 回包里的邮箱，没有就是 "")。"""
    if not profile_picker.ARN_RE.match(arn or ""):
        raise ApiError("other", i18n.t("kiro_api.unknown_region"))
    host = _HOSTS.get(profile_picker.region_of(arn))
    if not host:
        raise ApiError("other", i18n.t("kiro_api.region_no_usage"))
    payload = {"origin": "AI_EDITOR", "profileArn": arn}
    if want_email:
        payload["isEmailRequired"] = True
    status, text = post(host, _headers(access_token, _USAGE), json.dumps(payload).encode("utf-8"))
    # 有的账号不接受「顺便告诉我邮箱」：普通的 400 就不要邮箱再问一次
    if status == 400 and want_email and not is_auth_refusal(status, text):
        return get_usage(access_token, arn, post, want_email=False)
    _check(status, text, i18n.t("kiro_api.what_usage"))
    body = _json(text)
    reading = map_usage(body)
    if reading is None:
        raise ApiError("other", i18n.t("kiro_api.no_numbers"))
    return reading, _email(body)
