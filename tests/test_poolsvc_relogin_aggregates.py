"""需重新登录（relogin）的号：读数标 relogin_stale，并且不进区域合计、号池总额度、还能借的额度和月底预测；
恢复成 available 以后重新算进去。"""
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from poolsvc import alerts, config, db, report_trend, routes_web_a

TOKEN = "acct-token-SECRET-ONLY-IN-DB"
REGION = "us-east-1"


class ReloginAggregatesTest(S.PoolCase):
    def setUp(self):
        super().setUp()
        self.cfg = config.load(overrides={"data_dir": self.tmp})
        config.set_value(self.conn, "pool_switch_at", 9000.0)      # 借出线 = min(9000, 10000 x 95%) = 9000
        config.set_value(self.conn, "pool_stop_at", 10000.0)
        now = self.clock.now()
        for aid, used in (("a-ok", 1000.0), ("a-re", 4000.0)):
            db.upsert_account(self.conn, self.key, aid, "别名" + aid, TOKEN, now=now)
            db.update_account_usage(self.conn, aid, used=used, quota_limit=10000.0, overage=0.0,
                                    reset_day=None, read_at=now, region=REGION)
        db.set_account_status(self.conn, "a-re", "relogin", now=now)

    def region_row(self):
        rows = [r for r in routes_web_a._regions(self.conn, alerts.sched_cfg(self.conn, self.cfg), self.clock.now()) if r["region"] == REGION]
        self.assertEqual(len(rows), 1)
        return rows[0]

    def test_reading_json_relogin_is_relogin_stale_even_when_fresh(self):
        now = self.clock.now()
        fresh = {"used": 1.0, "limit": 10.0, "overage": 0.0, "reset_day": None, "read_at": now}
        out = routes_web_a._reading_json(fresh, now, "relogin")
        self.assertEqual((out["reading_state"], out["reading_stale"]), ("relogin_stale", True))
        self.assertEqual(routes_web_a._reading_json(fresh, now, "available")["reading_state"], "ok")

    def test_regions_sums_skip_relogin(self):
        row = self.region_row()
        self.assertEqual((row["used_sum"], row["limit_sum"]), (1000.0, 10000.0))
        self.assertEqual(row["total_slots"], 2)       # 格数照数，只是不算额度

    def test_pool_quota_total_skips_relogin(self):
        self.assertEqual(report_trend.pool_quota_total(self.conn), (10000.0, 0))

    def test_remaining_quota_skips_relogin(self):
        # 只剩 a-ok：借出线 min(9000, 10000 x 95%) = 9000，还能借 9000 - 1000
        self.assertEqual(report_trend.remaining_quota(self.conn, self.clock.now(), self.cfg), 8000.0)

    def test_forecast_skips_relogin(self):
        out = report_trend.forecast(self.conn, self.clock.now(), self.cfg)
        self.assertEqual((out["quota_total"], out["remaining_quota"]), (10000.0, 8000.0))

    def test_back_to_available_counts_again(self):
        db.set_account_status(self.conn, "a-re", "available", now=self.clock.now())
        row = self.region_row()
        self.assertEqual((row["used_sum"], row["limit_sum"]), (5000.0, 20000.0))
        self.assertEqual(report_trend.pool_quota_total(self.conn), (20000.0, 0))
        self.assertEqual(report_trend.remaining_quota(self.conn, self.clock.now(), self.cfg), 13000.0)
        out = report_trend.forecast(self.conn, self.clock.now(), self.cfg)
        self.assertEqual((out["quota_total"], out["remaining_quota"]), (20000.0, 13000.0))


if __name__ == "__main__":
    unittest.main()
