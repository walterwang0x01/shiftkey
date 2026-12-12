"""切换写完要核对：库不在、写库失败、写完对不上，都不能说「已切换」。

库和数据都在临时目录里（TempCase 的守门把 ROOT 和 HOME 指过去），钥匙串是假的，
sqlite3 用真的 /usr/bin/sqlite3（除了故意让它失败的那几条）。
"""
from __future__ import annotations

import os
import subprocess
import unittest
from unittest import mock

import _support
from _support import Proc, TempCase, read_kv, read_state

import i18n


def real_sql(args, script):
    """照原样用真的 sqlite3 跑。"""
    return subprocess.run(args, capture_output=True, text=True, input=script)


def messy(store_db):
    """把库里的值全弄乱：和备份对不上。"""
    subprocess.run(["sqlite3", store_db,
                    "UPDATE auth_kv SET value='zzz';"
                    "UPDATE state SET value='zzz';"], check=True)


NOT_APPLIED = i18n.t("account_store.switch_not_applied", name="acct")
DB_MISSING = i18n.t("account_store.db_missing")


class VerifyCase(TempCase):
    """存一份 acct 的备份，再把库弄乱（要弄的那条自己调）。"""

    def backup(self, name="acct"):
        ok, msg = self.store.save_account(name)
        self.assertTrue(ok, msg)

    def expect_not_applied(self, ok, msg):
        self.assertFalse(ok, msg)
        self.assertEqual(msg, NOT_APPLIED)


class NormalTests(VerifyCase):
    def test_a_normal_switch_still_succeeds(self):
        self.backup()
        want_kv, want_st = read_kv(self.db), read_state(self.db)
        messy(self.db)

        ok, msg = self.store.use_account("acct")

        self.assertTrue(ok, msg)
        self.assertEqual(read_kv(self.db), want_kv)
        self.assertEqual(read_state(self.db), want_st)


class WriteSignalTests(VerifyCase):
    def test_a_failed_write_is_reported_even_when_the_database_already_matches(self):
        """库本来就和备份一样：只有「命令失败」这个信号能让结果变成失败。"""
        self.backup()

        def failing(args, script):
            if "DELETE FROM auth_kv" in script:
                return Proc(1, "")
            return real_sql(args, script)

        self.store.sql_runner = failing
        self.expect_not_applied(*self.store.use_account("acct"))

    def test_a_write_that_pretends_to_work_is_caught_by_the_read_back(self):
        """库被弄乱了，假 sqlite3 说成功却什么都没做：只有读回核对能抓到。"""
        self.backup()
        messy(self.db)

        def pretending(args, script):
            if "DELETE FROM auth_kv" in script:
                return Proc(0, "")
            return real_sql(args, script)

        self.store.sql_runner = pretending
        self.expect_not_applied(*self.store.use_account("acct"))

    def test_a_failed_state_write_is_caught_by_the_state_check(self):
        self.backup()
        want_kv = read_kv(self.db)
        messy(self.db)

        def state_fails(args, script):
            if "INSERT INTO state" in script:
                return Proc(0, "")
            return real_sql(args, script)

        self.store.sql_runner = state_fails
        ok, msg = self.store.use_account("acct")

        self.expect_not_applied(ok, msg)
        # auth_kv 已经写回去了：能变红只可能是 state 那一半的核对
        self.assertEqual(read_kv(self.db), want_kv)


class MissingTableTests(VerifyCase):
    def test_a_missing_database_is_reported_before_the_keychain_is_touched(self):
        self.backup()
        self.store.db_path = os.path.join(self.tmp, "not-there.sqlite3")
        self.kc.writes.clear()

        ok, msg = self.store.use_account("acct")

        self.assertFalse(ok, msg)
        self.assertEqual(msg, DB_MISSING)
        self.assertEqual(self.kc.writes, [])
        self.assertFalse(os.path.exists(self.store.db_path))

    def test_a_database_without_the_login_table_is_reported_too(self):
        self.backup()
        path = os.path.join(self.tmp, "state-only.sqlite3")
        subprocess.run(["sqlite3", path,
                        "CREATE TABLE state (key TEXT PRIMARY KEY, value BLOB);"], check=True)
        self.store.db_path = path
        self.kc.writes.clear()

        ok, msg = self.store.use_account("acct")

        self.assertFalse(ok, msg)
        self.assertEqual(msg, DB_MISSING)
        self.assertEqual(self.kc.writes, [])


