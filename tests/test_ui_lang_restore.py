"""A3 后台侧：启动时把存着的 ui_lang 交给 i18n，让回包和提醒跟着页面语言。"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest

import _support  # noqa: F401  把 backend 加进 sys.path

import i18n
import server


def _zh():
    i18n.set_ui_lang("zh")


class RestoreUiLangTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.addCleanup(i18n.set_ui_lang, "zh")   # 别把语言带给别的测试

    def write(self, data):
        with open(os.path.join(self.root, "settings.json"), "w", encoding="utf-8") as f:
            json.dump(data, f)

    def test_saved_en_is_restored(self):
        with open(os.path.join(self.root, "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"ui_lang": "en"}, f)
        server.restore_ui_lang(self.root)
        self.assertEqual(i18n.get_ui_lang(), "en")

    def test_missing_file_falls_back_to_zh(self):
        server.restore_ui_lang(self.root)
        self.assertEqual(i18n.get_ui_lang(), "zh")

    def test_invalid_value_falls_back_to_zh(self):
        with open(os.path.join(self.root, "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"ui_lang": "fr"}, f)
        server.restore_ui_lang(self.root)
        self.assertEqual(i18n.get_ui_lang(), "zh")


if __name__ == "__main__":
    unittest.main()
