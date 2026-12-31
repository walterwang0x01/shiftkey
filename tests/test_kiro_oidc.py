"""设备码登录代码搬到 backend/kiro_oidc.py：号池壳加载的是同一份，默认行为和以前逐字节相同。不联网。"""
import ast
import json
import os
import sys
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S  # noqa: F401  号池端防联网
from poolsvc import kiro_login, skex

import kiro_oidc
import pool_build
import pool_cmd_admin

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Fake:
    def __init__(self):
        self.calls = []

    def __call__(self, url, headers, body):
        self.calls.append((url, headers, json.loads(body)))
        if url.endswith("/client/register"):
            return 200, json.dumps({"clientId": "CID", "clientSecret": "CS", "clientSecretExpiresAt": 1})
        if url.endswith("/device_authorization"):
            return 200, json.dumps({"deviceCode": "DC", "userCode": "ABCD-EFGH", "interval": 5, "expiresIn": 600,
                                    "verificationUriComplete": "https://view.awsapps.com/start/#/device"})
        if url.endswith("/token"):
            return 400, json.dumps({"error": "authorization_pending"})
        return 200, json.dumps({"profiles": []})


class KiroOidcTest(unittest.TestCase):
    def test_shell_reexports_same_functions(self):
        mod = sys.modules["poolsvc._kiro_oidc"]
        for name in ("start", "poll", "profiles_and_usage", "build_files", "credential_of", "account_id",
                     "check_params", "_oidc", "_kiro", "state_tsv"):
            self.assertIs(getattr(kiro_login, name), getattr(mod, name), name)
        self.assertIs(kiro_login.LoginError, mod.LoginError)
        self.assertEqual(kiro_login._UA, "ShiftKey-pool/1.0")

    def test_pool_defaults_unchanged(self):
        post = Fake()
        kiro_login.start("https://view.awsapps.com/start", "us-east-1", post)
        url, headers, body = post.calls[0]
        self.assertEqual(headers["User-Agent"], "ShiftKey-pool/1.0")
        self.assertEqual(body["clientName"], "ShiftKey pool")
        self.assertTrue(all(h["User-Agent"] == "ShiftKey-pool/1.0" for _, h, _ in post.calls))

    def test_client_ua_and_name(self):
        post = Fake()
        sess = kiro_oidc.start("https://view.awsapps.com/start", "us-east-1", post, ua=kiro_oidc.CLIENT_UA,
                               client_name="ShiftKey")
        self.assertEqual(post.calls[0][2]["clientName"], "ShiftKey")
        self.assertIsNone(kiro_oidc.poll(sess, post, ua=kiro_oidc.CLIENT_UA))
        kiro_oidc.profiles_and_usage("AT", post, ("us-east-1",), ua=kiro_oidc.CLIENT_UA)
        self.assertTrue(all(h["User-Agent"] == "ShiftKey-client/1.0" for _, h, _ in post.calls))

    def test_account_id_matches_other_implementations(self):
        for email, url in (("Dev.User@example.com", "https://view.awsapps.com/start/"),
                           (" a@b.co ", "https://X.awsapps.com/start")):
            want = skex.account_id_of(email, url)
            self.assertEqual(kiro_oidc.account_id_of(email, url), want)
            self.assertEqual(pool_cmd_admin.account_id_of({"email": email, "start_url": url}), want)
        self.assertEqual(kiro_oidc.alias_of("dev.user+x@example.com"), "dev.user-x")

    def test_list_models_uses_control_plane_target_and_pages(self):
        arn = "arn:aws:codewhisperer:us-east-1:123456789012:profile/ABCDEF"
        calls = []

        def post(url, headers, body):
            req = json.loads(body)
            calls.append((url, headers["X-Amz-Target"], headers["User-Agent"], req))
            if "nextToken" not in req:
                return 200, json.dumps({"models": [{"modelId": "claude-sonnet-5.5"}, {"modelId": "bad id!"}],
                                        "nextToken": "n1"})
            return 200, json.dumps({"models": [{"modelId": "gpt-5.6"}, {"modelId": "claude-sonnet-5.5"}]})

        self.assertEqual(kiro_login.list_models("AT", arn, "us-east-1", post), ["claude-sonnet-5.5", "gpt-5.6"])
        self.assertEqual(calls[0][1], "KiroControlPlaneBearerService.ListAvailableModels")
        self.assertEqual(calls[0][2], "ShiftKey-pool/1.0")
        self.assertEqual(calls[0][3], {"origin": "AI_EDITOR", "profileArn": arn})
        self.assertEqual(calls[1][3]["nextToken"], "n1")
        self.assertEqual(calls[1][0], "https://management.us-east-1.kiro.dev/")

    def test_list_models_returns_none_when_not_available(self):
        arn = "arn:aws:codewhisperer:us-east-1:123456789012:profile/ABCDEF"
        self.assertIsNone(kiro_login.list_models("AT", arn, "us-east-1", lambda *a: (403, json.dumps({"message": "no"}))))
        self.assertIsNone(kiro_login.list_models("AT", arn, "us-east-1", lambda *a: (200, "not json")))
        self.assertIsNone(kiro_login.list_models("AT", arn, "us-east-1", lambda *a: (200, json.dumps({"models": "x"}))))
        self.assertIsNone(kiro_login.list_models("AT", "not-an-arn", "us-east-1", lambda *a: self.fail("should not call")))
        self.assertIsNone(kiro_login.list_models("AT", arn, "ap-south-1", lambda *a: self.fail("should not call")))

    def test_only_stdlib_imports(self):
        with open(os.path.join(ROOT, "backend", "kiro_oidc.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        names = set()
        for node in tree.body:
            if isinstance(node, ast.Import):
                names.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0)
                names.add(node.module.split(".")[0])
        allowed = set(sys.stdlib_module_names) | {"__future__"}
        self.assertEqual(names - allowed, set())

    def test_in_client_package(self):
        self.assertIn("backend/kiro_oidc.py", pool_build.collect(ROOT))


if __name__ == "__main__":
    unittest.main()
