"""直接调 Kiro 接口读额度：请求发到哪、带什么、回包怎么认、出错怎么分。全部用假的 post，不联网。"""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

import _support  # noqa: F401  把 backend 加进 sys.path

import kiro_api

US = "arn:aws:codewhisperer:us-east-1:123456789012:profile/AAAA"
EU = "arn:aws:codewhisperer:eu-central-1:123456789012:profile/BBBB"

USAGE = {
    "nextDateReset": 1796083200.0,
    "overageConfiguration": {"overageStatus": "ENABLED"},
    "subscriptionInfo": {"subscriptionTitle": "KIRO POWER", "type": "Q_DEVELOPER_STANDALONE_POWER"},
    "usageBreakdownList": [
        {"resourceType": "TOKEN", "currentUsage": 5, "usageLimit": 9},
        {"resourceType": "CREDIT", "currentUsage": 10153, "currentUsageWithPrecision": 10153.01,
         "usageLimit": 10000, "usageLimitWithPrecision": 10000.0, "currentOverages": 153.0},
    ],
    "userInfo": {"email": "test.user@example.com", "userId": "u-1"},
}


class FakePost:
    """记下每次请求，按顺序回放给定的回包。"""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, url, headers, body):
        self.calls.append((url, dict(headers), json.loads(body)))
        status, payload = self.answers.pop(0)
        return status, payload if isinstance(payload, str) else json.dumps(payload)


class RefreshTests(unittest.TestCase):
    def test_refresh_goes_to_sso_oidc_of_the_login_region(self):
        post = FakePost((200, {"accessToken": "NEW", "expiresIn": 3600, "refreshToken": "R1"}))
        got = kiro_api.refresh("us-east-1", "CID", "SECRET", "R1", post=post)
        url, headers, body = post.calls[0]
        self.assertEqual(url, "https://oidc.us-east-1.amazonaws.com/token")
        self.assertEqual(body, {"clientId": "CID", "clientSecret": "SECRET",
                                "grantType": "refresh_token", "refreshToken": "R1"})
        self.assertEqual(headers["Content-Type"], "application/x-amz-json-1.1")
        self.assertEqual(got, {"access_token": "NEW", "expires_in": 3600, "refresh_token": "R1"})

    def test_no_new_refresh_token_is_none(self):
        post = FakePost((200, {"accessToken": "NEW", "expiresIn": 3600}))
        self.assertIsNone(kiro_api.refresh("us-east-1", "C", "S", "R", post=post)["refresh_token"])

    def test_bad_region_sends_nothing(self):
        post = FakePost()
        for region in ("", "evil.example.com/", "us-east-1.attacker", "../x"):
            with self.assertRaises(kiro_api.ApiError):
                kiro_api.refresh(region, "C", "S", "R", post=post)
        self.assertEqual(post.calls, [])

    def test_missing_client_info_is_relogin_and_sends_nothing(self):
        post = FakePost()
        with self.assertRaises(kiro_api.ApiError) as ctx:
            kiro_api.refresh("us-east-1", "", "S", "R", post=post)
        self.assertEqual(ctx.exception.kind, "auth")
        self.assertEqual(post.calls, [])

    def test_refused_grant_is_auth_for_each_refusal_status(self):
        for status in (400, 401, 403):
            with self.assertRaises(kiro_api.ApiError) as ctx:
                kiro_api.refresh("us-east-1", "C", "S", "R",
                                 post=FakePost((status, {"error": "invalid_grant"})))
            self.assertEqual(ctx.exception.kind, "auth")
            self.assertEqual(ctx.exception.reason, "token_rejected")

    def test_known_refresh_errors_have_a_reason_and_localized_copy(self):
        relogin = {"zh": "登录已过期，要重新登录这个账号",          # 令牌被拒仍用原来那句
                   "en": "This login has expired; sign in to this account again"}
        client = {"zh": "这个登录的客户端已失效，请重新登录这个账号",
                  "en": "This login's client is no longer valid; sign in to this account again"}
        cases = (("invalid_grant", "token_rejected", relogin),
                 ("expired_token", "token_rejected", relogin),
                 ("unauthorized_client", "client_invalid", client),
                 ("access_denied", "account_revoked",
                  {"zh": "这个账号的登录已被撤销，请重新登录这个账号",
                   "en": "This account's login was revoked; sign in to this account again"}),
                 ("invalid_client", "client_invalid",
                  {"zh": "这个登录的客户端已失效，请重新登录这个账号",
                   "en": "This login's client is no longer valid; sign in to this account again"}))
        self.addCleanup(kiro_api.i18n.set_ui_lang, "zh")
        for lang in ("zh", "en"):
            kiro_api.i18n.set_ui_lang(lang)
            for error, reason, copy in cases:
                with self.assertRaises(kiro_api.ApiError) as ctx:
                    kiro_api.refresh("us-east-1", "C", "S", "R",
                                     post=FakePost((400, {"error": error})))
                self.assertEqual(ctx.exception.kind, "auth")
                self.assertEqual(ctx.exception.reason, reason)
                self.assertEqual(ctx.exception.msg, copy[lang])

    def test_non_string_error_code_is_an_api_error_not_a_type_error(self):
        for payload in ({"error": ["x"]}, {"error": {"code": "invalid_grant"}}, {"error": 7}):
            try:
                kiro_api.refresh("us-east-1", "C", "S", "R", post=FakePost((400, payload)))
                got = None
            except Exception as e:      # noqa: BLE001  要看抛出来的是什么类型
                got = e
            self.assertIsInstance(got, kiro_api.ApiError, payload)
            self.assertEqual((got.kind, got.reason, got.msg), ("auth", None, kiro_api.relogin_msg()), payload)

    def test_unknown_or_non_json_refusal_keeps_the_generic_relogin_message(self):
        for payload in ({"error": "other"}, "not json"):
            with self.assertRaises(kiro_api.ApiError) as ctx:
                kiro_api.refresh("us-east-1", "C", "S", "R", post=FakePost((400, payload)))
            self.assertEqual(ctx.exception.kind, "auth")
            self.assertIsNone(ctx.exception.reason)
            self.assertEqual(ctx.exception.msg, kiro_api.relogin_msg())

    def test_api_error_reason_defaults_to_none(self):
        self.assertIsNone(kiro_api.ApiError("auth", "expired").reason)
        self.assertEqual(kiro_api.ApiError("auth", "expired", reason="token_rejected").reason,
                         "token_rejected")

    def test_refresh_and_usage_requests_identify_as_shiftkey(self):
        post = FakePost((200, {"accessToken": "NEW", "expiresIn": 3600}),
                        (200, USAGE))
        kiro_api.refresh("us-east-1", "C", "S", "R", post=post)
        kiro_api.get_usage("ACCESS", US, post=post)
        for _url, headers, _body in post.calls:
            self.assertTrue(headers["User-Agent"].startswith("ShiftKey/"))

    def test_server_trouble_is_try_later(self):
        with self.assertRaises(kiro_api.ApiError) as ctx:
            kiro_api.refresh("us-east-1", "C", "S", "R", post=FakePost((503, "")))
        self.assertEqual(ctx.exception.kind, "network")


