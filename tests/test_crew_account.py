"""Kiro Crew 现在用的账号：只读 Crew 的额度读数，读不到就不下结论；绝不碰登录接口。"""
from __future__ import annotations

import hashlib
import hmac
import json
import unittest
import urllib.error
import urllib.request
from unittest import mock

import _support  # noqa: F401  把 backend 放进 sys.path

import crew_account

ORIGIN = "http://127.0.0.1:9999"
SECRET = "test-secret"
TOKEN = "app-token-xyz"

# Crew 0.14 回的样子：跟着 kiro-cli 时身份字段来自 whoami，用自己的登录时来自它的加密库
USAGE = {"usage": {"credits_used": 1163.73, "credits_plan": 2000.0, "credits_overage": 0.0,
                   "percentage": 58.2, "plan": "KIRO PRO", "resets": "2026-12-01",
                   "source": "api", "email": "test.user@example.com",
                   "account": "KiroProfile-eu-central-1", "account_type": "IamIdentityCenter",
                   "start_url": "https://d-1234567890.awsapps.com/start"},
         "account": "0123456789abcdef"}


def env(**over):
    base = {
        "KIROCREW_GATEWAY_ORIGIN": ORIGIN,
        "KIROCREW_PROXY_SECRET": SECRET,
        "KIROCREW_GATEWAY_ORIGIN_PROOF": hmac.new(
            SECRET.encode(), ORIGIN.encode(), hashlib.sha256).hexdigest(),
        "KIROCREW_APP_NAME": "kiro-account-switch",
    }
    base.update(over)
    return {k: v for k, v in base.items() if v is not None}


class Resp:
    def __init__(self, payload, status=200):
        self._body = json.dumps(payload).encode("utf-8")
        self.status = status

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


_DEFAULT = object()


class FakeGateway:
    def __init__(self, usage=_DEFAULT, codes=None, token_code=200):
        self.usage = USAGE if usage is _DEFAULT else usage
        self.codes = list(codes or [])  # 额度接口依次回的状态码
        self.token_code = token_code
        self.token_calls = 0
        self.gets = []

    def __call__(self, request, timeout=10):
        if isinstance(request, urllib.request.Request):
            # 唯一允许的 POST 是换令牌
            assert request.full_url.endswith("/api/apps/kiro-account-switch/token"), request.full_url
            self.token_calls += 1
            if self.token_code != 200:
                raise urllib.error.HTTPError(request.full_url, self.token_code, "err", None, None)
            return Resp({"token": TOKEN})
        self.gets.append(request)
        path = request.split("?", 1)[0][len(ORIGIN):]
        assert path == crew_account.USAGE_PATH, path
        code = self.codes.pop(0) if self.codes else 200
        if code != 200:
            raise urllib.error.HTTPError(request, code, "err", None, None)
        return Resp(self.usage)


def usage(**fields):
    return {"usage": fields}


