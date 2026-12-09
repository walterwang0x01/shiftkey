"""备份写不进去时别动原来的文件：读不了算「说不准」，拿不到钥匙就不写。"""
from __future__ import annotations

import os
import unittest
from unittest import mock

import _support
from _support import TempCase

import backup_files
import keychain


class TargetEncryptedTests(TempCase):
    """_target_is_encrypted：读得出来看头几个字节，读不了返回 None（说不准）。"""

    def setUp(self):
        super().setUp()
        self.save()
        self.d = self.store.acct_dir("acct")
        self.path = os.path.join(self.d, "token.hex")

    def save(self):
        self.kc.items[keychain.SERVICE_TOKEN] = b"TOKEN-IN-DB"
        self.store.save_account("acct")

    def read_bytes(self):
        with open(self.path, "rb") as handle:
            return handle.read()

    def test_a_plain_file_is_false_and_an_unreadable_one_is_none(self):
        self.assertIs(backup_files._target_is_encrypted(self.path), False)
        # 文件还不在就是「不是加密的」；读不了（权限等）才是「说不准」
        self.assertIs(backup_files._target_is_encrypted(os.path.join(self.d, "nope")), False)

        def denied(path, mode="rb", *args, **kwargs):
            raise PermissionError("denied")

        with mock.patch.object(backup_files, "open", denied, create=True):
            self.assertIsNone(backup_files._target_is_encrypted(self.path))

    def test_an_unreadable_target_is_not_overwritten_with_plaintext(self):
        before = self.read_bytes()
        # 拿不到备份钥匙（钥匙串一直失败），目标又读不了：说不准，就不写
        self.kc.backup_key_fail = 52

        def denied(path, mode="rb", *args, **kwargs):
            raise PermissionError("denied")

        with mock.patch.object(backup_files, "open", denied, create=True):
            ok = backup_files.write_backup_raw(self.store, "acct", "token.hex", b"NEW")
        self.assertFalse(ok)
        self.assertEqual(self.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()