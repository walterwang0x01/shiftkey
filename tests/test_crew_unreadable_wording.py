"""读不到 Kiro Crew 时的说法：按 1.2.1 拼，原因不重复，也不从 reason 里截。

1.2.1 是「读不到 Kiro Crew 的运行状态：会话接口返回 500，先不切」。1.2.2 一开始把
整句 reason 塞进括号，成了「（读不到运行状态：…）」，重复又不像 1.2.1。现在检查
结果里除了 reason，再带一个 why（冒号后面那半句），各处拼自己的说法。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import unittest
import urllib.error
import urllib.request
from unittest import mock

import _support  # noqa: F401  把 backend 放进 sys.path

import diagnose
import i18n
import running_check
import server

ORIGIN = "http://127.0.0.1:9999"
SECRET = "test-secret"
CJK = "[\\u4e00-\\u9fff\\u3000-\\u303f\\uff00-\\uffef]"


def env(**over):
    """一套能通过网关地址校验的假环境变量。"""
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
    """照 Crew 回的每一行写，忙闲字段一个不少。"""
    base = {"key": "dashboard:chat-1", "title": "写周报", "last_message": "好的",
            "prompt_preview": "", "messages": 12, "running": False,
            "admission_queued": False, "compacting": False, "wake_starting": False,
            "preparing": False, "stopping": False, "queue_depth": 0,
            "subagents_running": False, "subagents_queued": 0}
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
    """按 URL 分派的假网关，各段可以用退出码失败。"""

    def __init__(self, slots=None, subagents=0, token_codes=None, slots_codes=None,
                 status_code=200, status_payload=None, token=""):
        self.slots = [] if slots is None else slots
        self.subagents = subagents
        self.token_codes = list(token_codes or [])
        self.slots_codes = list(slots_codes or [])
        self.status_code = status_code
        self.status_payload = status_payload
        self.token = token

    def __call__(self, request, timeout=10):
        if isinstance(request, urllib.request.Request):
            code = self.token_codes.pop(0) if self.token_codes else 200
            if code != 200:
                raise urllib.error.HTTPError(request.full_url, code, "err", None, None)
            return Resp(200, {"token": self.token})
        if "/api/chat/slots" in request:
            code = self.slots_codes.pop(0) if self.slots_codes else 200
            if code != 200:
                raise urllib.error.HTTPError(request, code, "err", None, None)
            return Resp(200, self.slots)
        if "/api/status" in request:
            if self.status_code != 200:
                raise urllib.error.HTTPError(request, self.status_code, "err", None, None)
            if self.status_payload is not None:
                return Resp(200, self.status_payload)
            return Resp(200, {"subagents": self.subagents})
        raise AssertionError("unexpected url " + str(request))


def unreadable_state(**over):
    """一份读不到的运行检查结果。"""
    base = {"busy": True, "kind": "unreadable", "sessions": [],
            "reason": i18n.t("running_check.check_failed"),
            "why": i18n.t("running_check.why_check_failed")}
    base.update(over)
    return base


class ZhCase(unittest.TestCase):
    """中文断言要稳定：每个用例前后把后台语言固定成中文。"""

    def setUp(self):
        self._lang = i18n.get_ui_lang()
        i18n.set_ui_lang("zh")
        self.addCleanup(i18n.set_ui_lang, self._lang)


class UnreadableWordingTests(ZhCase):
    """11 种读不到 + 2 种 server 自己出错：等待说明都和 1.2.1 的拼法一字不差。"""

    def expected(self, reason):
        """1.2.1 的拼法：reason 开头换成 Kiro Crew 那半句，再接「，先不切」。"""
        return reason.replace("读不到运行状态", "读不到 Kiro Crew 的运行状态", 1) + "，先不切"

    def check(self, state):
        """让 auto_crew_busy 看到这份结果，返回它的文字。"""
        with mock.patch.object(server, "RUNNING_CHECK", return_value=state):
            return server.auto_crew_busy()

    def running_check_cases(self):
        """11 种 running_check 的读不到，各给一份结果。"""
        cases = {}
        cases["no_gateway"] = running_check.check_running(
            env=env(KIROCREW_GATEWAY_ORIGIN=None), opener=FakeGateway())
        cases["bad_proof"] = running_check.check_running(
            env=env(KIROCREW_GATEWAY_ORIGIN_PROOF="0" * 64), opener=FakeGateway())
        cases["sessions_status"] = running_check.check_running(
            env=env(), opener=FakeGateway(slots_codes=[500]))
        cases["sessions_bad_shape"] = running_check.check_running(
            env=env(), opener=FakeGateway(slots="not-a-list"))
        broken = row()
        broken.pop("compacting")
        cases["sessions_missing_fields"] = running_check.check_running(
            env=env(), opener=FakeGateway(slots=[broken]))
        cases["session_field_not_number"] = running_check.check_running(
            env=env(), opener=FakeGateway(slots=[row(queue_depth="不是数")]))
        cases["state_status"] = running_check.check_running(
            env=env(), opener=FakeGateway(status_code=500))
        cases["state_missing_subagents"] = running_check.check_running(
            env=env(), opener=FakeGateway(status_payload={"sessions": 0}))
        cases["subagents_not_number"] = running_check.check_running(
            env=env(), opener=FakeGateway(status_payload={"subagents": "不是数"}))
        cases["gateway_error"] = running_check.check_running(
            env=env(), opener=FakeGateway(token_codes=[500]))
        cases["check_failed"] = running_check.check_running(
            env=env(), opener=lambda request, timeout=10: (_ for _ in ()).throw(OSError("boom")))
        return cases

    def test_all_running_check_reasons_read_like_1_2_1(self):
        for name, state in self.running_check_cases().items():
            with self.subTest(name=name):
                self.assertEqual(state["kind"], "unreadable")
                self.assertTrue(state["why"], name)
                self.assertEqual(self.check(state), self.expected(state["reason"]))

    def test_server_own_failures_also_read_like_1_2_1(self):
        def boom():
            raise RuntimeError("boom")

        with mock.patch.object(server, "RUNNING_CHECK", side_effect=boom):
            state = server.running_state()
        self.assertEqual(state["why"], i18n.t("running_check.why_check_failed"))
        self.assertEqual(self.check(state), self.expected(state["reason"]))

        with mock.patch.object(server, "RUNNING_CHECK", return_value="bad shape"):
            state = server.running_state()
        self.assertEqual(state["why"], i18n.t("server.why_check_result_bad_shape"))
        self.assertEqual(self.check(state), self.expected(state["reason"]))

    def test_no_reason_has_the_reason_inside_the_parentheses(self):
        for name, state in self.running_check_cases().items():
            with self.subTest(name=name):
                text = self.check(state)
                self.assertNotIn("（读不到运行状态", text)

    def test_the_self_check_names_only_the_why(self):
        for name, state in self.running_check_cases().items():
            with self.subTest(name=name):
                item = diagnose.check_crew_chats(lambda: state)
                self.assertEqual(item["status"], "problem")
                self.assertEqual(item["detail"],
                                 i18n.t("dg.crew_chats_unreadable", why=state["why"]))
                self.assertNotIn("读不到运行状态", item["detail"])
                self.assertNotIn("读不到 Kiro Crew 的运行状态", item["detail"])

    def test_english_wording_has_no_hanzi(self):
        import re
        i18n.set_ui_lang("en")
        for name, state in self.running_check_cases().items():
            with self.subTest(name=name):
                text = self.check(state)
                self.assertTrue(text)
                self.assertIsNone(re.search(CJK, text), text)
                item = diagnose.check_crew_chats(lambda: state)
                self.assertIsNone(re.search(CJK, item["detail"]), item["detail"])

    def test_a_state_without_why_falls_back_to_checking_failed(self):
        state = {"busy": True, "kind": "unreadable", "sessions": [], "reason": "x"}
        self.assertEqual(self.check(state),
                         i18n.t("server.crew_unreadable",
                                why=i18n.t("running_check.why_check_failed")))


if __name__ == "__main__":
    unittest.main()