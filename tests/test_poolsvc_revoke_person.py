"""E：网页「吊销此人」、移出即删令牌。"""
import base64
import json
import unittest

import _support  # noqa: F401  整进程防护
import test_poolsvc_admin as A
from poolsvc import crypto, db, routes_accounts


class RevokePersonTest(A.AdminCase):
    def setUp(self):
        super().setUp()
        self.person("u2")

    def path(self, pid):
        return "/api/v1/admin/people/%s/revoke" % pid

    def test_revokes_all_devices_and_leases_and_audits(self):
        self.borrow("u1-d1")
        self.borrow("u1-d2")
        other = self.borrow("u2-d1")
        st, js, _ = self.call("adm1-d1", "POST", self.path("u1"))
        self.assertEqual(st, 200, js)
        self.assertEqual((js["devices_revoked"], js["leases_revoked"], js["accounts_marked_relogin"]), (2, 2, []))
        self.assertIn("在线设备 1 分钟内收回；关机的设备最晚 1 小时", js["notice"])
        self.assertEqual(self.conn.execute("SELECT status FROM accounts WHERE id='acc1'").fetchone()[0], "available")
        q = self.conn.execute
        self.assertEqual(q("SELECT COUNT(*) FROM devices WHERE person_id='u1' AND revoked=0").fetchone()[0], 0)
        self.assertEqual(q("SELECT COUNT(*) FROM leases WHERE person_id='u1' AND revoked_at IS NULL").fetchone()[0], 0)
        self.assertEqual(q("SELECT status FROM people WHERE id='u1'").fetchone()[0], "disabled")
        self.assertIsNone(q("SELECT revoked_at FROM leases WHERE id=?", (int(other),)).fetchone()[0])
        rows = self.audits("person_revoke")
        self.assertEqual([(r[0], r[2]) for r in rows], [("adm1", "u1")])
        self.assertEqual(json.loads(rows[0][4])["leases_revoked"], 2)
        st, js, _ = self.call("u1-d1", "POST", "/api/v1/leases/acquire", {})
        self.assertIn(st, (401, 403))

    def test_cannot_revoke_the_server_pool_person(self):
        """所有服务器设备挂在 server-pool 名下，整个吊销没有恢复路径：接口拒绝，设备和人都不动。"""
        from poolsvc import servers_db
        servers_db.init(self.conn)
        servers_db.ensure_pool_person(self.conn, now=self.clock.now())
        self.conn.execute("INSERT INTO devices(id, person_id, name, os, token_hash, created_at) "
                          "VALUES ('srv1', 'server-pool', 's', 'linux', 'h', 0)")
        st, js, _ = self.call("adm1-d1", "POST", self.path("server-pool"))
        self.assertEqual((st, js["code"]), (409, "invalid_request"))
        q = self.conn.execute
        self.assertEqual(q("SELECT status FROM people WHERE id='server-pool'").fetchone()[0], "active")
        self.assertEqual(q("SELECT revoked FROM devices WHERE id='srv1'").fetchone()[0], 0)
        self.assertEqual(self.audits("person_revoke"), [])

    def test_cannot_revoke_self(self):
        st, js, _ = self.call("adm1-d1", "POST", self.path("adm1"))
        self.assertEqual((st, js["code"]), (409, "invalid_request"))
        self.assertEqual(self.audits("person_revoke"), [])

    def test_cannot_drop_below_two_admins(self):
        st, js, _ = self.call("adm1-d1", "POST", self.path("adm2"))
        self.assertEqual(st, 409)
        self.assertEqual(self.conn.execute("SELECT status FROM people WHERE id='adm2'").fetchone()[0], "active")

    def test_viewer_and_member_forbidden_and_unknown_404(self):
        for dev in ("view1-d1", "u2-d1"):
            st, js, _ = self.call(dev, "POST", self.path("u1"))
            self.assertEqual((st, js["code"]), (403, "forbidden"))
        st, js, _ = self.call("adm1-d1", "POST", self.path("nobody"))
        self.assertEqual(st, 404)

    def test_page_has_two_typed_confirmations(self):
        import _poolsvc_web_src as W
        src = W.page("People")
        self.assertIn("'/api/v1/admin/people/'", src)
        self.assertIn("吊销此人", src)
        self.assertIn("在线设备 1 分钟内收回；关机的设备最晚 1 小时", src)
        self.assertNotIn("令牌仍在设备上", src)
        # 两个吊销都要先输入名字，确认按钮才能点
        self.assertIn("disabled: !revokeDev || typed !== revokeDev.name", src)
        self.assertIn("disabled: !revokeP || typed !== revokeP.name", src)
        self.assertIn("!== 'server-pool'", src)       # 服务器专用的人不显示「吊销此人」


class RemoveWipesTokenTest(A.AdminCase):
    def setUp(self):
        super().setUp()
        routes_accounts.register(self.app)

    def test_remove_leaves_no_token_in_db(self):
        lid = self.borrow("u1-d1")
        st, js, _ = self.call("adm1-d1", "POST", "/api/v1/admin/accounts/acc1/remove")
        self.assertEqual(st, 200, js)
        cipher, status = self.conn.execute("SELECT token_cipher, status FROM accounts WHERE id='acc1'").fetchone()
        self.assertEqual((bytes(cipher), status), (b"", "disabled"))
        with self.assertRaises(db.TokenWiped):
            db.read_account_token(self.conn, self.key, "acc1")
        self.assertIsNotNone(self.conn.execute("SELECT revoked_at FROM leases WHERE id=?", (int(lid),)).fetchone()[0])
        after = json.loads(self.audits("account_remove")[0][4])
        self.assertTrue(after["token_wiped"])
        self.assertNotIn(A.ACCT_SECRET.encode(), self.conn.execute("SELECT token_cipher FROM accounts").fetchone()[0])

    def test_push_again_brings_it_back(self):
        self.call("adm1-d1", "POST", "/api/v1/admin/accounts/acc1/remove")
        cred = A.S.full_cred("new")
        st, js, _ = self.call("adm1-d1", "POST", "/api/v1/admin/accounts/push",
                              {"account_id": "acc1", "alias": "back", "credential": cred})
        self.assertEqual((st, js["result"], js["status"]), (200, "updated", "available"))
        self.assertEqual(json.loads(db.read_account_token(self.conn, self.key, "acc1"))["version"], 1)

    def test_wiped_is_a_decrypt_error(self):
        self.assertTrue(issubclass(db.TokenWiped, crypto.DecryptError))


if __name__ == "__main__":
    unittest.main()
