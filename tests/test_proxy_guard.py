"""后台验签：不带签名必须 401，签名错/缺头/重放也必须 401，/health 免签。"""
from __future__ import annotations

import json
import time
import unittest
from unittest import mock

import _support  # noqa: F401  把 backend 放进 sys.path
from _support import ServerCase

import proxy_guard


class SignatureTests(ServerCase):
    def test_health_needs_no_signature(self):
        status, _ = self.request("GET", "/health")
        self.assertEqual(status, 200)

    def test_list_without_signature_is_401(self):
        status, body = self.request("GET", "/api/list")
        self.assertEqual(status, 401)
        self.assertIn(b"unauthorized", body)

    def test_list_with_valid_signature_is_200(self):
        status, body = self.request("GET", "/api/list", headers=self.signed("GET", "/api/list"))
        self.assertEqual(status, 200)
        self.assertIn("current_email", json.loads(body))

    def test_wrong_signature_is_401(self):
        headers = self.signed("GET", "/api/list")
        sig = headers["X-KiroCrew-Proxy-V2"]
        # 换掉最后两位，且保证换出来的值一定不同（原来可能是 "00"）
        headers["X-KiroCrew-Proxy-V2"] = sig[:-2] + ("11" if sig[-2:] != "11" else "22")
        status, _ = self.request("GET", "/api/list", headers=headers)
        self.assertEqual(status, 401)

    def test_missing_nonce_header_is_401(self):
        headers = self.signed("GET", "/api/list")
        del headers["X-KiroCrew-Proxy-Nonce"]
        status, _ = self.request("GET", "/api/list", headers=headers)
        self.assertEqual(status, 401)

    def test_replayed_nonce_is_401(self):
        headers = self.signed("GET", "/api/list")
        self.assertEqual(self.request("GET", "/api/list", headers=headers)[0], 200)
        self.assertEqual(self.request("GET", "/api/list", headers=headers)[0], 401)

    def test_stale_timestamp_is_401(self):
        headers = self.signed("GET", "/api/list", ts=int(time.time()) - 3600)
        self.assertEqual(self.request("GET", "/api/list", headers=headers)[0], 401)

    def test_post_body_is_covered_by_signature(self):
        status, body = self.post("/api/remove", {"name": "nope"})
        self.assertEqual(status, 200)
        self.assertFalse(body["ok"])

    def test_tampered_post_body_is_401(self):
        payload = json.dumps({"name": "nope"}).encode("utf-8")
        headers = self.signed("POST", "/api/remove", payload)
        headers["Content-Type"] = "application/json"
        tampered = json.dumps({"name": "other"}).encode("utf-8")
        status, _ = self.request("POST", "/api/remove", tampered, headers)
        self.assertEqual(status, 401)

    def test_post_without_signature_is_401(self):
        status, _ = self.request("POST", "/api/remove", b'{"name":"nope"}')
        self.assertEqual(status, 401)

    def test_query_string_is_part_of_target(self):
        path = "/api/list?x=1"
        status, _ = self.request("GET", path, headers=self.signed("GET", "/api/list"))
        self.assertEqual(status, 401)
        status, _ = self.request("GET", path, headers=self.signed("GET", path))
        self.assertEqual(status, 200)


class FailClosedTests(unittest.TestCase):
    def test_verify_returns_false_when_module_missing(self):
        with mock.patch.object(proxy_guard, "AVAILABLE", False):
            self.assertFalse(proxy_guard.verify({}, "GET", "/api/list", b""))


if __name__ == "__main__":
    unittest.main()
