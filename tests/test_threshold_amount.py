"""固定用量切换线 threshold_amount：设置校验、自动切换、手动门禁共用一条线、命令行。

默认关（None），关着时一切照旧按百分比。设了以后只看已用量 used 是否 >= 它。
"""
import json
import os
import shutil
import tempfile
import threading
import unittest
from unittest import mock

import _support  # noqa: F401  把 backend 加进 sys.path

import auto_switch
import cli
import i18n
import manual_switch
import pool_state
import server
import settings
import test_auto_switch as base
import test_cli

US, EU = base.US, base.EU


class SettingsTests(unittest.TestCase):
    def test_default_is_off(self):
        self.assertIsNone(settings.defaults()["threshold_amount"])

    def test_validate_accepts_off_and_positive_ints(self):
        for ok in (None, 1, 10000, 1000000):
            out, err = settings.validate({"threshold_amount": ok})
            self.assertEqual((out, err), ({"threshold_amount": ok}, ""), ok)

    def test_validate_rejects_the_rest(self):
        for bad in (0, -1, 1000001, 1.5, "5000", True, [], {}):
            out, err = settings.validate({"threshold_amount": bad})
            self.assertEqual(out, {}, bad)
            self.assertIn("threshold_amount", err)

    def test_a_bad_value_in_the_file_falls_back_to_off(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        with open(os.path.join(root, "settings.json"), "w") as f:
            json.dump({"threshold_amount": 0, "threshold": 80}, f)
        cfg = settings.load(root)
        self.assertIsNone(cfg["threshold_amount"])
        self.assertEqual(cfg["threshold"], 80)

    def test_the_page_gets_it(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        settings.save({"threshold_amount": 10000}, root)
        fake = mock.Mock(root=root)
        with mock.patch.object(server, "pool_state_instance", return_value=fake):
            self.assertEqual(server.settings_view()["threshold_amount"], 10000)
            settings.save({"threshold_amount": None}, root)
            self.assertIsNone(server.settings_view()["threshold_amount"])


class AutoCase(unittest.TestCase):
    """和 test_auto_switch 一样的两个账号，但读数里 used 和 percentage 分开给。"""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = base.FakeStore()
        self.rd = {}      # (email, arn) -> (used, percentage)；缺 = 10 用量、10%
        self.notes = []
        self.wake = threading.Event()
        self.addCleanup(self.stop_waiting)
        state = pool_state.PoolState(self.store, "kiro-cli", base.FakePicker(self.store),
                                     root=self.root, clock=lambda: 1000, today="2026-11-25",
                                     notifier=self.notes.append)
        self.auto = auto_switch.AutoSwitch(
            state, self.read, terminal=lambda: False, crew=lambda: "",
            clock=lambda: 1000, today="2026-11-25", notifier=self.notes.append,
            idle_sleep=lambda seconds: self.wake.wait(seconds))
        settings.save({"auto_switch": True}, self.root)

    def stop_waiting(self):
        """等待线程睡在 wake 上：先关开关再叫醒，它就收尾。"""
        settings.save({"auto_switch": False}, self.root)
        self.wake.set()

    def read(self):
        used, pct = self.rd.get((self.store.email, self.store.arn), (10, 10))
        reading = {"limit": 10000, "percentage": pct, "resets": "2026-12-01",
                   "plan": "KIRO PRO", "overage": "disabled"}
        if used is not None:
            reading["used"] = used
        return True, "", reading

    def where(self):
        return self.store.email, self.store.arn

    def test_below_the_amount_does_not_switch_even_at_high_percent(self):
        settings.save({"threshold_amount": 10000}, self.root)
        self.rd[("a@example.com", US)] = (9999, 99.99)
        self.assertEqual(self.auto.check_once()["status"], "ok")
        self.assertEqual(self.where(), ("a@example.com", US))

    def test_at_the_amount_switches_even_at_low_percent(self):
        settings.save({"threshold_amount": 10000}, self.root)
        self.rd[("a@example.com", US)] = (10000, 10)
        self.assertEqual(self.auto.check_once()["status"], "switched")
        self.assertEqual(self.where(), ("a@example.com", EU))

    def test_next_slot_over_the_amount_is_skipped(self):
        settings.save({"threshold_amount": 10000}, self.root)
        self.rd[("a@example.com", US)] = (12000, 12)
        self.rd[("a@example.com", EU)] = (15000, 15)
        self.assertEqual(self.auto.check_once()["status"], "switched")
        self.assertEqual(self.where(), ("b@example.com", US))

    def test_next_slot_itself_uses_the_amount(self):
        """直接调 next_slot：已用 15000（15%）的格，固定线 10000 要被跳过；不设线才选它。"""
        slots = [{"email": "a@example.com", "arn": US}, {"email": "a@example.com", "arn": EU},
                 {"email": "b@example.com", "arn": US}]
        readings = {pool_state.slot_key("a@example.com", EU):
                    {"used": 15000, "limit": 100000, "percentage": 15}}
        current = pool_state.slot_key("a@example.com", US)
        picked = pool_state.next_slot(slots, current, readings, today="2026-11-25", amount=10000)
        self.assertEqual((picked["email"], picked["arn"]), ("b@example.com", US))
        picked = pool_state.next_slot(slots, current, readings, today="2026-11-25")
        self.assertEqual((picked["email"], picked["arn"]), ("a@example.com", EU))

    def test_off_goes_back_to_the_percentage_line(self):
        settings.save({"threshold_amount": 10000}, self.root)
        settings.save({"threshold_amount": None}, self.root)
        self.rd[("a@example.com", US)] = (50000, 94)      # 用量再大，没到 95% 就不切
        self.assertEqual(self.auto.check_once()["status"], "ok")
        self.rd[("a@example.com", US)] = (10, 95)
        self.assertEqual(self.auto.check_once()["status"], "switched")

    def test_unreadable_used_never_switches(self):
        settings.save({"threshold_amount": 100}, self.root)
        self.rd[("a@example.com", US)] = (None, 100)
        self.assertEqual(self.auto.check_once()["status"], "ok")
        self.assertEqual(self.where(), ("a@example.com", US))

    def test_a_full_use_slot_still_waits_for_100_percent(self):
        settings.save({"threshold_amount": 10000,
                       "full_use": [pool_state.slot_key("a@example.com", US)]}, self.root)
        self.rd[("a@example.com", US)] = (5000, 50)       # 没到用量线：不动
        self.assertEqual(self.auto.check_once()["status"], "ok")
        self.rd[("a@example.com", US)] = (20000, 97)      # 到线了，但勾了用到 100%：等
        self.assertEqual(self.auto.check_once()["status"], "full_use")
        self.assertEqual(self.where(), ("a@example.com", US))
        self.rd[("a@example.com", US)] = (20000, 100)     # 到 100%：切
        self.assertEqual(self.auto.check_once()["status"], "switched")


class GateTests(unittest.TestCase):
    def read(self, used, pct=50):
        reading = {"limit": 10000, "percentage": pct}
        if used is not None:
            reading["used"] = used
        return lambda: (True, "", reading)

    def test_amount_gate_blocks_below_and_passes_at_the_line(self):
        cfg = dict(settings.defaults(), threshold_amount=10000)
        self.assertIn("9,999", manual_switch.gate_msg(self.read(9999, 99.9), cfg)
                      .replace("9999", "9,999"))
        self.assertEqual(manual_switch.gate_msg(self.read(10000, 10), cfg), "")

    def test_amount_gate_does_not_block_when_used_is_unreadable(self):
        cfg = dict(settings.defaults(), threshold_amount=10000)
        self.assertEqual(manual_switch.gate_msg(self.read(None), cfg), "")

    def test_percentage_gate_is_unchanged_when_amount_is_off(self):
        cfg = settings.defaults()
        self.assertIn("95", manual_switch.gate_msg(self.read(1, 50), cfg))
        self.assertEqual(manual_switch.gate_msg(self.read(1, 95), cfg), "")

    def test_gate_and_auto_switch_ask_the_same_function(self):
        calls = []

        def never(reading, cfg, key=None):
            calls.append(key)
            return False

        cfg = dict(settings.defaults(), threshold_amount=1)
        with mock.patch.object(pool_state, "reached", never):
            self.assertNotEqual(manual_switch.gate_msg(self.read(99999, 99), cfg), "")
            case = AutoCase("test_at_the_amount_switches_even_at_low_percent")
            case.setUp()
            self.addCleanup(case.doCleanups)
            settings.save({"threshold_amount": 1}, case.root)
            case.rd[("a@example.com", US)] = (5, 99)
            self.assertEqual(case.auto.check_once()["status"], "ok")
        self.assertGreaterEqual(len(calls), 2)


class CliTests(test_cli.CliCase):
    def run_cli(self, *argv):
        lines = []
        return cli.run(list(argv), out=lines.append), lines

    def test_set_amount_and_off(self):
        code, lines = self.run_cli("set", "amount", "10000")
        self.assertEqual(code, 0, lines)
        self.assertEqual(settings.load(self.pool.root)["threshold_amount"], 10000)
        _, shown = self.run_cli("settings")
        self.assertIn(i18n.t("cli.set_amount", v=10000), "\n".join(shown))
        code, lines = self.run_cli("set", "amount", "off")
        self.assertEqual(code, 0, lines)
        self.assertIsNone(settings.load(self.pool.root)["threshold_amount"])
        _, shown = self.run_cli("settings")
        self.assertIn(i18n.t("cli.set_amount", v=i18n.t("cli.off")), "\n".join(shown))

    def test_bad_amounts_fail_and_do_not_save(self):
        for bad in ("0", "-5", "abc", "1.5", "1000001", ""):
            code, lines = self.run_cli("set", "amount", bad)
            self.assertEqual(code, 1, (bad, lines))
        self.assertIsNone(settings.load(self.pool.root)["threshold_amount"])


if __name__ == "__main__":
    unittest.main()
