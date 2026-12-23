"""管理网页 B：报告页的数据接口 /api/v1/web/reports 和页面文件。"""
import json
import os
import shutil
import subprocess
import unittest
from datetime import datetime, timezone

import _support  # noqa: F401  整进程防护
import _poolsvc_web_src as W_SRC
import test_poolsvc_web_people as P
from poolsvc import audit, http_app



def epoch(y, m, d, hh=12):
    return datetime(y, m, d, hh, tzinfo=timezone.utc).timestamp()


class ReportsDataTest(P.WebCase):
    def setUp(self):
        super().setUp()
        self.clock.set(epoch(2026, 12, 16))
        self.add_account("acc1", "号一", last_lease_at=epoch(2026, 12, 10))
        self.add_account("acc2", "号二", last_lease_at=epoch(2026, 10, 1))      # 76 天没人借
        self.add_account("acc3", "号三", last_lease_at=epoch(2026, 10, 1), status="disabled")
        self.add_account("acc4", "号四")                                          # 从没借过，建号在今天
        for rid, person, account, credit, when in (
                ("u1", "pu", "acc1", 100, epoch(2026, 12, 2)),
                ("u2", "pa", "acc1", 50.5, epoch(2026, 12, 5)),
                ("u3", "pu", "acc2", 20, epoch(2026, 12, 9)),
                ("n1", "pu", "acc1", 70, epoch(2026, 11, 20)),                    # 上个月
                ("n2", "pu", "acc1", 1, epoch(2027, 1, 1, 0))):                   # 下个月
            self.add_usage(rid, person, "dev-pa", account, credit, when=when)
        for day, acc, delta, rep in (("2026-12-01", "acc1", 100, 90), ("2026-12-02", "acc1", 60, 60.5),
                                     ("2026-12-03", "acc2", 20, 20), ("2026-11-30", "acc1", 999, 0)):
            self.conn.execute("INSERT INTO recon(day, account_id, account_delta, reported_sum, diff) VALUES (?,?,?,?,?)", (day, acc, delta, rep, delta - rep))
        for ts, action in ((epoch(2026, 12, 5), "device_revoke"),):
            audit.write(self.conn, "pa", action, "acc1", now=ts)
        for ts, target in ((epoch(2026, 12, 3), "acc1|us-east-1"), (epoch(2026, 12, 4), "acc1|eu-central-1"),
                           (epoch(2026, 12, 4), "acc1|eu-central-1"), (epoch(2026, 11, 3), "acc1|us-east-1")):
            self.conn.execute("INSERT INTO alerts(type,target,created_at) VALUES ('account_stopped',?,?)", (target, ts))

    def report(self, q=""):
        st, d, _ = self.get("/api/v1/web/reports" + q)
        self.assertEqual(st, 200)
        return d

    def test_default_month_numbers(self):
        d = self.report()
        self.assertEqual(d["month"], "2026-12")
        self.assertEqual(d["pool_usage_total"], 170.5)
        self.assertEqual({r["person_id"]: r["credit"] for r in d["per_person"]}, {"pu": 120, "pa": 50.5})
        self.assertEqual({r["account_id"]: r["credit"] for r in d["per_account"]}, {"acc1": 150.5, "acc2": 20})
        self.assertEqual(d["per_person"][0]["name"] in ("成员丙", "管理员甲"), True)
        self.assertEqual(d["per_account"][0]["alias"], "号一")

    def test_three_totals_equal_raw_usage_sum(self):
        d = self.report("?month=2026-12")
        raw = self.conn.execute("SELECT SUM(credit) FROM usage WHERE period_end >= ? AND period_end < ?",
                                (epoch(2026, 12, 1, 0), epoch(2027, 1, 1, 0))).fetchone()[0]
        self.assertAlmostEqual(d["pool_usage_total"], raw, places=6)
        self.assertAlmostEqual(sum(r["credit"] for r in d["per_person"]), raw, places=6)
        self.assertAlmostEqual(sum(r["credit"] for r in d["per_account"]), raw, places=6)

    def test_other_month_and_empty_month(self):
        d = self.report("?month=2026-11")
        self.assertEqual(d["pool_usage_total"], 70)
        self.assertEqual(d["stop_count"], 1)
        e = self.report("?month=2025-01")
        self.assertEqual((e["pool_usage_total"], e["per_person"], e["per_account"], e["recon"], e["stop_count"]),
                         (0, [], [], [], 0))

    def test_recon_is_per_account_and_not_split_to_people(self):
        d = self.report()
        by = {r["account_id"]: r for r in d["recon"]}
        self.assertEqual(sorted(by), ["acc1", "acc2"])
        self.assertEqual((by["acc1"]["used_delta"], by["acc1"]["reported_sum"], by["acc1"]["diff"]), (160, 150.5, 9.5))
        self.assertAlmostEqual(by["acc1"]["diff_ratio"], 9.5 / 160, places=5)
        self.assertEqual((by["acc2"]["diff"], by["acc2"]["diff_ratio"]), (0, 0.0))
        self.assertNotIn("person_id", by["acc1"])

    def test_stop_count_only_counts_stops_in_month(self):
        self.assertEqual(self.report()["stop_count"], 2)

    def test_review_list(self):
        d = self.report()
        self.assertEqual([r["account_id"] for r in d["review_list"]], ["acc2"])    # acc3 已停用，acc4 刚建
        self.assertEqual(d["review_list"][0]["last_borrowed_at"], http_app.rfc3339(epoch(2026, 10, 1)))

    def test_review_list_skips_account_kept_by_t06(self):
        until = self.clock.now() + 30 * 86400            # 和 routes_accounts.keep 写的格式一样
        self.conn.execute("INSERT INTO config(key, value) VALUES(?,?)", ("review_until:acc2", json.dumps(until)))
        self.assertEqual(self.report()["review_list"], [])

    def test_bad_month(self):
        for q in ("?month=2026-13", "?month=2026-1", "?month=abc", "?month=2026-00"):
            self.assertEqual(self.get("/api/v1/web/reports" + q)[0], 400, q)

    def test_december_boundary_does_not_leak_january(self):
        self.assertEqual(self.report("?month=2026-12")["pool_usage_total"], 170.5)
        self.assertEqual(self.report("?month=2027-01")["pool_usage_total"], 1)

    def test_no_token_cipher_or_email(self):
        _, _, resp = self.get("/api/v1/web/reports")
        text = resp.body.decode("utf-8")
        for bad in ("CIPHER", "token", "@", P.DEV_TOKEN):
            self.assertNotIn(bad, text)

    def test_roles(self):
        self.assertEqual(self.get("/api/v1/web/reports", who="pv")[0], 200)
        self.assertEqual(self.get("/api/v1/web/reports", who="pu")[0], 403)
        self.assertEqual(self.get("/api/v1/web/reports", who=None)[0], 401)


