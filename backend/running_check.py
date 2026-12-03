"""运行检查：Kiro Crew 里有没有正在跑的任务。

切换账号 / 切换区域 / 登录新账号之前必须先过这一关。判定原则是**读不到就算忙**：
网关地址没有、PROOF 对不上、换令牌失败、接口不是 200、字段缺失，一律拒绝，
绝不「读不到就放行」。

只回 `key` 和 `title`，不回 `last_message` / `prompt_preview` 这类内容字段。

看不到的东西：定时任务（/api/crons 只有本 App 建的）和工作流（403），
所以确认框里必须固定提醒用户自己确认。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import urllib.error
import urllib.parse
import urllib.request

import i18n

DEFAULT_APP_NAME = "shiftkey"

# 任一会话行命中这些就算忙
BOOL_KEYS = (
    "running",
    "admission_queued",
    "compacting",
    "wake_starting",
    "preparing",
    "stopping",
    "subagents_running",
)
COUNT_KEYS = ("queue_depth", "subagents_queued")

REQUIRED_KEYS = BOOL_KEYS + COUNT_KEYS


def confirm_notice():
    """切换确认里那句「定时任务查不到」的提示，按后台语言出。"""
    return i18n.t("running_check.confirm_notice")


class _GatewayError(Exception):
    """读不到运行状态，原因写进 message（不含任何令牌）。"""


def _default_open(request, timeout):
    return urllib.request.urlopen(request, timeout=timeout)


def _busy(reason, sessions=None):
    return {"busy": True, "reason": reason, "sessions": sessions or []}


def _idle():
    return {"busy": False, "reason": "", "sessions": []}


def _read_body(resp):
    data = resp.read() or b""
    return json.loads(data or b"null")


def _status_of(resp):
    return getattr(resp, "status", None) or getattr(resp, "code", None) or 0


def _exchange_token(origin, app_name, secret, opener, timeout):
    req = urllib.request.Request(
        f"{origin}/api/apps/{app_name}/token",
        data=b"",
        method="POST",
        headers={"X-App-Secret": secret},
    )
    try:
        with opener(req, timeout) as resp:
            status = _status_of(resp)
            if status != 200:
                raise _GatewayError(i18n.t("running_check.exchange_status", status=status))
            payload = _read_body(resp)
    except _GatewayError:
        raise
    except urllib.error.HTTPError as e:
        raise _GatewayError(i18n.t("running_check.exchange_status", status=e.code)) from None
    except Exception:
        raise _GatewayError(i18n.t("running_check.exchange_failed")) from None
    token = payload.get("token") if isinstance(payload, dict) else None
    if not isinstance(token, str) or not token:
        raise _GatewayError(i18n.t("running_check.exchange_no_token"))
    return token


def _get_json(origin, path, params, token, opener, timeout):
    query = dict(params or {})
    query["token"] = token
    url = f"{origin}{path}?{urllib.parse.urlencode(query)}"
    try:
        with opener(url, timeout) as resp:
            return _status_of(resp), _read_body(resp)
    except urllib.error.HTTPError as e:
        return e.code, None
    except Exception:
        return -1, None


def _rows_of(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("slots", "sessions", "rows"):
            if isinstance(payload.get(key), list):
                return payload[key]
    return None


def _session_label(row, index):
    title = row.get("title")
    if isinstance(title, str) and title.strip():
        return title.strip()[:120]
    key = row.get("key")
    if isinstance(key, str) and key.strip():
        return key.strip()[:120]
    return i18n.t("running_check.session_label", index=index + 1)


def _is_truthy(value):
    return value is True or value == 1


def _count(value):
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip() or 0)
        except ValueError:
            return -1
    return -1


def check_running(env=None, opener=None, timeout=10, app_name=None):
    """返回 {busy, reason, sessions:[{key,title}]}。任何异常都落到 busy=True。"""
    env = os.environ if env is None else env
    opener = opener or _default_open

    origin = (env.get("KIROCREW_GATEWAY_ORIGIN") or "").strip().rstrip("/")
    secret = env.get("KIROCREW_PROXY_SECRET") or ""
    proof = (env.get("KIROCREW_GATEWAY_ORIGIN_PROOF") or "").strip().lower()
    app = app_name or env.get("KIROCREW_APP_NAME") or DEFAULT_APP_NAME

    if not origin or not secret:
        return _busy(i18n.t("running_check.no_gateway"))

    expected = hmac.new(secret.encode("utf-8"), origin.encode("utf-8"),
                        hashlib.sha256).hexdigest()
    if not proof or not hmac.compare_digest(expected, proof):
        return _busy(i18n.t("running_check.bad_proof"))

    try:
        token = _exchange_token(origin, app, secret, opener, timeout)
        status, payload = _get_json(origin, "/api/chat/slots", {"crew": "all"},
                                    token, opener, timeout)
        if status == 401:  # 令牌过期，最多重换一次
            token = _exchange_token(origin, app, secret, opener, timeout)
            status, payload = _get_json(origin, "/api/chat/slots", {"crew": "all"},
                                        token, opener, timeout)
        if status != 200:
            return _busy(i18n.t("running_check.sessions_status", status=status))

        rows = _rows_of(payload)
        if rows is None:
            return _busy(i18n.t("running_check.sessions_bad_shape"))

        sessions = []
        for index, row in enumerate(rows):
            if not isinstance(row, dict):
                return _busy(i18n.t("running_check.sessions_bad_shape"))
            missing = [k for k in REQUIRED_KEYS if k not in row]
            if missing:
                return _busy(i18n.t("running_check.sessions_missing_fields", fields=", ".join(missing)))
            hit = any(_is_truthy(row.get(k)) for k in BOOL_KEYS)
            for key in COUNT_KEYS:
                n = _count(row.get(key))
                if n < 0:
                    return _busy(i18n.t("running_check.session_field_not_number", key=key))
                if n > 0:
                    hit = True
            if hit:
                sessions.append({"key": str(row.get("key") or ""),
                                 "title": _session_label(row, index)})

        status, payload = _get_json(origin, "/api/status", None, token, opener, timeout)
        if status != 200:
            return _busy(i18n.t("running_check.state_status", status=status))
        if not isinstance(payload, dict) or "subagents" not in payload:
            return _busy(i18n.t("running_check.state_missing_subagents"))
        subagents = _count(payload.get("subagents"))
        if subagents < 0:
            return _busy(i18n.t("running_check.subagents_not_number"))
    except _GatewayError as e:
        return _busy(i18n.t("running_check.gateway_error", why=e))
    except Exception:
        return _busy(i18n.t("running_check.check_failed"))

    if sessions:
        return _busy(i18n.t("running_check.busy_sessions", count=len(sessions)), sessions)
    if subagents > 0:
        return _busy(i18n.t("running_check.subagents_running", count=subagents))
    return _idle()
