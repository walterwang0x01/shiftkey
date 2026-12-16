"""T09 记账路由：上报去重、按人累加、没借过的号整包拒绝、换号前后分号记、差额对账。"""
import http.client
import json
import threading
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from poolsvc import config, db, http_app, recon, routes_usage
from poolsvc.auth import ApiError

T0 = 1_700_000_000.0          # FakeClock 的起点
ISO = http_app.rfc3339


def report(rid, items, p0=T0, p1=T0 + 600):
    return {"report_id": rid, "period_start": ISO(p0), "period_end": ISO(p1),
            "items": [{"account_id": a, "start_at": ISO(s), "end_at": ISO(e), "credit": c, "turns": 1}
                      for a, s, e, c in items]}


class UsageCase(S.PoolCase):
    def setUp(self):
        super().setUp()
        now = self.clock.now()
        for pid in ("pa", "pb"):
            db.add_person(self.conn, pid, "名" + pid, now=now)
            db.add_device(self.conn, "dev-" + pid, pid, "tok-" + pid, now=now)
        for aid in ("acc1", "acc2", "acc3"):
            db.upsert_account(self.conn, self.key, aid, "别名" + aid, "T", now=now)
        # pa 借过 acc1、acc2；pb 借过 acc1；acc3 谁也没借
        db.claim_lease(self.conn, "acc1", "pa", now=now, ttl=7200)
        db.claim_lease(self.conn, "acc2", "pa", now=now, ttl=7200)
        db.claim_lease(self.conn, "acc1", "pb", now=now, ttl=7200)

    def accept(self, person, rep):
        return routes_usage.accept_usage_report(self.conn, person, "dev-" + person, rep)

    def rows(self):
        return self.conn.execute("SELECT person_id, device_id, account_id, credit FROM usage "
                                 "ORDER BY report_id").fetchall()


class AcceptTest(UsageCase):
    def test_records_per_person_device_account(self):
        out = self.accept("pa", report("r1", [("acc1", T0, T0 + 300, 2.5), ("acc2", T0 + 300, T0 + 600, 1.0)]))
        self.assertEqual(out, {"accepted": True, "recorded_credit": 3.5})
        self.assertEqual(self.rows(), [("pa", "dev-pa", "acc1", 2.5), ("pa", "dev-pa", "acc2", 1.0)])

    def test_same_report_id_counts_once(self):
        rep = report("r1", [("acc1", T0, T0 + 300, 2.0)])
        self.assertTrue(self.accept("pa", rep)["accepted"])
        again = self.accept("pa", rep)
        self.assertEqual(again, {"accepted": False, "recorded_credit": 0})
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(self.conn.execute("SELECT SUM(credit) FROM usage").fetchone()[0], 2.0)

    def test_same_report_id_from_two_people_both_recorded(self):
        self.assertTrue(self.accept("pa", report("same", [("acc1", T0, T0 + 1, 1.0)]))["accepted"])
        self.assertTrue(self.accept("pb", report("same", [("acc1", T0, T0 + 1, 4.0)]))["accepted"])
        self.assertEqual(sorted(r[0] for r in self.rows()), ["pa", "pb"])

    def test_account_never_leased_rejects_whole_report(self):
        with self.assertRaises(ApiError) as cm:
            self.accept("pa", report("r2", [("acc1", T0, T0 + 1, 1.0), ("acc3", T0, T0 + 1, 1.0)]))
        self.assertEqual((cm.exception.status, cm.exception.code), (403, "account_not_leased"))
        self.assertEqual(self.rows(), [])          # 连合法的那一项也没记
        # 被拒的包不占 report_id：改对后同号还能再发
        self.assertTrue(self.accept("pa", report("r2", [("acc1", T0, T0 + 1, 1.0)]))["accepted"])

    def test_person_cannot_record_on_account_only_other_leased(self):
        with self.assertRaises(ApiError) as cm:
            self.accept("pb", report("r3", [("acc2", T0, T0 + 1, 1.0)]))   # acc2 只有 pa 借过
        self.assertEqual(cm.exception.code, "account_not_leased")
        self.assertEqual(self.rows(), [])

    def test_released_or_expired_lease_still_counts_as_leased(self):
        self.conn.execute("UPDATE leases SET revoked_at=? WHERE person_id='pa' AND account_id='acc1'", (T0,))
        self.assertTrue(self.accept("pa", report("r4", [("acc1", T0, T0 + 1, 1.0)]))["accepted"])

    def test_switch_between_accounts_each_goes_to_its_own(self):
        self.accept("pa", report("r5", [("acc1", T0, T0 + 100, 3.0), ("acc2", T0 + 100, T0 + 200, 5.0)]))
        by = dict(((r[2]), r[3]) for r in self.rows())
        self.assertEqual(by, {"acc1": 3.0, "acc2": 5.0})

    def test_bad_reports_rejected_with_400(self):
        good = report("r6", [("acc1", T0, T0 + 1, 1.0)])
        cases = []
        for mut in (lambda r: r.pop("report_id"),
                    lambda r: r.update(report_id="a" * 65),
                    lambda r: r.update(report_id="a#1"),
                    lambda r: r.update(report_id="a|b"),
                    lambda r: r.update(items="x"),
                    lambda r: r["items"][0].update(credit=-1),
                    lambda r: r["items"][0].update(credit=True),
                    lambda r: r["items"][0].update(credit=float("inf")),
                    lambda r: r["items"][0].update(credit="3"),
                    lambda r: r["items"][0].update(start_at="昨天"),
                    lambda r: r["items"][0].update(turns=-1),
                    lambda r: r["items"][0].pop("account_id"),
                    lambda r: r.update(period_end=ISO(T0 - 10))):
            r = json.loads(json.dumps(good))
            mut(r)
            cases.append(r)
        cases.append("不是对象")
        for r in cases:
            with self.assertRaises(ApiError) as cm:
                self.accept("pa", r)
            self.assertEqual((cm.exception.status, cm.exception.code), (400, "invalid_request"), r)
        self.assertEqual(self.rows(), [])

    def test_works_inside_callers_transaction(self):
        with db.tx(self.conn):
            self.assertTrue(self.accept("pa", report("r7", [("acc1", T0, T0 + 1, 1.0)]))["accepted"])
        self.assertEqual(len(self.rows()), 1)


