"""账号页改动：彻底删除（只收已移出的号）、入池弹窗的登录地址下拉接口、已移出标记。"""
import http.client
import json
import threading

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from poolsvc import audit, config, db, http_app, kiro_login, routes_accounts, routes_kiro_login

BASE = "/api/v1/admin/accounts"
SECRET = "REFRESH-TOKEN-SECRET-abc123XYZ"


def cred_at(tag, start_url, region="us-east-1"):
    sess = {"region": region, "start_url": start_url, "client_id": "CID", "client_secret": "CSEC",
            "client_secret_expires_at": 4_100_000_000}
    profile = {"email": "%s@example.com" % tag, "name": "P", "arn": "arn:aws:codewhisperer:%s:123456789012:profile/ABC" % region}
    tokens = {"access_token": "ACCESS-" + tag, "refresh_token": SECRET + tag, "expires_at": 4_000_000_000}
    return dict(kiro_login.credential_of(tag, kiro_login.build_files(sess, tokens, profile)), version=1)


class UiCase(S.PoolCase):
    def setUp(self):
        super().setUp()
        self.cfg = config.load(overrides={"data_dir": self.tmp})
        self.app = http_app.App(self.cfg, self.key, clock=self.clock.now)
        routes_accounts.register(self.app)
        routes_kiro_login.register(self.app)
        now = self.clock.now()
        self.tok = {}
        for pid, role in (("pa", "admin"), ("pv", "viewer"), ("pu", "user")):
            db.add_person(self.conn, pid, "名" + pid, now=now, role=role)
            self.tok[pid] = "dev-token-" + pid
            db.add_device(self.conn, "dev-" + pid, pid, self.tok[pid], now=now)
        self.srv = http_app.make_server(self.app, "127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def call(self, method, path, who="pa", body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Content-Type": "application/json"}
        if who:
            h["Authorization"] = "Bearer " + self.tok[who]
        c.request(method, path, body=None if body is None else json.dumps(body).encode(), headers=h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r.status, json.loads(raw), raw

    def add(self, aid, alias, cred):
        self.assertEqual(self.call("POST", BASE + "/push", body={"account_id": aid, "alias": alias, "credential": cred})[0], 200)


class DeleteTest(UiCase):
    def removed(self, aid="acc_1", alias="号一"):
        self.add(aid, alias, S.full_cred(aid))
        self.assertEqual(self.call("POST", "%s/%s/remove" % (BASE, aid))[0], 200)

    def fill(self, aid):
        """给号造齐所有挂在它名下的记录。"""
        c = self.conn
        c.execute("INSERT INTO usage(report_id, period_start, period_end, person_id, device_id, account_id, credit) "
                  "VALUES(?,?,?,?,?,?,?)", ("r-" + aid, 1, 2, "pu", "dev-pu", aid, 3))
        c.execute("INSERT INTO recon(day, account_id, account_delta, reported_sum, diff) VALUES('2026-01-01',?,1,1,0)", (aid,))
        c.execute("INSERT INTO used_delta(day, account_id, delta) VALUES('2026-01-01',?,1)", (aid,))
        c.execute("INSERT INTO account_slots(account_id, region) VALUES(?, 'eu-central-1')", (aid,))
        c.execute("INSERT INTO config(key, value) VALUES(?, '1')", ("review_until:" + aid,))
        c.commit()

    def count(self, aid):
        c = self.conn
        n = sum(c.execute("SELECT COUNT(*) FROM %s WHERE account_id=?" % t, (aid,)).fetchone()[0]
                for t in ("leases", "usage", "recon", "used_delta", "account_slots"))
        n += c.execute("SELECT COUNT(*) FROM accounts WHERE id=?", (aid,)).fetchone()[0]
        n += c.execute("SELECT COUNT(*) FROM config WHERE key=?", ("review_until:" + aid,)).fetchone()[0]
        return n

    def test_delete_removes_row_and_everything_under_it_but_keeps_audit(self):
        self.add("acc_2", "号二", S.full_cred("two"))
        self.lease2 = S.claim_lease(self.conn, "acc_2", "pu", now=self.clock.now(), ttl=3600)
        self.fill("acc_2")
        self.removed()
        self.fill("acc_1")
        before = self.count("acc_1")
        self.assertGreater(before, 3)
        st, js, _ = self.call("POST", BASE + "/acc_1/delete", body={"alias": "号一"})
        self.assertEqual((st, js), (200, {"account_id": "acc_1"}))
        self.assertEqual(self.count("acc_1"), 0)
        self.assertGreater(self.count("acc_2"), 3)                       # 别的号一点没动
        self.assertEqual(len(audit.query(self.conn, action="account_delete")), 1)
        self.assertEqual(len(audit.query(self.conn, action="account_remove")), 1)   # 老审计还在
        self.assertEqual(len(audit.query(self.conn, action="account_push")), 2)

    def test_delete_clears_leases_and_handoffs(self):
        self.add("acc_1", "号一", S.full_cred("one"))
        S.claim_lease(self.conn, "acc_1", "pu", now=self.clock.now(), ttl=3600)
        self.call("POST", BASE + "/acc_1/remove")
        self.add("acc_2", "号二", S.full_cred("two"))
        self.conn.execute("INSERT INTO handoffs(account_id, target_account, expires_at) VALUES('acc_2','acc_1',9e9)")
        self.conn.commit()
        self.assertEqual(self.call("POST", BASE + "/acc_1/delete", body={"alias": "号一"})[0], 200)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM leases").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM handoffs").fetchone()[0], 0)

    def test_delete_dialog_says_history_usage_and_reconciliation_go_too(self):
        import os
        with open(os.path.join(S.ROOT, "poolsvc", "web", "src", "pages", "Accounts.jsx"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("这个号的历史用量和对账记录也会一起删除", src)

    def test_delete_refuses_account_that_is_not_removed(self):
        self.add("acc_1", "号一", S.full_cred("one"))
        st, js, _ = self.call("POST", BASE + "/acc_1/delete", body={"alias": "号一"})
        self.assertEqual((st, js["code"]), (409, "not_removed"))
        self.assertEqual(self.count("acc_1"), 1)
        self.assertEqual(audit.query(self.conn, action="account_delete"), [])

    def test_delete_refuses_disabled_account_whose_token_is_still_there(self):
        self.add("acc_1", "号一", S.full_cred("one"))
        db.set_account_status(self.conn, "acc_1", "disabled", now=1)
        st, js, _ = self.call("POST", BASE + "/acc_1/delete", body={"alias": "号一"})
        self.assertEqual((st, js["code"]), (409, "not_removed"))
        self.assertFalse(db.account_removed(self.conn, "acc_1"))

    def test_delete_needs_the_alias_and_the_right_one(self):
        self.removed()
        for body in ({}, {"alias": "别的"}, {"alias": ""}):
            st, js, _ = self.call("POST", BASE + "/acc_1/delete", body=body)
            self.assertEqual((st, js["code"]), (400, "invalid_request"))
        self.assertEqual(self.count("acc_1"), 1)

    def test_delete_unknown_404_and_non_admin_403_and_second_delete_404(self):
        self.removed()
        self.assertEqual(self.call("POST", BASE + "/nope/delete", body={"alias": "x"})[0], 404)
        for who in ("pv", "pu", None):
            self.assertIn(self.call("POST", BASE + "/acc_1/delete", who=who, body={"alias": "号一"})[0], (401, 403))
        self.assertEqual(self.count("acc_1"), 1)
        self.assertEqual(self.call("POST", BASE + "/acc_1/delete", body={"alias": "号一"})[0], 200)
        self.assertEqual(self.call("POST", BASE + "/acc_1/delete", body={"alias": "号一"})[0], 404)

    def test_account_removed_flag(self):
        self.assertFalse(db.account_removed(self.conn, "none"))
        self.add("acc_1", "号一", S.full_cred("one"))
        self.assertFalse(db.account_removed(self.conn, "acc_1"))
        self.call("POST", BASE + "/acc_1/remove")
        self.assertTrue(db.account_removed(self.conn, "acc_1"))


class OptionsTest(UiCase):
    URL = BASE + "/login/options"
    CO = "https://corp.awsapps.com/start"

    def test_lists_distinct_addresses_most_used_first_without_secrets(self):
        self.add("a1", "a1", cred_at("a1", self.CO))
        self.add("a2", "a2", cred_at("a2", self.CO))
        self.add("a3", "a3", cred_at("a3", kiro_login.DEFAULT_START_URL, "eu-central-1"))
        st, js, raw = self.call("GET", self.URL)
        self.assertEqual(st, 200)
        self.assertEqual(js["items"], [{"start_url": self.CO, "region": "us-east-1", "count": 2},
                                       {"start_url": kiro_login.DEFAULT_START_URL, "region": "eu-central-1", "count": 1}])
        self.assertEqual(js["default"], {"start_url": kiro_login.DEFAULT_START_URL, "region": "us-east-1"})
        for bad in (SECRET.encode(), b"example.com", b"ACCESS-", b"data_b64"):
            self.assertNotIn(bad, raw)

    def test_empty_pool_gives_empty_list(self):
        st, js, _ = self.call("GET", self.URL)
        self.assertEqual((st, js["items"]), (200, []))

    def test_removed_and_unreadable_accounts_are_skipped(self):
        self.add("a1", "a1", cred_at("a1", self.CO))
        self.add("a2", "a2", cred_at("a2", "https://gone.awsapps.com/start"))
        self.call("POST", BASE + "/a2/remove")
        self.add("a3", "a3", cred_at("a3", self.CO))
        self.conn.execute("UPDATE accounts SET token_cipher=? WHERE id='a3'", (b"not-a-real-cipher-xxxxxxxxxxxxxxxx",))
        self.conn.commit()
        st, js, _ = self.call("GET", self.URL)
        self.assertEqual((st, [i["start_url"] for i in js["items"]]), (200, [self.CO]))

    def test_admin_only(self):
        for who in ("pv", "pu", None):
            self.assertIn(self.call("GET", self.URL, who=who)[0], (401, 403))
