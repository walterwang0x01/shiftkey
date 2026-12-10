"""每格「用到 100%」的页面：整页渲染（假 React + 假后端），看勾选、说明和请求。"""
from __future__ import annotations

import os
import subprocess
import unittest

import _support

HERE = os.path.dirname(os.path.abspath(__file__))
PROBE = os.path.join(HERE, "ui_full_use_probe.mjs")


class FullUseProbeTests(unittest.TestCase):
    def probe(self, case):
        """跑一个探针用例，node 退出码不是 0 就把输出贴出来。"""
        run = subprocess.run(["node", PROBE, case], cwd=HERE,
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_every_row_has_the_checkbox_and_the_hint(self):
        self.probe("full-rows")

    def test_ticking_sends_the_key_and_unticking_sends_empty(self):
        self.probe("full-toggle")

    def test_a_ticked_row_comes_out_checked(self):
        self.probe("checked-from-settings")

    def test_old_settings_without_full_use_still_render(self):
        self.probe("old-data")

    def test_the_english_page_has_no_chinese(self):
        self.probe("english")

    def test_full_use_is_a_warn_pill_without_a_reminder(self):
        self.probe("status-full-use")

    def test_the_next_card_uses_the_current_slots_line(self):
        self.probe("next-switch-at")


if __name__ == "__main__":
    unittest.main()
