"""报告页趋势：每日用量曲线、本月对比上月同期、月底预测，和「月底前额度会用完」告警。

时间都按北京时间（UTC+8）切天；下面 epoch() 给的是 UTC 时刻，注释里写了对应的北京时间。
"""
import unittest
from datetime import datetime, timezone

import _support  # noqa: F401  整进程防护
import test_poolsvc_alerts as A
import test_poolsvc_web_people as P
from poolsvc import alerts, db


def epoch(y, m, d, hh=12, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=timezone.utc).timestamp()


NOW = epoch(2026, 12, 16, 12)          # 北京时间 12 月 16 日 20:00


class TrendCase(P.WebCase):
    def setUp(self):
        super().setUp()
        self.clock.set(NOW)
        self.add_account("acc1", "号一")
        self.add_account("acc2", "号二")

    def use(self, rid, person, account, credit, when):
        self.add_usage(rid, person, "dev-pa", account, credit, when=when)

    def trend(self, q=""):
        st, d, _ = self.get("/api/v1/web/reports/trend" + q)
        self.assertEqual(st, 200)
        return d

    def day(self, d, key):
        return {x["day"]: x["credit"] for x in d["daily"]}[key]

    def limit(self, aid, quota, used=0):
        db.update_account_usage(self.conn, aid, used=used, quota_limit=quota, overage=0, reset_day=None, read_at=NOW)


class DailyTest(TrendCase):
    def test_days_are_cut_in_beijing_time_and_filters_work(self):
        self.use("u1", "pu", "acc1", 10, epoch(2026, 12, 1, 16, 30))    # 北京 12-02 00:30
        self.use("u2", "pa", "acc2", 5, epoch(2026, 12, 2, 3))          # 北京 12-02 11:00
        self.use("u3", "pa", "acc1", 7, epoch(2026, 12, 15, 20))        # 北京 12-16 04:00
        d = self.trend()
        self.assertEqual(d["timezone"], "Asia/Shanghai")
        self.assertEqual(len(d["daily"]), 31)
        self.assertEqual(self.day(d, "2026-12-02"), 15)
        self.assertEqual(self.day(d, "2026-12-16"), 7)
        self.assertEqual(self.day(d, "2026-12-01"), 0)
        d = self.trend("?account_id=acc1")
        self.assertEqual((self.day(d, "2026-12-02"), self.day(d, "2026-12-16")), (10, 7))
        d = self.trend("?person_id=pa")
        self.assertEqual((self.day(d, "2026-12-02"), self.day(d, "2026-12-16")), (5, 7))
        d = self.trend("?account_id=acc2&person_id=pu")
        self.assertEqual(sum(x["credit"] or 0 for x in d["daily"]), 0)

    def test_month_boundary_follows_beijing_midnight(self):
        self.use("a", "pu", "acc1", 1, epoch(2026, 11, 30, 15, 59))     # 北京 11-30 23:59，算 11 月
        self.use("b", "pu", "acc1", 2, epoch(2026, 11, 30, 16, 0))      # 北京 12-01 00:00，算 12 月
        self.use("c", "pu", "acc1", 4, epoch(2026, 12, 31, 15, 59))     # 北京 12-31 23:59，算 12 月
        self.use("d", "pu", "acc1", 8, epoch(2026, 12, 31, 16, 0))      # 北京 01-01 00:00，算下年 1 月
        self.clock.set(epoch(2027, 1, 5))                               # 12 月整月都在过去，曲线才有 31 号的点
        dec = self.trend("?month=2026-12")["daily"]
        self.assertEqual((dec[0]["credit"], dec[-1]["credit"]), (2, 4))
        nov = self.trend("?month=2026-11")["daily"]
        self.assertEqual(nov[-1]["credit"], 1)
        jan = self.trend("?month=2027-01")["daily"]
        self.assertEqual((len(jan), jan[0]["credit"]), (31, 8))

    def test_no_data_is_all_zero_not_error(self):
        d = self.trend()
        self.assertEqual(sum(x["credit"] or 0 for x in d["daily"]), 0)
        self.assertEqual(d["forecast"]["predicted_month_total"], 0)
        self.assertFalse(d["forecast"]["will_run_out"])
        self.assertIsNone(d["forecast"]["exhaust_date"])

    def test_bad_month_is_400_and_viewer_can_read(self):
        self.assertEqual(self.get("/api/v1/web/reports/trend?month=2026-13")[0], 400)
        self.assertEqual(self.get("/api/v1/web/reports/trend", who="pv")[0], 200)
        self.assertEqual(self.get("/api/v1/web/reports/trend", who=None)[0], 401)

    def test_existing_reports_response_keeps_its_keys(self):
        st, d, _ = self.get("/api/v1/web/reports")
        self.assertEqual(sorted(d), ["month", "per_account", "per_device", "per_person", "pool_usage_reported",
                                     "pool_usage_source", "pool_usage_total", "recon", "review_list", "stop_count"])


