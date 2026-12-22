"""额度历史的采样、权限、周期隔离和 95% 预测；全部使用临时目录。"""
from __future__ import annotations

import datetime
import json
import os
import stat
import unittest
from unittest import mock

import _support

import usage_history

KEY = "test.user@example.com|arn:aws:codewhisperer:us-east-1:123456789012:profile/TEST"
NOW = int(datetime.datetime(2027, 1, 10, 12, 0, 0).timestamp())
DAY = usage_history.DAY_SECONDS


def reading(used, limit=1000.0, resets="2027-02-01"):
    """造一格假额度读数。"""
    return {"used": float(used), "limit": float(limit), "resets": resets}


class HistoryTests(_support.TempCase):
    def record(self, at, used, resets="2027-02-01", limit=1000.0):
        """向当前测试的临时 history.json 记一个点。"""
        return usage_history.record(self.tmp, KEY, reading(used, limit, resets), at)

    def points(self):
        """读取当前测试格子的规范化采样点。"""
        return usage_history.load(self.tmp)["slots"].get(KEY, [])

    def forecast(self, at=NOW, used=None, resets="2027-02-01", line=None):
        """用当前历史计算预测，读数默认取最后一个采样点；line 不给就走默认切换线。"""
        current = self.points()[-1] if used is None else reading(used, resets=resets)
        loaded = usage_history.load(self.tmp)
        if line is None:
            return usage_history.forecast(loaded, KEY, current, at)
        return usage_history.forecast(loaded, KEY, current, at, line=line)

    def test_sampling_deduplicates_prunes_and_uses_0600(self):
        self.assertTrue(self.record(NOW - 9 * DAY, 1))
        self.assertTrue(self.record(NOW - 3600, 10))
        self.assertTrue(self.record(NOW, 20))
        self.assertFalse(self.record(NOW + 60, 30))
        self.assertEqual([p["used"] for p in self.points()], [10.0, 20.0])
        mode = stat.S_IMODE(os.stat(os.path.join(self.tmp, "history.json")).st_mode)
        if os.name != "nt":
            self.assertEqual(mode, 0o600)

    def test_clock_going_back_keeps_the_later_point_and_sorts_by_time(self):
        self.assertTrue(self.record(NOW, 20))
        self.assertTrue(self.record(NOW - 1000, 15))
        self.assertEqual([p["at"] for p in self.points()], [NOW - 1000, NOW])
        self.assertEqual([p["used"] for p in self.points()], [15.0, 20.0])

    def test_failed_atomic_replace_preserves_the_old_file(self):
        self.record(NOW - 3600, 10)
        path = os.path.join(self.tmp, "history.json")
        with open(path, "rb") as handle:
            before = handle.read()
        with mock.patch.object(usage_history.os, "replace", side_effect=OSError("read only")):
            self.assertFalse(self.record(NOW, 20))
        with open(path, "rb") as handle:
            self.assertEqual(handle.read(), before)
        self.assertFalse([name for name in os.listdir(self.tmp) if name.startswith(".history-")])

    def test_estimates_95_percent_and_24_hour_usage(self):
        self.record(NOW - 1800, 100)
        self.record(NOW, 200)
        got = self.forecast()
        self.assertEqual(got["status"], "estimate")
        self.assertEqual(got["estimate_at"], NOW + 13500)
        self.assertEqual(got["seconds_remaining"], 13500)
        self.assertEqual(got["used_24h"], 100)

    def test_amount_line_aims_at_the_used_amount_not_the_percent(self):
        self.record(NOW - 1800, 100)
        self.record(NOW, 200)
        loaded = usage_history.load(self.tmp)
        got = usage_history.forecast(loaded, KEY, self.points()[-1], NOW, amount=500)
        # 速度 100 / 1800 秒，从 200 涨到 500 要 5400 秒；不看 95%。
        self.assertEqual(got["status"], "estimate")
        self.assertEqual(got["seconds_remaining"], 5400)
        self.assertEqual(got["amount"], 500)
        done = usage_history.forecast(loaded, KEY, self.points()[-1], NOW, amount=150)
        self.assertEqual(done["status"], "passed")
        self.assertNotIn("amount", self.forecast())

    def test_forecast_starts_from_this_reading_not_the_last_sample(self):
        self.record(NOW - 7200, 90)
        self.record(NOW - 5400, 100)
        got = self.forecast(used=500)
        # 这次读到 500，最近两小时涨了 410；按这个速度再涨 450 到 95%。
        self.assertEqual(got["status"], "estimate")
        self.assertEqual(got["estimate_at"], NOW + 7902)
        self.assertEqual(got["seconds_remaining"], 7902)
        self.assertEqual(got["used_24h"], 410)

    def test_less_than_twenty_minutes_is_insufficient(self):
        self.record(NOW - 600, 100)
        self.record(NOW, 200)
        got = self.forecast()
        self.assertEqual(got["status"], "insufficient")
        self.assertIsNone(got["estimate_at"])

    def test_nearly_zero_rate_is_inactive(self):
        self.record(NOW - 1800, 100)
        self.record(NOW, 100)
        got = self.forecast()
        self.assertEqual(got["status"], "inactive")
        self.assertEqual(got["used_24h"], 0)

    def test_estimate_after_reset_is_not_reported_as_a_countdown(self):
        self.record(NOW - 1800, 0, resets="2027-01-10", limit=100)
        self.record(NOW, 10, resets="2027-01-10", limit=100)
        got = self.forecast(used=10, resets="2027-01-10")
        self.assertEqual(got["status"], "beyond_reset")
        self.assertGreater(got["estimate_at"], NOW)

    def test_forecast_to_the_switch_line(self):
        self.record(NOW - 7200, 780)
        self.record(NOW, 800)
        got = self.forecast(line=90)
        # 每小时 10，离 90% 还差 100，正好 10 小时
        self.assertEqual(got["status"], "estimate")
        self.assertEqual(got["estimate_at"], NOW + 10 * 3600)
        self.assertEqual(got["line"], 90)
        self.assertEqual(got["window_hours"], 2)

    def test_forecast_defaults_to_95(self):
        self.record(NOW - 7200, 780)
        self.record(NOW, 800)
        got = self.forecast()
        # 默认还是到 95%：离 950 还差 150，15 小时
        self.assertEqual(got["status"], "estimate")
        self.assertEqual(got["estimate_at"], NOW + 15 * 3600)
        self.assertEqual(got["line"], 95)
        self.assertEqual(got["window_hours"], 2)

    def test_forecast_passed_uses_the_switch_line(self):
        self.record(NOW - 7200, 780)
        self.record(NOW, 910)
        got = self.forecast(line=90)
        self.assertEqual(got["status"], "passed")
        self.assertEqual(got["line"], 90)
        self.assertIsNone(got["estimate_at"])

    def test_already_above_95_percent_has_no_estimate(self):
        self.record(NOW - 1800, 900, limit=1000)
        self.record(NOW, 960, limit=1000)
        got = self.forecast(used=960)
        self.assertEqual(got["status"], "passed")
        self.assertIsNone(got["estimate_at"])
        self.assertEqual(got["used_24h"], 60)

    def test_only_the_current_period_determines_rate_and_daily_usage(self):
        # 旧周期积累得更快；混入旧点会算出另一个预测时间和 24 小时用量。
        self.record(NOW - 3600, 0, resets="2027-01-01")
        self.record(NOW - 1800, 5, resets="2027-01-01")
        self.record(NOW - 1200, 10, resets="2027-02-01")
        self.record(NOW, 20, resets="2027-02-01")
        got = self.forecast(used=20)
        self.assertEqual(got["estimate_at"], NOW + 111600)
        self.assertEqual(got["used_24h"], 10)

    def test_changing_period_starts_daily_usage_from_the_new_period(self):
        self.record(NOW - 3600, 100, resets="2027-01-01")
        self.record(NOW - 1800, 5, resets="2027-02-01")
        self.record(NOW, 10, resets="2027-02-01")
        got = self.forecast(used=10)
        self.assertEqual(got["used_24h"], 5)
        self.assertGreaterEqual(got["used_24h"], 0)

    def test_usage_drop_cannot_make_negative_usage_or_rate(self):
        self.record(NOW - 3600, 50)
        self.record(NOW - 1800, 10)
        self.record(NOW, 20)
        got = self.forecast(used=20)
        self.assertEqual(got["used_24h"], 10)
        self.assertEqual(got["status"], "estimate")
        self.assertGreaterEqual(got["estimate_at"], NOW)

    def test_corrupt_history_is_ignored_and_can_be_rebuilt(self):
        path = os.path.join(self.tmp, "history.json")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("not json")
        self.assertEqual(usage_history.load(self.tmp), {"version": 1, "slots": {}})
        self.assertTrue(self.record(NOW, 10))
        self.assertEqual(len(self.points()), 1)
        with open(path, encoding="utf-8") as handle:
            self.assertIsInstance(json.load(handle), dict)


if __name__ == "__main__":
    unittest.main()
