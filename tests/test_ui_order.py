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

    def test_the_current_row_is_marked_and_so_is_the_next_slot(self):
        self.probe("marks")

    def test_no_next_slot_means_no_next_badge(self):
        self.probe("marks-no-next")

    def test_no_current_slot_means_no_now_badge(self):
        self.probe("marks-no-current")

    def test_the_ring_hint_shows_in_list_order(self):
        self.probe("hint-order")

    def test_the_ring_hint_hides_when_picking_the_most_credits(self):
        self.probe("hint-most")

    def test_the_english_page_has_no_chinese(self):
        self.probe("english")

    def test_dragging_a_row_down_puts_it_after_the_target(self):
        self.probe("drag-down")

    def test_dragging_a_row_up_puts_it_before_the_target(self):
        self.probe("drag-up")

    def test_dropping_a_row_on_itself_saves_nothing(self):
        self.probe("drag-self")

    def test_drag_end_without_drop_saves_nothing_and_clears_the_drag(self):
        self.probe("drag-end")

    def test_drag_events_set_move_and_prevent_the_default(self):
        self.probe("drag-events")

    def test_a_redraw_in_the_middle_of_a_drag_keeps_the_result(self):
        self.probe("drag-rerender")

    def test_the_english_page_has_no_chinese_while_dragging(self):
        self.probe("english-drag")


if __name__ == "__main__":
    unittest.main()
