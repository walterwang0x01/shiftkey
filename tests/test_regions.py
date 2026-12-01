"""区域名：常用候选 + 手输校验。区域只指登录区域，不做 profile 切换。"""
from __future__ import annotations

import unittest

import _support  # noqa: F401

import regions


class RegionTests(unittest.TestCase):
    def test_candidates_are_all_valid(self):
        for region in regions.REGIONS:
            self.assertEqual(regions.normalize(region), region)

    def test_normalize_trims_and_lowercases(self):
        self.assertEqual(regions.normalize("  US-EAST-1 "), "us-east-1")

    def test_accepts_custom_region(self):
        self.assertEqual(regions.normalize("us-gov-west-1"), "us-gov-west-1")
        self.assertTrue(regions.is_known("us-gov-west-1") is False)
        self.assertEqual(regions.normalize("ap-northeast-1"), "ap-northeast-1")

    def test_rejects_junk(self):
        for junk in ("", "  ", "us east 1", "us-east", "us-east-1; rm -rf /",
                     "a" * 40, None, "../etc", "US_EAST_1"):
            self.assertEqual(regions.normalize(junk), "", junk)

    def test_is_known(self):
        self.assertTrue(regions.is_known("eu-central-1"))
        self.assertFalse(regions.is_known("us-gov-west-1"))

    def test_kiro_label(self):
        self.assertEqual(regions.kiro_label("us-east-1"), "美国 us-east-1")
        self.assertEqual(regions.kiro_label("EU-Central-1"), "欧洲 eu-central-1")
        self.assertEqual(regions.kiro_label("ap-southeast-1"), "亚太 ap-southeast-1")
        self.assertEqual(regions.kiro_label("xx-moon-1"), "xx-moon-1")
        self.assertEqual(regions.kiro_label("junk"), "")


if __name__ == "__main__":
    unittest.main()
