"""账号备注的页面：整页渲染（假 React + 假后端），看小标、弹窗和发给 /note 的请求。"""
from __future__ import annotations

import os
import subprocess
import unittest

import _support

HERE = os.path.dirname(os.path.abspath(__file__))
PROBE = os.path.join(HERE, "ui_note_probe.mjs")


class NoteProbeTests(unittest.TestCase):
    def probe(self, case):
        """跑一个探针用例，node 退出码不是 0 就把输出贴出来。"""
        run = subprocess.run(["node", PROBE, case], cwd=HERE,
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_a_note_shows_as_a_badge(self):
        self.probe("badge")

    def test_the_menu_item_opens_the_modal(self):
        self.probe("open")

    def test_the_modal_starts_with_the_saved_note(self):
        self.probe("open-with-note")

    def test_saving_sends_the_name_and_the_note(self):
        self.probe("save")

    def test_clearing_sends_an_empty_note(self):
        self.probe("clear")

    def test_the_english_page_has_no_chinese(self):
        self.probe("english")


if __name__ == "__main__":
    unittest.main()
