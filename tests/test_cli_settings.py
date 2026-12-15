"""命令行 settings / set：看当前值、改值、非法值失败、写盘后 settings.load 读得到。"""
from __future__ import annotations

import os
import unittest
from unittest import mock

import _support  # noqa: F401
import cli
import settings
import test_cli


class CliSettingsTests(test_cli.CliCase):
    def run_cli(self, *argv):
        lines = []
        return cli.run(list(argv), out=lines.append), lines

    def loaded(self):
        return settings.load(self.pool.root)

    def test_settings_prints_the_four_values(self):
        settings.save({"threshold": 80, "hidden": ["acct"]}, self.pool.root)
        code, lines = self.run_cli("settings")
        self.assertEqual(code, 0, lines)
        text = "\n".join(lines)
        for want in ("自动切换：关", "阈值：80%", "手动切换门禁：关", "隐藏的账号：acct"):
            self.assertIn(want, text)

    def test_set_each_value_is_read_back_by_settings_load(self):
        for argv, key, want in (
                (("auto-switch", "on"), "auto_switch", True),
                (("threshold", "70"), "threshold", 70),
                (("manual-gate", "on"), "manual_switch_gate", True),
                (("auto-switch", "off"), "auto_switch", False),
                (("manual-gate", "off"), "manual_switch_gate", False)):
            code, lines = self.run_cli("set", *argv)
            self.assertEqual(code, 0, lines)
            self.assertEqual(self.loaded()[key], want)

    def test_bad_values_fail_with_1_and_change_nothing(self):
        before = self.loaded()
        for argv in (("threshold", "9"), ("threshold", "100"), ("threshold", "abc"),
                     ("auto-switch", "yes"), ("manual-gate", "1")):
            code, lines = self.run_cli("set", *argv)
            self.assertEqual(code, 1, (argv, lines))
            self.assertTrue(lines[-1].startswith("失败："), lines)
        self.assertEqual(self.loaded(), before)

    def test_wrong_usage_is_2(self):
        for argv in (("set",), ("set", "threshold"), ("set", "color", "red"),
                     ("set", "threshold", "50", "x"), ("settings", "x")):
            code, lines = self.run_cli(*argv)
            self.assertEqual(code, 2, (argv, lines))


if __name__ == "__main__":
    unittest.main()
