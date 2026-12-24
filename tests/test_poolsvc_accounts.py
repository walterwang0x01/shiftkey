"""poolsvc 入池路由：push、import、移出、改标签、保留。仅管理员；库里只有密文；响应、日志、审计无令牌。"""
import base64
import http.client
import json
import logging
import threading
from unittest import mock

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from poolsvc import audit, config, db, http_app, routes_accounts, scheduler, jobs_reports

SECRET = "REFRESH-TOKEN-SECRET-abc123XYZ"
CRED = S.full_cred("x", SECRET)            # 真格式的令牌包，长期令牌是 SECRET + "x"
DATA = CRED["data_b64"]
BASE = "/api/v1/admin/accounts"


def item(aid="acc_1", alias="号一", **kw):
    d = {"account_id": aid, "alias": alias, "credential": dict(CRED)}
    d.update(kw)
    return d


class AccCase(S.PoolCase):
    def setUp(self):
        super().setUp()
        self.cfg = config.load(overrides={"data_dir": self.tmp})
        self.app = http_app.App(self.cfg, self.key, clock=self.clock.now)
        routes_accounts.register(self.app)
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

    def lease(self, aid, pid, ttl=3600):
        return S.claim_lease(self.conn, aid, pid, now=self.clock.now(), ttl=ttl)


class PushTest(AccCase):
    def test_push_creates_and_db_holds_only_ciphertext(self):
        st, js, raw = self.call("POST", BASE + "/push", body=item(labels=["team_a"]))
        self.assertEqual((st, js), (200, {"account_id": "acc_1", "result": "created", "status": "available"}))
        blob = self.db_bytes()
        self.assertNotIn(SECRET.encode(), blob)      # 库里令牌不是明文
        self.assertNotIn(DATA.encode(), blob)
        self.assertNotIn(SECRET.encode(), raw)
        stored = json.loads(db.read_account_token(self.conn, self.key, "acc_1"))
        self.assertEqual(stored, {"kind": "full", "data_b64": DATA, "version": 1})

    def test_response_and_audit_have_no_token(self):
        st, _, raw = self.call("POST", BASE + "/push", body=item())
        self.assertNotIn(DATA.encode(), raw)
        self.assertNotIn(SECRET.encode(), raw)
        rows = audit.query(self.conn, action="account_push")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["actor"], "pa")
        self.assertNotIn(SECRET, json.dumps(rows))
        self.assertNotIn(DATA, json.dumps(rows))

    def test_logs_have_no_token(self):
        records = []

        class H(logging.Handler):
            def emit(self, rec):
                records.append(rec.getMessage())
        h = H()
        logging.getLogger("poolsvc").addHandler(h)
        logging.getLogger("poolsvc").setLevel(logging.DEBUG)
        try:
            self.call("POST", BASE + "/push", body=item())
        finally:
            logging.getLogger("poolsvc").removeHandler(h)
        self.assertTrue(records)
        self.assertNotIn(DATA, "\n".join(records))

    def test_repeat_push_updates_not_duplicates(self):
        self.call("POST", BASE + "/push", body=item(labels=["a"]))
        db.set_account_status(self.conn, "acc_1", "relogin", now=1)
        st, js, _ = self.call("POST", BASE + "/push", body=item(alias="号一新"))
        self.assertEqual((st, js["result"], js["status"]), (200, "updated", "available"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0], 1)
        self.assertEqual(json.loads(db.read_account_token(self.conn, self.key, "acc_1"))["version"], 2)
        row = self.conn.execute("SELECT alias, tags FROM accounts").fetchone()
        self.assertEqual((row[0], json.loads(row[1])), ("号一新", ["a"]))   # 没传 labels 就保持原标签

    def test_quota_recorded(self):
        self.call("POST", BASE + "/push", body=item(quota={"used": 7411, "limit": 5000, "overage": 2411}))
        row = self.conn.execute("SELECT used, quota_limit, overage FROM account_slots").fetchone()
        self.assertEqual(tuple(row), (7411, 5000, 2411))

    def test_invalid_requests_400(self):
        bad = [item(aid="a b"), item(alias="x@y.com"), item(alias=""), item(alias="x" * 65),
               item(labels="a"), item(labels=["bad label"]), item(quota={"used": "1"}),
               dict(item(), credential={"kind": "full"}), dict(item(), credential={"kind": "zz", "data_b64": "a"})]
        for b in bad:
            st, js, _ = self.call("POST", BASE + "/push", body=b)
            self.assertEqual((st, js["code"]), (400, "invalid_request"), b)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0], 0)


