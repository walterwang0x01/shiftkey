"""切换顺序列表：整页渲染（假 React + 假后端），点了以后看发给 /settings 的请求。"""
from __future__ import annotations

import os
import subprocess
import unittest

import _support

HERE = os.path.dirname(os.path.abspath(__file__))
PROBE = os.path.join(HERE, "ui_order_probe.mjs")


class OrderProbeTests(unittest.TestCase):
    def probe(self, case):
        """跑一个探针用例，node 退出码不是 0 就把输出贴出来。"""
        run = subprocess.run(["node", PROBE, case], cwd=HERE,
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_moving_a_row_up_keeps_the_skip_list(self):
        self.probe("move-up")

    def test_moving_the_first_row_down(self):
        self.probe("move-down")

    def test_the_first_row_cannot_go_up_and_the_last_cannot_go_down(self):
        self.probe("ends-disabled")

    def test_skip_toggles_on_and_off(self):
        self.probe("skip-toggle")

    def test_restore_default_order_sends_empty_lists(self):
        self.probe("reset")

    def test_saved_order_comes_first_then_the_rest_in_pool_order(self):
        self.probe("partial")

    def test_no_slots_shows_the_empty_line(self):
        self.probe("empty")


if __name__ == "__main__":
    unittest.main()
