"""页面：手动切换碰上 Kiro Crew 在忙，先弹确认框问「仍要切换」。

用 node 跑假 React 探针，不连接真实页面、账号或网关。
"""
from __future__ import annotations

import os
import subprocess
import unittest

import _support

HERE = os.path.dirname(os.path.abspath(__file__))
PROBE = os.path.join(HERE, "ui_crew_probe.mjs")


class CrewConfirmProbeTests(unittest.TestCase):
    """四种 case 各跑一遍假页面。"""

    def probe(self, case):
        run = subprocess.run(["node", PROBE, case], cwd=HERE,
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_409_lists_titles_and_force_resends_with_force(self):
        self.probe("confirm")

    def test_cancel_sends_nothing_and_drops_the_titles(self):
        self.probe("cancel")

    def test_switch_buttons_stay_enabled_while_crew_is_busy(self):
        self.probe("enabled")

    def test_english_page_with_the_dialog_open_has_no_cjk(self):
        self.probe("en")


if __name__ == "__main__":
    unittest.main()