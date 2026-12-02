"""后台中英两份文案表：键一样、{参数} 一样，英文里没有汉字和中文标点。

页面有同类的检查（ui_display_probe 的 lang 用例），后台这边补齐。
"""
from __future__ import annotations

import re
import unittest

import _support  # noqa: F401  把 backend 加进 sys.path

from i18n_zh import ZH
from i18n_en import EN

PARAM = re.compile(r"\{(\w+)\}")
CJK = re.compile(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]")


class I18nTableTests(unittest.TestCase):
    def test_key_sets_match(self):
        only_zh = sorted(set(ZH) - set(EN))
        only_en = sorted(set(EN) - set(ZH))
        self.assertEqual(only_zh, [], "只有中文有的键")
        self.assertEqual(only_en, [], "只有英文有的键")

    def test_params_match(self):
        for key, zh in ZH.items():
            zh_params = sorted(PARAM.findall(zh))
            en_params = sorted(PARAM.findall(EN[key]))
            self.assertEqual(zh_params, en_params, f"键 {key} 的参数不一致")

    def test_english_has_no_hanzi_or_cjk_punctuation(self):
        for key, en in EN.items():
            hit = CJK.search(en)
            self.assertIsNone(hit, f"键 {key} 的英文里有汉字或中文标点: {en}")


if __name__ == "__main__":
    unittest.main()
