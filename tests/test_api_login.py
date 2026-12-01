"""登录新账号的接口：不做运行检查，在单独的 HOME 里登录；原来的「换区域」已经去掉。"""
from __future__ import annotations

import json
import time
import unittest
from unittest import mock

import _support  # noqa: F401
from _support import FakeProc, ServerCase, WHOAMI, fake_cli

import login_flow
import server

REAL_OUTPUT = (
    "Opening this URL in your browser:\n"
    "https://device.sso.us-east-1.amazonaws.com/\n\n"
    "Then enter the code: ABCD-EFGH\n"
)

IDLE = {"busy": False, "reason": "", "sessions": []}
BUSY = {"busy": True, "reason": "1 个任务在运行",
        "sessions": [{"key": "a", "title": "写报告"}]}


class LoginApiTests(ServerCase):
    def setUp(self):
        super().setUp()
        self.store.cli_runner = fake_cli(WHOAMI)
        self.spawned = []

        def spawn(args, env=None):
            proc = FakeProc(REAL_OUTPUT)
            self.spawned.append((args, proc))
            return proc

        self.cli_calls = []

        def runner(args, inp=None, env=None):
            self.cli_calls.append(list(args))
            if env is not None:                     # 单独 HOME 里还没登录
                return _support.Proc(0, '{"account":null}\n')
            return _support.Proc(0, WHOAMI)

        self.flow = login_flow.LoginFlow(self.store, "/fake/kiro-cli",
                                         spawn=spawn, runner=runner)
        patcher = mock.patch.object(server, "LOGIN_FLOW", self.flow)
        patcher.start()
        self.addCleanup(patcher.stop)

    def patch_running(self, value):
        patcher = mock.patch.object(server, "RUNNING_CHECK", return_value=value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def start(self, **payload):
        return self.post("/api/login/start", payload)

    def test_old_region_mode_is_gone(self):
        # 它会先退出当前账号再换登录区域重登；Kiro 区域现在在「切换区域」里换
        self.patch_running(IDLE)
        status, body = self.start(mode="region", region="eu-central-1")
        self.assertEqual(status, 400)
        self.assertEqual(self.spawned, [])
        self.assertEqual(self.store.names(), [])
        self.assertNotIn("logout", [a[-1] for a in self.cli_calls])

    def test_add_mode_starts_even_when_busy(self):
        self.patch_running(BUSY)
        status, body = self.start(mode="add")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["session"]["status"], "waiting")
        self.assertEqual(len(self.spawned), 1)
        self.assertEqual(self.store.names(), [], "登录新账号不备份、不动当前账号")

    def test_idle_starts_device_flow(self):
        self.patch_running(IDLE)
        status, body = self.start()
        self.assertEqual(status, 200, body)
        self.assertTrue(body["ok"])
        self.assertEqual(body["session"]["status"], "waiting")
        self.assertEqual(self.store.names(), [], "不备份、不动当前账号")

    def test_region_is_passed_to_login(self):
        self.patch_running(IDLE)
        self.start(region="EU-Central-1")
        args = self.spawned[0][0]
        self.assertEqual(args[args.index("--region") + 1], "eu-central-1")

    def test_bad_region_is_400(self):
        self.patch_running(IDLE)
        status, body = self.start(region="us east 1; rm -rf /")
        self.assertEqual(status, 400)
        self.assertEqual(self.spawned, [])

    def test_mode_defaults_to_add(self):
        self.patch_running(IDLE)
        status, body = self.start()
        self.assertEqual(status, 200, body)
        self.assertEqual(body["session"]["mode"], "add")

    def test_unknown_mode_is_400(self):
        self.patch_running(IDLE)
        for bad in ("whatever", "ADD", "region", "region2", "adds"):
            status, body = self.start(mode=bad)
            self.assertEqual(status, 400, bad)
        self.assertEqual(self.spawned, [])

    def test_status_reports_parsed_url_and_code(self):
        self.patch_running(IDLE)
        _, body = self.start()
        sid = body["session"]["id"]
        for _ in range(40):
            status, raw = self.request(
                "GET", f"/api/login/status?id={sid}",
                headers=self.signed("GET", f"/api/login/status?id={sid}"))
            session = json.loads(raw)["session"]
            if session["url"]:
                break
            time.sleep(0.01)
        self.assertEqual(status, 200)
        self.assertEqual(session["url"], "https://device.sso.us-east-1.amazonaws.com/")
        self.assertEqual(session["code"], "ABCD-EFGH")

    def test_cancel_ends_the_login_and_leaves_the_current_account(self):
        self.patch_running(IDLE)
        _, body = self.start()
        sid = body["session"]["id"]
        original = dict(self.kc.items)
        status, body = self.post("/api/login/cancel", {"id": sid})
        self.assertEqual(status, 200)
        self.assertEqual(body["session"]["status"], "cancelled")
        self.assertIn("没受影响", body["session"]["message"])
        self.assertEqual(self.kc.items, original)
        self.assertEqual(self.kc.writes, [])

    def test_status_unknown_session_is_404(self):
        path = "/api/login/status?id=999"
        status, _ = self.request("GET", path, headers=self.signed("GET", path))
        self.assertEqual(status, 404)

    def test_start_does_not_wait_for_another_whoami(self):
        self.patch_running(IDLE)
        self.store.current_for_display()             # 页面打开时已经查过当前账号
        before = len(self.store.cli_runner.calls)
        status, body = self.start(mode="add")
        self.assertEqual(status, 200, body)
        self.assertEqual(len(self.store.cli_runner.calls), before)

    def test_regions_endpoint(self):
        status, raw = self.request("GET", "/api/regions",
                                   headers=self.signed("GET", "/api/regions"))
        self.assertEqual(status, 200)
        body = json.loads(raw)
        self.assertIn("us-east-1", body["regions"])
        self.assertEqual(body["current"], "us-east-1")


if __name__ == "__main__":
    unittest.main()
