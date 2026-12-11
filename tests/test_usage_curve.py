"""额度曲线的后台：7 / 30 天每天的点、缺天、重置、多区域、多 ARN、坏数据、隐私。

数据和备份都在临时目录里（TempCase 的守门把 ROOT 和 HOME 指过去），kiro-cli 用假的。
"""
from __future__ import annotations

import csv
import datetime
import json
import os
import unittest
from unittest import mock

import _support

import daily
import export_import
import i18n
import pool_state
import usage_curve
import usage_export

EMAIL = "test.user@example.com"
OTHER = "other.user@example.com"
US = "arn:aws:codewhisperer:us-east-1:123456789012:profile/AAAA"
EU = "arn:aws:codewhisperer:eu-central-1:123456789012:profile/BBBB"
US2 = "arn:aws:codewhisperer:us-east-1:123456789012:profile/CCCC"
TODAY = datetime.date(2026, 12, 6)


def entry(used, limit=1000, seen_at=0):
    """daily.json 里一格一天的读数。"""
    return {"used": used, "limit": limit, "plan": "KIRO POWER", "overage": "disabled",
            "overage_used": 0, "resets": "", "seen_at": seen_at}


def seed(root, rows):
    """把 [(日期, 邮箱, ARN, 读数)] 写进 daily.json；邮箱原样当键，不转小写。"""
    data = daily.load(root)
    for day, email, arn, cell in rows:
        data["days"].setdefault(day, {})[f"{email}|{arn}"] = cell
    daily.save(data, root)


class CurveCase(_support.TempCase):
    """存一份备份，再按邮箱和 ARN 往 daily.json 里记账。"""

    def backup(self, name="work", email=EMAIL, arn=US):
        ok, msg = _support.save_backup(self.store, self.db, name, "TOKEN-" + name,
                                       _support.whoami_text(email, arn))
        self.assertTrue(ok, msg)

    def curve(self, days=7, name="work", today=TODAY):
        return usage_curve.curve(self.store, name, days, root=self.tmp, today=today)

    def line(self, result, region):
        """按区域代码取一条线。"""
        found = [s for s in result["series"] if s["region"] == region]
        self.assertEqual(len(found), 1, f"只有一条 {region} 的线，实际：{result['series']}")
        return found[0]

    def point(self, result, region, day):
        """取一条线上某一天的点。"""
        line = self.line(result, region)
        index = result["days"].index(day)
        return line["points"][index]


class RangeTests(CurveCase):
    def test_seven_and_thirty_days_end_today(self):
        self.backup()
        for days in (7, 30):
            got = self.curve(days)
            self.assertEqual(len(got["days"]), days)
            self.assertEqual(got["days"][-1], TODAY.isoformat())
            self.assertEqual(got["days"], sorted(got["days"]))
            self.assertEqual(got["days"][0],
                             (TODAY - datetime.timedelta(days=days - 1)).isoformat())

    def test_bad_days_is_rejected(self):
        self.backup()
        for days in (0, 6, 8, 31):
            with self.assertRaises(ValueError):
                usage_curve.curve(self.store, "work", days, root=self.tmp, today=TODAY)

    def test_missing_backup_returns_none(self):
        self.assertIsNone(self.curve(name="nobody"))