class EmptyBackupTests(VerifyCase):
    """备份里一行合格的登录都没有：不能把库清空还说「已切换」。"""

    def test_an_empty_auth_kv_backup_does_not_wipe_the_database(self):
        self.backup()
        path = os.path.join(self.store.acct_dir("acct"), "auth_kv.tsv")
        with open(path, "w", encoding="utf-8") as f:
            f.write("")
        scripts = []

        def recording(args, script):
            scripts.append(script)
            return real_sql(args, script)

        self.store.sql_runner = recording

        ok, msg = self.store.use_account("acct")

        self.expect_not_applied(ok, msg)
        self.assertEqual(len(read_kv(self.db)), 3)
        self.assertFalse([s for s in scripts if "DELETE FROM auth_kv" in s], scripts)


class LockedDatabaseTests(VerifyCase):
    """库文件在、可是查不了（被锁、超时）：说的是「没切成」，不是「找不到数据库」。"""

    def test_a_locked_database_is_not_reported_as_missing(self):
        self.backup()
        self.kc.writes.clear()

        def locked(args, script):
            if "sqlite_master" in script:
                return Proc(1, "")
            return real_sql(args, script)

        self.store.sql_runner = locked

        ok, msg = self.store.use_account("acct")

        self.expect_not_applied(ok, msg)
        self.assertNotEqual(msg, DB_MISSING)
        self.assertEqual(self.kc.writes, [])


class RepeatedStateKeyTests(VerifyCase):
    """备份的 state.tsv 里同一个键写了两遍：后写的那一行赢。"""

    def test_the_last_row_of_a_repeated_state_key_wins(self):
        self.backup()
        path = os.path.join(self.store.acct_dir("acct"), "state.tsv")
        first = "22" + "65752D63656E7472616C2D3122"
        second = "22" + "75732D656173742D3122"
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"auth.idc.region\thex:{first}\n"
                    f"auth.idc.region\thex:{second}\n")
        subprocess.run(["sqlite3", self.db,
                        "UPDATE state SET value='zzz' WHERE key='auth.idc.region';"], check=True)

        ok, msg = self.store.use_account("acct")

        self.assertTrue(ok, msg)
        self.assertEqual(read_state(self.db)["auth.idc.region"], second.upper())


class CompareRulesTests(VerifyCase):
    def test_extra_state_keys_in_the_database_are_not_a_mismatch(self):
        self.backup()
        path = os.path.join(self.store.acct_dir("acct"), "state.tsv")
        with open(path, "w", encoding="utf-8") as f:
            f.write("auth.idc.region\thex:2275732D656173742D3122\n")
        self.assertEqual(len(read_state(self.db)), 4)

        ok, msg = self.store.use_account("acct")

        self.assertTrue(ok, msg)

    def test_lower_case_hex_in_the_backup_is_not_a_mismatch(self):
        self.backup()
        path = os.path.join(self.store.acct_dir("acct"), "auth_kv.tsv")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        lowered = "".join(
            line.split("\t")[0] + "\t" + line.split("\t")[1].lower() + "\n"
            for line in text.splitlines() if "\t" in line)
        self.assertNotEqual(lowered, text)
        with open(path, "w", encoding="utf-8") as f:
            f.write(lowered)

        ok, msg = self.store.use_account("acct")

        self.assertTrue(ok, msg)

    def test_an_unreadable_backup_auth_kv_is_not_applied(self):
        self.backup()
        before_kv, before_st = read_kv(self.db), read_state(self.db)
        real = self.store._read_backup_file

        def broken(d, name):
            if name == "auth_kv.tsv":
                return None, "missing"
            return real(d, name)

        with mock.patch.object(self.store, "_read_backup_file", side_effect=broken):
            ok, msg = self.store.use_account("acct")

        self.expect_not_applied(ok, msg)
        self.assertEqual(read_kv(self.db), before_kv)
        self.assertEqual(read_state(self.db), before_st)


if __name__ == "__main__":
    unittest.main()