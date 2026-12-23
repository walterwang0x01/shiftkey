"""T11 月报和闲置复核：合计与 usage 流水一致、30 天进名单 29 天不进、停借次数、月初任务。"""
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from poolsvc import alerts, config, db, http_app, jobs_reports, jobs_runner

T0 = 1_700_000_000.0        # 2023-11-14 22:13 UTC
DAY = 86400


class ReportCase(S.PoolCase):
    def setUp(self):
        super().setUp()
        self.sent = []
        self.cfg = config.load(overrides={"data_dir": self.tmp})
        self.app = http_app.App(self.cfg, self.key, clock=self.clock.now,
                                services={"alert_sender": self.sent.append})
        now = self.clock.now()
        for pid in ("pa", "pb"):
            db.add_person(self.conn, pid, "名" + pid, now=now)
        for aid in ("acc1", "acc2"):
            db.upsert_account(self.conn, self.key, aid, "别名" + aid, "T", now=now)
        self.n = 0

    def usage(self, person, account, credit, end):
        self.n += 1
        self.conn.execute("INSERT INTO usage(report_id, period_start, period_end, person_id, device_id, account_id, credit) VALUES (?,?,?,?,?,?,?)",
                          ("r%d" % self.n, end - 600, end, person, "dev-" + person, account, credit))

    def report(self, month="2023-11"):
        return jobs_reports.build_report(self.conn, self.cfg, month, self.clock.now())


class MonthlyReportTest(ReportCase):
    def test_totals_equal_usage_ledger(self):
        self.usage("pa", "acc1", 100.5, T0)
        self.usage("pa", "acc2", 40, T0 + 60)
        self.usage("pb", "acc1", 59.5, T0 + 120)
        self.usage("pb", "acc2", 10, T0 + 5 * DAY)
        self.usage("pa", "acc1", 999, T0 + 30 * DAY)        # 12 月，不进 11 月
        rep = self.report()
        ledger = self.conn.execute("SELECT SUM(credit) FROM usage WHERE period_end < ?",
                                   (T0 + 20 * DAY,)).fetchone()[0]
        self.assertEqual(ledger, 210.0)
        self.assertEqual(rep["pool_usage_total"], ledger)
        self.assertEqual(sum(x["credit"] for x in rep["per_person"]), ledger)
        self.assertEqual(sum(x["credit"] for x in rep["per_account"]), ledger)
        self.assertEqual({x["person_id"]: x["credit"] for x in rep["per_person"]}, {"pa": 140.5, "pb": 69.5})
        self.assertEqual({x["account_id"]: x["credit"] for x in rep["per_account"]},
                         {"acc1": 160.0, "acc2": 50.0})
        self.assertEqual(rep["per_account"][0]["alias"], "别名acc1")
        self.assertEqual(rep["month"], "2023-11")

    def test_month_boundary_is_utc(self):
        self.usage("pa", "acc1", 1, 1698796800.0 - 1)        # 2023-10-31 23:59:59
        self.usage("pa", "acc1", 2, 1698796800.0)            # 2023-11-01 00:00:00
        self.usage("pa", "acc1", 4, 1701388800.0)            # 2023-12-01 00:00:00
        self.assertEqual(self.report("2023-11")["pool_usage_total"], 2)
        self.assertEqual(self.report("2023-12")["pool_usage_total"], 4)

    def test_empty_month(self):
        rep = self.report("2023-01")
        self.assertEqual((rep["pool_usage_total"], rep["per_person"], rep["per_account"], rep["stop_count"]),
                         (0, [], [], 0))

    def test_recon_per_account_diff_single_listed(self):
        self.conn.execute("INSERT INTO recon(day, account_id, account_delta, reported_sum, diff) VALUES ('2023-11-01','acc1',100,60,40)")
        self.conn.execute("INSERT INTO recon(day, account_id, account_delta, reported_sum, diff) VALUES ('2023-11-02','acc1',100,90,10)")
        self.conn.execute("INSERT INTO recon(day, account_id, account_delta, reported_sum, diff) VALUES ('2023-12-01','acc1',100,0,100)")
        rec = self.report()["recon"]
        self.assertEqual(len(rec), 1)
        self.assertEqual((rec[0]["used_delta"], rec[0]["reported_sum"], rec[0]["diff"]), (200, 150, 50))
        self.assertAlmostEqual(rec[0]["diff_ratio"], 0.25)

    def test_stop_count(self):
        for ts, typ, target in ((T0, alerts.ACCOUNT_STOP, "acc1|us-east-1"), (T0 + DAY, alerts.ACCOUNT_STOP, "acc1|us-east-1"),
                                (T0 + DAY, alerts.ACCOUNT_STOP, "acc1|eu-central-1"),
                                (T0 + 2 * DAY, alerts.TOKEN_INVALID, "acc1"), (T0 + 30 * DAY, alerts.ACCOUNT_STOP, "acc2|us-east-1")):
            self.conn.execute("INSERT INTO alerts(type,target,created_at) VALUES (?,?,?)", (typ, target, ts))
        self.assertEqual(self.report()["stop_count"], 2)         # 同号同区每天重记不重复数；别的类型和别的月不算

    def test_monthly_job_reports_previous_month_and_pushes(self):
        self.usage("pa", "acc1", 70, T0)
        self.clock.set(1701388800.0 + 3600)                  # 2023-12-01 01:00
        runner = jobs_runner.JobRunner(self.app)
        jobs_reports.register(runner)
        rep = None
        runner.jobs["monthly_report"].fn  # 任务已登记
        conn = self.app.open_conn()
        try:
            rep = jobs_reports.monthly_report(jobs_runner.JobContext(self.app, conn, self.clock.now()))
        finally:
            conn.close()
        self.assertEqual(rep["month"], "2023-11")
        self.assertEqual(len(self.sent), 1)
        self.assertIn("2023-11", self.sent[0])
        self.assertIn("70", self.sent[0])

    def test_prev_month_across_year(self):
        self.assertEqual(jobs_reports.prev_month(1704067200.0 + 10), "2023-12")   # 2024-01-01
        self.assertEqual(jobs_reports.prev_month(1701388800.0 + 10), "2023-11")   # 2023-12-01


