"""备份写不进去时别动原来的文件：读不了算「说不准」，拿不到钥匙就不写。"""
from __future__ import annotations

import os
import unittest
from unittest import mock

import _support
from _support import TempCase

import backup_files
import export_import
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


class SaveRefusalTests(TempCase):
    """保存时只要有一个文件写不进去，整个保存就算失败，不能报「已备份」。"""

    def test_a_refused_write_fails_the_whole_save(self):
        for method in ("_write_hex", "_write_rows"):
            with mock.patch.object(self.store, method, return_value=False):
                ok, msg = self.store.save_account("acct")
            self.assertFalse(ok, method)
            self.assertIn("没有覆盖", msg, method)

    def test_a_normal_save_still_succeeds(self):
        ok, msg = self.store.save_account("acct")
        self.assertTrue(ok, msg)


class ImportRefusalTests(TempCase):
    """导入时写不进去，这个账号不算导入成功；刷新令牌写不进去，两个文件都不变。"""

    def setUp(self):
        super().setUp()
        self.store.save_account("acct")
        self.d = self.store.acct_dir("acct")
        self.exporter = export_import.ExportImport(self.store)

    def acct_dir(self, name):
        """导入落到哪个目录（不要求目录先存在）。"""
        return os.path.join(self.root, name)

    def test_an_account_whose_backup_cannot_be_written_is_not_imported(self):
        blob = self.exporter.export_bytes("pw-123")
        import shutil
        shutil.rmtree(self.root)
        os.makedirs(self.root)
        os.chmod(self.root, 0o700)
        with mock.patch.object(self.store, "write_backup_raw", return_value=False):
            result = self.exporter.import_bytes(blob, "pw-123")
        self.assertEqual(result["imported"], [], "写不进去就不算导入成功")
        self.assertFalse(os.path.exists(os.path.join(self.acct_dir("acct"), "token.hex")))

    def test_replace_login_row_writes_nothing_when_both_targets_refuse(self):
        with open(os.path.join(self.d, "auth_kv.tsv"), "rb") as handle:
            before_kv = handle.read()
        with open(os.path.join(self.d, "token.hex"), "rb") as handle:
            before_token = handle.read()
        with mock.patch.object(backup_files, "can_write", return_value=False):
            ok = self.store.replace_login_row("acct", keychain.SERVICE_TOKEN,
                                              "TOKEN-IN-DB", "NEW-TOKEN")
        self.assertFalse(ok)
        with open(os.path.join(self.d, "auth_kv.tsv"), "rb") as handle:
            self.assertEqual(handle.read(), before_kv)
        with open(os.path.join(self.d, "token.hex"), "rb") as handle:
            self.assertEqual(handle.read(), before_token)


if __name__ == "__main__":
    unittest.main()