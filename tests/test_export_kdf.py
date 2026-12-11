"""导出的钥匙从哪来：固定样本、两条 scrypt 路互通、挑哪条路。

SAMPLE_HEX 是用 hashlib.scrypt 那一条路做的（salt 16 个 0x11、nonce 12 个 0x22、
密码 pw-sample-1）。改 KDF 实现以后，新代码必须还能解开它。
"""
from __future__ import annotations

import hashlib
import json
import unittest
from unittest import mock

import _support

import export_import

# 这是用 hashlib.scrypt 做的，改 KDF 实现以后新代码必须能解开。
SAMPLE_HEX = (
    "53484946544b4559310a000000907b22636970686572223a224145532d3235362d47434d222c"
    "226b6466223a22736372797074222c226e223a33323736382c226e6f6e6365223a2232323232"
    "3232323232323232323232323232323232323232222c2270223a312c2272223a382c2273616c"
    "74223a223131313131313131313131313131313131313131313131313131313131313131222c"
    "2276223a317d80a07771a7cb17791b6af5985668b361ad319770f74e230e18f93372de2656fc"
    "c7aab40b1585c41956d76619fdca838ba9aba0df07718735285fdb0ea104b43542e70bfbb13d"
    "82805d325746bc2a2c051a3080d640d1b6"
)
SAMPLE_PASSWORD = "pw-sample-1"
SAMPLE_PLAINTEXT = json.dumps(
    {"v": 1, "exported_at": 1, "accounts": {"acct": {"token.hex": "AAAA"}}},
    ensure_ascii=False, sort_keys=True).encode("utf-8")

SAMPLE = bytes.fromhex(SAMPLE_HEX)


class FixedSampleTests(unittest.TestCase):
    """老 KDF（hashlib）做的样本，新代码要能解开。"""

    def test_k1_the_fixed_sample_still_opens(self):
        self.assertEqual(export_import.decrypt(SAMPLE, SAMPLE_PASSWORD), SAMPLE_PLAINTEXT)


if __name__ == "__main__":
    unittest.main()