class IdleReviewTest(ReportCase):
    def borrow(self, account, ago_days):
        self.conn.execute("INSERT INTO leases(account_id, person_id, expires_at, created_at) VALUES (?,?,?,?)",
                          (account, "pa", T0, T0 - ago_days * DAY))
        self.conn.execute("UPDATE accounts SET created_at=? WHERE id=?", (T0 - 100 * DAY, account))

    def ids(self):
        return [x["account_id"] for x in self.report()["review_list"]]

    def test_30_days_in_29_days_out(self):
        self.borrow("acc1", 30)
        self.borrow("acc2", 29)
        self.assertEqual(self.ids(), ["acc1"])
        item = self.report()["review_list"][0]
        self.assertEqual(item["alias"], "别名acc1")
        self.assertTrue(item["last_borrowed_at"].endswith("Z"))

    def test_latest_borrow_counts(self):
        self.borrow("acc1", 60)
        self.borrow("acc1", 5)
        self.assertNotIn("acc1", self.ids())

    def test_never_borrowed_counts_from_join_date(self):
        self.conn.execute("UPDATE accounts SET created_at=? WHERE id='acc1'", (T0 - 31 * DAY,))
        self.conn.execute("UPDATE accounts SET created_at=? WHERE id='acc2'", (T0 - 10 * DAY,))
        rep = self.report()
        self.assertEqual([x["account_id"] for x in rep["review_list"]], ["acc1"])
        self.assertIsNone(rep["review_list"][0]["last_borrowed_at"])

    def test_disabled_account_not_listed(self):
        self.borrow("acc1", 90)
        db.set_account_status(self.conn, "acc1", "disabled", now=T0)
        self.assertNotIn("acc1", self.ids())

    def test_days_follow_config(self):
        self.borrow("acc1", 10)
        config.set_value(self.conn, "idle_review_days", 7)
        self.assertEqual(self.ids(), ["acc1"])


if __name__ == "__main__":
    unittest.main()