class PointTests(CurveCase):
    def test_a_gap_day_is_null_and_the_day_after_has_no_delta(self):
        self.backup()
        seed(self.tmp, [
            ("2026-12-01", EMAIL, US, entry(100)),
            ("2026-12-02", EMAIL, US, entry(150)),
            ("2026-12-04", EMAIL, US, entry(260)),
        ])
        got = self.curve()
        self.assertIsNone(self.point(got, "us-east-1", "2026-12-03"))
        self.assertEqual(self.point(got, "us-east-1", "2026-12-02")["used_that_day"], 50)
        self.assertIsNone(self.point(got, "us-east-1", "2026-12-04")["used_that_day"])

    def test_first_day_compares_with_the_day_before_the_range(self):
        self.backup()
        seed(self.tmp, [
            ("2026-11-29", EMAIL, US, entry(900)),
            ("2026-11-30", EMAIL, US, entry(940)),
        ])
        got = self.curve(7)
        self.assertEqual(got["days"][0], "2026-11-30")
        self.assertEqual(self.point(got, "us-east-1", "2026-11-30")["used_that_day"], 40)

    def test_reset_uses_the_used_of_that_day(self):
        self.backup()
        seed(self.tmp, [
            ("2026-12-01", EMAIL, US, entry(500)),
            ("2026-12-02", EMAIL, US, entry(100)),
        ])
        got = self.curve()
        self.assertEqual(self.point(got, "us-east-1", "2026-12-02")["used_that_day"], 100)

    def test_pct_is_null_when_the_limit_is_not_positive(self):
        self.backup()
        seed(self.tmp, [
            ("2026-12-01", EMAIL, US, entry(300, limit=0)),
            ("2026-12-02", EMAIL, US, entry(10, limit=-5)),
        ])
        got = self.curve()
        zero = self.point(got, "us-east-1", "2026-12-01")
        self.assertIsNone(zero["pct"])
        self.assertEqual(zero["used"], 300)
        self.assertEqual(zero["limit"], 0)
        negative = self.point(got, "us-east-1", "2026-12-02")
        self.assertIsNone(negative["pct"])
        self.assertEqual(negative["used"], 10)
        self.assertEqual(negative["limit"], -5)

    def test_pct_keeps_one_decimal(self):
        self.backup()
        seed(self.tmp, [("2026-12-01", EMAIL, US, entry(1234, limit=1000))])
        self.assertEqual(self.point(self.curve(), "us-east-1", "2026-12-01")["pct"], 123.4)


class SeriesTests(CurveCase):
    def test_two_regions_sorted_and_other_accounts_left_out(self):
        self.backup()
        seed(self.tmp, [
            # 先写 us 再写 eu：线要按区域代码排序，不是按插入顺序
            ("2026-12-01", EMAIL, US, entry(100)),
            ("2026-12-01", EMAIL, EU, entry(50)),
            # 邮箱大小写不同，也算同一个账号
            ("2026-12-02", "Test.User@Example.com", US, entry(180)),
            # 别的账号的记录不混进来
            ("2026-12-01", OTHER, US, entry(900)),
            ("2026-12-02", OTHER, EU, entry(950)),
        ])
        got = self.curve()
        self.assertEqual([s["region"] for s in got["series"]],
                         ["eu-central-1", "us-east-1"])
        self.assertEqual(self.line(got, "us-east-1")["label"],
                         "美国 us-east-1")
        point = self.point(got, "us-east-1", "2026-12-02")
        self.assertIsNotNone(point, "us-east-1 在 2026-12-02 要有一个点")
        self.assertEqual(point["used"], 180)
        self.assertEqual(point["used_that_day"], 80)

    def test_two_arns_in_one_region_make_one_line_with_the_newest_reading(self):
        self.backup()
        seed(self.tmp, [
            ("2026-12-01", EMAIL, US, entry(100, seen_at=1000)),
            ("2026-12-01", EMAIL, US2, entry(300, seen_at=2000)),
            ("2026-12-02", EMAIL, US2, entry(400, seen_at=1000)),
            ("2026-12-02", EMAIL, US, entry(350, seen_at=1500)),
        ])
        got = self.curve()
        self.assertEqual([s["region"] for s in got["series"]], ["us-east-1"])
        self.assertEqual(self.point(got, "us-east-1", "2026-12-01")["used"], 300)
        self.assertEqual(self.point(got, "us-east-1", "2026-12-02")["used"], 350)

    def test_no_record_at_all_gives_an_empty_series(self):
        self.backup()
        seed(self.tmp, [("2026-12-01", OTHER, US, entry(900))])
        got = self.curve()
        self.assertEqual(got["series"], [])
        self.assertEqual(len(got["days"]), 7)

    def test_a_region_with_no_reading_in_the_range_is_left_out(self):
        self.backup()
        seed(self.tmp, [("2026-11-20", EMAIL, US, entry(400))])
        self.assertEqual(self.curve(7)["series"], [])
        wide = self.curve(30)
        self.assertEqual([s["region"] for s in wide["series"]], ["us-east-1"])
        self.assertEqual(self.point(wide, "us-east-1", "2026-11-20")["used"], 400)

    def test_only_the_region_with_a_reading_in_the_range_gets_a_line(self):
        self.backup()
        seed(self.tmp, [
            ("2026-12-01", EMAIL, US, entry(100)),
            ("2026-11-20", EMAIL, EU, entry(50)),
        ])
        got = self.curve(7)
        self.assertEqual([s["region"] for s in got["series"]], ["us-east-1"])

    def test_bad_cells_are_skipped_without_raising(self):
        self.backup()
        data = daily.load(self.tmp)
        data["days"].setdefault("2026-12-01", {})[f"{EMAIL}|{US}"] = entry(100)
        data["days"]["2026-12-01"][f"{EMAIL}|{EU}"] = "not a dict"
        data["days"].setdefault("2026-12-02", {})[f"{EMAIL}|{US}"] = {
            "used": "x", "limit": 1000, "seen_at": 0}
        daily.save(data, self.tmp)
        got = self.curve()
        self.assertEqual(self.point(got, "us-east-1", "2026-12-01")["used"], 100)
        self.assertIsNone(self.point(got, "us-east-1", "2026-12-02"))
        self.assertEqual([s["region"] for s in got["series"]], ["us-east-1"])


