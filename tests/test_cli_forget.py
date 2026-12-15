"""命令行 forget：没确认不删、--yes 才删、终端里输入 y 才删、不存在和坏名字失败、不删别的账号。"""
from __future__ import annotations

import unittest
from unittest import mock

import _support  # noqa: F401
import cli
import test_cli


class CliForgetTests(test_cli.CliCase):
    def run_cli(self, *argv):
        lines = []
        return cli.run(list(argv), out=lines.append), lines

    def tty(self, answer):
        """假装接着终端，用户输入 answer。"""
        stdin = mock.Mock()
        stdin.isatty.return_value = True
        return mock.patch.multiple(cli.sys, stdin=stdin), mock.patch("builtins.input", return_value=answer)

    def test_without_yes_and_without_a_terminal_nothing_is_deleted(self):
        code, lines = self.run_cli("forget", "acct")
        self.assertEqual(code, 1, lines)
        self.assertIn("没有删除", lines[-1])
        self.assertTrue(self.store.exists("acct"))

    def test_yes_deletes_only_that_account(self):
        code, lines = self.run_cli("forget", "acct", "--yes")
        self.assertEqual(code, 0, lines)
        self.assertFalse(self.store.exists("acct"))
        self.assertTrue(self.store.exists("other"))
        _, listed = self.run_cli("list", "--cached")
        self.assertFalse(any(line.startswith("acct\t") for line in listed), listed)
        self.assertTrue(any(line.startswith("other") for line in listed), listed)

    def test_yes_may_come_first(self):
        code, lines = self.run_cli("forget", "--yes", "acct")
        self.assertEqual(code, 0, lines)
        self.assertFalse(self.store.exists("acct"))

    def test_typing_y_in_a_terminal_deletes(self):
        a, b = self.tty("y")
        with a, b:
            code, lines = self.run_cli("forget", "acct")
        self.assertEqual(code, 0, lines)
        self.assertFalse(self.store.exists("acct"))

    def test_typing_anything_else_in_a_terminal_keeps_it(self):
        a, b = self.tty("n")
        with a, b:
            code, lines = self.run_cli("forget", "acct")
        self.assertEqual(code, 1, lines)
        self.assertTrue(self.store.exists("acct"))

    def test_the_current_account_can_be_deleted_like_on_the_web(self):
        code, lines = self.run_cli("forget", "other", "--yes")
        self.assertEqual(code, 0, lines)
        self.assertFalse(self.store.exists("other"))
        self.assertTrue(self.store.exists("acct"))

    def test_missing_and_bad_names_fail(self):
        for name in ("ghost", "../x"):
            code, lines = self.run_cli("forget", name, "--yes")
            self.assertEqual(code, 1, (name, lines))
        self.assertTrue(self.store.exists("acct"))
        self.assertTrue(self.store.exists("other"))

    def test_wrong_arguments_are_a_usage_error(self):
        for argv in (("forget",), ("forget", "--yes"), ("forget", "a", "b"), ("forget", "a", "--no")):
            code, _ = self.run_cli(*argv)
            self.assertEqual(code, 2, argv)


if __name__ == "__main__":
    unittest.main()
