"""poolsvc 设备放号入口：任何有效设备能把本机的号放进号池，但只新建、不覆盖、不带标签和用量，每台设备有上限。"""
import json
import threading
from unittest import mock

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from poolsvc import audit, config, db, http_app, routes_accounts, routes_contribute, servers_db, short_token

SECRET = "REFRESH-TOKEN-SECRET-abc123XYZ"
PATH = "/api/v1/device/accounts/contribute"


def item(aid="acc_1", alias="号一", tag="x", **kw):
    d = {"account_id": aid, "alias": alias, "credential": S.full_cred(tag, SECRET)}
    d.update(kw)
    return d


class ContribCase(S.PoolCase):
    def setUp(self):
        super().setUp()
        self.cfg = config.load(overrides={"data_dir": self.tmp})
        self.app = http_app.App(self.cfg, self.key, clock=self.clock.now)
        routes_accounts.register(self.app)
        routes_contribute.register(self.app)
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

    def call(self, items, who="pu", token=None, path=PATH):
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Content-Type": "application/json"}
        if who or token:
            h["Authorization"] = "Bearer " + (token or self.tok[who])
        c.request("POST", path, body=json.dumps({"items": items}).encode(), headers=h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r.status, json.loads(raw), raw

    def count(self):
        return self.conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]


