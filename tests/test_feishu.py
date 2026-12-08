"""飞书提醒：地址校验、签名、发送、脱敏、和提醒路径的集成。

测试里不连真的飞书：全部用假 opener / 假 sender，地址一律用一眼就假的值。
"""
import base64
import hashlib
import hmac
import json
import os
import shutil
import tempfile
import unittest
import urllib.request
from unittest import mock

import _support  # noqa: F401  把 backend 加进 sys.path

import feishu
import pool_state
import settings
import auto_switch
import notify_push

US = "arn:aws:codewhisperer:us-east-1:123456789012:profile/AAAA"
EU = "arn:aws:codewhisperer:eu-central-1:123456789012:profile/BBBB"
HOOK = "https://open.feishu.cn/open-apis/bot/v2/hook/test-hook-token-01"
SECRET = "unit-test-sign-secret"

# 从 tests/_support.py 的 FakeStore 复用的最小双账号假库
from test_auto_switch import FakeStore, FakePicker  # noqa: E402


class WebhookValidationTests(unittest.TestCase):
    def test_good_feishu_host(self):
        self.assertEqual(feishu.validate_webhook(HOOK), "")

    def test_good_larksuite_host(self):
        self.assertEqual(
            feishu.validate_webhook("https://open.larksuite.com/open-apis/bot/v2/hook/abc-12345"), "")

    def test_token_bounds(self):
        self.assertEqual(feishu.validate_webhook(
            "https://open.feishu.cn/open-apis/bot/v2/hook/" + "a" * 8), "")
        self.assertEqual(feishu.validate_webhook(
            "https://open.feishu.cn/open-apis/bot/v2/hook/" + "a" * 64), "")
        for token in ("a" * 7, "a" * 65, "a_b", "a b", "a.b", ""):
            bad = "https://open.feishu.cn/open-apis/bot/v2/hook/" + token
            self.assertNotEqual(feishu.validate_webhook(bad), "", bad)

    def test_scheme_and_host(self):
        for url in (
                "http://open.feishu.cn/open-apis/bot/v2/hook/abcdefgh",
                "https://open.feishu.cn.evil.com/open-apis/bot/v2/hook/abcdefgh",
                "https://evil.com/open-apis/bot/v2/hook/abcdefgh",
                "https://open.feishu.cn:8443/open-apis/bot/v2/hook/abcdefgh",
                "https://user@open.feishu.cn/open-apis/bot/v2/hook/abcdefgh",
                "https://user:pass@open.feishu.cn/open-apis/bot/v2/hook/abcdefgh",
                "https://open.feishu.cn/open-apis/bot/v2/hook/abcdefgh?x=1",
                "https://open.feishu.cn/open-apis/bot/v2/hook/abcdefgh#frag",
                "https://open.feishu.cn/open-apis/other/abcdefgh",
                "",
                "not a url",
                "https://open.feishu.cn/open-apis/bot/v2/hook/" + "a" * 300,
        ):
            self.assertNotEqual(feishu.validate_webhook(url), "", url)

    def test_lookalike_host_is_rejected(self):
        self.assertNotEqual(feishu.validate_webhook(
            "https://open.feishu.cn.evil.com/open-apis/bot/v2/hook/abcdefgh"), "")
        # 这两个会骗过 endswith 式的主机检查，必须用精确匹配挡住
        for host in ("xopen.feishu.cn", "evilopen.larksuite.com"):
            self.assertNotEqual(feishu.validate_webhook(
                f"https://{host}/open-apis/bot/v2/hook/abcdefgh"), "", host)

    def test_whitespace_and_special_characters_are_rejected(self):
        # urlsplit 会悄悄删掉换行和制表符，校验不能只看删过的那串
        for url in (
                "https://open.feishu.cn/open-apis/bot/v2/hook/abcde\nfghi",
                "https://open.feishu.cn/open-apis/bot/v2/hook/abcde\tfghi",
                "https://open.feishu.cn /open-apis/bot/v2/hook/abcdefgh",
                "https://open.feishu.cn／open-apis/bot/v2/hook/abcdefgh",
                "https://open.feishu.cn/open-apis/bot/v2/hook/abcdefgh\n?x=1",
        ):
            self.assertNotEqual(feishu.validate_webhook(url), "", repr(url))
        # 两头有空白没问题（server 会先 strip），中间夹了就拒
        self.assertEqual(
            feishu.validate_webhook("  https://open.feishu.cn/open-apis/bot/v2/hook/abcdefgh  \n"), "")


