"""号池文案表：每对中英表键一样、{参数} 一样、英文里没有汉字，键都以 pool. 开头；按需合并进 i18n.t。"""
from __future__ import annotations

import importlib
import re
import unittest

import _support  # noqa: F401

import i18n

NAMES = ("seam", "client", "join", "agent", "guard", "admin", "upgrade")
PARAM = re.compile(r"\{(\w+)\}")
CJK = re.compile(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]")


def tables(name):
    zh = importlib.import_module(f"i18n_pool_{name}_zh").ZH
    en = importlib.import_module(f"i18n_pool_{name}_en").EN
    return zh, en


class PoolTableTests(unittest.TestCase):
    def test_every_pair_matches(self):
        for name in NAMES:
            zh, en = tables(name)
            self.assertEqual(sorted(zh), sorted(en), f"{name}：中英键不一样")
            for key in zh:
                self.assertTrue(key.startswith("pool."), f"{name}：键 {key} 不以 pool. 开头")
                self.assertEqual(sorted(PARAM.findall(zh[key])), sorted(PARAM.findall(en[key])),
                                 f"{name}：键 {key} 的参数不一致")
                self.assertIsNone(CJK.search(en[key]), f"{name}：键 {key} 的英文里有汉字")

    def test_keys_do_not_collide_across_tables_or_with_the_main_tables(self):
        import i18n_zh
        seen = {}
        for name in NAMES:
            for key in tables(name)[0]:
                self.assertNotIn(key, seen, f"{key} 同时在 {seen.get(key)} 和 {name}")
                self.assertNotIn(key, i18n_zh.ZH)
                seen[key] = name

    def test_t_finds_pool_keys_in_both_languages_and_main_tables_stay_clean(self):
        import i18n_en
        import i18n_zh
        try:
            i18n.set_ui_lang("zh")
            self.assertIn("号池", i18n.t("pool.set_sync", v="开"))
            i18n.set_ui_lang("en")
            self.assertIn("pool", i18n.t("pool.set_sync", v="on"))
        finally:
            i18n.set_ui_lang("zh")
        self.assertFalse([k for k in i18n_zh.ZH if k.startswith("pool.")])
        self.assertFalse([k for k in i18n_en.EN if k.startswith("pool.")])


if __name__ == "__main__":
    unittest.main()
