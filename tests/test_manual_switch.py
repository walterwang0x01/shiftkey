"""手动切换那一层：切完核对，没生效就照留底换回（B1a 从 server.py 搬出来的部分）。"""
from __future__ import annotations

import subprocess
import unittest
from unittest import mock

import _support  # noqa: F401
from _support import EU_ARN, ServerCase, TempCase, read_kv, whoami_text

import manual_switch
import server
import switch_check
from test_switch_check import FailSecondRewrite


IDLE = {"busy": False, "reason": "", "sessions": []}


class CheckedSwitchTests(TempCase):
    def mess_up_db(self):
        """把库里的登录弄乱：真的写回去了才看得出和备份一样。"""
        subprocess.run(["sqlite3", self.db,
                        "UPDATE auth_kv SET value='zzz';"
                        "UPDATE state SET value='zzz';"], check=True)

    def test_switch_that_takes_returns_true(self):
        self.store.save_account("acct")
        before_kv = read_kv(self.db)
        self.mess_up_db()
        ok, msg, reverted = manual_switch.use_account_checked(self.store, "acct")
        self.assertTrue(ok, msg)
        self.assertFalse(reverted)
        self.assertEqual(read_kv(self.db), before_kv)

    def test_nothing_written_is_not_reverted(self):
        self.store.save_account("acct")
        before_kv = read_kv(self.db)
        self.mess_up_db()
        messy = read_kv(self.db)
        self.assertNotEqual(messy, before_kv)
        self.kc.fail_write = True
        ok, msg, reverted = manual_switch.use_account_checked(self.store, "acct")
        self.assertFalse(ok)
        self.assertFalse(reverted)
        self.assertEqual(read_kv(self.db), messy)   # 什么都没写进去，库一直是原样

    def test_wrong_login_is_reverted(self):
        # 备份里是另一个账号的邮箱；假 kiro-cli 永远回 test.user@example.com
        self.store.save_account("acct", whoami_text=whoami_text("other.person@example.com", EU_ARN))
        self.mess_up_db()
        before = read_kv(self.db)
        ok, msg, reverted = manual_switch.use_account_checked(self.store, "acct")
        self.assertFalse(ok)
        self.assertTrue(reverted)
        self.assertEqual(msg.kind, switch_check.REVERTED)
        self.assertEqual(read_kv(self.db), before)

    def test_a_revert_that_fails_is_named_in_the_message(self):
        self.store.save_account("acct", whoami_text=whoami_text("other.person@example.com", EU_ARN))
        self.mess_up_db()
        self.store.sql_runner = FailSecondRewrite()
        ok, msg, reverted = manual_switch.use_account_checked(self.store, "acct")
        self.assertFalse(ok)
        self.assertFalse(reverted)
        self.assertEqual(msg.kind, switch_check.REVERT_FAILED)

    def test_no_snapshot_means_no_restore_attempt(self):
        self.store.save_account("acct", whoami_text=whoami_text("other.person@example.com", EU_ARN))
        self.mess_up_db()
        with mock.patch.object(switch_check, "take", return_value=None), \
                mock.patch.object(switch_check, "restore", return_value=(True, "")) as restore:
            ok, why, reverted = manual_switch.use_account_checked(self.store, "acct")
        self.assertFalse(ok)
        self.assertFalse(reverted)
        self.assertTrue(why)
        self.assertEqual(restore.call_count, 0)

    def test_a_failed_switch_without_a_snapshot_is_not_reverted(self):
        """没有留底、use_account 自己就失败了：原样返回它的说明，不去换回。"""
        self.store.save_account("acct")
        with mock.patch.object(switch_check, "take", return_value=None), \
                mock.patch.object(self.store, "use_account", return_value=(False, "x")), \
                mock.patch.object(switch_check, "restore",
                                  return_value=(False, "")) as restore:
            ok, msg, reverted = manual_switch.use_account_checked(self.store, "acct")
        self.assertFalse(ok)
        self.assertFalse(reverted)
        self.assertEqual(msg, "x")
        restore.assert_not_called()


class RouteTests(ServerCase):
    def setUp(self):
        super().setUp()
        self.store.save_account("acct")

    def test_use_route_goes_through_manual_switch(self):
        patched = mock.patch.object(manual_switch, "use_account_checked",
                                    return_value=(True, "m", False)).start()
        self.addCleanup(mock.patch.stopall)
        with mock.patch.object(server, "RUNNING_CHECK", return_value=IDLE):
            status, body = self.post("/api/use", {"name": "acct"})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        self.assertEqual(patched.call_count, 1)
        args, _kwargs = patched.call_args
        self.assertEqual(args[0], server.store())
        self.assertEqual(args[1], "acct")


class ServerKeepsNoSwitchTests(unittest.TestCase):
    def test_functions_moved_out(self):
        self.assertFalse(hasattr(server, "use_account_checked"))
        self.assertFalse(hasattr(server, "login_taken"))


if __name__ == "__main__":
    unittest.main()