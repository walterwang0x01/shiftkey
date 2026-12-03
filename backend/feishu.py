"""飞书机器人提醒：铃铛推送之外，把提醒再发一份到飞书群。

机器人地址就是钥匙：任何接口回包、最近记录、自检结果、导出文件、报错文字里都
不能出现它。发送失败只记原因，不记地址。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

import i18n

TIMEOUT = 10
MAX_URL = 300
MAX_SECRET = 128
# 只认飞书的两个官方域名；长得像的假主机（open.feishu.cn.evil.com）不算
HOSTS = ("open.feishu.cn", "open.larksuite.com")
HOOK_PREFIX = "/open-apis/bot/v2/hook/"
TOKEN_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")


def validate_webhook(url):
    """校验机器人地址。返回错误说明，合格返回空串。

    先查字符再拆网址：urlsplit 会悄悄删掉换行和制表符，校验删过的串、存下原串，
    以后每次都发不出去。"""
    if not isinstance(url, str) or not url.strip():
        return i18n.t("feishu.webhook_not_url")
    url = url.strip()
    if len(url) > MAX_URL:
        return i18n.t("feishu.url_too_long", max=str(MAX_URL))
    if any(not (33 <= ord(c) <= 126) for c in url):
        return i18n.t("feishu.url_bad_chars")
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https":
        return i18n.t("feishu.https_required")
    if (parsed.hostname or "") not in HOSTS:
        return i18n.t("feishu.bad_host")
    if parsed.port is not None:
        return i18n.t("feishu.no_port")
    if parsed.username or parsed.password:
        return i18n.t("feishu.no_userinfo")
    if parsed.query or parsed.fragment:
        return i18n.t("feishu.no_query")
    if not parsed.path.startswith(HOOK_PREFIX):
        return i18n.t("feishu.bad_path", prefix=HOOK_PREFIX)
    token = parsed.path[len(HOOK_PREFIX):]
    if not TOKEN_RE.fullmatch(token):
        return i18n.t("feishu.bad_token")
    return ""


def validate_secret(secret):
    """校验签名密钥。可以不填（空串）。"""
    if not isinstance(secret, str):
        return i18n.t("feishu.secret_not_text")
    if len(secret) > MAX_SECRET:
        return i18n.t("feishu.secret_too_long")
    if any(not (32 <= ord(c) <= 126) for c in secret):
        return i18n.t("feishu.secret_bad_chars")
    return ""


def sign(secret, timestamp):
    """按飞书的规则算签名：base64(HMAC-SHA256，密钥是 timestamp + "\\n" + secret，消息为空)。"""
    key = (timestamp + "\n" + secret).encode("utf-8")
    return base64.b64encode(hmac.new(key, b"", hashlib.sha256).digest()).decode("ascii")


def _default_open(request, timeout):
    """默认 opener：超时按关键字传（urlopen 的第二个位置参数是 data，不是 timeout）。"""
    return urllib.request.urlopen(request, timeout=timeout)


def send(text, webhook, secret=None, clock=time.time, opener=None, timeout=TIMEOUT):
    """发一条飞书文本消息。返回 (成功, 失败原因)；原因里不含地址。

    回包 code 是 0（或旧格式的 StatusCode 是 0）才算成功。"""
    if validate_webhook(webhook):
        return False, i18n.t("feishu.bad_webhook")
    payload = {"msg_type": "text", "content": {"text": str(text)}}
    headers = {"Content-Type": "application/json"}
    if secret:
        ts = str(int(clock()))
        payload["timestamp"] = ts
        payload["sign"] = sign(secret, ts)
    request = urllib.request.Request(
        webhook, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST", headers=headers)
    opener = opener or _default_open
    try:
        with opener(request, timeout=timeout) as resp:
            status = getattr(resp, "status", None) or getattr(resp, "code", 0)
            body = resp.read() or b""
    except urllib.error.HTTPError as exc:
        return False, i18n.t("feishu.http_error", status=exc.code)
    except Exception:
        return False, i18n.t("feishu.unreachable")
    if status != 200:
        return False, i18n.t("feishu.http_error", status=status)
    try:
        reply = json.loads(body or b"null")
    except ValueError:
        reply = None
    if isinstance(reply, dict):
        code = reply.get("code", reply.get("StatusCode"))
        if code == 0:
            return True, ""
        detail = reply.get("msg") or reply.get("StatusMessage") or i18n.t("feishu.no_detail")
        return False, i18n.t("feishu.code_reply", code=code, detail=detail)
    return False, i18n.t("feishu.bad_reply")