class ExportParityTests(CurveCase):
    def test_used_that_day_matches_the_export(self):
        self.backup()
        seed(self.tmp, [
            ("2026-11-29", EMAIL, US, entry(900)),
            ("2026-11-30", EMAIL, US, entry(940)),
            ("2026-11-30", EMAIL, EU, entry(20)),
            ("2026-12-01", EMAIL, US, entry(1000)),
            ("2026-12-01", EMAIL, EU, entry(120)),
            ("2026-12-02", EMAIL, US, entry(30)),
            ("2026-12-03", EMAIL, EU, entry(140)),
            ("2026-12-05", EMAIL, US, entry(90)),
        ])
        start = TODAY - datetime.timedelta(days=29)
        with mock.patch.object(export_import, "default_export_dir", lambda: self.tmp):
            path, rows = usage_export.export_usage(
                self.store, "last_30_days", root=self.tmp,
                day_range=(start.isoformat(), TODAY.isoformat()))
        self.assertGreater(rows, 0)
        got = self.curve(30)
        with open(path, encoding="utf-8-sig", newline="") as f:
            parsed = list(csv.DictReader(f))
        checked = 0
        for row in parsed:
            for series in got["series"]:
                if series["label"] != row["region"]:
                    continue
                point = series["points"][got["days"].index(row["date"])]
                self.assertIsNotNone(point, row)
                if row["used_that_day"] == "":
                    self.assertIsNone(point["used_that_day"], row)
                else:
                    self.assertAlmostEqual(float(row["used_that_day"]),
                                           point["used_that_day"], places=6)
                checked += 1
        self.assertGreater(checked, 5)


class SlowCliTests(CurveCase):
    def test_reading_the_email_never_runs_whoami(self):
        self.backup()
        seed(self.tmp, [("2026-12-01", EMAIL, US, entry(100))])
        calls = []

        def boom(args, inp=None):
            calls.append(list(args))
            raise AssertionError("读取额度曲线不该跑 kiro-cli")

        self.store.cli_runner = boom
        got = self.curve()
        self.assertEqual(self.point(got, "us-east-1", "2026-12-01")["used"], 100)
        self.assertEqual(calls, [])


