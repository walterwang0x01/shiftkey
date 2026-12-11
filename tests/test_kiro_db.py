"""kiro-cli 数据库的读写：写回去的脚本原文、读回来的行、失败怎么表示。

数据和库都在临时目录里（TempCase 的守门把 ROOT 和 HOME 指过去），sqlite 是假的或者
真的 /usr/bin/sqlite3，不连任何真实服务。
"""
from __future__ import annotations

import os
import subprocess
import unittest
from unittest import mock

import _support
from _support import TempCase

import account_store
import kiro_db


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


if __name__ == "__main__":
    unittest.main()