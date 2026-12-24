"""号池报告修复（T99）：月底预测用剩余额度、日均按记录天数、每日图第一天不漏、停借次数按号区去重、差额表排除已移出的号。

数字取自线上排查（2026-12-23 10:00 北京时间）：loopool-02 当天 45.16、03 当天 308.85、05 当天 11.47，
kiro-01 美国 676.33，loopool-01 27.25；还能借的号合计约 5,694。
"""
import unittest
from types import SimpleNamespace

import _support  # noqa: F401  整进程防护
import test_poolsvc_report_snapshots as S
import test_poolsvc_report_trend as T
from poolsvc import db, jobs_recon, jobs_reports, report_trend

epoch = T.epoch
NOW = epoch(2026, 12, 23, 2, 0)            # 北京时间 12-23 10:00
US, EU = "us-east-1", "eu-central-1"

# (账号, 区域, 上限, 现在已用)
SLOTS = (("lp01", US, 1000, 131.26), ("lp02", US, 1000, 45.16), ("lp03", US, 1000, 308.85),
         ("lp05", US, 1000, 11.47), ("lp04", US, 1000, 1000), ("k01", US, 10000, 7808.85),
         ("k01", EU, 10000, 10000), ("k02", US, 10000, 15110), ("k02", EU, 10000, 10000))
REMAINING = 818.74 + 904.84 + 641.15 + 938.53 + 1691.15          # 借出线以下槽还能借的合计 4994.41


class Live(S.SnapCase):
    """线上那天的库：5 个能借的槽、4 个已停借的槽，读数按线上排查还原。"""

    def setUp(self):
        super().setUp()
        self.clock.set(NOW)
        for aid in ("lp01", "lp02", "lp03", "lp04", "lp05", "k01", "k02"):
            self.add_account(aid, aid)
        for aid, region, limit, used in SLOTS:
            db.update_account_usage(self.conn, aid, used=used, quota_limit=limit, overage=0, reset_day=None,
                                    read_at=NOW, region=region)

    def snapshots(self):
        d22, d23, early = epoch(2026, 12, 22, 4), NOW, epoch(2026, 12, 22, 17)      # 12-22 12:00、12-23 10:00、12-23 01:00
        self.snap("k01", US, 7132.52, d22)
        self.snap("k01", US, 7808.85, d23)                                          # 当天 676.33
        self.snap("lp01", US, 104.01, d22)
        self.snap("lp01", US, 131.26, d23)                                          # 当天 27.25
        for aid, last in (("lp02", 45.16), ("lp03", 308.85), ("lp05", 11.47)):      # 12-23 才入池：当天第一次读 0
            self.snap(aid, US, 0, early)
            self.snap(aid, US, last, d23)
        for aid, region, used in (("lp04", US, 1000), ("k01", EU, 10000), ("k02", US, 15110), ("k02", EU, 10000)):
            self.snap(aid, region, used, d22)
            self.snap(aid, region, used, d23)

    def fc(self):
        return report_trend.forecast(self.conn, NOW)


