"""报告页改用号池定时读额度记下的每日槽快照（slot_daily）：全池用量、每日曲线、本月对比、月底预测。

时间按北京时间切天。设备上报的 usage 只在「按人员筛选」或「库里一份快照都没有」时用。
"""
import unittest

import _support  # noqa: F401  整进程防护
import test_poolsvc_report_trend as T
from poolsvc import alerts, db, jobs_quota, report_trend

epoch = T.epoch


class SnapCase(T.TrendCase):
    def snap(self, aid, region, used, when):
        db.record_slot_daily(self.conn, aid, region, used, when)

    def daily(self, q=""):
        return {x["day"]: x["credit"] for x in self.trend(q)["daily"]}

    def base(self, *slots):
        """每个槽有史以来第一份快照只当基线。这些测试要的是「后面的读数算用量」，先在 10 月给槽记一份基线。"""
        for aid, region in slots:
            self.snap(aid, region, 0, epoch(2026, 10, 1, 4))


class SnapshotUsageTest(SnapCase):
    def test_pool_total_and_curve_come_from_pool_reads_when_devices_reported_nothing(self):
        self.base(("acc1", "us-east-1"), ("acc2", "us-east-1"))
        self.snap("acc1", "us-east-1", 7654, epoch(2026, 12, 10, 4))       # 北京 12-10 12:00
        self.snap("acc2", "us-east-1", 100, epoch(2026, 12, 10, 4))
        self.snap("acc1", "us-east-1", 7754, epoch(2026, 12, 11, 4))
        st, rep, _ = self.get("/api/v1/web/reports?month=2026-12")
        self.assertEqual(rep["pool_usage_total"], 7854)
        self.assertEqual(rep["per_person"], [])                            # 谁用了多少仍只看设备上报
        d = self.trend()
        self.assertEqual(d["source"], "pool_reads")
        days = self.daily()
        self.assertEqual((days["2026-12-10"], days["2026-12-11"]), (7754, 100))
        f = d["forecast"]
        self.assertEqual((f["source"], f["used_so_far"]), ("pool_reads", 7854))
        self.assertGreater(f["daily_avg"], 0)

    def test_days_after_today_are_none_not_zero_and_missing_days_are_none(self):
        self.base(("acc1", "us-east-1"))
        self.snap("acc1", "us-east-1", 100, epoch(2026, 12, 3, 4))
        self.snap("acc1", "us-east-1", 400, epoch(2026, 12, 6, 4))         # 4、5 号没读数
        days = self.daily()
        self.assertEqual((days["2026-12-03"], days["2026-12-06"]), (100, 300))   # 缺的两天增量并到 6 号
        self.assertIsNone(days["2026-12-04"])
        self.assertIsNone(days["2026-12-05"])
        self.assertIsNone(days["2026-12-01"])
        self.assertIsNone(days["2026-12-17"])                              # 今天是 12-16，之后不画点
        self.assertIsNone(days["2026-12-31"])
        self.assertEqual(sum(v for v in days.values() if v is not None), 400)

    def test_month_start_reset_and_in_month_drop(self):
        self.base(("acc1", "us-east-1"))
        self.snap("acc1", "us-east-1", 9000, epoch(2026, 11, 30, 4))
        self.snap("acc1", "us-east-1", 120, epoch(2026, 12, 1, 4))         # 新月第一次读数：读数本身是本月已用
        self.snap("acc1", "us-east-1", 200, epoch(2026, 12, 2, 4))
        self.snap("acc1", "us-east-1", 50, epoch(2026, 12, 3, 4))          # 月内读数变小：当作重置，取新读数
        days = self.daily()
        self.assertEqual((days["2026-12-01"], days["2026-12-02"], days["2026-12-03"]), (120, 80, 50))
        self.assertEqual(self.daily("?month=2026-11")["2026-11-30"], 9000)

    def test_compare_this_month_with_last_month_same_days(self):
        self.base(("acc1", "us-east-1"))
        self.snap("acc1", "us-east-1", 300, epoch(2026, 11, 10, 4))
        self.snap("acc1", "us-east-1", 500, epoch(2026, 11, 16, 4))        # 上月 1-16 号共 500
        self.snap("acc1", "us-east-1", 900, epoch(2026, 11, 20, 4))        # 17 号之后不算同期
        self.snap("acc1", "us-east-1", 250, epoch(2026, 12, 5, 4))
        self.snap("acc1", "us-east-1", 350, epoch(2026, 12, 15, 4))
        c = self.trend()["compare"]
        self.assertEqual((c["this_total"], c["prev_total"], c["diff"], c["pct"]), (350, 500, -150, -30.0))
        self.assertTrue(c["prev_has_data"])

    def test_last_month_without_reads_has_no_percent(self):
        self.base(("acc1", "us-east-1"))
        self.snap("acc1", "us-east-1", 250, epoch(2026, 12, 5, 4))
        c = self.trend()["compare"]
        self.assertEqual((c["this_total"], c["prev_total"], c["prev_has_data"], c["pct"]), (250, 0, False, None))

    def test_account_filter_and_person_filter(self):
        self.base(("acc1", "us-east-1"), ("acc2", "us-east-1"))
        self.use("u1", "pa", "acc1", 5, epoch(2026, 12, 10, 4))            # 设备上报
        self.snap("acc1", "us-east-1", 100, epoch(2026, 12, 10, 4))
        self.snap("acc2", "us-east-1", 40, epoch(2026, 12, 10, 4))
        self.assertEqual(self.daily("?account_id=acc2")["2026-12-10"], 40)
        d = self.trend("?person_id=pa")
        self.assertEqual(d["source"], "device_reports")                    # 人员筛选只能用设备上报
        self.assertEqual({x["day"]: x["credit"] for x in d["daily"]}["2026-12-10"], 5)
        self.assertIsNone({x["day"]: x["credit"] for x in d["daily"]}["2026-12-17"])

    def test_without_any_snapshot_falls_back_to_device_reports(self):
        self.use("u1", "pa", "acc1", 5, epoch(2026, 12, 10, 4))
        d = self.trend()
        self.assertEqual(d["source"], "device_reports")
        self.assertEqual(self.daily()["2026-12-10"], 5)
        st, rep, _ = self.get("/api/v1/web/reports?month=2026-12")
        self.assertEqual(rep["pool_usage_total"], 5)

    def test_same_day_reread_keeps_last_reading(self):
        self.base(("acc1", "us-east-1"))
        self.snap("acc1", "us-east-1", 100, epoch(2026, 12, 10, 1))
        self.snap("acc1", "us-east-1", 130, epoch(2026, 12, 10, 9))
        self.assertEqual(self.daily()["2026-12-10"], 130)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM slot_daily WHERE day >= '2026-12-01'").fetchone()[0], 1)

    def test_first_snapshot_is_baseline_not_that_days_usage(self):
        self.snap("acc1", "us-east-1", 39000, epoch(2026, 12, 15, 4))      # 接入号池时已用 39000：基线
        d = self.trend()
        self.assertIsNone(self.daily()["2026-12-15"])                      # 只有基线：不画点
        self.assertEqual(d["first_snapshot_day"], "2026-12-15")
        self.assertEqual(d["forecast"]["used_so_far"], 39000)              # T110：预测的已用含基线，和全池用量卡同口径
        self.assertEqual(d["compare"]["this_total"], 0)
        st, rep, _ = self.get("/api/v1/web/reports?month=2026-12")
        self.assertEqual(rep["pool_usage_total"], 39000)                   # 全池用量卡是本月累计，含基线
        self.snap("acc1", "us-east-1", 39050, epoch(2026, 12, 16, 4))
        self.assertEqual(self.daily()["2026-12-16"], 50)                   # 第二天 = 当天快照 - 前一天快照
        self.assertIsNone(self.daily()["2026-12-15"])

    def test_new_slot_baseline_does_not_hide_other_slots_usage(self):
        self.base(("acc1", "us-east-1"))
        self.snap("acc1", "us-east-1", 10, epoch(2026, 12, 10, 4))
        self.snap("acc2", "us-east-1", 5000, epoch(2026, 12, 10, 4))       # 新号当天入池：基线
        self.assertEqual(self.daily()["2026-12-10"], 10)

    def test_snapshot_day_is_beijing_day(self):
        self.snap("acc1", "us-east-1", 10, epoch(2026, 12, 9, 16, 30))     # 北京 12-10 00:30
        self.assertEqual(self.conn.execute("SELECT day FROM slot_daily").fetchone()[0], "2026-12-10")