class CompareTest(TrendCase):
    def test_same_period_last_month(self):
        self.use("u1", "pu", "acc1", 10, epoch(2026, 12, 1, 16, 30))
        self.use("u2", "pa", "acc2", 5, epoch(2026, 12, 2, 3))
        self.use("u3", "pa", "acc1", 7, epoch(2026, 12, 15, 20))
        self.use("n1", "pu", "acc1", 40, epoch(2026, 11, 16, 12))       # 北京 11-16 20:00，在 1-16 号内
        self.use("n2", "pu", "acc1", 99, epoch(2026, 11, 16, 16, 30))   # 北京 11-17 00:30，不算
        c = self.trend()["compare"]
        self.assertEqual((c["this_days"], c["prev_days"]), (16, 16))
        self.assertEqual((c["this_total"], c["prev_total"], c["diff"]), (22, 40, -18))
        self.assertTrue(c["prev_has_data"])
        self.assertEqual(c["pct"], -45.0)

    def test_last_month_empty_gives_no_percent(self):
        self.use("u1", "pu", "acc1", 10, epoch(2026, 12, 5))
        self.use("n2", "pu", "acc1", 99, epoch(2026, 11, 20))           # 上月有数据但在 17 号之后，同期仍为空
        c = self.trend()["compare"]
        self.assertFalse(c["prev_has_data"])
        self.assertIsNone(c["pct"])
        self.assertEqual((c["this_total"], c["prev_total"]), (10, 0))

    def test_shorter_last_month_is_capped(self):
        self.clock.set(epoch(2027, 3, 31, 4))                           # 北京 3 月 31 日 12:00
        self.use("f1", "pu", "acc1", 3, epoch(2027, 2, 28, 12))
        self.use("m1", "pu", "acc1", 6, epoch(2027, 3, 30))
        c = self.trend()["compare"]
        self.assertEqual((c["this_days"], c["prev_days"], c["prev_month"]), (31, 28, "2027-02"))
        self.assertEqual((c["this_total"], c["prev_total"], c["pct"]), (6, 3, 100.0))

    def test_january_compares_with_december(self):
        self.clock.set(epoch(2027, 1, 10))
        self.use("d1", "pu", "acc1", 5, epoch(2026, 12, 3))
        self.use("j1", "pu", "acc1", 10, epoch(2027, 1, 3))
        c = self.trend()["compare"]
        self.assertEqual((c["prev_month"], c["pct"]), ("2026-12", 100.0))

    def test_past_month_uses_whole_month_and_has_no_forecast(self):
        self.use("n1", "pu", "acc1", 40, epoch(2026, 11, 30, 3))
        d = self.trend("?month=2026-11")
        self.assertEqual(d["compare"]["this_days"], 30)
        self.assertIsNone(d["forecast"])


