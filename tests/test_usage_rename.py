"""今日用量合计与改名接口。"""
from __future__ import annotations

import json
import os
import unittest
from unittest import mock

import _support
from _support import ServerCase, TempCase

import server
import usage


class UsageTests(TempCase):
    def write(self, lines):
        directory = os.path.join(self.tmp, "usage")
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, "2026-11-02.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        return directory

    def test_sums_credits_and_cost(self):
        directory = self.write([
            json.dumps({"credits": 1.5, "cost": 0.01, "agent": "a"}),
            json.dumps({"credits": 2.25, "cost": 0.02}),
        ])
        total = usage.today_usage(day="2026-11-02", directory=directory)
        self.assertEqual(total["credits"], 3.75)
        self.assertAlmostEqual(total["cost"], 0.03)
        self.assertEqual(total["rows"], 2)

    def test_missing_file_returns_none(self):
        self.assertIsNone(usage.today_usage(day="2000-01-01", directory=self.tmp))

    def test_bad_lines_are_skipped(self):
        directory = self.write(["not json", json.dumps({"credits": 1})])
        total = usage.today_usage(day="2026-11-02", directory=directory)
        self.assertEqual(total["credits"], 1.0)
        self.assertEqual(total["rows"], 1)

    def test_empty_file_returns_none(self):
        directory = self.write([""])
        self.assertIsNone(usage.today_usage(day="2026-11-02", directory=directory))


class UsageEndpointTests(ServerCase):
    def test_endpoint_returns_today_or_null(self):
        with mock.patch.object(usage, "today_usage",
                               return_value={"credits": 4.0, "cost": 0.1, "rows": 3}):
            status, raw = self.request("GET", "/api/usage",
                                       headers=self.signed("GET", "/api/usage"))
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["today"]["credits"], 4.0)

    def test_endpoint_null_when_unreadable(self):
        with mock.patch.object(usage, "today_usage", return_value=None):
            status, raw = self.request("GET", "/api/usage",
                                       headers=self.signed("GET", "/api/usage"))
        self.assertEqual(status, 200)
        self.assertIsNone(json.loads(raw)["today"])


class RenameTests(ServerCase):
    def setUp(self):
        super().setUp()
        self.store.save_account("work")

    def test_rename(self):
        status, body = self.post("/api/rename", {"name": "work", "new_name": "office"})
        self.assertEqual(status, 200, body)
        self.assertTrue(body["ok"])
        self.assertEqual(self.store.names(), ["office"])

    def test_rename_onto_existing_is_400(self):
        self.store.save_account("home")
        status, body = self.post("/api/rename", {"name": "work", "new_name": "home"})
        self.assertEqual(status, 400)
        self.assertFalse(body["ok"])

    def test_rename_bad_name(self):
        status, body = self.post("/api/rename", {"name": "work", "new_name": "../x"})
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()
