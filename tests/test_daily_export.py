"""每日用量记录与用量导出：跨月、重置、缺天、补数、公式注入、不覆盖、权限。

全部用临时目录（TempCase 的守门把 ROOT 和 HOME 指过去），不连任何真实服务。
"""
from __future__ import annotations

import datetime
import json
import os
import unittest

import _support
from _support import TempCase

import daily
import usage_export
import export_import
import pool_state

US = "arn:aws:codewhisperer:us-east-1:123456789012:profile/AAAA"
EU = "arn:aws:codewhisperer:eu-central-1:123456789012:profile/BBBB"


def reading(used, limit=1000, plan="KIRO POWER", overage="disabled", over_used=0,
            resets="2026-12-01"):
    return {"used": used, "limit": limit, "percentage": used / limit * 100,
            "plan": plan, "overage": overage, "overage_used": over_used, "resets": resets}


class RecordTests(TempCase):
    def test_same_day_keeps_last_entry(self):
        ts = datetime.datetime(2026, 12, 2, 9, 0, 0).timestamp()
        daily.record(self.tmp, "test.user@example.com", US, reading(100), now=ts)
        daily.record(self.tmp, "test.user@example.com", US, reading(180), now=ts + 60)
        data = daily.load(self.tmp)
        self.assertEqual(list(data["days"]), ["2026-12-02"])
        entry = data["days"]["2026-12-02"][pool_state.slot_key("test.user@example.com", US)]
        self.assertEqual(entry["used"], 180)
        self.assertEqual(entry["plan"], "KIRO POWER")

    def test_cross_month_two_days(self):
        for day, used in ((("2026-11-30"), 100), (("2026-12-01"), 400)):
            ts = datetime.datetime.fromisoformat(day + "T09:00:00").timestamp()
            daily.record(self.tmp, "test.user@example.com", US, reading(used), day=day, now=ts)
        data = daily.load(self.tmp)
        self.assertEqual(sorted(data["days"]), ["2026-11-30", "2026-12-01"])

    @unittest.skipIf(os.name == "nt", "POSIX permission bits do not exist on Windows")
    def test_file_permission_0600(self):
        daily.record(self.tmp, "test.user@example.com", US, reading(10), now=0)
        self.assertEqual(oct(os.stat(daily._path(self.tmp)).st_mode & 0o777), "0o600")

    def test_keep_400_days(self):
        base = datetime.date(2020, 1, 1)
        for i in range(405):
            day = (base + datetime.timedelta(days=i)).isoformat()
            daily.record(self.tmp, "test.user@example.com", US, reading(i), day=day, now=0)
        data = daily.load(self.tmp)
        self.assertEqual(len(data["days"]), 400)
        self.assertEqual(min(data["days"]),
                         (base + datetime.timedelta(days=5)).isoformat())

    def test_backfill_from_history_only_when_missing(self):
        # 先有 history.json 的采样点，再首次触发补数
        import usage_history
        ts = datetime.datetime(2026, 12, 1, 8, 0, 0).timestamp()
        usage_history.record(self.tmp, pool_state.slot_key("test.user@example.com", US),
                             reading(120), ts)
        usage_history.record(self.tmp, pool_state.slot_key("test.user@example.com", US),
                             reading(200), ts + 3600)
        n = daily.backfill_from_history(self.tmp)
        self.assertEqual(n, 1)      # 同一天同格只留最后一个点
        data = daily.load(self.tmp)
        entry = data["days"]["2026-12-01"][pool_state.slot_key("test.user@example.com", US)]
        self.assertEqual(entry["used"], 200)
        self.assertEqual(entry["plan"], "")     # 套餐拿不到就留空
        # 已有 daily.json 就不再补：新的一天照常记，旧的一天保持补出来的样子
        daily.record(self.tmp, "test.user@example.com", US, reading(300),
                     day="2026-12-02", now=0)
        n = daily.backfill_from_history(self.tmp)
        self.assertEqual(n, 0)
        data = daily.load(self.tmp)
        self.assertEqual(data["days"]["2026-12-01"][
            pool_state.slot_key("test.user@example.com", US)]["used"], 200)
        self.assertEqual(data["days"]["2026-12-02"][
            pool_state.slot_key("test.user@example.com", US)]["used"], 300)


