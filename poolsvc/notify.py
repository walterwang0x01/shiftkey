"""告警群机器人消息。地址只从配置读（cfg.alert_webhook，来自环境变量或密钥存放处），不进代码、日志、返回值。

发送器可注入：app.services["alert_sender"] = callable(text) -> None。测试用替身，不真发。
没配地址又没注入发送器时，不发，返回 False（告警记录保持「未发」，之后配好会补发）。
"""
from __future__ import annotations

import json
import logging
import urllib.request

log = logging.getLogger("poolsvc")


def _post_webhook(url: str, text: str) -> None:
    body = json.dumps({"msg_type": "text", "content": {"text": text}}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        resp.read()


def send(app, text: str) -> bool:
    """发一条消息。成功返回 True；没地址、发送失败返回 False。日志只记异常类名。"""
    sender = app.services.get("alert_sender")
    if sender is None:
        url = app.cfg.alert_webhook
        if not url:
            return False

        def sender(t, _url=url):
            _post_webhook(_url, t)
    try:
        sender(text)
        return True
    except Exception as e:
        log.error("alert send failed type=%s", type(e).__name__)
        return False