class ForecastTest(TrendCase):
    """设备上报来源（库里没有槽快照）：近 7 天日均 x 到月底剩余天数，对比没停借的槽还能借的额度。"""

    def setUp(self):
        super().setUp()
        self.use("u1", "pu", "acc1", 10, epoch(2026, 12, 12, 4))     # 北京 12-12 12:00，这是有记录的第一天
        self.use("u2", "pa", "acc2", 12, epoch(2026, 12, 14, 4))

    def test_enough_quota(self):
        self.limit("acc1", 100)
        f = self.trend()["forecast"]
        self.assertEqual(f["method"], "recent_avg_vs_remaining_quota")
        self.assertEqual(f["used_so_far"], 22)
        self.assertAlmostEqual(f["recorded_days"], 4 + 20 / 24, places=3)         # 12-12 0 点到 12-16 20 点，不是从 1 号算
        self.assertAlmostEqual(f["daily_avg"], 22 / (4 + 20 / 24), places=4)
        self.assertAlmostEqual(f["predicted_month_total"], 22 + f["daily_avg"] * (15 + 4 / 24), places=2)
        self.assertEqual((f["quota_total"], f["remaining_quota"]), (100, 100))
        self.assertFalse(f["will_run_out"])
        self.assertEqual(f["resets_on"], "2027-01-01")

    def test_runs_out_before_month_end(self):
        self.limit("acc1", 30, used=22)
        f = self.trend()["forecast"]
        self.assertTrue(f["will_run_out"])
        self.assertEqual(f["exhaust_date"], "2026-12-18")             # 还能借 8，日均约 4.55，约 1.8 天后
        self.assertTrue(f["enough_data"])

    def test_already_over_quota_exhausts_today(self):
        self.limit("acc1", 20, used=22)                                # 到停借线：还能借 0
        f = self.trend()["forecast"]
        self.assertEqual((f["will_run_out"], f["exhaust_date"], f["remaining_quota"]), (True, "2026-12-16", 0))

    def test_unknown_or_disabled_accounts_do_not_count(self):
        self.limit("acc1", 0)                                        # 上限未知
        f = self.trend()["forecast"]
        self.assertIsNone(f["quota_total"])
        self.assertFalse(f["will_run_out"])
        self.limit("acc2", 5)
        db.wipe_account_token(self.conn, "acc2", now=NOW)                   # 已移出的号不算
        self.assertIsNone(self.trend()["forecast"]["quota_total"])

    def test_forecast_ignores_filters(self):
        self.limit("acc1", 30)
        self.assertEqual(self.trend("?person_id=pu")["forecast"]["used_so_far"], 22)


class ForecastAlertTest(A.AlertCase):
    def use(self, rid, credit, when):
        self.conn.execute("INSERT INTO usage(report_id, period_start, period_end, person_id, device_id, account_id, credit) "
                          "VALUES (?,?,?,?,?,?,?)", (rid, when - 600, when, "pa", "dev-x", "ok0", credit))

    def test_orange_alert_once_per_day_then_again_next_day(self):
        self.clock.set(NOW)
        self.use("u1", 30000, epoch(2026, 12, 12))                    # 还能借 4 x 10000，近 7 天日均约 6200，约 12-23 用完
        self.run_alerts()
        self.run_alerts()
        self.assertEqual([r[:2] for r in self.rows(alerts.QUOTA_FORECAST)], [("quota_forecast", "pool")])
        self.assertEqual(alerts.CARD_META[alerts.QUOTA_FORECAST][1], alerts.notify.ORANGE)
        self.assertIn("月底前额度会用完", str(self.sent))
        self.assertIn("2026-12-23", str(self.sent))
        self.clock.set(NOW + A.DAY)
        self.run_alerts()
        self.assertEqual(len(self.rows(alerts.QUOTA_FORECAST)), 2)

    def test_recovers_when_forecast_is_fine(self):
        self.clock.set(NOW)
        self.use("u1", 30000, epoch(2026, 12, 10))
        self.run_alerts()
        self.conn.execute("DELETE FROM usage")
        self.run_alerts()
        self.assertEqual(self.rows(alerts.QUOTA_FORECAST)[0][3], 1)    # 已处理

    def test_no_alert_in_first_three_days_or_without_data(self):
        self.clock.set(epoch(2026, 12, 2, 12))                         # 本月才过 1.8 天
        self.use("u1", 30000, epoch(2026, 12, 1, 20))
        self.run_alerts()
        self.assertEqual(self.rows(alerts.QUOTA_FORECAST), [])
        self.clock.set(NOW)
        self.conn.execute("DELETE FROM usage")
        self.run_alerts()
        self.assertEqual(self.rows(alerts.QUOTA_FORECAST), [])


if __name__ == "__main__":
    unittest.main()
