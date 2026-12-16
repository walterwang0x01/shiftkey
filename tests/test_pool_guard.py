"""pool_sync 守卫：0 个、1 个账号通过，2 个以上拒绝；只读不改账号。"""
from __future__ import annotations

import os
import unittest

import _support
from _support import TempCase

import i18n
import pool_guard


class PoolGuardTests(TempCase):
    def add(self, *names):
        for n in names:
            os.makedirs(os.path.join(self.root, n))

    def snapshot(self):
        return sorted((d, sorted(f)) for d, _s, f in os.walk(self.root))

    def test_zero_accounts_pass(self):
        self.assertEqual(pool_guard.check_single_account(self.store), (True, ""))

    def test_one_account_passes(self):
        self.add("a")
        self.assertEqual(pool_guard.check_single_account(self.store), (True, ""))

    def test_two_accounts_refused_with_both_command_names(self):
        self.add("a", "b")
        ok, why = pool_guard.check_single_account(self.store)
        self.assertFalse(ok)
        self.assertIn("sk export", why)
        self.assertIn("sk forget", why)
        self.assertIn("2", why)

    def test_refusal_text_in_english_too(self):
        self.add("a", "b", "c")
        i18n.set_ui_lang("en")
        self.addCleanup(i18n.set_ui_lang, "zh")
        ok, why = pool_guard.check_single_account(self.store)
        self.assertFalse(ok)
        self.assertIn("sk export", why)
        self.assertIn("sk forget", why)
        self.assertIn("3", why)

    def test_hidden_temp_dirs_do_not_count(self):
        self.add("a", ".relogin-old-b-xyz")
        self.assertTrue(pool_guard.check_single_account(self.store)[0])

    def test_guard_changes_nothing(self):
        self.add("a", "b")
        before = self.snapshot()
        pool_guard.check_single_account(self.store)
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
