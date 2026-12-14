"""切换账号必须过运行检查：忙就 409，不忙才写四块数据。"""
from __future__ import annotations

import unittest
from unittest import mock

import _support  # noqa: F401
from _support import ServerCase

import server
import settings


IDLE = {"busy": False, "reason": "", "sessions": []}
BUSY = {"busy": True, "reason": "2 个任务在运行",
        "sessions": [{"key": "a", "title": "写报告"}, {"key": "b", "title": "跑测试"}]}


class UseTests(ServerCase):
    def setUp(self):
        super().setUp()
        self.store.save_account("acct")

    def patch_running(self, value):
        patcher = mock.patch.object(server, "RUNNING_CHECK", return_value=value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_busy_is_rejected_with_409_and_reason(self):
        self.patch_running(BUSY)
        spy = mock.patch.object(self.store, "use_account", wraps=self.store.use_account)
        spy.start()
        self.addCleanup(spy.stop)

        status, body = self.post("/api/use", {"name": "acct"})
        self.assertEqual(status, 409)
        self.assertTrue(body["busy"])
        self.assertEqual(body["reason"], "2 个任务在运行")
        self.assertEqual([s["title"] for s in body["sessions"]], ["写报告", "跑测试"])
        self.store.use_account.assert_not_called()

    def test_busy_does_not_touch_keychain(self):
        self.patch_running(BUSY)
        self.kc.writes.clear()
        self.post("/api/use", {"name": "acct"})
        self.assertEqual(self.kc.writes, [])

    def test_idle_writes_and_returns_restart_notice(self):
        self.patch_running(IDLE)
        status, body = self.post("/api/use", {"name": "acct"})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        # Crew 跟着 kiro-cli 时不用重启：开着的对话下一条消息就换过去
        self.assertIn("不用重启", body["notice"])
        self.assertIn("新开的对话用新号", body["notice"])
        self.assertIn("下一条消息", body["notice"])
        self.assertNotIn("kirocrew restart", body["notice"])
        self.assertTrue(self.kc.writes, "空闲时应写钥匙串")

    def test_checker_exception_is_treated_as_busy(self):
        patcher = mock.patch.object(server, "RUNNING_CHECK", side_effect=RuntimeError("boom"))
        patcher.start()
        self.addCleanup(patcher.stop)
        status, body = self.post("/api/use", {"name": "acct"})
        self.assertEqual(status, 409)
        self.assertTrue(body["busy"])

    def test_bad_name_is_400_before_any_check(self):
        self.patch_running(IDLE)
        status, body = self.post("/api/use", {"name": "../x"})
        self.assertEqual(status, 400)


class ManualGateTests(ServerCase):
    """manual_switch_gate：开着且现在这号低于切换线才拦；关着、读不到、已到线都不拦。"""

    def setUp(self):
        super().setUp()
        self.store.save_account("acct")
        self.patch_running(IDLE)

    def patch_running(self, value):
        patcher = mock.patch.object(server, "RUNNING_CHECK", return_value=value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def gate_on(self):
        settings.save({"manual_switch_gate": True})

    def patch_reading(self, result):
        patcher = mock.patch.object(self.pool, "read_current", return_value=result)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_gate_off_does_not_read_or_block(self):
        # 默认关着：一步都不多走，连用量都不读
        self.patch_reading(AssertionError("关着时不该读用量"))
        status, body = self.post("/api/use", {"name": "acct"})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)

    def test_gate_on_below_threshold_is_blocked_with_text(self):
        self.gate_on()
        self.patch_reading((True, "", {"percentage": 40.5}))
        spy = mock.patch.object(self.store, "use_account", wraps=self.store.use_account)
        spy.start()
        self.addCleanup(spy.stop)
        status, body = self.post("/api/use", {"name": "acct"})
        self.assertEqual(status, 200)
        self.assertFalse(body["ok"], body)
        self.assertIn("40.5", body["msg"])
        self.assertIn("95", body["msg"])
        self.assertEqual(body["notice"], "")
        self.store.use_account.assert_not_called()

    def test_gate_on_unreadable_reading_does_not_block(self):
        self.gate_on()
        for result in ((False, "读不到额度", None), (True, "", {"percentage": None}),
                       (True, "", None)):
            with self.subTest(result=result):
                self.patch_reading(result)
                status, body = self.post("/api/use", {"name": "acct"})
                self.assertEqual(status, 200)
                self.assertTrue(body["ok"], body)

    def test_gate_on_at_threshold_lets_it_switch(self):
        self.gate_on()
        self.patch_reading((True, "", {"percentage": 95}))
        status, body = self.post("/api/use", {"name": "acct"})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)


class RunningEndpointTests(ServerCase):
    def test_running_endpoint_returns_state(self):
        with mock.patch.object(server, "RUNNING_CHECK", return_value=BUSY):
            status, raw = self.request("GET", "/api/running",
                                       headers=self.signed("GET", "/api/running"))
        self.assertEqual(status, 200)
        import json
        body = json.loads(raw)
        self.assertTrue(body["busy"])
        # 1.2.2 起 /api/running 只回个数，不回标题（sessions 不给页面）
        self.assertNotIn("sessions", body)
        self.assertEqual(body["running"], 2)

    def test_list_carries_fixed_notice(self):
        import json
        status, raw = self.request("GET", "/api/list", headers=self.signed("GET", "/api/list"))
        self.assertEqual(status, 200)
        body = json.loads(raw)
        self.assertIn("定时任务和工作流查不到", body["confirm_notice"])


if __name__ == "__main__":
    unittest.main()
