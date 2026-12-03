"""A3 页面侧：页面算出的语言要通知后台（ui_lang），lang 变化时重渲染并重新对一次。"""
from __future__ import annotations

import os
import subprocess
import unittest

import _support

HERE = os.path.dirname(os.path.abspath(__file__))
PROBE = os.path.join(HERE, "ui_page_probe.mjs")


class PageLanguageFlowTests(unittest.TestCase):
    def probe(self, case):
        run = subprocess.run(["node", PROBE, case], cwd=HERE,
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_language_en_tells_the_backend(self):
        self.probe("lang-post-en")

    def test_auto_zh_agrees_with_backend_and_does_not_post(self):
        self.probe("lang-auto-no-post")

    def test_lang_change_rerenders_and_tells_the_backend(self):
        self.probe("lang-switch")


if __name__ == "__main__":
    unittest.main()
