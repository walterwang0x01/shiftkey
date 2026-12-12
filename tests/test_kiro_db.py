"""kiro-cli 数据库的读写：写回去的脚本原文、读回来的行、失败怎么表示。

数据和库都在临时目录里（TempCase 的守门把 ROOT 和 HOME 指过去），sqlite 是假的或者
真的 /usr/bin/sqlite3，不连任何真实服务。
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import threading
import time
import unittest
from unittest import mock

import _support
from _support import TempCase

import account_store
import kiro_db
from _support import read_kv, read_state


# 把备份整套写回库时发给 sqlite3 的两段脚本，逐字钉住。
# 这两段在 B1a 的所有步骤里都不许变一个字（备份就是 make_db 建的那份库）。
WRITE_KV_SCRIPT = (
    "BEGIN IMMEDIATE;\n"
    "DELETE FROM auth_kv;\n"
    "INSERT INTO auth_kv(key,value) VALUES('kirocli:odic:token', "
    "CAST(x'544F4B454E2D494E2D4442' AS TEXT));\n"
    "INSERT INTO auth_kv(key,value) VALUES('kirocli:odic:device-registration', "
    "CAST(x'4445565245472D494E2D4442' AS TEXT));\n"
    "INSERT INTO auth_kv(key,value) VALUES('kirocli:auth:last-forced-refresh-at', "
    "CAST(x'31373030303030303030' AS TEXT));\n"
    "COMMIT;"
)
WRITE_STATE_SCRIPT = (
    "BEGIN IMMEDIATE;\n"
    "INSERT INTO state(key,value) VALUES('api.codewhisperer.profile', "
    "CAST(x'61726E3A6177733A636F64657768697370657265723A65752D63656E7472616C2D313A3132"
    "333435363738393031323A70726F66696C652F414243444546313233343536' AS TEXT)) "
    "ON CONFLICT(key) DO UPDATE SET value=excluded.value;\n"
    "INSERT INTO state(key,value) VALUES('auth.idc.region', "
    "CAST(x'2275732D656173742D3122' AS TEXT)) "
    "ON CONFLICT(key) DO UPDATE SET value=excluded.value;\n"
    "INSERT INTO state(key,value) VALUES('auth.idc.start-url', "
    "CAST(x'68747470733A2F2F642D313233343536373839302E617773617070732E636F6D2F73746172"
    "742F' AS TEXT)) ON CONFLICT(key) DO UPDATE SET value=excluded.value;\n"
    "INSERT INTO state(key,value) VALUES('desktop.auth-watcher.logged-in', "
    "CAST(x'74727565' AS TEXT)) ON CONFLICT(key) DO UPDATE SET value=excluded.value;\n"
    "COMMIT;"
)


class Recorder:
    """记下发给 sqlite3 的整段脚本，再原样用真的 sqlite3 跑（替身，真执行）。"""

    def __init__(self):
        self.scripts = []

    def __call__(self, args, inp=None):
        self.scripts.append(inp or "")
        return subprocess.run(args, capture_output=True, text=True, input=inp)


class Proc:
    """假 runner 的返回值。"""

    def __init__(self, returncode=0, stdout=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = ""


class WriteScriptTests(TempCase):
    def test_writing_a_backup_back_sends_exactly_two_pinned_scripts(self):
        self.store.save_account("acct")
        subprocess.run(["sqlite3", self.db,
                        "UPDATE auth_kv SET value='zzz';"
                        "UPDATE state SET value='zzz';"], check=True)
        recorder = Recorder()
        self.store.sql_runner = recorder

        ok, msg = self.store.use_account("acct")

        self.assertTrue(ok, msg)
        writes = [s for s in recorder.scripts if "BEGIN IMMEDIATE" in s]
        self.assertEqual(len(writes), 2, recorder.scripts)
        self.assertEqual(writes[0], WRITE_KV_SCRIPT)
        self.assertEqual(writes[1], WRITE_STATE_SCRIPT)


class ReadRowsTests(TempCase):
    def test_db_rows_reads_the_three_kv_rows_and_the_four_state_keys(self):
        kv, st = self.store._db_rows()
        want_kv = sorted((k, v.encode("utf-8").hex().upper())
                         for k, v in _support.AUTH_KV_ROWS)
        want_st = sorted((k, v.encode("utf-8").hex().upper())
                         for k, v in _support.STATE_ROWS
                         if k in account_store.STATE_KEYS)
        self.assertEqual(sorted(kv), want_kv)
        self.assertEqual(sorted(st), want_st)
        self.assertEqual(len(kv), 3)
        self.assertEqual(len(st), 4)

    def test_a_bad_key_and_a_key_outside_the_list_are_dropped(self):
        subprocess.run(["sqlite3", self.db,
                        "INSERT INTO auth_kv VALUES ('bad key', 'x');"
                        "INSERT INTO state VALUES ('other.key', 'y');"], check=True)

        kv, st = self.store._db_rows()

        self.assertNotIn("bad key", [k for k, _v in kv])
        self.assertEqual(len(kv), 3)
        self.assertNotIn("other.key", [k for k, _v in st])
        self.assertEqual(len(st), 4)


class SqliteConventionTests(TempCase):
    def test_a_runner_that_raises_gives_an_empty_string(self):
        def boom(args, inp=None):
            raise RuntimeError("no sqlite here")

        self.store.sql_runner = boom
        self.assertEqual(self.store._sqlite("SELECT 1;"), "")

    def test_stdout_comes_back_even_when_the_exit_code_is_not_zero(self):
        self.store.sql_runner = lambda args, inp=None: Proc(1, "line one\nline two\n")
        self.assertEqual(self.store._sqlite("SELECT 1;"), "line one\nline two\n")
        self.store.sql_runner = lambda args, inp=None: Proc(0, "fine\n")
        self.assertEqual(self.store._sqlite("SELECT 1;"), "fine\n")


class SqliteArgsTests(TempCase):
    def test_sqlite_passes_the_store_values_to_kiro_db_run(self):
        self.store.timeout = 7
        self.store.sqlite_bin = "x-sqlite"
        sentinel = object()
        self.store.sql_runner = sentinel

        with mock.patch.object(account_store.kiro_db, "run",
                               return_value=(True, "")) as run:
            self.store._sqlite("SELECT 1;")

        self.assertEqual(run.call_count, 1)
        kwargs = run.call_args.kwargs
        self.assertEqual(kwargs.get("timeout"), 7)
        self.assertEqual(kwargs.get("sqlite_bin"), "x-sqlite")
        self.assertIs(kwargs.get("runner"), sentinel)


class LoginTableReadyTests(TempCase):
    """库在不在、查得到查不到，是三种结果：有表、没有表、查不了。"""

    def test_a_missing_file_is_false_not_none(self):
        path = os.path.join(self.tmp, "not-there.sqlite3")
        self.assertIs(kiro_db.login_table_ready(self.store._sqlite_ok, path), False)

    def test_a_database_without_the_table_is_false(self):
        path = os.path.join(self.tmp, "state-only.sqlite3")
        subprocess.run(["sqlite3", path,
                        "CREATE TABLE state (key TEXT PRIMARY KEY, value BLOB);"], check=True)
        self.assertIs(kiro_db.login_table_ready(self.store._sqlite_ok, path), False)

    def test_a_query_that_fails_is_none(self):
        def broken(script, path):
            return False, ""

        self.assertIsNone(kiro_db.login_table_ready(broken, self.db))

    def test_a_real_database_with_the_table_is_true(self):
        self.assertIs(kiro_db.login_table_ready(self.store._sqlite_ok, self.db), True)


class BackupStateRowsTests(unittest.TestCase):
    """备份 state.tsv 的筛选：只留身份键，同键只留最后一行。"""

    def test_a_repeated_key_keeps_the_last_value_in_first_position(self):
        text = ("api.codewhisperer.profile\thex:aa\n"
                "auth.idc.region\thex:11\n"
                "api.codewhisperer.profile\thex:bb\n"
                "auth.idc.region\thex:22\n")
        self.assertEqual(kiro_db.backup_state_rows(text, account_store.STATE_KEYS),
                         [("api.codewhisperer.profile", "bb"), ("auth.idc.region", "22")])


PY_ONLY = "no-such-sqlite3-xyz"


class TwoPathsTests(TempCase):
    """命令和 Python 两条路：同一个起始库，同样的脚本，输出和库都要一样。"""

    def setUp(self):
        super().setUp()
        # 目录名带空格和 #：路径必须编码好才能当 URI 用
        self.dir = os.path.join(self.tmp, "dir with space #1")
        os.makedirs(self.dir)
        self.cmd_db = os.path.join(self.dir, "cmd.sqlite3")
        self.py_db = os.path.join(self.dir, "py.sqlite3")
        shutil.copyfile(self.db, self.cmd_db)
        shutil.copyfile(self.db, self.py_db)

    def both(self, script):
        return (kiro_db.run(script, self.cmd_db, sqlite_bin="sqlite3"),
                kiro_db.run(script, self.py_db, sqlite_bin=PY_ONLY))

    def same(self, script):
        cmd, py = self.both(script)
        self.assertEqual(cmd, py, script)
        return cmd

    def test_the_two_paths_give_the_same_output(self):
        self.same("SELECT key, hex(value) FROM auth_kv;")
        self.same("SELECT key, hex(value) FROM state WHERE key IN "
                  "('auth.idc.region','api.codewhisperer.profile');")
        wrote = self.same(
            "BEGIN IMMEDIATE;\n"
            "DELETE FROM auth_kv;\n"
            "INSERT INTO auth_kv(key,value) VALUES('k1', CAST(x'4142' AS TEXT));\n"
            "INSERT INTO auth_kv(key,value) VALUES('k2', CAST(x'4344' AS TEXT));\n"
            "COMMIT;")
        self.assertTrue(wrote[0], wrote)
        changes = self.same(
            "BEGIN IMMEDIATE;\n"
            "UPDATE auth_kv SET value=CAST(x'5A5A' AS TEXT) WHERE key='k1';\n"
            "SELECT changes();\n"
            "COMMIT;")
        self.assertEqual(changes[1], "1\n", changes)
        self.assertEqual(self.same("SELECT NULL;"), (True, "\n"))
        self.assertEqual(read_kv(self.cmd_db), read_kv(self.py_db))
        self.assertEqual(read_state(self.cmd_db), read_state(self.py_db))

    def test_a_failure_in_the_middle_looks_the_same_and_rolls_back(self):
        script = ("BEGIN IMMEDIATE;\n"
                  "SELECT count(*) FROM auth_kv;\n"
                  "DELETE FROM auth_kv;\n"
                  "INSERT INTO no_such_table VALUES(1);\n"
                  "COMMIT;")
        cmd, py = self.both(script)
        self.assertFalse(cmd[0], cmd)
        self.assertFalse(py[0], py)
        self.assertEqual(cmd[1], py[1])
        self.assertNotEqual(py[1].strip(), "")
        for db in (self.cmd_db, self.py_db):
            rows = read_kv(db)
            self.assertEqual(len(rows), len(_support.AUTH_KV_ROWS), db)

    def test_a_missing_database_is_not_created(self):
        path = os.path.join(self.dir, "not-there.sqlite3")
        self.assertEqual(kiro_db.run("SELECT 1;", path, sqlite_bin=PY_ONLY), (False, ""))
        self.assertFalse(os.path.exists(path))

    def test_it_waits_for_a_lock_and_gives_up_after_busy_ms(self):
        holder = sqlite3.connect(self.py_db, isolation_level=None, check_same_thread=False)
        self.addCleanup(holder.close)
        holder.execute("BEGIN IMMEDIATE;")

        write = ("BEGIN IMMEDIATE;\n"
                 "INSERT INTO auth_kv(key,value) VALUES('k1', CAST(x'4142' AS TEXT));\n"
                 "COMMIT;")
        started = time.monotonic()
        self.assertFalse(kiro_db.run(write, self.py_db, sqlite_bin=PY_ONLY, busy_ms=100)[0])
        self.assertLess(time.monotonic() - started, 3.0)
        self.assertNotIn("k1", read_kv(self.py_db))

        holder.execute("ROLLBACK;")
        holder.execute("BEGIN IMMEDIATE;")
        timer = threading.Timer(0.3, holder.execute, args=("COMMIT;",))
        timer.start()
        self.addCleanup(timer.cancel)
        started = time.monotonic()
        ok, out = kiro_db.run(write, self.py_db, sqlite_bin=PY_ONLY, busy_ms=3000)
        waited = time.monotonic() - started
        timer.join(5)
        self.assertTrue(ok, out)
        self.assertGreaterEqual(waited, 0.2)
        self.assertIn("k1", read_kv(self.py_db))

    def test_the_last_statement_runs_without_a_semicolon(self):
        script = ("BEGIN IMMEDIATE;\n"
                  "DELETE FROM auth_kv;\n"
                  "INSERT INTO auth_kv(key,value) VALUES('k1', CAST(x'4142' AS TEXT));\n"
                  "COMMIT")
        cmd, py = self.both(script)
        self.assertEqual(cmd, py)
        self.assertTrue(py[0], py)
        for db in (self.cmd_db, self.py_db):
            self.assertEqual(sorted(read_kv(db)), ["k1"], db)


class PythonPathFailuresTests(TempCase):
    """Python 这条路和命令一样：失败就返回 (False, "")，不把异常抛给调用方。"""

    def test_a_path_with_a_null_byte_fails_instead_of_raising(self):
        self.assertEqual(kiro_db.run("SELECT 1;", self.db + "\0x", sqlite_bin=PY_ONLY),
                         (False, ""))

    def test_a_sqlite_warning_fails_instead_of_raising(self):
        before = read_kv(self.db)
        with mock.patch.object(kiro_db, "_statement_text",
                               side_effect=sqlite3.Warning("x")):
            self.assertEqual(
                kiro_db.run("DELETE FROM auth_kv;", self.db, sqlite_bin=PY_ONLY), (False, ""))
        self.assertEqual(read_kv(self.db), before)

    def test_an_os_error_fails_instead_of_raising(self):
        before = read_kv(self.db)
        with mock.patch.object(kiro_db, "_statement_text", side_effect=OSError("x")):
            self.assertEqual(
                kiro_db.run("DELETE FROM auth_kv;", self.db, sqlite_bin=PY_ONLY), (False, ""))
        self.assertEqual(read_kv(self.db), before)


class CommandPathTests(TempCase):
    def test_ok_follows_the_exit_code_of_the_fake_runner(self):
        self.assertEqual(kiro_db.run("SELECT 1;", self.db, runner=lambda a, s: Proc(0, "x\n")),
                         (True, "x\n"))
        self.assertEqual(kiro_db.run("SELECT 1;", self.db, runner=lambda a, s: Proc(1, "")),
                         (False, ""))

        def boom(args, script):
            raise RuntimeError("no sqlite here")

        self.assertEqual(kiro_db.run("SELECT 1;", self.db, runner=boom), (False, ""))

    def test_sqlite_ok_reports_the_failure_and_sqlite_only_the_text(self):
        self.store.sql_runner = lambda args, inp=None: Proc(1, "half\n")
        self.assertEqual(self.store._sqlite_ok("SELECT 1;"), (False, "half\n"))
        self.assertEqual(self.store._sqlite("SELECT 1;"), "half\n")

    def test_mac_takes_the_command_path(self):
        with mock.patch.object(kiro_db.sqlite3, "connect",
                               side_effect=AssertionError("Mac 上不许走 Python 这条路")):
            ok, out = kiro_db.run("SELECT key, hex(value) FROM auth_kv;", self.db,
                                  sqlite_bin="sqlite3")
        self.assertTrue(ok)
        self.assertEqual(len(out.splitlines()), len(_support.AUTH_KV_ROWS))

    def test_the_whole_store_works_without_the_command(self):
        want_fp = self.store.login_fingerprint()
        want_kv, want_st = self.store._db_rows()
        self.assertNotEqual(want_fp, "")
        self.store.sqlite_bin = PY_ONLY
        self.assertEqual(self.store.login_fingerprint(), want_fp)
        kv, st = self.store._db_rows()
        self.assertEqual(sorted(kv), sorted(want_kv))
        self.assertEqual(sorted(st), sorted(want_st))


if __name__ == "__main__":
    unittest.main()