"""设备小代理配合 relogin_guard：号池说「号没问题、是本机装不上」时按手动换号走；本机装号失败换号时带上 install_error。"""
import json
import unittest
from unittest import mock

import _support  # noqa: F401  整进程防护
import pool_agent
import test_pool_agent as TA
from test_pool_agent import RENEW1, SWITCH1, lease


def setUpModule():
    TA.setUpModule()


def tearDownModule():
    TA.tearDownModule()


class AgentGuardTests(TA.AgentCase):
    def test_device_install_failed_reply_switches_with_manual_reason(self):
        self.borrow()
        self.respond(RENEW1, 200, {"action": "switch", "reason": "device_install_failed", "lease": lease()})
        self.pool.responses[SWITCH1] = self.grant("srcB", lease_id="L2")
        self.tick()
        body = json.loads(self.calls(SWITCH1)[0]["body"])
        self.assertEqual(body["reason"], "manual")
        self.assertNotIn("install_error", body)             # 这次失败号池已在续租里记过，不重复数

    def test_local_install_failure_switch_reports_install_error(self):
        self.pool.responses[TA.ACQUIRE] = self.grant("srcA")
        with mock.patch.object(pool_agent.export_import, "_write_account", return_value=False):
            self.tick()
        self.pool.responses[SWITCH1] = self.grant("srcB", lease_id="L2")
        self.tick()
        body = json.loads(self.calls(SWITCH1)[0]["body"])
        self.assertEqual((body["reason"], body["install_error"]), ("manual", {"kind": "install_failed"}))

    def test_ordinary_switch_has_no_install_error(self):
        self.borrow()
        self.respond(RENEW1, 200, {"action": "switch", "reason": "quota_at_switch_line", "lease": lease()})
        self.pool.responses[SWITCH1] = self.grant("srcB", lease_id="L2")
        self.tick()
        self.assertNotIn("install_error", json.loads(self.calls(SWITCH1)[0]["body"]))


if __name__ == "__main__":
    unittest.main()
