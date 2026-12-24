"""月底预测的「已用」要含接入号池之前已经用掉的量（基线），和报告页头部「本月已用」同口径。
日均、还能借、用完日期仍只看接入后的增量。"""
import unittest

import _support  # noqa: F401  整进程防护
import test_poolsvc_t99_report_fix as L
from poolsvc import alerts, report_trend

NOW, US = L.NOW, L.US


class ForecastBaselineTest(L.Live):
    def seed(self):
        """lp01 接入时已用 40,000（基线），12-22 到 12-23 又用了 3,000。"""
        self.snapshots()
        self.snap("base1", US, 40000, L.epoch(2026, 12, 20, 4))        # 12-20 开始记录，够天数发告警
        self.snap("base1", US, 43000, NOW)

    def test_used_so_far_is_the_page_total_with_baseline(self):
        self.seed()
        f = self.fc()
        page_total = report_trend.snapshot_month_total(self.conn, 2026, 12)
        self.assertGreater(page_total, 40000)
        self.assertEqual(f["used_so_far"], page_total)
        self.assertGreaterEqual(f["predicted_month_total"], page_total)

    def test_daily_avg_and_remaining_ignore_baseline(self):
        self.snapshots()
        before = self.fc()
        self.seed()
        f = self.fc()
        self.assertAlmostEqual(f["daily_avg"] * f["recorded_days"] - before["daily_avg"] * before["recorded_days"], 3000, places=1)   # 窗口里只多了 3,000 增量
        self.assertEqual(f["remaining_quota"], before["remaining_quota"])
        self.assertAlmostEqual(f["predicted_month_total"], f["used_so_far"] + f["daily_avg"] * f["days_left"], places=1)
        self.assertEqual(f["exhaust_date"] is None, not f["will_run_out"])

    def test_exhaust_date_does_not_move_when_only_baseline_changes(self):
        self.snapshots()
        self.snap("base1", US, 100, L.epoch(2026, 12, 22, 4))
        self.snap("base1", US, 100, NOW)
        a = self.fc()
        self.snap("base2", US, 30000, L.epoch(2026, 12, 22, 4))        # 又接入一个带 30,000 基线、没有增量的槽
        self.snap("base2", US, 30000, NOW)
        b = self.fc()
        self.assertEqual((a["exhaust_date"], a["daily_avg"], a["will_run_out"]), (b["exhaust_date"], b["daily_avg"], b["will_run_out"]))
        self.assertAlmostEqual(b["used_so_far"] - a["used_so_far"], 30000, places=2)

    def test_alert_text_carries_the_baseline_used(self):
        self.seed()
        cond = alerts._conditions(self.conn, self.app.cfg, NOW)
        text = str(cond[(alerts.QUOTA_FORECAST, "pool")])
        f = self.fc()
        self.assertTrue(f["will_run_out"] and f["enough_data"])
        self.assertIn("本月已用 %g" % f["used_so_far"], text)
        self.assertGreater(f["used_so_far"], 40000)


if __name__ == "__main__":
    unittest.main()