class RouteTests(_support.ServerCase):
    ROUTE = "/api/usage-curve"

    def setUp(self):
        super().setUp()
        ok, msg = _support.save_backup(self.store, self.db, "work", "TOKEN-work",
                                       _support.whoami_text(EMAIL, US))
        self.assertTrue(ok, msg)
        # 路由不传 today，用的是本机的今天，所以这条读数也要放在今天。
        seed(self.tmp, [(datetime.date.today().isoformat(), EMAIL, US, entry(100))])

    def path(self, name="work", days="7"):
        parts = []
        if name is not None:
            parts.append("name=" + name)
        if days is not None:
            parts.append("days=" + days)
        return self.ROUTE + ("?" + "&".join(parts) if parts else "")

    def get(self, path):
        status, raw = self.request("GET", path, headers=self.signed("GET", path))
        return status, json.loads(raw or b"{}"), raw

    def test_bad_chars(self):
        for path in (self.path(name="a%20b"), self.path(name="../x"),
                     self.path(days="8"), self.path(days="abc"),
                     self.ROUTE, self.path(days=None)):
            status, body, _raw = self.get(path)
            self.assertEqual(status, 400, path)
            self.assertEqual(body["msg"], i18n.t("usage_curve.bad"), path)

    def test_repeated_parameters_are_rejected(self):
        for path in (self.ROUTE + "?name=work&name=other&days=7",
                     self.ROUTE + "?name=work&days=7&days=30"):
            status, body, _raw = self.get(path)
            self.assertEqual(status, 400, path)
            self.assertEqual(body["msg"], i18n.t("usage_curve.bad"), path)

    def test_missing_backup_is_404(self):
        status, body, _raw = self.get(self.path(name="nobody"))
        self.assertEqual(status, 404)
        self.assertEqual(body["msg"], i18n.t("login_flow.no_backup", name="nobody"))

    def test_unsigned_is_401(self):
        status, _raw = self.request("GET", self.path())
        self.assertEqual(status, 401)

    def test_ok(self):
        status, body, _raw = self.get(self.path())
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["name"], "work")
        self.assertEqual(len(body["days"]), 7)
        self.assertEqual([s["region"] for s in body["series"]], ["us-east-1"])
        # 设的那条读数就在范围内：线上至少有一个点，且它的 used 是 100。
        points = [p for p in body["series"][0]["points"] if p is not None]
        self.assertTrue(points, "us-east-1 的线上至少要有一个点")
        self.assertEqual([p["used"] for p in points], [100])
        self.assertNotIn(b"@", _raw)
        self.assertNotIn(b"arn:", _raw)
        self.assertNotIn(b"123456789012", _raw)

    def test_no_record_still_returns_200_and_an_empty_series(self):
        seed(self.tmp, [])
        os.unlink(daily._path(self.tmp))
        status, body, _raw = self.get(self.path())
        self.assertEqual(status, 200)
        self.assertEqual(body["series"], [])

    def test_a_record_outside_the_range_gives_an_empty_series(self):
        os.unlink(daily._path(self.tmp))
        old = (datetime.date.today() - datetime.timedelta(days=40)).isoformat()
        seed(self.tmp, [(old, EMAIL, US, entry(100))])
        status, body, _raw = self.get(self.path())
        self.assertEqual(status, 200)
        self.assertEqual(body["series"], [])

    def test_a_failure_is_500_without_the_exception_text(self):
        def boom(*args, **kwargs):
            raise RuntimeError("secret boom text")
        with mock.patch.object(usage_curve, "curve", boom):
            status, body, raw = self.get(self.path())
        self.assertEqual(status, 500)
        self.assertEqual(body["msg"], i18n.t("usage_curve.failed"))
        self.assertNotIn(b"secret boom text", raw)


class PrivacyTests(CurveCase):
    def test_no_email_no_arn_and_only_the_expected_keys(self):
        self.backup()
        seed(self.tmp, [
            ("2026-12-01", EMAIL, US, entry(100)),
            ("2026-12-02", EMAIL, US, entry(200, limit=0)),
        ])
        got = self.curve()
        text = json.dumps(got)
        self.assertNotIn("@", text)
        self.assertNotIn("arn:", text)
        self.assertNotIn("123456789012", text)
        for series in got["series"]:
            self.assertEqual(sorted(series), ["label", "points", "region"])
            for point in series["points"]:
                if point is None:
                    continue
                self.assertEqual(sorted(point),
                                 ["date", "limit", "pct", "used", "used_that_day"])


if __name__ == "__main__":
    unittest.main()
