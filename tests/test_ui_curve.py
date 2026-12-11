"""额度曲线的页面：整页渲染（假 React + 假后端），看请求、折线、坐标轴、表格和英文页。"""
from __future__ import annotations

import os
import subprocess
import unittest

import _support

HERE = os.path.dirname(os.path.abspath(__file__))
PROBE = os.path.join(HERE, "ui_curve_probe.mjs")


class CurveProbeTests(unittest.TestCase):
    def probe(self, case):
        """跑一个探针用例，node 退出码不是 0 就把输出贴出来。"""
        run = subprocess.run(["node", PROBE, case], cwd=HERE,
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_open_asks_for_seven_days_and_escapes_the_name(self):
        self.probe("first-request")

    def test_switching_between_seven_and_thirty_days(self):
        self.probe("switch-days")

    def test_a_missing_day_breaks_the_line(self):
        self.probe("gap")

    def test_a_lone_point_is_a_dot(self):
        self.probe("single-dot")

    def test_two_regions_have_two_lines_and_two_legend_names(self):
        self.probe("two-regions")

    def test_the_top_of_the_axis_follows_the_highest_reading(self):
        self.probe("axis")

    def test_the_day_labels_are_first_middle_and_last(self):
        self.probe("day-labels")

    def test_the_table_runs_from_new_to_old(self):
        self.probe("table")

    def test_no_record_shows_the_empty_note_without_a_chart(self):
        self.probe("empty")

    def test_a_failure_shows_the_message_without_a_chart(self):
        self.probe("error")

    def test_the_note_is_always_there(self):
        self.probe("note")

    def test_the_menu_item_opens_and_closes_the_modal(self):
        self.probe("menu")

    def test_the_english_page_has_no_chinese(self):
        self.probe("english")

    def test_the_source_keeps_the_rules(self):
        self.probe("source")

    def test_a_day_without_a_percentage_gets_the_plain_cell(self):
        self.probe("null-pct")

    def test_a_late_reply_does_not_replace_the_new_range(self):
        self.probe("late-reply")


if __name__ == "__main__":
    unittest.main()