class ListProfileTests(unittest.TestCase):
    def test_each_region_asks_its_own_fixed_host(self):
        post = FakePost((200, {"profiles": [{"arn": US, "profileName": "KiroProfile-us-east-1"}]}),
                        (200, {"profiles": [{"arn": EU, "profileName": "KiroProfile-eu-central-1"}]}))
        us = kiro_api.list_profiles("ACCESS", "us-east-1", post=post)
        eu = kiro_api.list_profiles("ACCESS", "eu-central-1", post=post)
        self.assertEqual(post.calls[0][0], "https://management.us-east-1.kiro.dev/")
        self.assertEqual(post.calls[1][0], "https://management.eu-central-1.kiro.dev/")
        headers = post.calls[0][1]
        self.assertEqual(headers["Authorization"], "Bearer ACCESS")
        self.assertTrue(headers["X-Amz-Target"].endswith(".ListAvailableProfiles"))
        self.assertTrue(headers["User-Agent"].startswith("ShiftKey/"))
        self.assertEqual(us, [{"arn": US, "name": "KiroProfile-us-east-1", "region": "us-east-1"}])
        self.assertEqual(eu[0]["region"], "eu-central-1")

    def test_pages_are_followed_and_bad_entries_dropped(self):
        post = FakePost((200, {"profiles": [{"arn": US}, {"arn": "not-an-arn"}, "x"],
                               "nextToken": "p2"}),
                        (200, {"profiles": [{"profileArn": US}, {"arn": EU}]}))
        items = kiro_api.list_profiles("A", "us-east-1", post=post)
        self.assertEqual([i["arn"] for i in items], [US, EU])
        self.assertEqual(post.calls[1][2], {"nextToken": "p2"})

    def test_repeated_page_token_stops(self):
        post = FakePost((200, {"profiles": [], "nextToken": "same"}),
                        (200, {"profiles": [], "nextToken": "same"}))
        self.assertEqual(kiro_api.list_profiles("A", "us-east-1", post=post), [])
        self.assertEqual(len(post.calls), 2)

    def test_unknown_region_sends_nothing(self):
        post = FakePost()
        with self.assertRaises(kiro_api.ApiError):
            kiro_api.list_profiles("A", "ap-south-1", post=post)
        self.assertEqual(post.calls, [])

    def test_errors_are_sorted_by_what_to_do(self):
        cases = [((401, ""), "auth"),
                 ((400, {"__type": "com.amazon#AccessDeniedException"}), "auth"),
                 ((403, {"__type": "AccessDeniedException"}), "other"),
                 ((400, {"__type": "ValidationException"}), "other"),
                 ((500, ""), "network"), ((429, ""), "network")]
        for answer, kind in cases:
            with self.assertRaises(kiro_api.ApiError) as ctx:
                kiro_api.list_profiles("SECRET-ACCESS", "us-east-1", post=FakePost(answer))
            self.assertEqual(ctx.exception.kind, kind, answer)
            self.assertNotIn("SECRET-ACCESS", ctx.exception.msg)


