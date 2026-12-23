"""管理员生成的一次性码默认已批准；勾选「还要批准」才进待批准。过期和重复使用照旧被拒。"""
import _support  # noqa: F401  整进程防护
from test_poolsvc_servers import ServersCase


class PreapprovedTests(ServersCase):
    def test_default_code_needs_no_approval_and_token_comes_once(self):
        poll_code = self.registered_default()
        st, js = self.poll(poll_code)
        self.assertEqual((st, js["status"]), (200, "done"))
        self.assertTrue(js["device_token"])
        self.assertEqual(self.poll(poll_code)[0], 410)                       # 轮询码只能用一次
        self.assertEqual(self.call("GET", "/api/v1/admin/servers/pending", who="pa")[1]["items"], [])

    def test_ticked_box_keeps_the_pending_step(self):
        poll_code = self.registered()                                        # 基类默认勾选
        self.assertEqual(self.poll(poll_code), (200, {"status": "pending"}))
        self.assertEqual(self.decide(self.pending_id())[0], 200)
        self.assertEqual(self.poll(poll_code)[1]["status"], "done")

    def test_response_says_whether_approval_is_needed(self):
        for needs in (False, True):
            st, js = self.call("POST", "/api/v1/admin/servers/codes",
                               {"name": "s%s" % needs, "owner_person_id": "pu", "needs_approval": needs}, who="pa")
            self.assertEqual(js["needs_approval"], needs)
        st, js = self.call("POST", "/api/v1/admin/servers/codes", {"name": "s", "owner_person_id": "pu"}, who="pa")
        self.assertFalse(js["needs_approval"])

    def test_expired_and_reused_default_codes_are_refused(self):
        code = self.new_code(needs=False)
        self.assertEqual(self.register(code)[0], 200)
        self.assertEqual(self.register(code)[0], 400)                        # 用过
        old = self.new_code(needs=False, name="old")
        self.clock.advance(601)
        self.assertEqual(self.register(old)[0], 400)                         # 过期
        self.assertEqual(self.call("GET", "/api/v1/admin/servers/pending", who="pa")[1]["items"], [])

    def test_audit_records_status_and_who_made_the_code(self):
        self.poll(self.registered_default())
        rows = [r[0] for r in self.conn.execute("SELECT after FROM audit WHERE action IN "
                                                 "('server_code_create','server_register')")]
        self.assertTrue(any('"needs_approval": false' in r for r in rows), rows)
        self.assertTrue(any('"status": "approved"' in r for r in rows), rows)

    def test_old_database_without_the_column_is_upgraded(self):
        self.conn.execute("DROP TABLE join_codes")
        self.conn.execute("CREATE TABLE join_codes (id INTEGER PRIMARY KEY AUTOINCREMENT, code_hash TEXT NOT NULL "
                          "UNIQUE, name TEXT NOT NULL, owner TEXT NOT NULL, created_by TEXT NOT NULL, "
                          "created_at REAL NOT NULL, expires_at REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0)")
        self.poll(self.registered_default())                                 # 请求里 init 一次，补列后照常用

    def registered_default(self):
        st, js = self.register(self.new_code(needs=False))
        self.assertEqual(st, 200, js)
        return js["poll_code"]


if __name__ == "__main__":
    import unittest
    unittest.main()
