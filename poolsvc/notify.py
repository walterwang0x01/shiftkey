"""告警群机器人消息。地址只从配置读（cfg.alert_webhook，来自环境变量或密钥存放处），不进代码、日志、返回值。

发送器可注入：app.services["alert_sender"] = callable(text) -> None。测试用替身，不真发。
告警卡片：send_card 传给发送器的是 CardText（str 的子类，内容是纯文本版，.card 是飞书 interactive 卡片 dict），
只收 text 的旧发送器照常用；默认发送器看到 .card 就发卡片，否则发一行文字。
没配地址又没注入发送器时，不发，返回 False（告警记录保持「未发」，之后配好会补发）。
"""
from __future__ import annotations

import json
import logging
import urllib.request

log = logging.getLogger("poolsvc")


class CardText(str):
    """纯文本版告警，.card 带飞书卡片。"""
    card: dict = None


RED, ORANGE, GREEN = "red", "orange", "green"


def build_card(title: str, color: str, lines: list, button_url: str = "") -> dict:
    """飞书自定义机器人的 interactive 卡片。lines 是正文每段（lark_md）；button_url 为空就不放按钮。"""
    elements = [{"tag": "div", "text": {"tag": "lark_md", "content": "\n".join(lines)}}]
    if button_url:
        elements.append({"tag": "action", "actions": [{
            "tag": "button", "text": {"tag": "plain_text", "content": "打开号池"},
            "type": "primary", "url": button_url}]})
    return {"header": {"title": {"tag": "plain_text", "content": title}, "template": color}, "elements": elements}


def t2(zh: str, en: str) -> dict:
    """一段文字的中英文两套：content 写中文，i18n_content 按客户端语言取。"""
    return {"content": zh, "i18n_content": {"zh_cn": zh, "en_us": en}}


def md(pair, size: str = "") -> dict:
    """markdown 组件。pair 是 (中文, 英文)。size 可写 notation（灰色小字备注）。"""
    e = dict({"tag": "markdown"}, **t2(*pair))
    if size:
        e["text_size"] = size
    return e


def row(cells, weights=(3, 3, 2)) -> dict:
    """一行多栏：cells 里每格是一个 (中文, 英文)。"""
    return {"tag": "column_set", "flex_mode": "none", "columns": [
        {"tag": "column", "width": "weighted", "weight": w, "vertical_align": "top", "elements": [md(c)]}
        for c, w in zip(cells, weights)]}


def button(pair, url: str) -> dict:
    return {"tag": "button", "type": "primary", "text": dict({"tag": "plain_text"}, **t2(*pair)),
            "behaviors": [{"type": "open_url", "default_url": url}]}


def card_v2(title, color: str, elements: list) -> dict:
    """飞书卡片 JSON 2.0。title 是 (中文, 英文)；摘要（聊天列表里的预览）同标题。"""
    zh, en = title
    return {"schema": "2.0",
            "config": {"width_mode": "fill", "summary": t2(zh, en)},
            "header": {"title": {"tag": "plain_text", "content": zh, "i18n": {"zh_cn": zh, "en_us": en}}, "template": color},
            "body": {"elements": elements}}


def walk(card: dict):
    """卡片里所有组件（含分栏里的），测试和核对用。"""
    def rec(els):
        for e in els:
            yield e
            for c in e.get("columns", []):
                yield from rec(c.get("elements", []))
    yield from rec(card.get("body", {}).get("elements", card.get("elements", [])))


def _post_webhook(url: str, text: str) -> None:
    card = getattr(text, "card", None)
    payload = ({"msg_type": "interactive", "card": card} if card
               else {"msg_type": "text", "content": {"text": str(text)}})
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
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


def send_card(app, text: str, card: dict) -> bool:
    """发一张卡片（text 是纯文本版，给只收文字的发送器和日志用）。成功、失败的含义同 send。"""
    msg = CardText(text)
    msg.card = card
    return send(app, msg)
