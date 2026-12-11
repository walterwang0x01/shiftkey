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

    def test_k3_the_fixed_sample_opens_without_hashlib_scrypt(self):
        """没有 hashlib.scrypt 的机器（走 cryptography）也要能解开老样本。"""
        def boom(*args, **kwargs):
            raise AssertionError("不该走 hashlib.scrypt")

        with mock.patch.object(hashlib, "scrypt", boom):
            self.assertEqual(export_import.decrypt(SAMPLE, SAMPLE_PASSWORD),
                             SAMPLE_PLAINTEXT)


@unittest.skipUnless(hasattr(hashlib, "scrypt"), "这个 Python 没有 hashlib.scrypt")
class TwoPathsTests(unittest.TestCase):
    """两条路算出的钥匙逐字节一样；有 cryptography 时走它。"""

    CASES = (("pw-1", bytes(range(16))),
             ("correct horse battery", bytes([0xFF] * 16)),
             ("pw-sample-1", bytes([0x11] * 16)))

    def test_k2_both_paths_derive_the_same_key(self):
        for password, salt in self.CASES:
            with self.subTest(password=password, salt=salt.hex()):
                self.assertEqual(
                    export_import._scrypt_cryptography(password, salt),
                    export_import._scrypt_hashlib(password, salt))

    def test_k4_an_export_without_cryptography_opens_with_it(self):
        self.assertIsNotNone(export_import.Scrypt, "这台机器应该有 cryptography")
        with mock.patch.object(export_import, "Scrypt", None):
            blob = export_import.encrypt(b"plain", "pw-four")
        self.assertEqual(export_import.decrypt(blob, "pw-four"), b"plain")
        blob2 = export_import.encrypt(b"plain", "pw-four")
        with mock.patch.object(export_import, "Scrypt", None):
            self.assertEqual(export_import.decrypt(blob2, "pw-four"), b"plain")

    def test_k5_the_cryptography_path_is_the_one_used(self):
        def boom(*args, **kwargs):
            raise AssertionError("有 cryptography 时不该走 hashlib.scrypt")

        with mock.patch.object(hashlib, "scrypt", boom):
            blob = export_import.encrypt(b"plain", "pw-five")
        self.assertEqual(export_import.decrypt(blob, "pw-five"), b"plain")

    def test_k6_without_cryptography_it_falls_back_to_hashlib(self):
        calls = []
        real = hashlib.scrypt

        def counting(*args, **kwargs):
            calls.append(1)
            return real(*args, **kwargs)

        with mock.patch.object(export_import, "Scrypt", None), \
                mock.patch.object(hashlib, "scrypt", counting):
            export_import.encrypt(b"plain", "pw-six")
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()