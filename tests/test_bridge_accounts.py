"""bridge_accounts 账号库测试：增删查、加密凭据、CAS、状态机、事件、隔离。"""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

import _support  # noqa: F401  整进程防护
import bridge_accounts
import pool_client


def fake_os(protect=True):
    """假 OS 抽象：可开关的 protect/unprotect（像 DPAPI），chmod/replace 记日志。"""
    calls = []

    def seal(raw):
        calls.append(("seal", len(raw)))
        return b"ENC:" + raw

    def unseal(blob):
        if not blob.startswith(b"ENC:"):
            raise ValueError("bad blob")
        return blob[4:]

    os_obj = mock.Mock()
    os_obj.protect_secret = seal if protect else None
    os_obj.unprotect_secret = unseal if protect else None
    os_obj.chmod_private = lambda p, m: calls.append(("chmod", os.path.basename(p)))
    os_obj.replace_file = os.replace
    os_obj.calls = calls
    return os_obj


class BridgeAccountsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="bridge-test-")
        self.root = os.path.join(self.tmp, "bridge")
        bridge_accounts.reset_cache()
        self.addCleanup(bridge_accounts.reset_cache)
        self.os_obj = fake_os(protect=True)
        patcher = mock.patch.object(bridge_accounts.os_select, "current",
                                    return_value=self.os_obj)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        bridge_accounts.reset_cache()

    def test_add_list_and_credential_roundtrip_encrypted(self):
        ok, msg, aid = bridge_accounts.add_account(
            "workbuddy", "wb-main", identity="u123",
            credential={"accessToken": "AT", "refreshToken": "RT"}, root=self.root)
        self.assertTrue(ok, msg)
        # 凭据在库里是加密字节，不落明文
        conn = sqlite3.connect(bridge_accounts.db_path(self.root))
        blob = conn.execute("SELECT cred FROM accounts WHERE id=?", (aid,)).fetchone()[0]
        conn.close()
        self.assertIsInstance(blob, bytes)
        # 走了密封路径（DPAPI 魔数 + 假 protect 的 ENC: 前缀）；真机上是 DPAPI 密文
        self.assertTrue(blob.startswith(pool_client.DPAPI_MAGIC + b"ENC:"))
        # 取回与原样一致
        self.assertEqual(bridge_accounts.get_credential(aid, root=self.root),
                         {"accessToken": "AT", "refreshToken": "RT"})
        # 列表不带凭据
        rows = bridge_accounts.list_accounts(root=self.root)
        self.assertEqual(len(rows), 1)
        self.assertNotIn("cred", rows[0])
        self.assertEqual(rows[0]["status"], "unknown")

    def test_add_requires_vendor_label_and_credential(self):
        ok, msg, _ = bridge_accounts.add_account("nope", "x", credential={"a": 1}, root=self.root)
        self.assertFalse(ok)
        self.assertIn("厂商", msg)
        ok, msg, _ = bridge_accounts.add_account("workbuddy", "", credential={"a": 1}, root=self.root)
        self.assertFalse(ok)
        ok, msg, _ = bridge_accounts.add_account("workbuddy", "x", credential=None, root=self.root)
        self.assertFalse(ok)
        self.assertEqual(bridge_accounts.list_accounts(root=self.root), [])

    def test_duplicate_vendor_label_is_rejected(self):
        ok1, _, _ = bridge_accounts.add_account("loomy", "a", credential={"t": 1}, root=self.root)
        ok2, msg, _ = bridge_accounts.add_account("loomy", "a", credential={"t": 2}, root=self.root)
        self.assertTrue(ok1)
        self.assertFalse(ok2)
        self.assertIn("a", msg)
        # 同名不同厂商可以
        ok3, _, _ = bridge_accounts.add_account("workbuddy", "a", credential={"t": 3}, root=self.root)
        self.assertTrue(ok3)

    def test_set_credential_cas_race_guard(self):
        _, _, aid = bridge_accounts.add_account(
            "workbuddy", "wb", credential={"accessToken": "OLD"}, root=self.root)
        ok, _ = bridge_accounts.set_credential(
            aid, {"accessToken": "NEW"}, expect_prev_hash="wrong", root=self.root)
        self.assertFalse(ok)     # 哈希对不上不写
        self.assertEqual(bridge_accounts.get_credential(aid, root=self.root),
                         {"accessToken": "OLD"})
        import hashlib
        good = hashlib.sha256(json.dumps(
            {"accessToken": "OLD"}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:32]
        ok, _ = bridge_accounts.set_credential(
            aid, {"accessToken": "NEW"}, expect_prev_hash=good, root=self.root)
        self.assertTrue(ok)
        self.assertEqual(bridge_accounts.get_credential(aid, root=self.root),
                         {"accessToken": "NEW"})

    def test_status_quota_checkin_and_events(self):
        _, _, aid = bridge_accounts.add_account(
            "workbuddy", "wb", credential={"accessToken": "AT"}, root=self.root)
        ok, _ = bridge_accounts.set_status(aid, "ready", root=self.root)
        self.assertTrue(ok)
        ok, _ = bridge_accounts.set_status(aid, "nope", root=self.root)
        self.assertFalse(ok)
        bridge_accounts.record_quota(aid, {"used": 10, "total": 100}, root=self.root)
        row = bridge_accounts.list_accounts(root=self.root)[0]
        self.assertEqual(row["status"], "ready")
        self.assertEqual(row["quota"], {"used": 10, "total": 100})
        self.assertFalse(row["quota_stale"])
        bridge_accounts.record_checkin(aid, True, "ok", extra={"already": False},
                                       root=self.root)
        row = bridge_accounts.list_accounts(root=self.root)[0]
        self.assertTrue(row["checkin"]["ok"])
        events = bridge_accounts.recent_events(root=self.root)
        kinds = [e["kind"] for e in events]
        self.assertIn("status", kinds)
        self.assertIn("checkin", kinds)
        self.assertNotIn("cred", json.dumps(events))

    def test_remove_account_and_events_kept(self):
        _, _, aid = bridge_accounts.add_account(
            "loomy", "lm", credential={"t": 1}, root=self.root)
        ok, _ = bridge_accounts.remove_account(aid, root=self.root)
        self.assertTrue(ok)
        self.assertEqual(bridge_accounts.list_accounts(root=self.root), [])
        self.assertIsNone(bridge_accounts.get_credential(aid, root=self.root))
        ok, msg = bridge_accounts.remove_account("ghost", root=self.root)
        self.assertFalse(ok)

    def test_plaintext_fallback_when_os_cannot_protect(self):
        os_obj = fake_os(protect=False)
        with mock.patch.object(bridge_accounts.os_select, "current", return_value=os_obj):
            ok, _, aid = bridge_accounts.add_account(
                "workbuddy", "plain", credential={"accessToken": "AT"}, root=self.root)
            self.assertTrue(ok)
            self.assertEqual(bridge_accounts.get_credential(aid, root=self.root),
                             {"accessToken": "AT"})

    def test_export_for_ui_never_contains_credentials(self):
        bridge_accounts.add_account("loomy", "lm", credential={"t": "secret"}, root=self.root)
        view = bridge_accounts.export_for_ui(root=self.root)
        self.assertNotIn("secret", json.dumps(view, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