class RoleTest(AccCase):
    def test_non_admin_403_and_anonymous_401(self):
        self.call("POST", BASE + "/push", body=item())
        reqs = [("POST", BASE + "/push", item("acc_2")), ("POST", BASE + "/import", {"items": [item("acc_2")]}),
                ("POST", BASE + "/acc_1/remove", None), ("PUT", BASE + "/acc_1/labels", {"labels": []}),
                ("POST", BASE + "/acc_1/keep", None)]
        for who in ("pu", "pv"):
            for m, p, b in reqs:
                st, js, _ = self.call(m, p, who=who, body=b)
                self.assertEqual((st, js.get("code")), (403, "forbidden"), (who, p))
        for m, p, b in reqs:
            st, js, _ = self.call(m, p, who=None, body=b)
            self.assertEqual((st, js["code"]), (401, "token_missing"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT status FROM accounts").fetchone()[0], "available")


class ImportTest(AccCase):
    def test_mixed_batch_one_failure_does_not_block(self):
        self.call("POST", BASE + "/push", body=item("acc_1"))
        st, js, raw = self.call("POST", BASE + "/import", body={"items": [
            item("acc_1"), item("acc_2"), item("acc_3", alias="a@b.com"), "oops"]})
        self.assertEqual(st, 200)
        self.assertEqual(js["results"], [
            {"account_id": "acc_1", "result": "updated", "error_code": None},
            {"account_id": "acc_2", "result": "created", "error_code": None},
            {"account_id": "acc_3", "result": "failed", "error_code": "invalid_request"},
            {"account_id": None, "result": "failed", "error_code": "invalid_request"}])
        self.assertNotIn(DATA.encode(), raw)
        self.assertNotIn(SECRET.encode(), self.db_bytes())
        self.assertEqual(len(audit.query(self.conn, action="account_import")), 2)

    def test_items_bounds(self):
        for items in ([], [item("a%d" % i) for i in range(51)], "x"):
            st, js, _ = self.call("POST", BASE + "/import", body={"items": items})
            self.assertEqual((st, js["code"]), (400, "invalid_request"))

    def test_big_body_allowed_up_to_1mb(self):
        big = item("acc_big")
        pack = json.loads(base64.b64decode(big["credential"]["data_b64"]))
        next(iter(pack["accounts"].values()))["pad.bin"] = "A" * 200000        # 令牌包本身合格，只是很大
        big["credential"]["data_b64"] = base64.b64encode(json.dumps(pack).encode()).decode()
        st, js, _ = self.call("POST", BASE + "/import", body={"items": [big]})
        self.assertEqual((st, js["results"][0]["result"]), (200, "created"))


class RemoveTest(AccCase):
    def test_remove_revokes_leases_first_and_disables(self):
        self.call("POST", BASE + "/push", body=item())
        l1 = self.lease("acc_1", "pu")
        l2 = self.lease("acc_1", "pv")
        st, js, _ = self.call("POST", BASE + "/acc_1/remove")
        self.assertEqual((st, js), (200, {"account_id": "acc_1", "revoked_leases": 2}))
        rows = self.conn.execute("SELECT id, revoked_at FROM leases").fetchall()
        self.assertEqual(sorted(r[0] for r in rows), sorted([l1, l2]))
        self.assertTrue(all(r[1] is not None for r in rows))
        self.assertEqual(self.conn.execute("SELECT status FROM accounts").fetchone()[0], "disabled")
        self.assertEqual(len(audit.query(self.conn, action="lease_revoke")), 2)
        self.assertEqual(len(audit.query(self.conn, action="account_remove")), 1)
        # 停用后借不到
        self.assertIsNone(S.claim_lease(self.conn, "acc_1", "pa", now=self.clock.now(), ttl=60))

    def test_remove_uses_the_scheduler_revoke_path(self):
        self.call("POST", BASE + "/push", body=item())
        self.lease("acc_1", "pu")
        with mock.patch.object(scheduler, "revoke_by_account", wraps=scheduler.revoke_by_account) as spy:
            st, js, _ = self.call("POST", BASE + "/acc_1/remove")
        self.assertEqual((st, js["revoked_leases"]), (200, 1))
        self.assertEqual([c.args[1] for c in spy.call_args_list], ["acc_1"])
        self.assertIsNone(self.conn.execute("SELECT 1 FROM leases WHERE revoked_at IS NULL").fetchone())

    def test_remove_is_idempotent_and_404(self):
        self.call("POST", BASE + "/push", body=item())
        self.call("POST", BASE + "/acc_1/remove")
        st, js, _ = self.call("POST", BASE + "/acc_1/remove")
        self.assertEqual((st, js["revoked_leases"]), (200, 0))
        st, js, _ = self.call("POST", BASE + "/nope/remove")
        self.assertEqual((st, js["code"]), (404, "not_found"))

    def test_push_after_remove_restores(self):
        self.call("POST", BASE + "/push", body=item())
        self.call("POST", BASE + "/acc_1/remove")
        st, js, _ = self.call("POST", BASE + "/push", body=item())
        self.assertEqual((js["result"], js["status"]), ("updated", "available"))


class LabelsKeepTest(AccCase):
    def test_labels_replace_and_audit(self):
        self.call("POST", BASE + "/push", body=item(labels=["a", "b"]))
        st, js, _ = self.call("PUT", BASE + "/acc_1/labels", body={"labels": ["team_a", "backup", "team_a"]})
        self.assertEqual((st, js), (200, {"account_id": "acc_1", "labels": ["team_a", "backup"]}))
        row = audit.query(self.conn, action="account_labels_update")[0]
        self.assertEqual((row["before"], row["after"]), ({"labels": ["a", "b"]}, {"labels": ["team_a", "backup"]}))

    def test_labels_validation_and_404(self):
        self.call("POST", BASE + "/push", body=item())
        for bad in ({"labels": ["x"] * 21}, {"labels": ["a" * 33]}, {"labels": ["a b"]}, {"labels": "a"}, {}):
            st, js, _ = self.call("PUT", BASE + "/acc_1/labels", body=bad)
            self.assertEqual((st, js["code"]), (400, "invalid_request"), bad)
        st, js, _ = self.call("PUT", BASE + "/nope/labels", body={"labels": []})
        self.assertEqual((st, js["code"]), (404, "not_found"))

    def test_keep_sets_30_days(self):
        self.call("POST", BASE + "/push", body=item())
        st, js, _ = self.call("POST", BASE + "/acc_1/keep")
        self.assertEqual(st, 200)
        self.assertEqual(js["review_until"], http_app.rfc3339(self.clock.now() + 30 * 86400))
        self.assertEqual(len(audit.query(self.conn, action="account_keep")), 1)
        st, js, _ = self.call("POST", BASE + "/nope/keep")
        self.assertEqual((st, js["code"]), (404, "not_found"))

    def test_keep_takes_account_off_the_idle_review_list_for_30_days(self):
        self.call("POST", BASE + "/push", body=item())
        self.clock.advance(31 * 86400)                       # 入池后 31 天没人借
        cfg = config.load(overrides={"data_dir": self.tmp})
        self.assertEqual([r["account_id"] for r in jobs_reports.review_list(self.conn, cfg, self.clock.now())],
                         ["acc_1"])
        self.call("POST", BASE + "/acc_1/keep")
        self.assertEqual(jobs_reports.review_list(self.conn, cfg, self.clock.now()), [])
        self.clock.advance(31 * 86400)                       # 保留到期，又进名单
        self.assertEqual([r["account_id"] for r in jobs_reports.review_list(self.conn, cfg, self.clock.now())],
                         ["acc_1"])


if __name__ == "__main__":
    import unittest
    unittest.main()


class RemoveReasonTest(AccCase):
    def test_default_remove_marks_account_removed_but_immediate_keeps_revoked(self):
        self.call("POST", BASE + "/push", body=item())
        lid = self.lease("acc_1", "pu")
        self.assertEqual(self.call("POST", BASE + "/acc_1/remove")[0], 200)
        self.assertEqual(self.conn.execute("SELECT end_reason FROM leases WHERE id=?", (lid,)).fetchone()[0], "account_removed")
        self.call("POST", BASE + "/push", body=item())
        lid2 = self.lease("acc_1", "pv")
        self.assertEqual(self.call("POST", BASE + "/acc_1/remove", body={"immediate": True})[0], 200)
        self.assertEqual(self.conn.execute("SELECT end_reason FROM leases WHERE id=?", (lid2,)).fetchone()[0], "revoked")


class RemoveBodyCompatibilityTest(AccCase):
    def test_empty_and_non_json_remove_bodies_default_to_seamless_removal(self):
        for raw in (b"", b"not json"):
            self.call("POST", BASE + "/push", body=item())
            lid = self.lease("acc_1", "pu")
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            c.request("POST", BASE + "/acc_1/remove", body=raw,
                      headers={"Authorization": "Bearer " + self.tok["pa"], "Content-Type": "application/json"})
            resp = c.getresponse()
            body = json.loads(resp.read())
            c.close()
            self.assertEqual((resp.status, body), (200, {"account_id": "acc_1", "revoked_leases": 1}))
            self.assertEqual(self.conn.execute("SELECT end_reason FROM leases WHERE id=?", (lid,)).fetchone()[0], "account_removed")
            self.conn.execute("DELETE FROM leases")
            self.conn.execute("DELETE FROM accounts WHERE id='acc_1'")