class QuotaTotalTest(SnapCase):
    def test_total_counts_every_known_slot_of_non_disabled_accounts(self):
        for aid, region, limit in (("acc1", "us-east-1", 10000), ("acc1", "eu-central-1", 5000),
                                   ("acc2", "us-east-1", 10000), ("acc2", "eu-central-1", 0)):
            db.update_account_usage(self.conn, aid, used=0, quota_limit=limit, overage=0, reset_day=None,
                                    read_at=T.NOW, region=region)
        self.assertEqual(report_trend.pool_quota_total(self.conn), (25000, 1))     # 上限未知的槽不加，只数个数
        self.conn.execute("UPDATE accounts SET status='disabled' WHERE id='acc2'")      # 停用但没移出（令牌还在）：仍算
        self.assertEqual(report_trend.pool_quota_total(self.conn), (25000, 1))
        db.wipe_account_token(self.conn, "acc2", now=T.NOW)                              # 已移出：不算
        self.assertEqual(report_trend.pool_quota_total(self.conn), (15000, 0))


class OverviewRegionsTest(SnapCase):
    def regions(self):
        from poolsvc import routes_web_a
        return routes_web_a._regions(self.conn, alerts.sched_cfg(self.conn, self.app.cfg), T.NOW)

    def test_removed_accounts_are_not_counted_in_region_slots_or_quota(self):
        for aid in ("acc1", "acc2"):
            db.update_account_usage(self.conn, aid, used=100, quota_limit=10000, overage=0, reset_day=None,
                                    read_at=T.NOW, region="us-east-1")
        us = self.regions()[0]
        self.assertEqual((us["total_slots"], us["limit_sum"], us["used_sum"]), (2, 20000, 200))
        db.wipe_account_token(self.conn, "acc2", now=T.NOW)
        us = self.regions()[0]
        self.assertEqual((us["total_slots"], us["available_slots"], us["limit_sum"], us["used_sum"]),
                         (1, 1, 10000, 100))