class FetchTests(unittest.TestCase):
    def test_reads_email_region_and_credits(self):
        r = crew_account.fetch(env=env(), opener=FakeGateway())
        self.assertTrue(r["available"])
        self.assertTrue(r["signed_in"])
        self.assertEqual(r["email"], "test.user@example.com")
        self.assertEqual(r["region"], "eu-central-1")
        self.assertEqual((r["used"], r["limit"], r["percentage"]), (1163.73, 2000.0, 58.19))
        self.assertFalse(r["stale"])
        self.assertIn("agent.kiro-sign-in", r["settings_route"])

    def test_only_reads_the_usage_endpoint(self):
        # Crew 0.14 的 /api/kas-login 只给仪表盘主人，App 去读只会被拒、还会被记一笔
        gw = FakeGateway()
        crew_account.fetch(env=env(), opener=gw)
        paths = [u.split("?", 1)[0][len(ORIGIN):] for u in gw.gets]
        self.assertEqual(paths, [crew_account.USAGE_PATH])
        self.assertFalse(any("kas-login" in u for u in gw.gets))

    def test_does_not_show_the_start_url_or_tag(self):
        r = crew_account.fetch(env=env(), opener=FakeGateway())
        text = json.dumps(r)
        self.assertNotIn("awsapps", text)
        self.assertNotIn("0123456789abcdef", text)

    def test_reading_in_progress_is_loading(self):
        r = crew_account.fetch(env=env(), opener=FakeGateway(usage={"usage": {}}))
        self.assertTrue(r["available"])
        self.assertTrue(r["loading"])
        self.assertFalse(r["signed_in"])
        self.assertEqual(r["email"], "")

    def test_sign_in_required_is_signed_out(self):
        r = crew_account.fetch(env=env(), opener=FakeGateway(
            usage=usage(available=False, reason="signin_required")))
        self.assertTrue(r["available"])
        self.assertFalse(r["signed_in"])
        self.assertIn("重新登录", r["reason"])

    def test_other_unavailable_reasons_decide_nothing(self):
        for reason, word in (("account_unproven", "认不出"), ("api_key", "API key"),
                             (None, "还没读到"), ("something_new", "还没读到")):
            fields = {"available": False}
            if reason:
                fields["reason"] = reason
            r = crew_account.fetch(env=env(), opener=FakeGateway(usage=usage(**fields)))
            self.assertFalse(r["available"], reason)
            self.assertIn(word, r["reason"], reason)

    def test_numbers_that_make_no_sense_are_not_shown(self):
        for fields in ({"credits_used": "x", "credits_plan": 10},
                       {"credits_used": 1, "credits_plan": 0},
                       {"credits_used": float("nan"), "credits_plan": 10},
                       {"credits_used": True, "credits_plan": 10},
                       {"credits_plan": 10}):
            r = crew_account.fetch(env=env(), opener=FakeGateway(usage=usage(**fields)))
            self.assertFalse(r["available"], fields)

    def test_old_reading_is_marked_stale(self):
        r = crew_account.fetch(env=env(), opener=FakeGateway(
            usage=usage(credits_used=5, credits_plan=10, stale=True, email="a@example.com")))
        self.assertTrue(r["signed_in"])
        self.assertTrue(r["stale"])

    def test_reading_without_email_still_shows_credits(self):
        r = crew_account.fetch(env=env(), opener=FakeGateway(
            usage=usage(credits_used=5, credits_plan=10)))
        self.assertTrue(r["signed_in"])
        self.assertEqual(r["email"], "")
        self.assertEqual(r["region"], "")
        self.assertEqual(r["used"], 5)

    def test_bad_email_is_dropped(self):
        r = crew_account.fetch(env=env(), opener=FakeGateway(usage=usage(
            credits_used=1, credits_plan=10, email="not an email",
            account="KiroProfile-us-east-1")))
        self.assertEqual(r["email"], "")
        self.assertEqual(r["region"], "us-east-1")

    def test_wrong_shape_is_unavailable(self):
        for body in ({"usage": "x"}, {}, [], None):
            r = crew_account.fetch(env=env(), opener=FakeGateway(usage=body))
            self.assertFalse(r["available"], body)

    def test_403_asks_for_the_usage_grant(self):
        r = crew_account.fetch(env=env(), opener=FakeGateway(codes=[403]))
        self.assertFalse(r["available"])
        self.assertIn("/api/sessions/usage", r["reason"])

    def test_other_status_is_unavailable(self):
        r = crew_account.fetch(env=env(), opener=FakeGateway(codes=[503]))
        self.assertFalse(r["available"])
        self.assertIn("503", r["reason"])

    def test_401_retries_token_once(self):
        gw = FakeGateway(codes=[401, 200])
        r = crew_account.fetch(env=env(), opener=gw)
        self.assertTrue(r["signed_in"])
        self.assertEqual(gw.token_calls, 2)

    def test_proof_mismatch_is_unavailable(self):
        gw = FakeGateway()
        r = crew_account.fetch(env=env(KIROCREW_GATEWAY_ORIGIN_PROOF="00"), opener=gw)
        self.assertFalse(r["available"])
        self.assertEqual(gw.token_calls, 0)

    def test_token_exchange_failure_is_unavailable(self):
        r = crew_account.fetch(env=env(), opener=FakeGateway(token_code=403))
        self.assertFalse(r["available"])


