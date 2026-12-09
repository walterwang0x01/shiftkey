"""账号页的纯显示规则：用 node 跑假 React 探针，不连接真实页面或账号。"""
from __future__ import annotations

import os
import subprocess
import unittest

import _support

HERE = os.path.dirname(os.path.abspath(__file__))
PROBE = os.path.join(HERE, "ui_display_probe.mjs")


class DisplayProbeTests(unittest.TestCase):
    def probe(self, case):
        run = subprocess.run(["node", PROBE, case], cwd=HERE,
                             capture_output=True, text=True, timeout=20)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_near_slots_count_as_near_not_used_up(self):
        self.probe("pool")

    def test_used_up_slots_cannot_switch_but_overage_slots_can(self):
        self.probe("grid")

    def test_credit_numbers_are_rounded_to_whole_units(self):
        self.probe("number")

    def test_no_kiro_cells_are_grey_and_counted_apart(self):
        self.probe("nokiro")

    def test_next_card_has_a_usage_bar(self):
        self.probe("nextbar")

    def test_pool_view_is_ready_only_with_a_slots_array(self):
        self.probe("ready")

    def test_forecast_line_names_the_pace_and_the_switch_line(self):
        self.probe("prediction")

    def test_zh_and_en_key_sets_and_params_match_and_en_has_no_hanzi(self):
        self.probe("lang")

    def test_chinese_copy_matches_1_1_0_word_for_word(self):
        self.probe("lang")


if __name__ == "__main__":
    unittest.main()
