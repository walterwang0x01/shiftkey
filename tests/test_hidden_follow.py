"""改名和删除备份后，hidden（按账号名存）要跟上：命令行和网页走同一个函数。"""
from __future__ import annotations

import os
import unittest

import _support
from _support import ServerCase

import cli
import server
import settings
import test_cli


class CliHiddenFollowTests(test_cli.CliCase):
    def run_cli(self, *argv):
        lines = []
        return cli.run(list(argv), out=lines.append), lines

    def test_rename_keeps_the_account_hidden_under_the_new_name(self):
        settings.save({"hidden": ["acct", "other"]}, self.tmp)
        code, lines = self.run_cli("rename", "acct", "fresh")
        self.assertEqual(code, 0, lines)
        self.assertEqual(settings.load(self.tmp)["hidden"], ["fresh", "other"])

    def test_rename_of_a_visible_account_leaves_hidden_alone(self):
        settings.save({"hidden": ["other"]}, self.tmp)
        self.run_cli("rename", "acct", "fresh")
        self.assertEqual(settings.load(self.tmp)["hidden"], ["other"])

    def test_failed_rename_leaves_hidden_alone(self):
        settings.save({"hidden": ["acct"]}, self.tmp)
        code, _ = self.run_cli("rename", "acct", "other")
        self.assertEqual(code, 1)
        self.assertEqual(settings.load(self.tmp)["hidden"], ["acct"])

    def test_forget_drops_the_name_from_hidden(self):
        settings.save({"hidden": ["acct", "other"]}, self.tmp)
        code, lines = self.run_cli("forget", "acct", "--yes")
        self.assertEqual(code, 0, lines)
        self.assertEqual(settings.load(self.tmp)["hidden"], ["other"])

    def test_forget_without_yes_keeps_hidden(self):
        settings.save({"hidden": ["acct"]}, self.tmp)
        self.run_cli("forget", "acct")
        self.assertEqual(settings.load(self.tmp)["hidden"], ["acct"])

    def test_dot_names_are_refused_and_nothing_moves(self):
        os.makedirs(self.store.acct_dir(".tmp-xx"))
        for argv in (("rename", ".tmp-xx", "fresh"), ("forget", ".tmp-xx", "--yes"),
                     ("rename", "acct", ".tmp-yy")):
            code, lines = self.run_cli(*argv)
            self.assertEqual(code, 1, (argv, lines))
        self.assertTrue(os.path.isdir(self.store.acct_dir(".tmp-xx")))
        self.assertTrue(self.store.exists("acct"))
        self.assertFalse(self.store.exists("fresh"))


class WebHiddenFollowTests(ServerCase):
    def setUp(self):
        super().setUp()
        self.store.save_account("work")
        self.root = server.pool_state_instance().root

    def hidden(self):
        return settings.load(self.root)["hidden"]

    def test_rename_route_moves_the_hidden_name(self):
        settings.save({"hidden": ["work"]}, self.root)
        status, body = self.post("/api/rename", {"name": "work", "new_name": "office"})
        self.assertEqual(status, 200, body)
        self.assertEqual(self.hidden(), ["office"])

    def test_remove_route_drops_the_hidden_name(self):
        settings.save({"hidden": ["work"]}, self.root)
        status, body = self.post("/api/remove", {"name": "work"})
        self.assertEqual(status, 200, body)
        self.assertEqual(self.hidden(), [])

    def test_failed_rename_keeps_hidden(self):
        self.store.save_account("home")
        settings.save({"hidden": ["work"]}, self.root)
        status, _ = self.post("/api/rename", {"name": "work", "new_name": "home"})
        self.assertEqual(status, 400)
        self.assertEqual(self.hidden(), ["work"])


if __name__ == "__main__":
    unittest.main()