class ReportsPageFileTest(unittest.TestCase):
    def setUp(self):
        self.src = W_SRC.page("Reports")

    def test_contract_and_testids(self):
        self.assertIn("import('./pages/Reports.jsx')", W_SRC.src("App.jsx"))
        for tid in ("reports-month-input", "reports-total", "reports-per-person", "reports-per-account", "reports-recon", "reports-review"):
            self.assertIn(tid, self.src)
        self.assertIn("'/api/v1/web/reports?month='", self.src)

    def test_chart_library_is_only_loaded_by_this_page(self):
        self.assertIn("React.lazy(() => import('../Chart.jsx'))", self.src)
        importers = [os.path.basename(p) for p in W_SRC.own_source_files() if p.endswith((".jsx", ".js")) and "from 'echarts" in W_SRC.read(p)]
        self.assertEqual(importers, ["Chart.jsx"])

    def test_no_token_no_raw_html(self):
        self.assertEqual(W_SRC.hits(self.src, W_SRC.RAW_HTML), [])
        self.assertEqual(W_SRC.hits(self.src, W_SRC.TOKEN_FIELDS, ignore_case=True), [])

    def test_csv_is_disabled_not_faked_and_daily_curve_uses_trend_api(self):
        self.assertGreaterEqual(self.src.count("<Pending"), 1)    # 每日用量已接真数据，只剩导出 CSV
        self.assertIn("/api/v1/web/reports/trend?month=", self.src)
        for tid in ("reports-daily", "reports-compare", "reports-forecast"):
            self.assertIn(tid, self.src)


if __name__ == "__main__":
    unittest.main()
