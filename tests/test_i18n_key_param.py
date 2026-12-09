"""i18n.t 收 key= 参数：文案里的 {key} 由字段名塞进 params，不被首个参数吃掉。

key 只能按位置传，key= 落进 params，文字里的 {key} 照常换成字段名。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import unittest
import urllib.request
from unittest import mock

import _support  # noqa: F401  把 backend 加进 sys.path
from _support import ROOT  # noqa: F401

import i18n
import running_check
import server


ORIGIN = "http://127.0.0.1:9999"
SECRET = "test-secret"


def env(**over):
    """一套能过网关地址校验的假环境变量。"""
    base = {
        "KIROCREW_GATEWAY_ORIGIN": ORIGIN,
        "KIROCREW_PROXY_SECRET": SECRET,
        "KIROCREW_GATEWAY_ORIGIN_PROOF": hmac.new(
            SECRET.encode(), ORIGIN.encode(), hashlib.sha256).hexdigest(),
        "KIROCREW_APP_NAME": "shiftkey",
    }
    base.update(over)
    return {k: v for k, v in base.items() if v is not None}


def row(**over):
    """照 Crew 回的一行：busy 字段一个不少，queue_depth 可覆盖成坏值。"""
    base = {
        "key": "dashboard:chat-1",
        "title": "写周报",
        "last_message": "好的",
        "prompt_preview": "",
        "messages": 12,
        "running": False,
        "admission_queued": False,
        "compacting": False,
        "wake_starting": False,
        "preparing": False,
        "stopping": False,
        "subagents_running": False,
        "queue_depth": 0,
        "subagents_queued": 0,
        "options": {},
        "todo": [],
        "pending_approval_info": None,
        "workspace": "demo",
        "project": "demo",
    }
    base.update(over)
    return base


class Resp:
    """支持 with 的假回包。"""

    def __init__(self, status, payload):
        self.status = status
        self._body = b"" if payload is None else json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeGateway:
    """按 URL 分派的假网关：slots 由用例给定，status 只回 subagents。"""

    def __init__(self, slots=None, subagents=0):
        self.slots = [] if slots is None else slots
        self.subagents = subagents

    def __call__(self, request, timeout=10):
        if isinstance(request, urllib.request.Request):
            return Resp(200, {"token": "tok"})
        if "/api/chat/slots" in request:
            return Resp(200, self.slots)
        if "/api/status" in request:
            return Resp(200, {"subagents": self.subagents})
        raise AssertionError("unexpected url " + str(request))


class TFuncTests(unittest.TestCase):
    """i18n.t 的 key= 落进 params，{key} 换成字段名。"""

    def setUp(self):
        self._lang = i18n.get_ui_lang()
        i18n.set_ui_lang("zh")
        self.addCleanup(i18n.set_ui_lang, self._lang)

    def test_key_kwarg_fills_the_placeholder_in_zh(self):
        text = i18n.t("running_check.why_session_field_not_number", key="queue_depth")
        self.assertEqual(text, "会话字段 queue_depth 不是数字")

    def test_key_kwarg_fills_the_placeholder_in_en(self):
        i18n.set_ui_lang("en")
        text = i18n.t("running_check.why_session_field_not_number", key="queue_depth")
        self.assertEqual(text, "session field queue_depth is not a number")


class UnreadableTests(unittest.TestCase):
    """queue_depth 是坏值时，kind 是 unreadable，说法带字段名。"""

    def setUp(self):
        self._lang = i18n.get_ui_lang()
        i18n.set_ui_lang("zh")
        self.addCleanup(i18n.set_ui_lang, self._lang)

    def check(self, gateway):
        return running_check.check_running(env=env(), opener=gateway)

    def test_bad_queue_depth_is_unreadable_and_names_the_field(self):
        gateway = FakeGateway(slots=[row(queue_depth="x")])
        state = self.check(gateway)
        self.assertEqual(state["kind"], "unreadable")
        self.assertTrue(state["busy"])
        self.assertEqual(state["why"], "会话字段 queue_depth 不是数字")

    def test_auto_crew_busy_wraps_the_why_with_the_field(self):
        gateway = FakeGateway(slots=[row(queue_depth="x")])
        state = self.check(gateway)
        with mock.patch.object(server, "RUNNING_CHECK", return_value=state):
            text = server.auto_crew_busy()
        self.assertEqual(
            text, "读不到 Kiro Crew 的运行状态：会话字段 queue_depth 不是数字，先不切")


if __name__ == "__main__":
    unittest.main()