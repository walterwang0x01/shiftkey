"""移出后恢复：已移出的号用同一个号重新登录，落回原来那一行，回到可借，历史和标签保留；
登录的不是这个号就不覆盖、不入池（重新登录也一样防登错号）；恢复记一条 account_restore 审计。"""
import json
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_web_src as W
import test_poolsvc_kiro_login as TK
from poolsvc import db


class RestoreTest(TK.LoginCase):
    def setUp(self):
        super().setUp()
        self.to_ready()
        st, js, _ = self.call("confirm", {})
        self.aid = js["account_id"]
        now = self.clock.now()
        self.conn.execute("UPDATE accounts SET tags=? WHERE id=?", (json.dumps(["team_a"]), self.aid))
        self.conn.execute("UPDATE accounts SET recover_fail_n=3, recover_fail_why='invalid_grant' WHERE id=?", (self.aid,))
        db.wipe_account_token(self.conn, self.aid, now=now)          # 移出号池
        self.assertTrue(db.account_removed(self.conn, self.aid))
        self.aws.pending = 1

    def row(self):
        return self.conn.execute("SELECT alias, status, tags, recover_fail_n FROM accounts WHERE id=?", (self.aid,)).fetchone()

    def audits(self, action):
        return self.conn.execute("SELECT actor, target, after FROM audit WHERE action=? ORDER BY id", (action,)).fetchall()

    def test_same_account_login_restores_the_old_row(self):
        self.to_ready()
        st, js, _ = self.call("confirm", {"alias": "Dev.User", "expect_account_id": self.aid})
        self.assertEqual((st, js["account_id"], js["result"]), (200, self.aid, "updated"))
        self.assertFalse(db.account_removed(self.conn, self.aid))
        alias, status, tags, fail_n = self.row()
        self.assertEqual((alias, status, json.loads(tags), fail_n), ("Dev.User", "available", ["team_a"], 0))
        self.assertTrue(json.loads(db.read_account_token(self.conn, self.key, self.aid)))     # 新令牌已入库
        self.assertEqual([(r[0], r[1]) for r in self.audits("account_restore")], [("pa", self.aid)])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0], 1)

    def test_restore_does_not_ask_to_overwrite(self):
        self.to_ready()
        st, js, _ = self.call("confirm", {"expect_account_id": self.aid})
        self.assertEqual(st, 200, js)

    def test_other_account_login_is_refused_and_nothing_changes(self):
        self.to_ready()
        st, js, raw = self.call("confirm", {"expect_account_id": "acct-someone-else"})
        self.assertEqual((st, js["code"]), (409, "account_mismatch"))
        self.assertNotIn("example.com", raw)
        self.assertTrue(db.account_removed(self.conn, self.aid))
        self.assertEqual(self.audits("account_restore"), [])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0], 1)

    def test_bad_expect_is_400(self):
        self.to_ready()
        st, js, _ = self.call("confirm", {"expect_account_id": 7})
        self.assertEqual(st, 400)

    def test_relogin_of_a_live_account_writes_no_restore_audit(self):
        self.to_ready()
        self.call("confirm", {"expect_account_id": self.aid})
        self.aws.pending = 1
        self.to_ready()
        st, js, _ = self.call("confirm", {"expect_account_id": self.aid})
        self.assertEqual(st, 200, js)
        self.assertEqual(len(self.audits("account_restore")), 1)


class RestorePageTest(unittest.TestCase):
    def setUp(self):
        self.accounts, self.modal = W.page("Accounts"), W.src("components/AddAccount.jsx")

    def test_removed_rows_have_a_restore_item(self):
        self.assertIn("{ key: 'restore', icon: <RollbackOutlined />, label: t('恢复', 'Restore') }", self.accounts)
        self.assertIn("if (key === 'restore') setRestore(a);", self.accounts)
        self.assertIn("<AddAccountModal open={!!restore} restore={restore}", self.accounts)

    def test_modal_sends_the_expected_account(self):
        self.assertIn("const target = restore || relogin;", self.modal)
        self.assertIn("expect_account_id: target ? target.account_id : undefined", self.modal)
        self.assertIn("t('恢复 ', 'Restore ')", self.modal)


if __name__ == "__main__":
    unittest.main()