class SecretValidationTests(unittest.TestCase):
    def test_empty_secret_is_allowed(self):
        self.assertEqual(feishu.validate_secret(""), "")

    def test_printable_secret_is_allowed(self):
        self.assertEqual(feishu.validate_secret("abc" + "!@# " * 10), "")

    def test_too_long_is_rejected(self):
        self.assertNotEqual(feishu.validate_secret("a" * 129), "")
        self.assertEqual(feishu.validate_secret("a" * 128), "")

    def test_non_printable_is_rejected(self):
        self.assertNotEqual(feishu.validate_secret("ab\tcd"), "")
        self.assertNotEqual(feishu.validate_secret("ab\ncd"), "")
        self.assertNotEqual(feishu.validate_secret("中文密钥"), "")


class SignTests(unittest.TestCase):
    def test_sign_matches_hand_computed_hmac(self):
        ts = "1700000000"
        expected = base64.b64encode(hmac.new(
            (ts + "\n" + SECRET).encode("utf-8"), b"", hashlib.sha256).digest()).decode("ascii")
        self.assertEqual(feishu.sign(SECRET, ts), expected)

    def test_sign_changes_with_secret_and_timestamp(self):
        a = feishu.sign(SECRET, "1700000000")
        self.assertNotEqual(a, feishu.sign("other", "1700000000"))
        self.assertNotEqual(a, feishu.sign(SECRET, "1700000001"))


class SendTests(unittest.TestCase):
    """发送：payload 形状、签名、回包解析、失败原因。全程假 opener。"""

    def setUp(self):
        self.requests = []
        self.now = [1700000000]

    def opener(self, records):
        def _open(request, timeout=None):
            self.requests.append(json.loads(request.data.decode("utf-8")))
            return records.pop(0)
        return _open

    def resp(self, status=200, body=None):
        class R:
            def __init__(self, status, body):
                self.status = status
                self._body = json.dumps(body).encode("utf-8") if body is not None else b""

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return self._body
        return R(status, body)

    def test_success_with_code_zero(self):
        ok, why = feishu.send("ShiftKey 额度提醒\nx", HOOK, None,
                              opener=self.opener([self.resp(200, {"code": 0})]))
        self.assertTrue(ok, why)
        self.assertEqual(self.requests, [{"msg_type": "text",
                                          "content": {"text": "ShiftKey 额度提醒\nx"}}])

    def test_success_with_legacy_status_code(self):
        ok, _ = feishu.send("x", HOOK, None,
                            opener=self.opener([self.resp(200, {"StatusCode": 0})]))
        self.assertTrue(ok)

    def test_signed_request_has_timestamp_and_sign(self):
        ok, why = feishu.send("x", HOOK, SECRET, clock=lambda: 1700000000.7,
                              opener=self.opener([self.resp(200, {"code": 0})]))
        self.assertTrue(ok, why)
        sent = self.requests[0]
        self.assertEqual(sent["timestamp"], "1700000000")
        self.assertEqual(sent["sign"], feishu.sign(SECRET, "1700000000"))

    def test_unsigned_request_has_no_sign(self):
        feishu.send("x", HOOK, None, opener=self.opener([self.resp(200, {"code": 0})]))
        self.assertNotIn("sign", self.requests[0])
        self.assertNotIn("timestamp", self.requests[0])

    def test_nonzero_code_fails_and_reason_has_no_url(self):
        ok, why = feishu.send("x", HOOK, None,
                              opener=self.opener([self.resp(200, {"code": 19021, "msg": "关键词不匹配"})]))
        self.assertFalse(ok)
        self.assertIn("19021", why)
        self.assertNotIn("feishu", why.lower())
        self.assertNotIn(HOOK, why)

    def test_http_500_fails(self):
        try:
            raise feishu.urllib.error.HTTPError(HOOK, 500, "boom", {}, None)
        except feishu.urllib.error.HTTPError as e:
            ok, why = feishu.send("x", HOOK, None,
                                  opener=lambda req, timeout=None: (_ for _ in ()).throw(e))
        self.assertFalse(ok)
        self.assertIn("500", why)
        self.assertNotIn(HOOK, why)

    def test_timeout_and_broken_pipe_fail(self):
        def broken(request, timeout=None):
            raise TimeoutError("timed out")
        ok, why = feishu.send("x", HOOK, None, opener=broken)
        self.assertFalse(ok)
        self.assertNotIn(HOOK, why)

    def test_unreadable_reply_fails(self):
        class R:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return b"not-json{"
        ok, why = feishu.send("x", HOOK, None, opener=lambda req, timeout=None: R())
        self.assertFalse(ok)

    def test_bad_webhook_never_sends(self):
        ok, why = feishu.send("x", "https://evil.com/open-apis/bot/v2/hook/abcdefgh", None,
                              opener=self.opener([self.resp(200, {"code": 0})]))
        self.assertFalse(ok)
        self.assertEqual(self.requests, [])

    def test_default_open_passes_timeout_by_keyword(self):
        # 不传 opener 时走真的 urllib.request.urlopen（feishu._default_open 里调用的那个）：
        # 超时必须是关键字参数，10 不能被当成 data（urlopen 的第二个位置参数是 data）。
        calls = []

        def fake_urlopen(url, data=None, timeout=None, **kw):
            calls.append({"method": url.get_method(),
                          "body": url.data,
                          "data": data, "timeout": timeout})
            return self.resp(200, {"code": 0})

        with mock.patch.object(urllib.request, "urlopen", fake_urlopen):
            ok, why = feishu.send("ShiftKey 额度提醒\n正文", HOOK, None)
        self.assertTrue(ok, why)
        self.assertEqual(len(calls), 1)
        call = calls[0]
        self.assertIsNone(call["data"])                       # 10 没有被当成 data
        self.assertEqual(call["timeout"], 10)
        self.assertEqual(call["method"], "POST")
        self.assertEqual(json.loads(call["body"].decode("utf-8")),
                         {"msg_type": "text", "content": {"text": "ShiftKey 额度提醒\n正文"}})


