"""把提醒推到 Kiro Crew 的通知中心：只用假网关，不连真的 Kiro Crew。"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import unittest
import urllib.error

import _support
from _support import TempCase
from test_auto_switch import FakePicker, FakeStore, US

import auto_switch
import notify_push


class FakeResponse:
    """假网关回包，支持 with。"""

    def __init__(self, payload, status=200):
        self.payload = payload
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class FakeGateway:
    """假的换令牌 + 推送网关：按顺序回放推送状态，并记下每个请求。"""

    def __init__(self, push_statuses=(200,), token_status=200):
        self.push_statuses = list(push_statuses)
        self.token_status = token_status
        self.requests = []
        self.pushes = 0
        self.tokens = 0

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        url = request.full_url
        if "/token" in url:
            self.tokens += 1
            if self.token_status != 200:
                raise urllib.error.HTTPError(url, self.token_status, "denied", {}, None)
            return FakeResponse({"token": "FAKE-TOKEN"})
        self.pushes += 1
        status = (self.push_statuses.pop(0) if len(self.push_statuses) > 1
                  else self.push_statuses[0])
        body = {"ok": True} if status == 200 else {"error": "nope", "code": "fake"}
        return FakeResponse(body, status)


class PushTests(unittest.TestCase):
    def setUp(self):
        self.origin = "http://127.0.0.1:1"
        self.secret = "unit-test-secret"
        proof = hmac.new(self.secret.encode(), self.origin.encode(), hashlib.sha256).hexdigest()
        self.env = {"KIROCREW_GATEWAY_ORIGIN": self.origin,
                    "KIROCREW_PROXY_SECRET": self.secret,
                    "KIROCREW_GATEWAY_ORIGIN_PROOF": proof,
                    "KIROCREW_APP_NAME": "kiro-account-switch"}

    def test_push_posts_title_body_key_and_url(self):
        gateway = FakeGateway()
        ok, why = notify_push.push("KiroFather", "额度提醒：测试", "a@example.com|arn|near",
                                   env=self.env, opener=gateway)
        self.assertTrue(ok, why)
        request = gateway.requests[-1]
        self.assertEqual(request.get_method(), "POST")
        self.assertIn("/api/notifications/push", request.full_url)
        self.assertIn("token=FAKE-TOKEN", request.full_url)
        body = json.loads(request.data.decode("utf-8"))
        self.assertEqual(body["channel"], notify_push.CHANNEL)
        self.assertEqual(body["title"], "KiroFather")
        self.assertEqual(body["body"], "额度提醒：测试")
        self.assertEqual(body["key"], "a@example.com|arn|near")
        self.assertEqual(body["group_key"], body["key"])
        self.assertEqual(body["url"], "/apps/kiro-account-switch")
        self.assertTrue(body["url"].startswith("/") and not body["url"].startswith("//"))

    def test_failures_are_reported_without_raising(self):
        for status in (500, 403, 429):
            gateway = FakeGateway(push_statuses=(status,))
            ok, why = notify_push.push("KiroFather", "x", "k", env=self.env, opener=gateway)
            self.assertFalse(ok)
            self.assertIn(str(status), why)
        gateway = FakeGateway(token_status=401)
        ok, why = notify_push.push("KiroFather", "x", "k", env=self.env, opener=gateway)
        self.assertFalse(ok)
        self.assertIn("401", why)
        self.assertFalse(notify_push.push("KiroFather", "x", "k", env={}, opener=gateway)[0])
        bad_proof = dict(self.env, KIROCREW_GATEWAY_ORIGIN_PROOF="wrong")
        ok, why = notify_push.push("KiroFather", "x", "k", env=bad_proof, opener=gateway)
        self.assertFalse(ok)
        self.assertEqual(why, "网关地址校验不通过")
        self.assertEqual(gateway.pushes, 0, "校验不过时一个推送都不该发出去")

    def test_one_retry_after_401(self):
        gateway = FakeGateway(push_statuses=(401, 200))
        ok, why = notify_push.push("KiroFather", "x", "k", env=self.env, opener=gateway)
        self.assertTrue(ok, why)
        self.assertEqual(gateway.tokens, 2)
        self.assertEqual(gateway.pushes, 2)


class DeliveryTests(TempCase):
    """提醒先推送；推不出去才用 osascript，并记进最近记录。"""

    def build(self, result):
        self.notes = []
        self.pushes = []
        self.store = FakeStore()
        self.auto = auto_switch.AutoSwitch(
            self.store, "kiro-cli", FakePicker(self.store), None, busy=lambda: "",
            root=self.tmp, clock=lambda: 1000, today="2026-11-25",
            notifier=self.notes.append,
            pusher=lambda title, body, key, url: (
                self.pushes.append((title, body, key, url)) or result()))
        return self.auto

    def pool(self, used=96.0):
        """像账号池刷新那样把一格 96% 的读数并进来，触发一次额度提醒。"""
        self.auto.record_pool([{
            "email": "a@example.com", "profiles": [US],
            "readings": {US: {"used": used, "limit": 100.0, "remaining": 100.0 - used,
                              "percentage": used, "resets": "2026-12-01",
                              "plan": "KIRO PRO", "overage": "disabled", "overage_used": 0.0}},
            "errors": {}}])
        return [e["text"] for e in auto_switch.load(self.tmp)["log"]]

    def test_successful_push_does_not_touch_osascript(self):
        self.build(lambda: (True, ""))
        log = self.pool()
        self.assertEqual(self.notes, [])
        self.assertEqual(len(self.pushes), 1)
        title, body, key, url = self.pushes[0]
        self.assertEqual(title, "KiroFather")
        self.assertEqual(body, "额度提醒：「a」美国 us-east-1 已用 96.0%（96 / 100）")
        self.assertTrue(key.startswith(auto_switch.slot_key("a@example.com", US) + "|"), key)
        self.assertTrue(key.endswith("|" + auto_switch.NEAR), key)
        self.assertEqual(url, notify_push.APP_URL)
        self.assertFalse([text for text in log if "没推出去" in text])

    def test_failed_push_falls_back_and_is_logged(self):
        self.build(lambda: (False, "通知接口返回 500"))
        log = self.pool()
        self.assertEqual(len(self.notes), 1)
        self.assertTrue(self.notes[0].startswith("额度提醒："), self.notes)
        self.assertTrue(any("Kiro Crew 通知没推出去（通知接口返回 500）" in text for text in log),
                        log)

    def test_push_crash_still_delivers_through_osascript(self):
        def boom():
            raise RuntimeError("pusher broke")
        self.build(boom)
        log = self.pool()
        self.assertEqual(len(self.notes), 1)
        self.assertTrue(any("推送出错" in text for text in log), log)


class ManifestTests(unittest.TestCase):
    def test_app_declares_the_channel_and_links_to_its_own_page(self):
        with open(os.path.join(_support.ROOT, "app.json"), encoding="utf-8") as handle:
            data = json.load(handle)
        channels = data.get("notifications", {}).get("channels", [])
        ids = [channel.get("id") for channel in channels]
        self.assertIn(notify_push.CHANNEL, ids)
        self.assertTrue(all(channel.get("name") for channel in channels), channels)
        self.assertEqual(notify_push.APP_URL, "/apps/kiro-account-switch")
        self.assertNotIn("//", notify_push.APP_URL)


if __name__ == "__main__":
    unittest.main()