class ReconTest(UsageCase):
    DAY = "2023-11-14"        # T0 落在这一天（UTC）

    def test_diff_is_account_delta_minus_sum_of_people(self):
        self.accept("pa", report("a1", [("acc1", T0, T0 + 100, 10.0)]))
        self.accept("pb", report("b1", [("acc1", T0, T0 + 100, 4.0)]))
        self.accept("pa", report("a2", [("acc2", T0, T0 + 100, 7.0)]))
        row = recon.reconcile(self.conn, self.DAY, "acc1", 20.0)
        self.assertEqual((row["reported_sum"], row["diff"]), (14.0, 6.0))
        self.assertEqual(recon.person_totals(self.conn, "acc1", self.DAY), {"pa": 10.0, "pb": 4.0})
        stored = self.conn.execute("SELECT account_delta, reported_sum, diff FROM recon "
                                   "WHERE day=? AND account_id='acc1'", (self.DAY,)).fetchone()
        self.assertEqual(stored, (20.0, 14.0, 6.0))
        # 差额不摊到人头：usage 里每人的数没变
        self.assertEqual(recon.person_totals(self.conn, "acc1", self.DAY), {"pa": 10.0, "pb": 4.0})

    def test_unreported_account_is_all_diff_and_recompute_overwrites(self):
        rows = recon.reconcile_day(self.conn, self.DAY, {"acc3": 9.0, "acc2": 1.0})
        self.assertEqual([(r["account_id"], r["diff"]) for r in rows], [("acc2", 1.0), ("acc3", 9.0)])
        recon.reconcile(self.conn, self.DAY, "acc3", 5.0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*), MAX(diff) FROM recon WHERE account_id='acc3'")
                         .fetchone(), (1, 5.0))

    def test_other_days_not_counted(self):
        self.accept("pa", report("d1", [("acc1", T0 + 86400, T0 + 86500, 8.0)]))   # 次日
        self.assertEqual(recon.reported_sum(self.conn, "acc1", self.DAY), 0.0)
        self.assertEqual(recon.reported_sum(self.conn, "acc1", "2023-11-15"), 8.0)


class HttpTest(UsageCase):
    def setUp(self):
        super().setUp()
        cfg = config.load(overrides={"data_dir": self.tmp})
        self.app = http_app.App(cfg, self.key, clock=self.clock.now)
        routes_usage.register(self.app)
        self.srv = http_app.make_server(self.app, "127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def post(self, token, body):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Content-Type": "application/json"}
        if token:
            h["Authorization"] = "Bearer " + token
        c.request("POST", "/api/v1/usage/report", body=json.dumps(body).encode(), headers=h)
        r = c.getresponse()
        js = json.loads(r.read())
        c.close()
        return r.status, js

    def test_report_twice_via_http(self):
        rep = report("h1", [("acc1", T0, T0 + 10, 2.0)])
        self.assertEqual(self.post("tok-pa", rep), (200, {"accepted": True, "recorded_credit": 2.0}))
        self.assertEqual(self.post("tok-pa", rep), (200, {"accepted": False, "recorded_credit": 0}))

    def test_person_comes_from_token_not_body(self):
        rep = report("h2", [("acc1", T0, T0 + 10, 2.0)])
        rep["person_id"] = "pa"
        self.assertEqual(self.post("tok-pb", rep)[0], 200)
        self.assertEqual(self.rows(), [("pb", "dev-pb", "acc1", 2.0)])

    def test_no_token_unknown_token_and_not_leased(self):
        rep = report("h3", [("acc1", T0, T0 + 10, 2.0)])
        self.assertEqual(self.post(None, rep)[1]["code"], "token_missing")
        self.assertEqual(self.post("nope", rep)[0], 401)
        st, js = self.post("tok-pa", report("h4", [("acc3", T0, T0 + 10, 1.0)]))
        self.assertEqual((st, js["code"]), (403, "account_not_leased"))
        self.assertEqual(self.post("tok-pa", {"report_id": "h5"})[0], 400)


if __name__ == "__main__":
    unittest.main()