class ForecastTest(Live):
    def test_remaining_quota_counts_only_slots_not_stopped_and_not_removed(self):
        self.snapshots()
        f = self.fc()
        self.assertAlmostEqual(f["remaining_quota"], REMAINING, places=2)
        self.assertEqual(f["quota_total"], 1000 * 5 + 10000 * 4)               # 总额度 45,000 还在
        db.wipe_account_token(self.conn, "k01", now=NOW)                        # 移出后它的槽不再算
        self.assertAlmostEqual(self.fc()["remaining_quota"], REMAINING - 1691.15, places=2)

    def test_real_numbers_say_not_enough(self):
        """剩余可借约 5,694，近 7 天日均约 755，到月底还有约 8.6 天：要用约 6,477，不够。旧算法拿 45,000 比，说「够」。"""
        self.snapshots()
        f = self.fc()
        self.assertAlmostEqual(f["used_so_far"], 44415.59, places=2)            # T110：已用含接入前用量（基线），和页面头部同口径
        self.assertAlmostEqual(f["daily_avg"], 1069.06 / (34 / 24), places=2)    # 日均仍只算接入后的增量
        self.assertTrue(f["will_run_out"])
        self.assertEqual(f["exhaust_date"], "2026-12-30")
        self.assertAlmostEqual(f["predicted_month_total"], f["used_so_far"] + f["daily_avg"] * f["days_left"], places=1)
        self.assertTrue(self.trend()["forecast"]["will_run_out"])

    def test_enough_when_remaining_covers_the_rest_of_the_month(self):
        self.snapshots()
        db.update_account_usage(self.conn, "k01", used=0, quota_limit=10000, overage=0, reset_day=None,
                                read_at=NOW, region=US)                         # 美国区没用过：剩 10,000
        f = self.fc()
        self.assertFalse(f["will_run_out"])
        self.assertIsNone(f["exhaust_date"])

    def test_daily_avg_divides_by_recorded_days_not_days_since_the_first(self):
        now = epoch(2026, 12, 23, 4)                                            # 北京 12-23 12:00
        self.snap("lp01", US, 0, epoch(2026, 12, 20, 4))                        # 12-20 开始记录
        self.snap("lp01", US, 350, now)
        f = report_trend.forecast(self.conn, now)
        self.assertAlmostEqual(f["recorded_days"], 3.5, places=3)
        self.assertAlmostEqual(f["daily_avg"], 350 / 3.5, places=3)              # 旧算法 350 / 22.5

    def test_window_is_the_last_7_days(self):
        now = epoch(2026, 12, 23, 4)
        self.snap("lp01", US, 0, epoch(2026, 12, 1, 4))
        self.snap("lp01", US, 5000, epoch(2026, 12, 2, 4))                      # 7 天之前的量不进日均
        self.snap("lp01", US, 5070, now)
        f = report_trend.forecast(self.conn, now)
        self.assertAlmostEqual(f["used_so_far"], 5070, places=3)
        self.assertAlmostEqual(f["daily_avg"], 70 / 6.5, places=3)       # 12-17 0 点到 12-23 12 点，6.5 天

    def test_min_days_for_alert_counts_recorded_days(self):
        self.snapshots()
        self.assertFalse(self.fc()["enough_data"])                              # 只记了 1.4 天，本月已过 22 天也不够
        self.snap("lp01", US, 0, epoch(2026, 12, 19, 4))                        # 往前补一份 12-19 的读数
        self.conn.execute("DELETE FROM slot_daily WHERE account_id='lp01' AND day='2026-12-22'")
        self.assertTrue(self.fc()["enough_data"])                               # 记了 4.4 天

    def test_interface_keeps_old_keys(self):
        self.snapshots()
        for k in ("month", "method", "source", "elapsed_days", "days_in_month", "used_so_far", "daily_avg",
                  "predicted_month_total", "quota_total", "unknown_limit_slots", "enough_data", "will_run_out",
                  "exhaust_date", "resets_on"):
            self.assertIn(k, self.fc())


class DailyFirstDayTest(Live):
    def test_first_snapshot_day_counts_last_minus_first_reading_of_the_day(self):
        self.snapshots()
        days = self.daily()
        self.assertAlmostEqual(days["2026-12-23"], 1069.06, places=2)           # 旧算法 703.58，少了 loopool-02、03、05
        self.assertIsNone(days["2026-12-22"])                                   # 12-22 只有一份读数的槽：不画
        self.assertAlmostEqual(self.trend()["compare"]["this_total"], 1069.06, places=2)

    def test_loopool_02_45_16_is_in_the_point(self):
        self.snap("lp02", US, 0, epoch(2026, 12, 22, 17))
        self.snap("lp02", US, 45.16, NOW)
        self.assertAlmostEqual(self.daily()["2026-12-23"], 45.16, places=2)

    def test_amount_before_the_first_reading_is_not_counted(self):
        self.snap("lp02", US, 3000, epoch(2026, 12, 22, 17))                    # 接入前已经累计 3000
        self.snap("lp02", US, 3045.16, NOW)
        self.assertAlmostEqual(self.daily()["2026-12-23"], 45.16, places=2)

    def test_legacy_first_day_row_without_first_reading_stays_baseline(self):
        self.conn.execute("INSERT INTO slot_daily(day, account_id, region, used, read_at, first_used) "
                          "VALUES ('2026-12-23','lp02','%s',45.16,?,NULL)" % US, (NOW,))
        self.assertIsNone(self.daily()["2026-12-23"])

    def test_second_read_of_a_legacy_row_fills_first_reading_from_the_old_value(self):
        self.conn.execute("INSERT INTO slot_daily(day, account_id, region, used, read_at, first_used) "
                          "VALUES ('2026-12-23','lp02','%s',40,?,NULL)" % US, (NOW - 3600,))
        self.snap("lp02", US, 45.16, NOW)
        self.assertAlmostEqual(self.daily()["2026-12-23"], 5.16, places=2)

    def test_today_point_says_until_when(self):
        self.snapshots()
        d = self.trend()
        self.assertEqual((d["today"], d["as_of"]), ("2026-12-23", "10:00"))