class CompareTests(unittest.TestCase):
    CREW = {"available": True, "signed_in": True, "email": "Test.User@example.com",
            "region": "eu-central-1"}

    def test_same_email_and_region_matches(self):
        r = crew_account.compare(self.CREW, "test.user@example.com", "eu-central-1")
        self.assertIs(r["matches_cli"], True)

    def test_different_email_does_not_match(self):
        r = crew_account.compare(self.CREW, "other@example.com", "eu-central-1")
        self.assertIs(r["matches_cli"], False)

    def test_different_region_does_not_match(self):
        r = crew_account.compare(self.CREW, "test.user@example.com", "us-east-1")
        self.assertIs(r["matches_cli"], False)

    def test_target_mismatch_is_reported(self):
        r = crew_account.compare(self.CREW, "test.user@example.com", "eu-central-1",
                                 target_email="other@example.com")
        self.assertIs(r["matches_target"], False)

    def test_no_crew_email_decides_nothing(self):
        crew = dict(self.CREW, email="")
        r = crew_account.compare(crew, "test.user@example.com", "eu-central-1", "x@example.com")
        self.assertIsNone(r["matches_cli"])
        self.assertIsNone(r["matches_target"])

    def test_unavailable_decides_nothing(self):
        r = crew_account.compare({"available": False, "reason": "x"}, "a@example.com", "")
        self.assertIsNone(r["matches_cli"])

    def test_loading_decides_nothing(self):
        r = crew_account.compare({"available": True, "loading": True, "signed_in": False,
                                  "email": ""}, "a@example.com", "", "a@example.com")
        self.assertIsNone(r["matches_cli"])
        self.assertIsNone(r["matches_target"])


class RegionTests(unittest.TestCase):
    def test_profile_names(self):
        self.assertEqual(crew_account.region_of_profile("KiroProfile-us-east-1"), "us-east-1")
        self.assertEqual(crew_account.region_of_profile("KiroProfile-eu-central-1"), "eu-central-1")
        self.assertEqual(crew_account.region_of_profile("weird"), "")
        self.assertEqual(crew_account.region_of_profile(None), "")


class EndpointTests(_support.ServerCase):
    """/api/crew-account：把 Crew 的账号和 kiro-cli（测试里是 test.user@，欧洲）对一对。"""

    def get(self, path):
        status, raw = self.request("GET", path, headers=self.signed("GET", path))
        return status, json.loads(raw)

    def crew_reads(self, value):
        patcher = mock.patch.object(crew_account, "fetch", return_value=value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_same_account_as_kiro_cli(self):
        self.crew_reads(crew_account.parse(USAGE))
        status, body = self.get("/api/crew-account")
        self.assertEqual(status, 200)
        self.assertIs(body["matches_cli"], True)
        self.assertEqual(body["region_label"], "欧洲 eu-central-1")

    def test_other_account_than_last_switch(self):
        with open(self.store.last_switch_path(), "w", encoding="utf-8") as f:
            json.dump({"name": "me", "email": "test.user@example.com"}, f)
        self.crew_reads(crew_account.parse(usage(
            credits_used=1, credits_plan=10, email="someone.else@example.com",
            account="KiroProfile-us-east-1")))
        status, body = self.get("/api/crew-account")
        self.assertIs(body["matches_cli"], False)
        self.assertIs(body["matches_target"], False)
        self.assertEqual(body["target_email"], "test.user@example.com")

    def test_unreadable_crew_decides_nothing(self):
        self.crew_reads({"available": False, "reason": "读不到 Crew 用的账号：接口返回 500"})
        status, body = self.get("/api/crew-account")
        self.assertEqual(status, 200)
        self.assertFalse(body["available"])
        self.assertIsNone(body["matches_cli"])

    def test_unsigned_request_is_refused(self):
        status, _ = self.request("GET", "/api/crew-account")
        self.assertEqual(status, 401)


if __name__ == "__main__":
    unittest.main()
