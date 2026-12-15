"""命令行 rename：成功、重名、不存在、名字不合法，改名后 list 里当前格标记还在。"""
from __future__ import annotations

import unittest

import _support  # noqa: F401
import cli
import test_cli


class CliRenameTests(test_cli.CliCase):
    def run_cli(self, *argv):
        lines = []
        return cli.run(list(argv), out=lines.append), lines

    def test_rename_succeeds_and_list_shows_the_new_name(self):
        code, lines = self.run_cli("rename", "acct", "fresh")
        self.assertEqual(code, 0, lines)
        self.assertTrue(self.store.exists("fresh"))
        self.assertFalse(self.store.exists("acct"))
        _, listed = self.run_cli("list", "--cached")
        self.assertTrue(any(line.startswith("fresh\t") for line in listed), listed)
        self.assertFalse(any(line.startswith("acct\t") for line in listed), listed)

    def test_current_marker_survives_renaming_the_current_slot(self):
        code, lines = self.run_cli("rename", "other", "renamed")
        self.assertEqual(code, 0, lines)
        _, listed = self.run_cli("list", "--cached")
        row = [line for line in listed if line.startswith("renamed")]
        self.assertEqual(len(row), 1, listed)
        self.assertIn("当前", row[0])

    def test_taken_name_fails_and_changes_nothing(self):
        code, lines = self.run_cli("rename", "acct", "other")
        self.assertEqual(code, 1, lines)
        self.assertIn("失败", lines[-1])
        self.assertTrue(self.store.exists("acct"))
        self.assertTrue(self.store.exists("other"))

    def test_missing_account_fails(self):
        code, lines = self.run_cli("rename", "ghost", "fresh")
        self.assertEqual(code, 1, lines)
        self.assertFalse(self.store.exists("fresh"))

    def test_bad_names_fail(self):
        for old, new in (("../x", "fresh"), ("acct", "a/b"), ("acct", "")):
            code, lines = self.run_cli("rename", old, new)
            self.assertEqual(code, 1, (old, new, lines))
        self.assertTrue(self.store.exists("acct"))

    def test_wrong_argument_count_is_a_usage_error(self):
        for argv in (("rename",), ("rename", "acct"), ("rename", "a", "b", "c")):
            code, _ = self.run_cli(*argv)
            self.assertEqual(code, 2, argv)


if __name__ == "__main__":
    unittest.main()
