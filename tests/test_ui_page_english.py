"""A2 验证：页面代码里不再直接写中文标点；英文整页（含弹窗）没有汉字和中文标点。"""
from __future__ import annotations

import os
import subprocess
import unittest

import _support

HERE = os.path.dirname(os.path.abspath(__file__))
PROBE = os.path.join(HERE, "ui_page_probe.mjs")


class PageEnglishTests(unittest.TestCase):
    def probe(self, case):
        run = subprocess.run(["node", PROBE, case], cwd=HERE,
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_page_source_has_no_chinese_literals_outside_i18n_tables(self):
        self.probe("source")

    def test_default_page_renders_english_without_cjk(self):
        self.probe("page")

    def test_alerts_section_renders_english_without_cjk(self):
        self.probe("alerts")

    def test_auto_switch_section_renders_english_without_cjk(self):
        self.probe("auto")

    def test_diagnose_modal_renders_english_without_cjk(self):
        self.probe("diagnose")

    def test_usage_export_modal_renders_english_without_cjk(self):
        self.probe("usage-export")


if __name__ == "__main__":
    unittest.main()
