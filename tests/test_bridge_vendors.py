"""bridge_vendors 适配器框架测试：统一结果形状、ENABLED 门、错误翻译、run_for_account 落库。"""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
import urllib.error
from unittest import mock

import _support  # noqa: F401  整进程防护
import bridge_accounts
import bridge_vendors


def http_ok(body):
    return mock.Mock(status=200, read=lambda: json.dumps(body).encode("utf-8"),
                     __enter__=lambda s: s, __exit__=lambda s, *a: None)


def http_fail(code):
    return urllib.error.HTTPError("url", code, "nope", None, io.BytesIO(b"{}"))


class AdapterShapeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="bridge-vendor-test-")
        self.root = os.path.join(self.tmp, "bridge")
        bridge_accounts.reset_cache()
        self.addCleanup(bridge_accounts.reset_cache)

    def test_registry_has_three_vendors(self):
        self.assertEqual(set(bridge_vendors.vendor_names()),
                         {"workbuddy", "workbuddy-ai", "loomy"})

    def test_disabled_adapter_returns_not_configured(self):
        adapter = bridge_vendors.get_adapter("workbuddy")
        self.assertFalse(adapter.ENABLED)          # 端点没验证前不许发请求
        for action in ("probe", "quota", "checkin"):
            with mock.patch.object(bridge_vendors, "_get_json") as g, \
                    mock.patch.object(bridge_vendors, "_post_json") as p:
                result = getattr(adapter, action)({"accessToken": "AT"})
                self.assertEqual(result["why"], "not_configured")
                g.assert_not_called()
                p.assert_not_called()

    def test_chat_is_p2(self):
        adapter = bridge_vendors.get_adapter("loomy")
        self.assertEqual(adapter.chat({}, []), {"ok": False, "why": "not_in_p1"})

    def test_enabled_adapter_translates_http_and_network(self):
        adapter = bridge_vendors.get_adapter("workbuddy")
        adapter.ENABLED = True
        self.addCleanup(setattr, adapter, "ENABLED", False)
        with mock.patch.object(bridge_vendors, "_get_json",
                               side_effect=urllib.error.URLError("down")):
            result = adapter.probe({"accessToken": "AT"})
            self.assertEqual(result, {"ok": False, "why": "network"})
        with mock.patch.object(bridge_vendors, "_get_json",
                               side_effect=http_fail(403)):
            result = adapter.probe({"accessToken": "AT"})
            self.assertEqual(result["ok"], False)
            self.assertEqual(result["why"], "vendor_rejected")
            self.assertEqual(result["code"], 403)
        # 成功形状
        with mock.patch.object(bridge_vendors, "_get_json",
                               return_value=(200, {"nickname": "walter"})):
            result = adapter.probe({"accessToken": "AT"})
            self.assertTrue(result["ok"])
            self.assertEqual(result["identity"], "walter")

    def test_quota_sums_credit_segments(self):
        adapter = bridge_vendors.get_adapter("workbuddy")
        adapter.ENABLED = True
        self.addCleanup(setattr, adapter, "ENABLED", False)
        body = {"creditSegments": [{"used": 30, "total": 100},
                                   {"used": 20, "total": 100}]}
        with mock.patch.object(bridge_vendors, "_get_json", return_value=(200, body)):
            result = adapter.quota({"accessToken": "AT"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["credits"], {"used": 50, "total": 200})
        self.assertEqual(len(result["segments"]), 2)

    def test_checkin_reports_already(self):
        adapter = bridge_vendors.get_adapter("workbuddy")
        adapter.ENABLED = True
        self.addCleanup(setattr, adapter, "ENABLED", False)
        with mock.patch.object(bridge_vendors, "_post_json",
                               return_value=(200, {"already": True})):
            result = adapter.checkin({"accessToken": "AT"})
        self.assertTrue(result["ok"])
        self.assertTrue(result["already"])


class RunForAccountTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="bridge-run-test-")
        self.root = os.path.join(self.tmp, "bridge")
        bridge_accounts.reset_cache()
        self.addCleanup(bridge_accounts.reset_cache)

    def _add(self, vendor="workbuddy"):
        _, _, aid = bridge_accounts.add_account(
            vendor, "acc", credential={"accessToken": "AT"}, root=self.root)
        return aid

    def test_missing_account_and_unknown_vendor(self):
        self.assertEqual(bridge_vendors.run_for_account("ghost", "probe", root=self.root),
                         {"ok": False, "why": "no_account"})
        _, _, aid = bridge_accounts.add_account(
            "workbuddy", "x", credential={"t": 1}, root=self.root)
        # vendor 表里没有的 → vendor_unknown
        with mock.patch.dict(bridge_vendors.REGISTRY, clear=True):
            self.assertEqual(bridge_vendors.run_for_account(aid, "probe", root=self.root),
                             {"ok": False, "why": "vendor_unknown"})

    def test_bad_action(self):
        aid = self._add()
        self.assertEqual(bridge_vendors.run_for_account(aid, "cook", root=self.root),
                         {"ok": False, "why": "bad_action"})

    def test_probe_updates_status_and_quota_records(self):
        aid = self._add()
        adapter = bridge_vendors.get_adapter("workbuddy")
        with mock.patch.object(adapter, "probe",
                               return_value={"ok": True, "why": "", "identity": "u"}), \
                mock.patch.object(adapter, "quota", return_value={
                    "ok": True, "why": "",
                    "credits": {"used": 5, "total": 100}, "segments": []}):
            probe = bridge_vendors.run_for_account(aid, "probe", root=self.root)
            quota = bridge_vendors.run_for_account(aid, "quota", root=self.root)
        self.assertTrue(probe["ok"])
        self.assertTrue(quota["ok"])
        row = bridge_accounts.list_accounts(root=self.root)[0]
        self.assertEqual(row["status"], "ready")
        self.assertEqual(row["quota"], {"used": 5, "total": 100})

    def test_rejected_probe_marks_expired(self):
        aid = self._add()
        adapter = bridge_vendors.get_adapter("workbuddy")
        with mock.patch.object(adapter, "probe",
                               return_value={"ok": False, "why": "vendor_rejected"}):
            bridge_vendors.run_for_account(aid, "probe", root=self.root)
        row = bridge_accounts.list_accounts(root=self.root)[0]
        self.assertEqual(row["status"], "expired")

    def test_checkin_records_result(self):
        aid = self._add()
        adapter = bridge_vendors.get_adapter("workbuddy")
        with mock.patch.object(adapter, "checkin",
                               return_value={"ok": True, "already": True, "detail": ""}):
            bridge_vendors.run_for_account(aid, "checkin", root=self.root)
        row = bridge_accounts.list_accounts(root=self.root)[0]
        self.assertTrue(row["checkin"]["ok"])
        self.assertTrue(row["checkin"]["already"])

    def test_why_text_is_closed_set(self):
        for why in ("not_configured", "vendor_rejected", "network", "broken",
                    "no_account", "cred_missing"):
            text = bridge_vendors.why_text(why)
            self.assertTrue(text and text != "bridge.why_" + why)
        self.assertEqual(bridge_vendors.why_text("mystery"),
                         bridge_vendors.why_text("broken"))


if __name__ == "__main__":
    unittest.main()
