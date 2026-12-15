"""Linux 上存账号：令牌从 kiro-cli 库的 auth_kv 表读（不走钥匙串）。

用假的库文件，全在临时目录里；系统模块换成 os_linux，备份钥匙换成「没有」
（明文备份），所以不碰真钥匙环，也不碰真的 HOME。
"""
from __future__ import annotations

import os
import unittest
from unittest import mock

import _support
from _support import TempCase, make_db

import backup_files
import keychain
import os_linux
import os_select


class LinuxTokenReadTests(TempCase):
    def setUp(self):
        super().setUp()
        for target, name, value in (
                (os_select, "current", lambda: os_linux),
                (backup_files, "_backup_key", lambda store: (None, "none"))):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_save_reads_the_token_from_the_database(self):
        ok, msg = self.store.save_account("t1")
        self.assertTrue(ok, msg)
        with open(os.path.join(self.root, "t1", "token.hex"), encoding="utf-8") as f:
            self.assertEqual(bytes.fromhex(f.read().strip()), b"TOKEN-IN-DB")

    def test_missing_token_row_names_the_file_and_the_key(self):
        make_db_path = os.path.join(self.tmp, "empty.sqlite3")
        make_db(make_db_path, auth_rows=[])
        self.store.db_path = make_db_path
        ok, msg = self.store.save_account("t1")
        self.assertFalse(ok)
        self.assertIn(make_db_path, msg)
        self.assertIn(keychain.SERVICE_TOKEN, msg)
        self.assertNotIn("钥匙串", msg)
        self.assertFalse(os.path.exists(os.path.join(self.root, "t1", "token.hex")))


if __name__ == "__main__":
    unittest.main()