class ExportTests(TempCase):
    def setUp(self):
        super().setUp()
        # 假账号列表：按邮箱给备份名
        self.store.list_accounts = lambda: {"accounts": [
            {"name": "work", "email": "test.user@example.com"}]}

    def seed(self, rows):
        for day, email, arn, used, over_used, resets in rows:
            data = daily.load(self.tmp)
            key = pool_state.slot_key(email, arn)
            data["days"].setdefault(day, {})[key] = {
                "used": used, "limit": 1000, "plan": "KIRO POWER",
                "overage": "enabled" if over_used else "disabled",
                "overage_used": over_used, "resets": resets, "seen_at": 0}
            daily.save(data, self.tmp)

    def export(self, range_name, today=None):
        now = datetime.datetime.combine(today or datetime.date.today(),
                                        datetime.time(12, 0)).timestamp()
        return usage_export.export_usage(self.store, range_name, root=self.tmp,
                                         now=now,
                                         day_range=usage_export._range_days(
                                             range_name, today or datetime.date.today()))

    def test_bad_range_is_rejected(self):
        with self.assertRaises(export_import.ExportError):
            usage_export.export_usage(self.store, "forever", root=self.tmp)
        with self.assertRaises(export_import.ExportError):
            usage_export.export_usage(self.store, "", root=self.tmp)

    def test_export_writes_csv_with_used_that_day(self):
        self.seed([
            ("2026-12-01", "test.user@example.com", US, 100, 0, "2026-12-15"),
            ("2026-12-02", "test.user@example.com", US, 250, 0, "2026-12-15"),
            ("2026-12-03", "test.user@example.com", US, 200, 0, "2027-01-01"),   # 中间重置
            ("2026-12-03", "test.user@example.com", EU, 50, 30, "2027-01-01"),
            ("2026-12-05", "test.user@example.com", US, 260, 0, "2027-01-01"),   # 缺 04
        ])
        today = datetime.date(2026, 12, 6)
        path, rows = self.export("last_30_days", today=today)
        self.assertEqual(rows, 5)
        self.assertIn("shiftkey-usage-", path)
        self.assertEqual(os.path.realpath(os.path.dirname(path)),
                         os.path.realpath(self.tmp))
        if os.name != "nt":
            self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o600")
        with open(path, encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
        self.assertEqual(lines[0].split(",")[0], "date")
        self.assertEqual(lines[0].count(","), 9)
        body = [line.split(",") for line in lines[1:]]
        by_day_region = {(r[0], r[2]): r for r in body}
        # 12-02 比 12-01 多用 150；12-03 重置（200 < 250）用当天已用；缺 04，
        # 12-05 前一个日历日没有记录 → 留空（不填当天累计，也不跨缺口相减）
        self.assertEqual(float(by_day_region[("2026-12-02", "美国 us-east-1")][5]), 150)
        self.assertEqual(float(by_day_region[("2026-12-03", "美国 us-east-1")][5]), 200)
        self.assertEqual(by_day_region[("2026-12-05", "美国 us-east-1")][5], "")
        # 账号用备份名，不写邮箱
        self.assertEqual(by_day_region[("2026-12-01", "美国 us-east-1")][1], "work")
        self.assertNotIn("example.com", open(path, encoding="utf-8-sig").read())
        # 超额估算 = 30 × $0.04（欧洲那格）
        self.assertEqual(float(by_day_region[("2026-12-03", "欧洲 eu-central-1")][8]), 1.2)

    def test_first_day_of_range_uses_previous_day_outside_the_range(self):
        """「最近 30 天」第一天：前一天（11-06）在区间外，有记录也算差值。"""
        self.seed([
            ("2026-11-06", "test.user@example.com", US, 900, 0, "2026-11-15"),
            ("2026-11-07", "test.user@example.com", US, 940, 0, "2027-01-01"),
        ])
        path, rows = self.export("last_30_days", today=datetime.date(2026, 12, 6))
        self.assertEqual(rows, 1)     # 11-06 在区间外，不导出
        with open(path, encoding="utf-8-sig") as f:
            body = f.read().splitlines()[1].split(",")
        self.assertEqual(body[0], "2026-11-07")
        self.assertEqual(float(body[5]), 40)

    def test_first_day_without_previous_day_is_empty(self):
        """区间第一天前一天没有记录：used_that_day 留空，不填当天累计。"""
        self.seed([("2026-11-07", "test.user@example.com", US, 940, 0, "2027-01-01")])
        path, _rows = self.export("last_30_days", today=datetime.date(2026, 12, 6))
        with open(path, encoding="utf-8-sig") as f:
            body = f.read().splitlines()[1].split(",")
        self.assertEqual(body[5], "")

    def test_duplicate_names_get_a_numbered_csv_extension(self):
        """重名时换 <基础名>-1.csv、-2.csv，扩展名始终是 .csv，绝不覆盖。"""
        self.seed([("2026-12-01", "test.user@example.com", US, 100, 0, "2026-12-15")])
        path1, _ = self.export("last_30_days", today=datetime.date(2026, 12, 2))
        path2, _ = self.export("last_30_days", today=datetime.date(2026, 12, 2))
        path3, _ = self.export("last_30_days", today=datetime.date(2026, 12, 2))
        self.assertEqual(os.path.basename(path1).count("."), 1)
        self.assertTrue(path2.endswith(".csv") and os.path.basename(path2)[:-4].endswith("-1"))
        self.assertTrue(path3.endswith(".csv") and os.path.basename(path3)[:-4].endswith("-2"))
        self.assertTrue(os.path.exists(path2) and os.path.exists(path3))

    def test_tab_and_cr_leading_cells_are_escaped(self):
        """Tab / 回车开头的格子文本前面也要加 '，免得被表格软件当公式。"""
        self.store.list_accounts = lambda: {"accounts": [
            {"name": "\t=1+1", "email": "test.user@example.com"}]}
        self.seed([("2026-12-01", "test.user@example.com", US, 100, 0, "\r2026-12-15")])
        path, _ = self.export("this_month", today=datetime.date(2026, 12, 2))
        import csv as csv_mod
        with open(path, encoding="utf-8-sig", newline="") as f:
            parsed = list(csv_mod.reader(f))
        self.assertTrue(parsed[1][1].startswith("'\t"))
        self.assertTrue(parsed[1][9].startswith("'\r"))

    def test_formula_injection_is_neutralised(self):
        self.store.list_accounts = lambda: {"accounts": [
            {"name": "=cmd|' /c calc'!A0", "email": "test.user@example.com"}]}
        self.seed([("2026-12-01", "test.user@example.com", US, 100, 0, "2026-12-15")])
        path, rows = self.export("this_month", today=datetime.date(2026, 12, 2))
        with open(path, encoding="utf-8-sig") as f:
            body = f.read().splitlines()[1]
        self.assertTrue(body.split(",")[1].startswith("'="))

    def test_unknown_account_leaves_the_name_empty_not_the_email(self):
        # 找不到备份名的格子：account 列留空，邮箱绝不进 CSV
        self.seed([
            ("2026-12-01", "gone@example.com", US, 100, 0, "2026-12-15"),
            ("2026-12-02", "gone@example.com", US, 150, 0, "2026-12-15"),
        ])
        path, rows = self.export("last_30_days", today=datetime.date(2026, 12, 3))
        self.assertEqual(rows, 2)
        with open(path, encoding="utf-8-sig") as f:
            content = f.read()
        for line in content.splitlines()[1:]:
            self.assertEqual(line.split(",")[1], "")
        self.assertNotIn("example.com", content)
        # 边界：两个找不到备份名的账号也不会互相撞（各自算自己的 used_that_day）：
        # other@ 12-02 的前一个日历日没有它的记录 → 留空，绝不会和 gone@ 的 150 相减
        self.seed([("2026-12-02", "other@example.com", US, 200, 0, "2026-12-15")])
        path2, rows2 = self.export("last_30_days", today=datetime.date(2026, 12, 3))
        self.assertEqual(rows2, 3)
        with open(path2, encoding="utf-8-sig") as f:
            by_used = {line.split(",")[4]: line.split(",")
                       for line in f.read().splitlines()[1:]}
        self.assertEqual(float(by_used["150.0"][5]), 50)  # gone@：12-01 → 12-02 差值
        self.assertEqual(by_used["200.0"][5], "")         # other@：没有前一天记录 → 空

    def test_store_error_also_leaves_the_name_empty(self):
        # 账号列表读不出来：同样留空，不写邮箱
        def boom():
            raise RuntimeError("boom")
        self.store.list_accounts = boom
        self.seed([("2026-12-01", "test.user@example.com", US, 100, 0, "2026-12-15")])
        path, rows = self.export("this_month", today=datetime.date(2026, 12, 2))
        self.assertEqual(rows, 1)
        with open(path, encoding="utf-8-sig") as f:
            self.assertEqual(f.read().splitlines()[1].split(",")[1], "")

    def test_never_overwrites_an_existing_file(self):
        self.seed([("2026-12-01", "test.user@example.com", US, 100, 0, "2026-12-15")])
        path1, _ = self.export("last_30_days", today=datetime.date(2026, 12, 2))
        with open(path1, encoding="utf-8") as f:
            first = f.read()
        path2, _ = self.export("last_30_days", today=datetime.date(2026, 12, 2))
        self.assertNotEqual(path1, path2)
        with open(path1, encoding="utf-8") as f:
            self.assertEqual(f.read(), first)     # 原文件一字未动
        self.assertTrue(os.path.exists(path2))

    def test_no_data_still_writes_a_header_only_csv(self):
        path, rows = self.export("this_month", today=datetime.date(2026, 12, 2))
        self.assertEqual(rows, 0)
        with open(path, encoding="utf-8-sig") as f:
            self.assertEqual(len(f.read().splitlines()), 1)

    def test_last_month_range(self):
        self.seed([
            ("2026-11-30", "test.user@example.com", US, 900, 0, "2026-12-01"),
            ("2026-12-01", "test.user@example.com", US, 100, 0, "2027-01-01"),
        ])
        path, rows = self.export("last_month", today=datetime.date(2026, 12, 6))
        self.assertEqual(rows, 1)
        with open(path, encoding="utf-8-sig") as f:
            self.assertIn("2026-11-30", f.read())


class EndpointTests(_support.ServerCase):
    def setUp(self):
        super().setUp()
        self.store.list_accounts = lambda: {"accounts": [
            {"name": "work", "email": "test.user@example.com"}]}

    def post_raw(self, path, payload):
        import json
        body = json.dumps(payload).encode()
        headers = self.signed("POST", path, body)
        headers["Content-Type"] = "application/json"
        return self.request("POST", path, body, headers)

    def test_export_endpoint(self):
        status, raw = self.post_raw("/api/usage-export", {"range": "this_month"})
        self.assertEqual(status, 200)
        import json
        body = json.loads(raw)
        self.assertTrue(body["ok"])
        self.assertIn("shiftkey-usage-", body["path"])
        self.assertEqual(body["rows"], 0)
        self.assertEqual(os.path.realpath(os.path.dirname(body["path"])),
                         os.path.realpath(self.tmp))

    def test_export_endpoint_rejects_bad_range(self):
        status, raw = self.post_raw("/api/usage-export", {"range": "yesterday"})
        self.assertEqual(status, 400)
        import json
        self.assertIn("range", json.loads(raw)["msg"])

    def test_export_endpoint_requires_signature(self):
        import json
        status, _ = self.request("POST", "/api/usage-export", b'{"range": "this_month"}',
                                 {"Content-Type": "application/json"})
        self.assertEqual(status, 401)


if __name__ == "__main__":
    unittest.main()
