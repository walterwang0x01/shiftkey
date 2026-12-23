"""设备自动切换设置：续租时报本机设置，服务端下发的设置写进本机；没下发或不合格时本机设置不变。"""
from __future__ import annotations

import json

import _support  # noqa: F401
import pool_agent
import settings
import test_pool_agent as tpa
from test_pool_agent import RENEW1, lease

NEW = {"auto_switch": True, "threshold": 88, "amount": 7000, "manual_gate": True, "version": "abc123"}


def setUpModule():
    tpa.setUpModule()


def tearDownModule():
    tpa.tearDownModule()


class AgentSettingsTests(tpa.AgentCase):
    def renew_body(self):
        return json.loads(self.calls(RENEW1)[-1]["body"])

    def test_renew_reports_local_settings(self):
        settings.save({"threshold": 91, "threshold_amount": 5000})
        self.borrow()
        self.respond(RENEW1, 200, {"action": "keep", "lease": lease()})
        self.tick()
        body = self.renew_body()
        self.assertEqual(body["device_settings"], {"auto_switch": False, "threshold": 91, "amount": 5000,
                                                   "manual_gate": False})
        self.assertNotIn("settings_version", body)          # 还没收到过下发

    def test_delivered_settings_are_written_and_version_sent_back(self):
        self.borrow()
        self.respond(RENEW1, 200, {"action": "keep", "lease": lease(), "settings": NEW})
        self.tick()
        cfg = settings.load()
        self.assertEqual((cfg["auto_switch"], cfg["threshold"], cfg["threshold_amount"], cfg["manual_switch_gate"]),
                         (True, 88, 7000, True))
        self.assertEqual(pool_agent.load_state()["settings_version"], "abc123")
        self.tick()
        self.assertEqual(self.renew_body()["settings_version"], "abc123")

    def test_no_settings_in_response_keeps_local_settings(self):
        settings.save({"threshold": 91})
        self.borrow()
        self.respond(RENEW1, 200, {"action": "keep", "lease": lease()})          # 旧服务端：没有 settings 字段
        self.tick()
        self.assertEqual(settings.load()["threshold"], 91)
        self.assertNotIn("settings_version", pool_agent.load_state())

    def test_bad_settings_change_nothing(self):
        settings.save({"threshold": 91})
        self.borrow()
        for bad in (dict(NEW, threshold=5), dict(NEW, auto_switch="yes"), dict(NEW, amount=0),
                    {k: v for k, v in NEW.items() if k != "version"}, "x"):
            self.respond(RENEW1, 200, {"action": "keep", "lease": lease(), "settings": bad})
            self.tick()
        cfg = settings.load()
        self.assertEqual((cfg["threshold"], cfg["auto_switch"]), (91, False))
        self.assertNotIn("settings_version", pool_agent.load_state())