class ReminderIntegrationTests(unittest.TestCase):
    """填了飞书地址：额度提醒、已切换、全都快满也发一份；失败记进最近记录且不写地址。"""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = FakeStore()
        self.notes = []
        self.sent = []
        self.reply = (True, "")

        def sender(text, webhook, secret):
            self.sent.append((text, webhook, secret))
            return self.reply
        state = pool_state.PoolState(self.store, "kiro-cli", FakePicker(self.store),
                                     root=self.root, clock=lambda: 1000,
                                     today="2026-11-25", notifier=self.notes.append,
                                     feishu_sender=sender)
        self.state = state
        # 终端和 Crew 传假的：这一组只测飞书，不碰真的 pgrep 和网关
        self.auto = auto_switch.AutoSwitch(state, self.read, terminal=lambda: "",
                                           crew=lambda: "", clock=lambda: 1000,
                                           today="2026-11-25", notifier=self.notes.append)

    def read(self):
        pct = self.pct.get((self.store.email, self.store.arn), 10.0) \
            if hasattr(self, "pct") else 10.0
        return True, "", {"used": pct * 10, "limit": 1000, "percentage": pct,
                          "resets": "2026-12-01", "plan": "KIRO PRO", "overage": "disabled"}

    def set_feishu(self):
        settings.save({"feishu": {"webhook": HOOK, "secret": SECRET}}, self.root)

    def test_pool_alerts_also_go_to_feishu(self):
        self.set_feishu()
        self.state.record_pool([{"email": "a@example.com", "profiles": [US],
                                 "readings": {US: {"used": 96, "limit": 100, "remaining": 4,
                                                   "percentage": 96, "resets": "2026-12-01",
                                                   "plan": "", "overage": "disabled"}},
                                 "errors": {}}])
        self.assertEqual(len(self.sent), 1)
        text, webhook, secret = self.sent[0]
        self.assertTrue(text.startswith("ShiftKey 额度提醒\n"), text)
        self.assertEqual(webhook, HOOK)
        self.assertEqual(secret, SECRET)

    def test_no_feishu_nothing_is_sent(self):
        self.state.record_pool([{"email": "a@example.com", "profiles": [US],
                                 "readings": {US: {"used": 96, "limit": 100, "remaining": 4,
                                                   "percentage": 96, "resets": "2026-12-01",
                                                   "plan": "", "overage": "disabled"}},
                                 "errors": {}}])
        self.assertEqual(self.sent, [])

    def test_switched_notice_also_goes_to_feishu(self):
        self.set_feishu()
        self.pct = {("a@example.com", US): 99.0}
        settings.save({"auto_switch": True}, self.root)
        self.auto.usage_reader = self.read
        data = self.auto.check_once()
        self.assertEqual(data["status"], "switched")
        # 99% 的额度提醒和「已切换」各发一条
        self.assertGreaterEqual(len(self.sent), 2)
        self.assertTrue(any("已切换到" in s[0] for s in self.sent), self.sent)

    def test_all_full_notice_also_goes_to_feishu(self):
        self.set_feishu()
        self.pct = {("a@example.com", US): 100.0, ("a@example.com", EU): 100.0,
                    ("b@example.com", US): 100.0, ("b@example.com", EU): 100.0}
        settings.save({"auto_switch": True}, self.root)
        self.auto.usage_reader = self.read
        data = self.auto.check_once()
        self.assertEqual(data["status"], "all_full")
        self.assertTrue(self.sent)
        self.assertIn("都快用完了", self.sent[0][0])

    def test_feishu_failure_is_logged_without_the_url(self):
        self.set_feishu()
        self.reply = (False, "飞书返回 500")
        self.state.record_pool([{"email": "a@example.com", "profiles": [US],
                                 "readings": {US: {"used": 96, "limit": 100, "remaining": 4,
                                                   "percentage": 96, "resets": "2026-12-01",
                                                   "plan": "", "overage": "disabled"}},
                                 "errors": {}}])
        log = [e["text"] for e in pool_state.load(self.root)["log"]]
        self.assertTrue(any("飞书提醒没发出去（飞书返回 500）" in t for t in log), log)
        for line in log:
            self.assertNotIn("open.feishu.cn", line)
            self.assertNotIn("hook", line)

    def test_sender_exception_is_swallowed_and_logged(self):
        self.set_feishu()

        def broken(text, webhook, secret):
            raise RuntimeError("boom")
        self.state.feishu_sender = broken
        self.state.record_pool([{"email": "a@example.com", "profiles": [US],
                                 "readings": {US: {"used": 96, "limit": 100, "remaining": 4,
                                                   "percentage": 96, "resets": "2026-12-01",
                                                   "plan": "", "overage": "disabled"}},
                                 "errors": {}}])
        log = [e["text"] for e in pool_state.load(self.root)["log"]]
        self.assertTrue(any("飞书提醒没发出去" in t for t in log), log)
        # 铃铛提醒照常走（推送失败退回假 notifier）
        self.assertTrue(self.notes, self.notes)

    def test_bell_pushes_run_before_feishu(self):
        # 铃铛全部推完（含失败退回）之后才发飞书；飞书一条最多等 10 秒，不能挡在前面
        self.set_feishu()
        order = []

        def pusher(title, body, key, url):
            order.append("bell")
            return False, "no gateway"

        def sender(text, webhook, secret):
            order.append("feishu")
            return True, ""
        self.state.pusher = pusher
        self.state.feishu_sender = sender
        self.state.record_pool([{"email": "a@example.com", "profiles": [US],
                                 "readings": {US: {"used": 96, "limit": 100, "remaining": 4,
                                                   "percentage": 96, "resets": "2026-12-01",
                                                   "plan": "", "overage": "disabled"}},
                                 "errors": {}}])
        self.assertEqual(order, ["bell", "feishu"], order)


