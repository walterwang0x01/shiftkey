"""Kiro Crew 现在用的是哪个账号、哪个区域。只读。

从 Crew 的额度读数认：`GET /api/sessions/usage` 的读数里带着这份额度属于的账号邮箱
（`email`）和席位名（`account`，例如 KiroProfile-eu-central-1）。Crew 用它自己的登录，
还是跟着 kiro-cli 用同一个登录，读数里都带这两样：Crew 只在能证明读数属于这个账号时
才把邮箱放进去（kiro_crew/dashboard/handlers/sessions.py 的 _refresh_from_vault 和
_fetch_usage_bg）。

不再读 `GET /api/kas-login`：Crew 0.14 起它只给仪表盘主人，App 一律 403（owner_only）。
改登录的接口同样只认主人，ShiftKey 一个都不碰。

读不到就返回 available=False，页面显示「—」，绝不猜。
"""
from __future__ import annotations

import hashlib
import hmac
import math
import os
import re

import i18n
import running_check

USAGE_PATH = "/api/sessions/usage"
SETTINGS_ROUTE = "/settings/agent?highlight=agent.kiro-sign-in"

_REGION_RE = re.compile(r"(?:^|[^a-z])([a-z]{2}(?:-[a-z]+)+-\d)$")
_MAX_EMAIL = 254
_MAX_CREDITS = 1_000_000.0

# Crew 读不到额度时写的原因（kiro_crew/dashboard/handlers/sessions_parts/usage_scrape.py）；
# 值是「出文字的函数」，出口按后台语言取
SIGNIN_REQUIRED = "signin_required"
_REASONS = {
    SIGNIN_REQUIRED: lambda: i18n.t("crew_account.reason_signin_required"),
    "account_unproven": lambda: i18n.t("crew_account.reason_account_unproven"),
    "api_key": lambda: i18n.t("crew_account.reason_api_key"),
    "plan_without_limit": lambda: i18n.t("crew_account.reason_plan_without_limit"),
}


def _unavailable(reason):
    return {"available": False, "reason": reason, "settings_route": SETTINGS_ROUTE}


def _email(value):
    if (isinstance(value, str) and "@" in value and len(value) <= _MAX_EMAIL
            and value.isprintable() and not any(ch.isspace() for ch in value)):
        return value
    return ""


def _num(value):
    if isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f) or f < 0 or f > _MAX_CREDITS:
        return None
    return f


def region_of_profile(name):
    """`KiroProfile-us-east-1` -> `us-east-1`；认不出就给空串。"""
    if not isinstance(name, str):
        return ""
    match = _REGION_RE.search(name.strip())
    return match.group(1) if match else ""


def parse(payload):
    """把 `/api/sessions/usage` 的回包变成页面要的样子。"""
    usage = payload.get("usage") if isinstance(payload, dict) else None
    if not isinstance(usage, dict):
        return _unavailable(i18n.t("crew_account.bad_shape"))
    if not usage:
        # Crew 刚发现换了账号，旧读数丢掉了，新的正在读
        return {"available": True, "loading": True, "signed_in": False, "email": "",
                "region": "", "settings_route": SETTINGS_ROUTE}
    used, limit = _num(usage.get("credits_used")), _num(usage.get("credits_plan"))
    if usage.get("available") is False or used is None or limit is None or limit <= 0:
        reason = usage.get("reason")
        if reason == SIGNIN_REQUIRED:
            return {"available": True, "signed_in": False, "email": "", "region": "",
                    "reason": _REASONS[SIGNIN_REQUIRED](), "settings_route": SETTINGS_ROUTE}
        make = _REASONS.get(reason)
        return _unavailable(make() if make else i18n.t("crew_account.reason_unread"))
    return {
        "available": True,
        "signed_in": True,
        "email": _email(usage.get("email")),
        "region": region_of_profile(usage.get("account")),
        "used": used,
        "limit": limit,
        "percentage": round(used / limit * 100, 2),
        "stale": usage.get("stale") is True,
        "settings_route": SETTINGS_ROUTE,
    }


def fetch(env=None, opener=None, timeout=10, app_name=None):
    """读 Crew 现在用的账号；任何一步读不到都落到 available=False。"""
    env = os.environ if env is None else env
    opener = opener or running_check._default_open
    origin = (env.get("KIROCREW_GATEWAY_ORIGIN") or "").strip().rstrip("/")
    secret = env.get("KIROCREW_PROXY_SECRET") or ""
    proof = (env.get("KIROCREW_GATEWAY_ORIGIN_PROOF") or "").strip().lower()
    app = app_name or env.get("KIROCREW_APP_NAME") or running_check.DEFAULT_APP_NAME

    if not origin or not secret:
        return _unavailable(i18n.t("crew_account.unavailable_no_gateway"))
    expected = hmac.new(secret.encode("utf-8"), origin.encode("utf-8"),
                        hashlib.sha256).hexdigest()
    if not proof or not hmac.compare_digest(expected, proof):
        return _unavailable(i18n.t("crew_account.unavailable_bad_proof"))

    try:
        token = running_check._exchange_token(origin, app, secret, opener, timeout)
        code, body = running_check._get_json(origin, USAGE_PATH, None, token, opener, timeout)
        if code == 401:  # 令牌过期，最多重换一次
            token = running_check._exchange_token(origin, app, secret, opener, timeout)
            code, body = running_check._get_json(origin, USAGE_PATH, None, token, opener, timeout)
    except running_check._GatewayError as e:
        return _unavailable(i18n.t("crew_account.unavailable_error", why=e))
    except Exception:
        return _unavailable(i18n.t("crew_account.unavailable_read_failed"))

    if code == 403:
        return _unavailable(i18n.t("crew_account.unavailable_forbidden"))
    if code != 200:
        return _unavailable(i18n.t("crew_account.unavailable_status", code=code))
    return parse(body)


def compare(crew, cli_email, cli_region, target_email=""):
    """Crew 用的账号和 kiro-cli 的、和上次切换的目标比一比。

    只有两边邮箱都读得到才下结论；读不到就是 None（页面不说对也不说错）。"""
    out = dict(crew)
    email = crew.get("email") if crew.get("available") and crew.get("signed_in") else ""
    if not email:
        out["matches_cli"] = None
        out["matches_target"] = None
        return out
    same_email = bool(cli_email) and email.lower() == cli_email.lower()
    region = crew.get("region") or ""
    same_region = (not region or not cli_region) or region == cli_region
    out["matches_cli"] = (same_email and same_region) if cli_email else None
    out["matches_target"] = (email.lower() == target_email.lower()) if target_email else None
    return out
