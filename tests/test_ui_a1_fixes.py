"""A1 修复验证：5 处页面中文与 1.1.0 原文一字不差（见 ui_a1_probe.mjs）。"""
from __future__ import annotations

import os
import subprocess
import unittest

import _support

HERE = os.path.dirname(os.path.abspath(__file__))
PROBE = os.path.join(HERE, "ui_a1_probe.mjs")


class A1ProbeTests(unittest.TestCase):
    def probe(self, case):
        run = subprocess.run(["node", PROBE, case], cwd=HERE,
                             capture_output=True, text=True, timeout=20)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_overage_reminder_line_matches_1_1_0(self):
        self.probe("reminder")

    def test_busy_line_is_told_apart_by_flag_not_by_text(self):
        """启动检查中按 checking 标记区分：切语言后不会多出「，先不能切」。"""
        self.probe("busy-line")

    def test_pool_line_says_not_refreshed_without_borrowing_other_text(self):
        self.probe("pool")

    def test_login_modal_title_is_not_the_toolbar_text(self):
        self.probe("login-title")

    def test_expanded_details_usage_line_keeps_the_percentage(self):
        self.probe("details")

    def test_delete_backup_confirm_text_matches_1_1_0(self):
        self.probe("confirm")


if __name__ == "__main__":
    unittest.main()