class EndpointTests(_support.ServerCase):
    """/api/settings/feishu：保存、测试、清除、脱敏。全程假 sender。"""

    def setUp(self):
        super().setUp()
        from unittest import mock
        self.sent = []
        self.reply = (True, "")

        def sender(text, webhook, secret):
            self.sent.append((text, webhook, secret))
            return self.reply
        # 全部 PoolState 用例共用这个假 sender（包括 server 里现建的实例）
        patcher = mock.patch.object(pool_state, "feishu_mod", None)
        patcher.start()
        self.addCleanup(patcher.stop)
        # server 里现建的 PoolState：feishu_sender 默认 None，发送时取 feishu_mod.send。
        # 上面把 feishu_mod 置 None 会炸，这里改成直接替换模块属性。
        patcher.stop()
        self.mod_patcher = mock.patch.object(feishu, "send", sender)
        self.mod_patcher.start()
        self.addCleanup(self.mod_patcher.stop)

    def get(self, path):
        status, raw = self.request("GET", path, headers=self.signed("GET", path))
        return status, json.loads(raw)

    def test_save_and_summary_are_masked(self):
        status, body = self.post("/api/settings/feishu", {"webhook": HOOK, "secret": SECRET})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["settings"]["feishu"],
                         {"set": True, "tail": "n-01", "signed": True})
        status, body = self.get("/api/settings")
        self.assertEqual(body["feishu"], {"set": True, "tail": "n-01", "signed": True})
        # 完整回包里不能出现地址
        self.assertNotIn("open.feishu.cn", json.dumps(body))

    def test_saved_settings_file_holds_the_url_but_api_never_returns_it(self):
        self.post("/api/settings/feishu", {"webhook": HOOK, "secret": ""})
        with open(os.path.join(self.tmp, "settings.json"), encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["feishu"]["webhook"], HOOK)
        status, raw = self.request("GET", "/api/settings", headers=self.signed("GET", "/api/settings"))
        self.assertNotIn(HOOK.encode(), raw)
        self.assertNotIn(b"open.feishu.cn", raw)

    def test_bad_webhook_is_400_and_nothing_saved(self):
        for url in ("http://open.feishu.cn/open-apis/bot/v2/hook/abcdefgh",
                    "https://open.feishu.cn.evil.com/open-apis/bot/v2/hook/abcdefgh",
                    "not a url"):
            status, body = self.post("/api/settings/feishu", {"webhook": url, "secret": ""})
            self.assertEqual(status, 400, url)
            self.assertIn("msg", body)
        status, body = self.get("/api/settings")
        self.assertFalse(body["feishu"]["set"])

    def test_bad_secret_is_400(self):
        status, body = self.post("/api/settings/feishu", {"webhook": HOOK, "secret": "中文"})
        self.assertEqual(status, 400)
        self.assertIn("签名密钥", body["msg"])

    def test_clear_empties_feishu(self):
        self.post("/api/settings/feishu", {"webhook": HOOK, "secret": SECRET})
        status, body = self.post("/api/settings/feishu/clear", {})
        self.assertEqual(status, 200)
        self.assertEqual(body["settings"]["feishu"], {"set": False, "tail": "", "signed": False})
        with open(os.path.join(self.tmp, "settings.json"), encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["feishu"], {})

    def test_test_endpoint_sends_a_test_message(self):
        status, body = self.post("/api/settings/feishu/test", {})
        self.assertEqual(status, 400)   # 还没填地址
        self.post("/api/settings/feishu", {"webhook": HOOK, "secret": SECRET})
        status, body = self.post("/api/settings/feishu/test", {})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(self.sent[0][0], "ShiftKey 测试消息")
        self.assertEqual(self.sent[0][1], HOOK)
        self.assertEqual(self.sent[0][2], SECRET)

    def test_test_endpoint_reports_failure_reason_without_the_url(self):
        self.post("/api/settings/feishu", {"webhook": HOOK, "secret": ""})
        self.reply = (False, "飞书返回 500")
        status, body = self.post("/api/settings/feishu/test", {})
        self.assertEqual(status, 200)
        self.assertFalse(body["ok"])
        self.assertIn("飞书返回 500", body["msg"])
        self.assertNotIn(HOOK, body["msg"])

    def test_unsigned_request_is_refused(self):
        status, _ = self.request("POST", "/api/settings/feishu",
                                 json.dumps({"webhook": HOOK}).encode())
        self.assertEqual(status, 401)


if __name__ == "__main__":
    unittest.main()