class JobWritesSnapshotTest(SnapCase):
    def test_write_slot_records_snapshot_and_skips_ignored_lower_reading(self):
        p = {"region": "us-east-1", "used": 700.0, "limit": 10000.0, "overage": 0, "resets": None, "email": None}
        jobs_quota._write_slot(self.conn, "acc1", p, T.NOW)
        self.assertEqual(self.conn.execute("SELECT account_id, region, used FROM slot_daily").fetchall(),
                         [("acc1", "us-east-1", 700.0)])
        jobs_quota._write_slot(self.conn, "acc1", dict(p, used=300.0), T.NOW + 60)       # 比库里低、没到重置日：忽略
        self.assertEqual(self.conn.execute("SELECT used FROM slot_daily").fetchall(), [(700.0,)])


class ForecastAlertFromReadsTest(T.A.AlertCase):
    def test_quota_forecast_alert_uses_snapshots(self):
        self.clock.set(T.NOW)
        db.record_slot_daily(self.conn, "ok0", "us-east-1", 0, epoch(2026, 10, 1))          # 基线
        db.record_slot_daily(self.conn, "ok0", "us-east-1", 30000, epoch(2026, 12, 10))
        self.run_alerts()
        self.assertEqual([r[:2] for r in self.rows(alerts.QUOTA_FORECAST)], [("quota_forecast", "pool")])


if __name__ == "__main__":
    unittest.main()
