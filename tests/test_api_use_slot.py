"""POST /api/use-slot：一步切换指定账号和区域，所有外部状态都用假实现。"""
from __future__ import annotations

import json
import unittest
from unittest import mock

import _support
from _support import ServerCase
from test_auto_switch import EU, US, FakePicker, FakeStore

import auto_switch
import server


IDLE = {"busy": False, "reason": "", "sessions": []}
BUSY = {"busy": True, "reason": "2 个任务在运行",
        "sessions": [{"key": "a", "title": "写报告"}, {"key": "b", "title": "跑测试"}]}
OTHER_ARN = "arn:aws:codewhisperer:eu-central-1:123456789012:profile/CCCC"


class UseSlotTests(ServerCase):
    def setUp(self):
        super().setUp()
        self.fake = FakeStore()
        self.picker = FakePicker(self.fake)
        self.auto = auto_switch.AutoSwitch(
            self.fake, "kiro-cli", self.picker,
            lambda: (False, "测试里不读额度", None), busy=lambda: "",
            root=self.tmp, clock=lambda: 1000, today="2026-11-25",
            notifier=lambda text: None)
        data = auto_switch.load(self.tmp)
        for email in ("a@example.com", "b@example.com"):
            data["profiles"][email] = [US, EU]
        auto_switch.save(data, self.tmp)
        for target, name, value in ((server, "AUTO", self.auto),
                                    (server, "STORE_OBJ", self.fake),
                                    (server, "RUNNING_CHECK", lambda: IDLE)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_switches_account_and_region_in_one_request(self):
        status, body = self.post("/api/use-slot", {"name": "b", "arn": EU})

        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        self.assertIn("已切到", body["msg"])
        self.assertEqual(body["notice"], server.RESTART_NOTICE)
        self.assertEqual((self.fake.email, self.fake.arn), ("b@example.com", EU))
        self.assertEqual(self.fake.used, ["b"])
        self.assertEqual(self.picker.selected, [EU])
        self.assertEqual(self.pool.started, 1)
        self.assertFalse(self.auto.lock.locked())

    def test_current_slot_is_an_idempotent_success(self):
        status, body = self.post("/api/use-slot", {"name": "a", "arn": US})

        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        self.assertEqual(body["msg"], "已经是这一格了")
        self.assertEqual(body["notice"], "")
        self.assertEqual(self.fake.used, [])
        self.assertEqual(self.picker.selected, [])
        self.assertEqual(self.pool.started, 1)

    def test_busy_running_tasks_return_409_before_switching(self):
        patcher = mock.patch.object(server, "RUNNING_CHECK", return_value=BUSY)
        patcher.start()
        self.addCleanup(patcher.stop)
        with mock.patch.object(self.auto, "_apply", wraps=self.auto._apply) as apply:
            status, body = self.post("/api/use-slot", {"name": "b", "arn": EU})

        self.assertEqual(status, 409)
        self.assertTrue(body["busy"])
        self.assertEqual(body["reason"], "2 个任务在运行")
        self.assertEqual([s["title"] for s in body["sessions"]], ["写报告", "跑测试"])
        apply.assert_not_called()
        self.assertEqual((self.fake.email, self.fake.arn), ("a@example.com", US))

    def test_any_auth_error_rejects_the_whole_account(self):
        data = auto_switch.load(self.tmp)
        data["errors"][auto_switch.slot_key("b@example.com", US)] = {
            "kind": "auth", "text": "expired credential"}
        auto_switch.save(data, self.tmp)

        status, body = self.post("/api/use-slot", {"name": "b", "arn": EU})

        self.assertEqual(status, 400)
        self.assertFalse(body["ok"])
        self.assertEqual(body["msg"], "这个号登录过期了，先重新登录")
        self.assertEqual(self.fake.used, [])

    def test_slot_outside_pool_is_rejected(self):
        status, body = self.post("/api/use-slot", {"name": "b", "arn": OTHER_ARN})

        self.assertEqual(status, 400)
        self.assertFalse(body["ok"])
        self.assertIn("不在账号池", body["msg"])
        self.assertEqual(self.fake.used, [])

    def test_invalid_name_or_arn_is_rejected(self):
        for payload in ({"name": "../b", "arn": EU}, {"name": "b", "arn": "not-an-arn"}):
            with self.subTest(payload=payload):
                status, body = self.post("/api/use-slot", payload)
                self.assertEqual(status, 400)
                self.assertFalse(body["ok"])
        self.assertEqual(self.fake.used, [])

    def test_held_auto_switch_lock_rejects_without_waiting(self):
        self.auto.lock.acquire()
        try:
            status, body = self.post("/api/use-slot", {"name": "b", "arn": EU})
        finally:
            self.auto.lock.release()

        self.assertEqual(status, 409)
        self.assertTrue(body["busy"])
        self.assertEqual(body["msg"], auto_switch.CHECK_IN_PROGRESS)
        self.assertEqual(self.fake.used, [])

    def test_apply_failure_does_not_refresh_pool(self):
        with mock.patch.object(self.auto, "_apply", return_value=(False, "换号失败")):
            status, body = self.post("/api/use-slot", {"name": "b", "arn": EU})

        self.assertEqual(status, 200)
        self.assertFalse(body["ok"])
        self.assertEqual(body["msg"], "换号失败")
        self.assertEqual(body["notice"], "")
        self.assertEqual(self.pool.started, 0)

    def test_unsigned_request_is_refused(self):
        raw = json.dumps({"name": "b", "arn": EU}).encode("utf-8")
        status, _ = self.request("POST", "/api/use-slot", raw,
                                 {"Content-Type": "application/json"})

        self.assertEqual(status, 401)
        self.assertEqual(self.fake.used, [])
        self.assertEqual(self.picker.selected, [])


if __name__ == "__main__":
    unittest.main()