class StopCountTest(Live):
    def alert(self, typ, target, when):
        self.conn.execute("INSERT INTO alerts(type,target,created_at) VALUES (?,?,?)", (typ, target, when))

    def test_counts_distinct_account_region_in_the_month(self):
        for t, target, when in (("account_stopped", "lp04|" + US, epoch(2026, 12, 22, 1)),
                                ("account_stopped", "lp04|" + US, epoch(2026, 12, 23, 0, 1)),     # 每天重复记
                                ("account_stopped", "k01|" + EU, epoch(2026, 12, 22, 9)),
                                ("account_stopped", "k02|" + US, epoch(2026, 12, 5)),
                                ("account_stopped", "k02|" + EU, epoch(2026, 12, 5)),
                                ("account_stopped", "k02|" + EU, epoch(2026, 11, 5)),            # 上月
                                ("token_invalid", "lp01", epoch(2026, 12, 5))):                  # 别的类型
            self.alert(t, target, when)
        st, rep, _ = self.get("/api/v1/web/reports")
        self.assertEqual(rep["stop_count"], 4)
        self.assertEqual(jobs_reports.build_report(self.conn, self.app.cfg, "2026-12", NOW)["stop_count"], 4)

    def test_server_side_stops_without_audit_rows_are_counted(self):
        self.alert("account_stopped", "lp04|" + US, epoch(2026, 12, 22, 1))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM audit WHERE action='account_stop'").fetchone()[0], 0)
        self.assertEqual(self.get("/api/v1/web/reports")[1]["stop_count"], 1)

    def test_header_comment_matches_the_code(self):
        self.assertNotIn("同号同天一条", jobs_reports.__doc__)


class ReconPageTest(Live):
    def test_removed_accounts_are_left_out_of_the_recon_table(self):
        for day, acc, delta in (("2026-12-20", "lp01", 100), ("2026-12-20", "lp02", 50)):
            self.conn.execute("INSERT INTO recon(day, account_id, account_delta, reported_sum, diff) VALUES (?,?,?,0,?)",
                              (day, acc, delta, delta))
        db.wipe_account_token(self.conn, "lp02", now=NOW)
        rec = self.get("/api/v1/web/reports")[1]["recon"]
        self.assertEqual([r["account_id"] for r in rec], ["lp01"])


    def test_device_reported_total_is_not_overwritten_by_the_recon_loop(self):
        self.add_usage("r1", "pa", "dev-pa", "lp01", 7, when=epoch(2026, 12, 20))
        self.conn.execute("INSERT INTO recon(day, account_id, account_delta, reported_sum, diff) VALUES "
                          "('2026-12-20','lp01',100,3,97)")
        rep = self.get("/api/v1/web/reports")[1]
        self.assertEqual((rep["pool_usage_reported"], rep["recon"][0]["reported_sum"]), (7, 3))


class ReconFirstReadingTest(Live):
    """差额和曲线同一口径：槽第一份快照那天之前的量不算；第一份快照那天只算当天最后读数减第一次读数。"""

    def used_delta(self, day, aid, region, delta):
        self.conn.execute("INSERT INTO used_delta(day, account_id, region, delta) VALUES (?,?,?,?)", (day, aid, region, delta))

    def run_job(self, now=epoch(2026, 12, 24, 1)):
        return jobs_recon.reconcile_pending(SimpleNamespace(conn=self.conn, now=now))

    def recon(self):
        return {(d, a): v for d, a, v in self.conn.execute("SELECT day, account_id, account_delta FROM recon")}

    def test_jump_before_and_on_the_first_snapshot_day_is_replaced_by_the_curve_value(self):
        self.snap("k01", US, 7116.7, epoch(2026, 12, 22, 2))
        self.snap("k01", US, 7808.85, epoch(2026, 12, 22, 14))                  # 12-22 当天 692.15
        self.used_delta("2026-12-20", "k01", US, 1500)                          # 第一份快照之前
        self.used_delta("2026-12-22", "k01", US, 6993.77)                       # 含第一次读数的跳变
        self.used_delta("2026-12-23", "k01", US, 10)
        self.used_delta("2026-12-22", "lp01", US, 5)                            # 没有快照的槽：原样
        self.run_job()
        got = self.recon()
        self.assertAlmostEqual(got[("2026-12-22", "k01")], 692.15, places=2)
        self.assertAlmostEqual(got[("2026-12-23", "k01")], 10, places=6)
        self.assertEqual(got[("2026-12-22", "lp01")], 5)
        self.assertEqual(got.get(("2026-12-20", "k01"), 0), 0)

    def test_old_recon_rows_with_the_jump_are_recomputed(self):
        self.snap("k01", US, 7116.7, epoch(2026, 12, 22, 2))
        self.snap("k01", US, 7808.85, epoch(2026, 12, 22, 14))
        self.used_delta("2026-12-22", "k01", US, 6993.77)
        self.conn.execute("INSERT INTO recon(day, account_id, account_delta, reported_sum, diff) VALUES "
                          "('2026-12-22','k01',6993.77,0,6993.77)")
        self.run_job()
        self.assertAlmostEqual(self.recon()[("2026-12-22", "k01")], 692.15, places=2)
        self.assertEqual(self.run_job(), 0)                                      # 再跑一次没有要改的

    def test_slot_without_first_reading_is_unchanged_when_no_snapshot_exists(self):
        self.used_delta("2026-12-21", "lp03", US, 12)
        self.assertEqual(self.run_job(), 1)
        self.assertEqual(self.recon()[("2026-12-21", "lp03")], 12)


if __name__ == "__main__":
    unittest.main()
