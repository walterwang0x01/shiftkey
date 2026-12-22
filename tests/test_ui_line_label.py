"""切换线显示：按实际生效的线写，还差多少，接近总额提示，自动切换开着不写「先问你」。"""
from __future__ import annotations

import os
import subprocess
import unittest

import _support

HERE = os.path.dirname(os.path.abspath(__file__))
PROBE = os.path.join(HERE, "ui_line_label_probe.mjs")


class LineLabelProbeTests(unittest.TestCase):
    def probe(self, case):
        run = subprocess.run(["node", PROBE, case], cwd=HERE,
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_card_names_the_amount_line_when_it_is_set(self):
        self.probe("line-amount")

    def test_card_names_the_percent_line_when_no_amount_line(self):
        self.probe("line-percent")

    def test_card_shows_how_far_the_current_slot_is_from_the_line(self):
        self.probe("gap")

    def test_card_hides_the_gap_when_the_reading_is_missing(self):
        self.probe("gap-unreadable")

    def test_card_warns_when_the_line_is_near_the_total(self):
        self.probe("near-total")

    def test_settings_hint_when_the_line_is_near_the_total(self):
        self.probe("near-total-settings")

    def test_slot_forecast_names_the_amount_line(self):
        self.probe("forecast-amount")

    def test_ask_first_suffix_is_dropped_while_auto_switch_is_on(self):
        self.probe("busy-suffix")


if __name__ == "__main__":
    unittest.main()
