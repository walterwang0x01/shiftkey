"""命令行管账号：save / login / export / import，各一条正常、一条失败。

数据、钥匙串、kiro-cli 全是假的；口令走环境变量，不碰终端。
"""
from __future__ import annotations

import os
import unittest
from unittest import mock

import _support
from _support import TempCase

import account_store
import cli

PASS = {"SHIFTKEY_PASSPHRASE": "pw-for-test"}


class AccountCliCase(TempCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(cli, "STORE", self.store)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_cli(self, *argv, env=None):
        lines = []
        with mock.patch.dict(os.environ, env or {}):
            code = cli.run(list(argv), out=lines.append)
        return code, lines


class SaveTests(AccountCliCase):
    def test_save_makes_a_new_backup(self):
        code, lines = self.run_cli("save", "mine")
        self.assertEqual(code, 0, lines)
        self.assertTrue(self.store.exists("mine"))

    def test_save_again_updates_the_same_account(self):
        self.run_cli("save", "mine")
        code, lines = self.run_cli("save", "mine")
        self.assertEqual(code, 0, lines)

    def test_save_rejects_a_bad_name(self):
        code, lines = self.run_cli("save", "../x")
        self.assertEqual(code, 1, lines)
        self.assertEqual(self.store.names(), [])

    def test_save_without_a_login_fails(self):
        self.store.cli_runner = lambda args, inp=None: _support.Proc(0, "")
        code, lines = self.run_cli("save", "mine")
        self.assertEqual(code, 1, lines)
        self.assertFalse(self.store.exists("mine"))


class LoginTests(AccountCliCase):
    def test_login_then_saves_under_the_email_name(self):
        with mock.patch.object(cli, "_run_login", return_value=0) as run_login:
            code, lines = self.run_cli("login")
        self.assertEqual(code, 0, lines)
        run_login.assert_called_once_with()
        self.assertEqual(self.store.names(), [account_store.AccountStore.name_from_email(
            self.store.current_for_display()["email"])])

    def test_failed_login_saves_nothing(self):
        with mock.patch.object(cli, "_run_login", return_value=1):
            code, lines = self.run_cli("login")
        self.assertEqual(code, 1, lines)
        self.assertEqual(self.store.names(), [])
        self.assertIn("save <名字>", lines[-1])
        self.assertIn("kiro-cli logout", lines[-1])


class ExportEmptyTests(AccountCliCase):
    def test_export_with_no_accounts_fails_and_writes_nothing(self):
        path = os.path.join(self.tmp, "empty.skex")
        code, lines = self.run_cli("export", path, env=PASS)
        self.assertEqual(code, 1, lines)
        self.assertIn("没有可导出的账号", lines[-1])
        self.assertFalse(os.path.exists(path))


class CancelTests(AccountCliCase):
    def test_ctrl_c_at_the_passphrase_prompt_fails_with_cancelled(self):
        self.run_cli("save", "mine")
        path = os.path.join(self.tmp, "c.skex")
        with mock.patch("getpass.getpass", side_effect=KeyboardInterrupt):
            try:
                code, lines = self.run_cli("export", path)
            except KeyboardInterrupt:
                self.fail("Ctrl+C escaped run()")
        self.assertEqual(code, 1, lines)
        self.assertEqual(lines, ["失败：已取消"])
        self.assertFalse(os.path.exists(path))


class ExportImportTests(AccountCliCase):
    def setUp(self):
        super().setUp()
        self.run_cli("save", "mine")
        self.path = os.path.join(self.tmp, "out.skex")

    def other_store(self):
        root = os.path.join(self.tmp, "other-accounts")
        os.makedirs(root)
        return account_store.AccountStore(
            root=root, db_path=self.db, cli_path="/fake/kiro-cli",
            cli_runner=self.cli, keychain_runner=self.kc)

    def test_export_writes_a_private_file_and_import_reads_it_back(self):
        code, lines = self.run_cli("export", self.path, "mine", env=PASS)
        self.assertEqual(code, 0, lines)
        if os.name != "nt":
            self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        other = self.other_store()
        with mock.patch.object(cli, "STORE", other):
            code, lines = self.run_cli("import", self.path, env=PASS)
        self.assertEqual(code, 0, lines)
        self.assertEqual(other.names(), ["mine"])

    def test_export_expands_a_leading_tilde_like_import(self):
        env = dict(PASS, HOME=self.tmp, USERPROFILE=self.tmp)
        code, lines = self.run_cli("export", "~/home-out.skex", "mine", env=env)
        self.assertEqual(code, 0, lines)
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "home-out.skex")))
        code, lines = self.run_cli("import", "~/home-out.skex", env=env)
        self.assertEqual(code, 0, lines)

    def test_export_never_overwrites(self):
        self.run_cli("export", self.path, env=PASS)
        code, lines = self.run_cli("export", self.path, env=PASS)
        self.assertEqual(code, 1, lines)

    def test_export_unknown_name_fails_before_writing(self):
        code, lines = self.run_cli("export", self.path, "nobody", env=PASS)
        self.assertEqual(code, 1, lines)
        self.assertFalse(os.path.exists(self.path))

    def test_import_with_the_wrong_passphrase_fails(self):
        self.run_cli("export", self.path, env=PASS)
        other = self.other_store()
        with mock.patch.object(cli, "STORE", other):
            code, lines = self.run_cli("import", self.path,
                                       env={"SHIFTKEY_PASSPHRASE": "wrong"})
        self.assertEqual(code, 1, lines)
        self.assertEqual(other.names(), [])

    def test_import_missing_file_fails(self):
        code, lines = self.run_cli("import", os.path.join(self.tmp, "nope.skex"), env=PASS)
        self.assertEqual(code, 1, lines)

    def test_passphrase_is_asked_when_the_variable_is_not_set(self):
        with mock.patch.object(cli.getpass, "getpass", return_value="typed") as ask:
            code, lines = self.run_cli("export", self.path)
        self.assertEqual(code, 0, lines)
        self.assertEqual(ask.call_count, 2)

    def test_empty_passphrase_fails(self):
        code, lines = self.run_cli("export", self.path, env={"SHIFTKEY_PASSPHRASE": ""})
        self.assertEqual(code, 1, lines)


if __name__ == "__main__":
    unittest.main()
