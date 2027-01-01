"""运行检查的范围：声明 slots:user 以后，分清「看得到但都空着」和「看不到」。

1.2.2 起 App 只申请看人开的对话（slots:user）。接口只回一个数组，没有「批没批准」
这种字段，所以 [] 只能说明看不到：可能没批准，也可能一个对话都没开。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import subprocess
import unittest
import urllib.error
import urllib.request
from unittest import mock

import _support  # noqa: F401  把 backend 放进 sys.path
from _support import ROOT, ServerCase

import running_check
import server

ORIGIN = "http://127.0.0.1:9999"
SECRET = "test-secret"
BASE_REV = "0fe114e"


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
    """照 Crew 回的每一行写：忙闲字段一个不少，外加只读不看的内容字段。"""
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
        "queue_depth": 0,
        "subagents_running": False,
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
    """按 URL 分派的假网关，slots 和 status 都由用例给定。"""

    def __init__(self, slots=None, subagents=0, slots_code=200):
        self.slots = [] if slots is None else slots
        self.subagents = subagents
        self.slots_code = slots_code

    def __call__(self, request, timeout=10):
        if isinstance(request, urllib.request.Request):
            return Resp(200, {"token": "tok"})
        if "/api/chat/slots" in request:
            if self.slots_code != 200:
                raise urllib.error.HTTPError(request, self.slots_code, "denied", None, None)
            return Resp(200, self.slots)
        if "/api/status" in request:
            return Resp(200, {"subagents": self.subagents})
        raise AssertionError("unexpected url " + str(request))


def check(gateway):
    """用假网关跑一次运行检查。"""
    return running_check.check_running(env=env(), opener=gateway)


class KindTests(unittest.TestCase):
    """五种 kind 的判断。"""

    def test_empty_list_and_no_subagents_is_unseen(self):
        result = check(FakeGateway(slots=[], subagents=0))
        self.assertEqual(result["kind"], "unseen")
        self.assertTrue(result["busy"])
        self.assertEqual(result["chats"], 0)
        self.assertEqual(result["running"], 0)
        self.assertEqual(result["sessions"], [])
        self.assertIn("看不到 Kiro Crew 里的对话", result["reason"])

    def test_three_idle_chats_are_not_busy(self):
        result = check(FakeGateway(slots=[row(), row(key="k2", title="b"), row(key="k3", title="c")]))
        self.assertEqual(result["kind"], "")
        self.assertFalse(result["busy"])
        self.assertEqual(result["chats"], 3)
        self.assertEqual(result["running"], 0)
        self.assertEqual(result["sessions"], [])

    def test_one_running_row_lists_its_title(self):
        result = check(FakeGateway(slots=[
            row(key="k1", title="a"),
            row(key="k2", title="写周报", running=True),
            row(key="k3", title="c"),
        ]))
        self.assertEqual(result["kind"], "running")
        self.assertEqual(result["running"], 1)
        self.assertEqual(result["chats"], 3)
        self.assertEqual(result["sessions"], [{"key": "k2", "title": "写周报"}])

    def test_subagents_when_no_chat_is_running(self):
        result = check(FakeGateway(slots=[row(), row(key="k2", title="b"), row(key="k3", title="c")],
                                   subagents=2))
        self.assertEqual(result["kind"], "subagents")
        self.assertTrue(result["busy"])
        self.assertEqual(result["sessions"], [])

    def test_subagents_when_nothing_is_visible(self):
        result = check(FakeGateway(slots=[], subagents=1))
        self.assertEqual(result["kind"], "subagents")
        self.assertTrue(result["busy"])

    def test_missing_busy_field_is_unreadable(self):
        broken = row()
        broken.pop("subagents_queued")
        result = check(FakeGateway(slots=[broken]))
        self.assertEqual(result["kind"], "unreadable")
        self.assertTrue(result["busy"])

    def test_403_is_unreadable(self):
        result = check(FakeGateway(slots=[], slots_code=403))
        self.assertEqual(result["kind"], "unreadable")
        self.assertTrue(result["busy"])

    def test_long_title_is_cut_to_60(self):
        long_title = "标" * 80
        result = check(FakeGateway(slots=[row(title=long_title, running=True)]))
        self.assertEqual(result["sessions"], [{"key": "dashboard:chat-1", "title": "标" * 60}])


class AppManifestTests(unittest.TestCase):
    """app.json：正好声明 slots:user，别的权限一点都不动。"""

    def current(self):
        """工作区里的 app.json（还没提交也能测）。"""
        with open(os.path.join(ROOT, "app.json"), encoding="utf-8") as handle:
            return json.load(handle)

    def at_base(self):
        """0fe114e（发布的 v1.2.1）里的 app.json；本 checkout 没有这段历史就跳过。"""
        probe = subprocess.run(["git", "cat-file", "-e", BASE_REV + "^{commit}"],
                               cwd=ROOT, capture_output=True)
        if probe.returncode != 0:
            raise unittest.SkipTest(
                "base revision %s is not in this checkout's history" % BASE_REV)
        out = subprocess.run(["git", "show", BASE_REV + ":app.json"], cwd=ROOT,
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_events_is_exactly_slots_user(self):
        self.assertEqual(self.current()["permissions"]["events"], ["slots:user"])

    def test_api_permissions_are_unchanged(self):
        self.assertEqual(self.current()["permissions"]["api"],
                         self.at_base()["permissions"]["api"])


class RunningEndpointTests(ServerCase):
    """/api/running 只给个数，不给标题。"""

    BUSY = {"busy": True, "kind": "running", "reason": "1 个任务在运行", "running": 1,
            "chats": 2, "sessions": [{"key": "k1", "title": "SK-TITLE-MARK"}]}

    def test_endpoint_has_no_titles(self):
        with mock.patch.object(server, "RUNNING_CHECK", return_value=self.BUSY):
            status, raw = self.request("GET", "/api/running",
                                       headers=self.signed("GET", "/api/running"))
        self.assertEqual(status, 200)
        body = json.loads(raw)
        self.assertEqual(set(body), {"busy", "kind", "reason", "running", "chats"})
        self.assertEqual(body["kind"], "running")
        self.assertEqual(body["running"], 1)
        self.assertEqual(body["chats"], 2)
        self.assertNotIn("title", raw.decode("utf-8"))
        self.assertNotIn("SK-TITLE-MARK", raw.decode("utf-8"))


if __name__ == "__main__":
    unittest.main()