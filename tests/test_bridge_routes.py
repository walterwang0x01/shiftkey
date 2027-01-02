"""模型网关路由测试：/api/bridge 的增删查、巡检、签到走真 HTTP + 签名。"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest import mock

import _support  # noqa: F401
from _support import ServerCase

import bridge_accounts
import bridge_vendors
import server


class BridgeRoutesTests(ServerCase):
    def setUp(self):
        super().setUp()
        bridge_accounts.reset_cache()
        self.addCleanup(bridge_accounts.reset_cache)
        self.broot = os.path.join(self.tmp, "bridge")
        patcher = mock.patch.object(server, "BRIDGE_ROOT", self.broot)
        patcher.start()
        self.addCleanup(patcher.stop)

    def get(self, path):
        status, raw = self.request("GET", path, headers=self.signed("GET", path))
        return status, json.loads(raw)

    _MISSING = object()

    def add(self, label="wb-main", vendor="workbuddy", credential=_MISSING):
        status, body = self.post("/api/bridge/account/add", {
            "vendor": vendor, "label": label,
            "credential": {"accessToken": "AT", "refreshToken": "RT"}
            if credential is self._MISSING else credential,
        })
        return status, body

    # ---------- 添加 / 列表 ----------
    def test_add_and_list_roundtrip(self):
        status, body = self.add()
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        status, view = self.get("/api/bridge")
        self.assertEqual(status, 200)
        self.assertEqual(len(view["accounts"]), 1)
        acc = view["accounts"][0]
        self.assertEqual(acc["label"], "wb-main")
        self.assertEqual(acc["vendor"], "workbuddy")
        self.assertNotIn("credential", json.dumps(view))       # 凭据永不回传
        self.assertIn("vendors", view)
        self.assertEqual({v["name"] for v in view["vendors"]},
                         {"workbuddy", "workbuddy-ai", "loomy"})

    def test_add_rejects_bad_vendor_and_missing_credential(self):
        status, body = self.add(vendor="nope")
        self.assertEqual(status, 400)
        status, body = self.add(credential=None)
        self.assertEqual(status, 400)
        status, body = self.add(label="")
        self.assertEqual(status, 400)

    def test_duplicate_add_is_400(self):
        self.add()
        status, body = self.add()
        self.assertEqual(status, 400)
        self.assertIn("wb-main", body["msg"])

    # ---------- 删除 ----------
    def test_remove_then_get_reflects_it(self):
        _, body = self.add()
        aid = None
        _, view = self.get("/api/bridge")
        aid = view["accounts"][0]["id"]
        status, body = self.post("/api/bridge/account/remove", {"id": aid})
        self.assertEqual(status, 200)
        _, view = self.get("/api/bridge")
        self.assertEqual(view["accounts"], [])
        status, body = self.post("/api/bridge/account/remove", {"id": aid})
        self.assertEqual(status, 400)

    # ---------- 巡检 ----------
    def test_inspect_updates_status_and_quota(self):
        _, body = self.add()
        _, view = self.get("/api/bridge")
        aid = view["accounts"][0]["id"]
        adapter = bridge_vendors.get_adapter("workbuddy")
        with mock.patch.object(adapter, "probe",
                               return_value={"ok": True, "why": "", "identity": "u"}), \
                mock.patch.object(adapter, "quota", return_value={
                    "ok": True, "why": "",
                    "credits": {"used": 7, "total": 99}, "segments": []}):
            status, body = self.post("/api/bridge/inspect", {"id": aid})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        _, view = self.get("/api/bridge")
        acc = view["accounts"][0]
        self.assertEqual(acc["status"], "ready")
        self.assertEqual(acc["quota"], {"used": 7, "total": 99})

    def test_inspect_unknown_id_is_400ish_payload(self):
        status, body = self.post("/api/bridge/inspect", {"id": "ghost"})
        self.assertEqual(status, 200)
        self.assertFalse(body["ok"])

    # ---------- 签到 ----------
    def test_checkin_dry_run_explains(self):
        _, body = self.add(label="wb-dry")
        _, view = self.get("/api/bridge")
        aid = view["accounts"][0]["id"]
        status, body = self.post("/api/bridge/checkin", {"id": aid, "dry_run": True})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        self.assertIn("wb-dry", body["msg"])

    def test_checkin_when_not_configured_returns_steps_not_failure(self):
        _, body = self.add(label="wb-nc")
        _, view = self.get("/api/bridge")
        aid = view["accounts"][0]["id"]
        status, body = self.post("/api/bridge/checkin", {"id": aid})
        self.assertEqual(status, 200)
        self.assertIn("wb-nc", body["msg"])

    def test_checkin_success_and_already(self):
        _, body = self.add(label="wb-ck")
        _, view = self.get("/api/bridge")
        aid = view["accounts"][0]["id"]
        adapter = bridge_vendors.get_adapter("workbuddy")
        with mock.patch.object(adapter, "checkin",
                               return_value={"ok": True, "already": False, "detail": ""}):
            status, body = self.post("/api/bridge/checkin", {"id": aid})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        with mock.patch.object(adapter, "checkin",
                               return_value={"ok": True, "already": True, "detail": ""}):
            status, body = self.post("/api/bridge/checkin", {"id": aid})
        self.assertEqual(status, 200)
        self.assertEqual(body["msg"], "今天已经签过了")


if __name__ == "__main__":
    unittest.main()