class ContributeTests(ContribCase):
    def test_plain_user_device_creates_accounts_and_db_holds_only_ciphertext(self):
        st, js, raw = self.call([item("acc_1"), item("acc_2", "号二", tag="y")])
        self.assertEqual(st, 200)
        self.assertEqual([r["result"] for r in js["results"]], ["created", "created"])
        self.assertEqual(self.count(), 2)
        self.assertNotIn(SECRET.encode(), self.db_bytes())
        self.assertNotIn(SECRET.encode(), raw)
        self.assertTrue(short_token.has_refresh_token(json.loads(db.read_account_token(self.conn, self.key, "acc_1"))))

    def test_audit_names_the_device_and_has_no_token(self):
        self.call([item()], who="pv")
        rows = audit.query(self.conn, action="account_contribute")
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["actor"], rows[0]["after"]["device_id"]), ("pv", "dev-pv"))
        self.assertNotIn(SECRET, json.dumps(rows))

    def test_no_token_or_bad_token_is_refused(self):
        self.assertEqual(self.call([item()], who=None)[0], 401)
        self.assertEqual(self.call([item()], who=None, token="nope")[0], 401)
        self.assertEqual(self.count(), 0)

    def test_revoked_device_is_refused(self):
        self.conn.execute("UPDATE devices SET revoked=1 WHERE id='dev-pu'")
        self.assertEqual(self.call([item()])[0], 401)
        self.assertEqual(self.count(), 0)

    def test_exists_carries_the_pool_status_of_that_account(self):
        self.call([item("acc_1")], who="pa")
        self.assertEqual(self.call([item("acc_1")])[1]["results"][0].get("status"), "available")
        self.conn.execute("UPDATE accounts SET status='relogin' WHERE id='acc_1'")
        r = self.call([item("acc_1")])[1]["results"][0]
        self.assertEqual((r["result"], r.get("status")), ("exists", "relogin"))

    def test_existing_account_is_not_overwritten_even_by_a_device(self):
        self.assertEqual(self.call([item("acc_1")], who="pa")[1]["results"][0]["result"], "created")
        before = db.read_account_token(self.conn, self.key, "acc_1")
        st, js, _ = self.call([item("acc_1", "别名", tag="evil")], who="pu")
        self.assertEqual(js["results"][0]["result"], "exists")
        self.assertEqual(db.read_account_token(self.conn, self.key, "acc_1"), before)
        self.assertEqual(self.conn.execute("SELECT alias FROM accounts").fetchone()[0], "号一")

    def test_removed_account_is_not_brought_back_and_is_reported_as_failed(self):
        self.call([item("acc_1")])
        db.wipe_account_token(self.conn, "acc_1", now=1)
        r = self.call([item("acc_1")])[1]["results"][0]
        self.assertEqual((r["result"], r["error_code"]), ("failed", "removed_in_pool"))
        self.assertTrue(db.account_removed(self.conn, "acc_1"))

    def test_owner_is_the_person_who_joined_the_device(self):
        self.call([item("acc_1")], who="pu")
        self.assertEqual(routes_contribute.owner_of_account(self.conn, "acc_1"), "pu")
        self.assertEqual(audit.query(self.conn, action="account_contribute")[0]["after"]["owner"], "pu")

    def test_owner_of_a_server_is_the_person_chosen_when_it_was_registered(self):
        servers_db.init(self.conn)
        self.conn.execute("INSERT INTO server_meta(device_id, owner, status) VALUES (?,?,?)", ("dev-pu", "pv", "active"))
        self.call([item("acc_1")], who="pu")
        self.assertEqual(routes_contribute.owner_of_account(self.conn, "acc_1"), "pv")

    def test_account_without_a_recorded_owner_has_none(self):
        self.assertIsNone(routes_contribute.owner_of_account(self.conn, "nope"))

    def test_bundle_without_refresh_token_is_not_taken(self):
        cred = dict(short_token.short_of(S.full_cred("z", SECRET)), kind="full")
        st, js, _ = self.call([item("acc_1", credential=cred), item("acc_2")])
        self.assertEqual([(r["result"], r["error_code"]) for r in js["results"]],
                         [("failed", "no_refresh_token"), ("created", None)])
        self.assertEqual(self.count(), 1)

    def test_labels_and_quota_from_a_device_are_ignored(self):
        self.call([item(labels=["team_a"], quota={"used": 1, "limit": 2, "overage": 3})])
        self.assertEqual(json.loads(self.conn.execute("SELECT tags FROM accounts").fetchone()[0]), [])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM account_slots WHERE used > 0").fetchone()[0], 0)

    def test_one_bad_item_does_not_stop_the_others(self):
        st, js, _ = self.call([{"account_id": "acc_1", "alias": "a@b.com", "credential": {}}, item("acc_2")])
        self.assertEqual([r["result"] for r in js["results"]], ["failed", "created"])

    def test_per_device_total_limit_and_other_device_is_not_affected(self):
        with mock.patch.object(routes_contribute, "DEVICE_TOTAL_MAX", 2):
            js = self.call([item("a1"), item("a2", tag="b"), item("a3", tag="c")], who="pu")[1]
            self.assertEqual([(r["result"], r["error_code"]) for r in js["results"]],
                             [("created", None), ("created", None), ("failed", "contribute_limit")])
            self.assertEqual(self.call([item("a4", tag="d")], who="pu")[1]["results"][0]["error_code"], "contribute_limit")
            self.assertEqual(self.call([item("a5", tag="e")], who="pv")[1]["results"][0]["result"], "created")

    def test_item_count_bounds(self):
        self.assertEqual(self.call([])[0], 400)
        self.assertEqual(self.call([item("a%d" % i) for i in range(51)])[0], 400)
        self.assertEqual(self.count(), 0)

    def test_admin_push_still_needs_an_admin(self):
        st, js, _ = self.call(item(), who="pu", path="/api/v1/admin/accounts/push")
        self.assertEqual(st, 403)


if __name__ == "__main__":
    import unittest
    unittest.main()


class AutoAliasTests(ContribCase):
    def alias(self, aid):
        return self.conn.execute("SELECT alias FROM accounts WHERE id=?", (aid,)).fetchone()[0]

    def test_auto_alias_gets_suffix_when_name_is_taken(self):
        st, js, _ = self.call([item("acc_1", "kiro-01", alias_auto=True), item("acc_2", "kiro-01", tag="y", alias_auto=True),
                               item("acc_3", "kiro-01", tag="z", alias_auto=True)])
        self.assertEqual(st, 200, js)
        self.assertEqual([self.alias(a) for a in ("acc_1", "acc_2", "acc_3")], ["kiro-01", "kiro-01-2", "kiro-01-3"])

    def test_hand_named_alias_is_never_changed_even_if_taken(self):
        self.call([item("acc_1", "kiro-01", alias_auto=True)])
        st, js, _ = self.call([item("acc_2", "kiro-01", tag="y")])
        self.assertEqual(self.alias("acc_2"), "kiro-01")

