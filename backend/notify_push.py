"""把提醒推到 Kiro Crew 的通知中心，点开落到 ShiftKey 自己的页面。

系统通知在 macOS 上常归在「脚本编辑器」名下，点开只会新建一个空文稿，没法指定去哪。
Kiro Crew 给 App 的通知接口不一样：带上 App 令牌 POST /api/notifications/push，
通知归到本 App 名下，点开走 url 指定的页面。

频道必须在 app.json 的 notifications.channels 里声明过；推送失败由调用方退回
系统通知（macOS 用 osascript，Windows 用 PowerShell Toast），并把原因记进「最近记录」。
令牌和网关地址复用 running_check 的那一套：
KIROCREW_GATEWAY_ORIGIN、KIROCREW_PROXY_SECRET、KIROCREW_GATEWAY_ORIGIN_PROOF。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import urllib.error
import urllib.parse
import urllib.request

import running_check
import i18n

APP_NAME = running_check.DEFAULT_APP_NAME

# 与 app.json 的 notifications.channels 里那一条保持一致。
CHANNEL = "quota"

# 自己装的 App，页面在 /apps/:name（见 kiro_crew/docs/apps.md）。
# /apps/detail/:name 是应用库里的介绍页，只有说明、截图和版本号，点开看不到账号。
APP_URL = "/apps/shiftkey"

PUSH_PATH = "/api/notifications/push"

# 总线限制是 500 / 20000；留足余量，超了截断而不是被拒。
MAX_TITLE = 200
MAX_BODY = 2000
MAX_KEY = 200


def _post_json(origin, path, token, payload, opener, timeout):
    """POST 一条 JSON 到网关，令牌放在查询串里（和读运行状态时一样）。"""
    url = f"{origin}{path}?{urllib.parse.urlencode({'token': token})}"
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with opener(request, timeout) as resp:
            return running_check._status_of(resp), running_check._read_body(resp)
    except urllib.error.HTTPError as exc:
        return exc.code, None
    except Exception:
        return -1, None


def push(title, body, key, url=APP_URL, env=None, opener=None, timeout=8):
    """推一条通知。返回 (成功, 失败原因)。

    原因里不含任何令牌，可以直接记进「最近记录」。没有网关地址、校验不通过、
    换不到令牌、接口不是 200 都算失败，由调用方决定退回 osascript。
    """
    env = os.environ if env is None else env
    opener = opener or running_check._default_open
    origin = (env.get("KIROCREW_GATEWAY_ORIGIN") or "").strip().rstrip("/")
    secret = env.get("KIROCREW_PROXY_SECRET") or ""
    proof = (env.get("KIROCREW_GATEWAY_ORIGIN_PROOF") or "").strip().lower()
    app = env.get("KIROCREW_APP_NAME") or APP_NAME
    if not origin or not secret:
        return False, i18n.t("notify_push.no_gateway")
    expected = hmac.new(secret.encode("utf-8"), origin.encode("utf-8"),
                        hashlib.sha256).hexdigest()
    if not proof or not hmac.compare_digest(expected, proof):
        return False, i18n.t("notify_push.bad_proof")

    payload = {
        "channel": CHANNEL,
        "title": str(title)[:MAX_TITLE],
        "body": str(body)[:MAX_BODY],
        # Kiro Crew 的推送接口不读 key，只用 group_key 把通知归成一叠。
        # key 作为兼容字段照旧一起发。
        "key": str(key)[:MAX_KEY],
        "group_key": str(key)[:MAX_KEY],
        "url": url,
    }
    try:
        token = running_check._exchange_token(origin, app, secret, opener, timeout)
    except running_check._GatewayError as exc:
        return False, str(exc)
    status, reply = _post_json(origin, PUSH_PATH, token, payload, opener, timeout)
    if status == 401:
        # 令牌过期：和读运行状态一样，最多重换一次。
        try:
            token = running_check._exchange_token(origin, app, secret, opener, timeout)
        except running_check._GatewayError as exc:
            return False, str(exc)
        status, reply = _post_json(origin, PUSH_PATH, token, payload, opener, timeout)
    if status != 200:
        return False, i18n.t("notify_push.status_not_ok", status=status)
    if not isinstance(reply, dict) or reply.get("ok") is not True:
        return False, i18n.t("notify_push.no_confirm")
    return True, ""