class UsageTests(unittest.TestCase):
    def test_reads_the_credit_pool_of_that_profile(self):
        post = FakePost((200, USAGE))
        reading, email = kiro_api.get_usage("ACCESS", US, post=post)
        url, headers, body = post.calls[0]
        self.assertEqual(url, "https://management.us-east-1.kiro.dev/")
        self.assertTrue(headers["X-Amz-Target"].endswith(".GetUsageLimits"))
        self.assertEqual(body, {"origin": "AI_EDITOR", "profileArn": US, "isEmailRequired": True})
        self.assertEqual(reading["used"], 10153.01)
        self.assertEqual(reading["limit"], 10000.0)
        self.assertEqual(reading["remaining"], 0.0)
        self.assertEqual(reading["percentage"], 101.53)
        self.assertEqual(reading["plan"], "KIRO POWER")
        self.assertEqual(reading["resets"], "2026-12-01")
        self.assertEqual(reading["overage"], "enabled")
        self.assertEqual(reading["overage_used"], 153.0)
        self.assertEqual(email, "test.user@example.com")

    def test_eu_profile_goes_to_the_eu_host(self):
        post = FakePost((200, USAGE))
        kiro_api.get_usage("ACCESS", EU, post=post)
        self.assertEqual(post.calls[0][0], "https://management.eu-central-1.kiro.dev/")

    def test_plain_400_asks_again_without_the_email(self):
        post = FakePost((400, {"__type": "ValidationException"}), (200, USAGE))
        reading, _ = kiro_api.get_usage("ACCESS", US, post=post)
        self.assertNotIn("isEmailRequired", post.calls[1][2])
        self.assertEqual(reading["limit"], 10000.0)

    def test_refused_token_is_not_asked_twice(self):
        post = FakePost((400, {"__type": "AccessDeniedException"}))
        with self.assertRaises(kiro_api.ApiError) as ctx:
            kiro_api.get_usage("ACCESS", US, post=post)
        self.assertEqual(ctx.exception.kind, "auth")
        self.assertEqual(len(post.calls), 1)

    def test_no_credit_pool_or_bad_numbers_give_no_reading(self):
        bad = [{"usageBreakdownList": [{"resourceType": "TOKEN", "currentUsage": 1, "usageLimit": 2}]},
               {"usageBreakdownList": [{"resourceType": "CREDIT", "currentUsage": "x", "usageLimit": 10}]},
               {"usageBreakdownList": [{"resourceType": "CREDIT", "currentUsage": 1, "usageLimit": 0}]},
               {"usageBreakdownList": [{"resourceType": "CREDIT", "currentUsage": 1e12, "usageLimit": 10}]},
               {}]
        for body in bad:
            with self.assertRaises(kiro_api.ApiError):
                kiro_api.get_usage("ACCESS", US, post=FakePost((200, body)))

    def test_bad_arn_sends_nothing(self):
        post = FakePost()
        with self.assertRaises(kiro_api.ApiError):
            kiro_api.get_usage("ACCESS", "arn:aws:codewhisperer:us-east-1:1:profile/x;", post=post)
        self.assertEqual(post.calls, [])

    def test_strange_email_is_ignored(self):
        body = dict(USAGE, userInfo={"email": "a b@example.com"})
        _, email = kiro_api.get_usage("ACCESS", US, post=FakePost((200, body)))
        self.assertEqual(email, "")


class _Redirector(BaseHTTPRequestHandler):
    hits = []

    def do_POST(self):
        self.hits.append(self.path)
        if self.path == "/start":
            self.send_response(302)
            self.send_header("Location", "/stolen")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *a):
        pass


class TransportTests(unittest.TestCase):
    def test_redirects_are_not_followed(self):
        srv = HTTPServer(("127.0.0.1", 0), _Redirector)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        _Redirector.hits = []
        status, _ = kiro_api.http_post(f"http://127.0.0.1:{srv.server_address[1]}/start",
                                       {"Authorization": "Bearer SECRET"}, b"{}")
        self.assertEqual(status, 302)
        self.assertEqual(_Redirector.hits, ["/start"])

    def test_unreachable_is_network(self):
        with self.assertRaises(kiro_api.ApiError) as ctx:
            kiro_api.http_post("http://127.0.0.1:9/", {}, b"{}", timeout=2)
        self.assertEqual(ctx.exception.kind, "network")


if __name__ == "__main__":
    unittest.main()
