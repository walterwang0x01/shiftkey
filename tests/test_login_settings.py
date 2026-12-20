"""公司登录链接：校验规范、记住/忘记、/api/login/start 的取用规则。链接都是假的。"""
from __future__ import annotations

import json
import os
import stat
import unittest
from unittest import mock

import _support  # noqa: F401
from _support import FakeProc, ServerCase, TempCase, WHOAMI, fake_cli

import login_flow
import login_settings
import pool_state
import server

GOOD = "https://example-co.awsapps.com/start/"
IDLE = {"busy": False, "reason": "", "sessions": []}


class NormalizeTests(unittest.TestCase):
    def test_good_links_become_start_slash(self):
        for raw in ("https://example-co.awsapps.com/start/",
                    "https://example-co.awsapps.com/start",
                    "  https://example-co.awsapps.com/start/#/  ",
                    "https://example-co.awsapps.com/start/#/device?user_code=ABCD-EFGH",
                    "https://EXAMPLE-CO.AwsApps.com/start/",
                    "https://d-1234567890.awsapps.com/start"):
            url, err = login_settings.normalize(raw)
            self.assertEqual(err, "", raw)
            self.assertTrue(url.endswith(".awsapps.com/start/"), url)
        self.assertEqual(login_settings.normalize("https://EXAMPLE-CO.AwsApps.com/start#/")[0], GOOD)

    def test_bad_links_are_rejected(self):
        bad = ("http://example-co.awsapps.com/start/",
               "https://evil.com/start/",
               "https://awsapps.com.evil.com/start/",
               "https://example-co.awsapps.com.evil.com/start/",
               "https://x.awsapps.com.cn/start/",
               "https://user:pw@example-co.awsapps.com/start/",
               "https://user@example-co.awsapps.com/start/",
               "https://example-co.awsapps.com:8443/start/",
               "https://example-co.awsapps.com:443/start/",
               "https://example-co.awsapps.com/start/?x=1",
               "https://example-co.awsapps.com/start/?",
               "https://example-co.awsapps.com/other/",
               "https://example-co.awsapps.com/start/more",
               "https://example-co.awsapps.com/",
               "https://a.b.awsapps.com/start/",
               "https://-bad.awsapps.com/start/",
               "https://.awsapps.com/start/",
               "", "   ", "not a url",
               "https://" + "a" * 200 + ".awsapps.com/start/",
               None, 123, ["x"], {})
        for raw in bad:
            url, err = login_settings.normalize(raw)
            self.assertEqual(url, "", repr(raw))
            self.assertEqual(err, login_settings.bad_msg(), repr(raw))

    def test_personal_builder_id_link_gets_its_own_hint(self):
        for raw in ("https://view.awsapps.com/start/", "https://VIEW.awsapps.com/start",
                    "https://view.awsapps.com/start/#/"):
            url, err = login_settings.normalize(raw)
            self.assertEqual((url, err), ("", login_settings.personal_msg()), raw)
        self.assertIn("个人号", login_settings.personal_msg())

    def test_instance_portal_urls_are_accepted_and_canonical(self):
        # AWS 文档写明的两种实例门户（AWS Sign-In / IAM Identity Center 用户指南）
        for raw, canonical in (
                ("https://ssoins-111111h2222j33pp.portal.eu-west-1.app.aws",
                 "https://ssoins-111111h2222j33pp.portal.eu-west-1.app.aws"),
                ("https://ssoins-111111h2222j33pp.portal.eu-west-1.app.aws/",
                 "https://ssoins-111111h2222j33pp.portal.eu-west-1.app.aws"),
                ("https://ssoins-111111h2222j33pp.eu-west-1.portal.amazonaws.com",
                 "https://ssoins-111111h2222j33pp.eu-west-1.portal.amazonaws.com"),
                ("https://ssoins-111111h2222j33pp.eu-west-1.portal.amazonaws.com/",
                 "https://ssoins-111111h2222j33pp.eu-west-1.portal.amazonaws.com")):
            with self.subTest(raw=raw):
                url, err = login_settings.normalize(raw)
                self.assertEqual((url, err), (canonical, ""), raw)

    def test_instance_portal_lookalikes_are_refused(self):
        # 文档没有写 /start；长得像的假主机和假后缀一律拒收；
        # GovCloud / 中国区 / ISO 区域用不了 Kiro，也拒收
        for raw in ("https://ssoins-111111h2222j33pp.portal.eu-west-1.app.aws/start",
                    "https://x.portal.us-east-1.app.aws.evil.com",
                    "https://evil-ssoins.portal.us-east-1.app.aws",
                    "https://ssoins-x.eu-west-1.portal.amazonaws.com.evil.example",
                    "https://x.eu-west-1.portal.amazonaws.com",
                    "http://ssoins-111111h2222j33pp.portal.eu-west-1.app.aws",
                    "https://ssoins-1234567890abcdef.portal.us-gov-west-1.app.aws",
                    "https://ssoins-1234567890abcdef.us-gov-west-1.portal.amazonaws.com",
                    "https://ssoins-1234567890abcdef.cn-north-1.portal.amazonaws.com",
                    "https://ssoins-1234567890abcdef.portal.us-iso-east-1.app.aws"):
            with self.subTest(raw=raw):
                url, err = login_settings.normalize(raw)
                self.assertEqual((url, err), ("", login_settings.bad_msg()), raw)


class LoginPageTests(unittest.TestCase):
    """页面渲染：用带真 hooks 的假 React 跑 login.mjs（不连真实页面）。"""

    def probe(self, case):
        import subprocess
        here = os.path.dirname(os.path.abspath(__file__))
        run = subprocess.run(["node", os.path.join(here, "ui_login_probe.mjs"), case],
                             cwd=here, capture_output=True, text=True, timeout=20)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_add_mode_has_the_box_and_relogin_does_not(self):
        self.probe("box")

    def test_remembered_link_fills_box_region_and_clear_button(self):
        self.probe("remembered")

    def test_nothing_remembered_means_empty_box_and_no_clear_button(self):
        self.probe("empty")

    def test_clear_button_forgets_and_empties_the_box(self):
        self.probe("clear")

    def test_start_and_new_code_send_start_url(self):
        self.probe("start")


class StoreFileTests(TempCase):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(pool_state, "ROOT", os.path.join(self.tmp, "root"))
        p.start()
        self.addCleanup(p.stop)
        self.path = os.path.join(pool_state.ROOT, "login.json")

    def test_round_trip_and_forget(self):
        self.assertEqual(login_settings.load(), {"start_url": "", "region": ""})
        login_settings.save(GOOD, "eu-central-1")
        self.assertEqual(login_settings.load(), {"start_url": GOOD, "region": "eu-central-1"})
        login_settings.forget()
        self.assertFalse(os.path.exists(self.path))
        login_settings.forget()                       # 再忘一次不报错

    def test_broken_or_unfit_file_counts_as_nothing_remembered(self):
        os.makedirs(pool_state.ROOT)
        empty = {"start_url": "", "region": ""}
        for text in ("{not json", "[]", "null", '{"start_url": 5}',
                     '{"start_url": "https://evil.com/start/"}',
                     '{"start_url": "https://view.awsapps.com/start/"}'):
            with open(self.path, "w") as f:
                f.write(text)
            self.assertEqual(login_settings.load(), empty, text)

    def test_bad_region_in_file_is_dropped_but_link_kept(self):
        os.makedirs(pool_state.ROOT)
        with open(self.path, "w") as f:
            json.dump({"start_url": GOOD, "region": "nope; rm"}, f)
        self.assertEqual(login_settings.load(), {"start_url": GOOD, "region": ""})


class PermissionTests(StoreFileTests):
    def setUp(self):
        super().setUp()
        previous = os.umask(0o022)
        self.addCleanup(os.umask, previous)

    def test_file_is_0600_and_dir_is_0700(self):
        login_settings.save(GOOD, "us-east-1")
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(os.stat(pool_state.ROOT).st_mode), 0o700)


class CompanyLinkApiTests(ServerCase):
    def setUp(self):
        super().setUp()
        self.store.cli_runner = fake_cli(WHOAMI)
        self.spawned = []

        def spawn(args, env=None):
            proc = FakeProc("Opening this URL in your browser:\n"
                            "https://device.sso.us-east-1.amazonaws.com/\n\n"
                            "Then enter the code: ABCD-EFGH\n")
            self.spawned.append(args)
            return proc

        def runner(args, inp=None, env=None):
            if env is not None:
                return _support.Proc(0, '{"account":null}\n')
            return _support.Proc(0, WHOAMI)

        self.flow = login_flow.LoginFlow(self.store, "/fake/kiro-cli", spawn=spawn, runner=runner)
        p = mock.patch.object(server, "LOGIN_FLOW", self.flow)
        p.start()
        self.addCleanup(p.stop)
        self.path = os.path.join(self.tmp, "login.json")
        previous = os.umask(0o022)
        self.addCleanup(os.umask, previous)

    def get(self, path):
        status, raw = self.request("GET", path, headers=self.signed("GET", path))
        return status, json.loads(raw or b"{}")

    def url_arg(self):
        args = self.spawned[0]
        return args[args.index("--identity-provider") + 1] if "--identity-provider" in args else ""

    def saved(self):
        with open(self.path) as f:
            return json.load(f)

    # ----- /api/login/start
    def test_good_link_is_normalized_started_and_remembered(self):
        status, body = self.post("/api/login/start", {
            "mode": "add", "region": "eu-central-1",
            "start_url": " https://EXAMPLE-CO.awsapps.com/start#/ "})
        self.assertEqual(status, 200, body)
        self.assertEqual(self.url_arg(), GOOD)
        args = self.spawned[0]
        self.assertEqual(args[args.index("--region") + 1], "eu-central-1")
        self.assertEqual(self.saved(), {"start_url": GOOD, "region": "eu-central-1"})
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)

    def test_bad_link_is_400_and_nothing_starts_or_is_written(self):
        for raw, msg in (("http://example-co.awsapps.com/start/", login_settings.bad_msg()),
                         ("https://awsapps.com.evil.com/start/", login_settings.bad_msg()),
                         ("https://view.awsapps.com/start/", login_settings.personal_msg())):
            status, body = self.post("/api/login/start", {"mode": "add", "start_url": raw})
            self.assertEqual(status, 400, raw)
            self.assertEqual(body["msg"], msg)
        self.assertEqual(self.spawned, [])
        self.assertFalse(os.path.exists(self.path))

    def test_failed_start_does_not_remember(self):
        self.flow.start = lambda **kw: (False, "boom", None)
        status, _ = self.post("/api/login/start", {"mode": "add", "start_url": GOOD})
        self.assertEqual(status, 400)
        self.assertFalse(os.path.exists(self.path))

    def test_empty_link_borrows_current_account_and_keeps_saved_link(self):
        login_settings.save(GOOD, "us-east-1")
        before = self.saved()
        self.store.current_for_display()
        status, body = self.post("/api/login/start", {"mode": "add", "start_url": ""})
        self.assertEqual(status, 200, body)
        self.assertEqual(self.url_arg(), "https://d-1234567890.awsapps.com/start/")
        self.assertEqual(self.saved(), before)

    def test_empty_link_with_nobody_logged_in_sends_empty_and_writes_nothing(self):
        self.store.cli_runner = fake_cli('{"account":null}\n')
        status, body = self.post("/api/login/start", {"mode": "add"})
        self.assertEqual(status, 200, body)
        self.assertEqual(self.url_arg(), "")
        self.assertFalse(os.path.exists(self.path))

    def test_relogin_ignores_start_url_and_leaves_login_json(self):
        login_settings.save(GOOD, "us-east-1")
        before = self.saved()
        seen = {}
        self.flow.start = lambda **kw: (seen.update(kw) or (True, "", {"id": "1"}))
        status, _ = self.post("/api/login/start", {
            "mode": "relogin", "name": "x", "start_url": "https://other-co.awsapps.com/start/"})
        self.assertEqual(status, 200)
        self.assertNotEqual(seen["start_url"], "https://other-co.awsapps.com/start/")
        self.assertEqual(self.saved(), before)

    def test_non_string_start_url_is_400(self):
        status, _ = self.post("/api/login/start", {"mode": "add", "start_url": ["x"]})
        self.assertEqual(status, 400)
        self.assertEqual(self.spawned, [])

    # ----- GET / forget
    def test_get_company_link_none_present_and_broken(self):
        status, body = self.get("/api/login/company-link")
        self.assertEqual((status, body), (200, {"ok": True, "start_url": "", "region": ""}))
        login_settings.save(GOOD, "eu-central-1")
        status, body = self.get("/api/login/company-link")
        self.assertEqual(body, {"ok": True, "start_url": GOOD, "region": "eu-central-1"})
        with open(self.path, "w") as f:
            f.write("{broken")
        status, body = self.get("/api/login/company-link")
        self.assertEqual((status, body["start_url"]), (200, ""))

    def test_company_link_routes_need_a_signature(self):
        status, _ = self.request("GET", "/api/login/company-link")
        self.assertEqual(status, 401)
        status, _ = self.request("POST", "/api/login/company-link/forget", b"{}")
        self.assertEqual(status, 401)
        login_settings.save(GOOD, "us-east-1")
        self.request("POST", "/api/login/company-link/forget", b"{}")
        self.assertTrue(os.path.exists(self.path), "没签名不能删")

    def test_forget_removes_the_file_and_is_safe_twice(self):
        login_settings.save(GOOD, "us-east-1")
        status, body = self.post("/api/login/company-link/forget", {})
        self.assertEqual((status, body), (200, {"ok": True}))
        self.assertEqual(self.get("/api/login/company-link")[1]["start_url"], "")
        status, body = self.post("/api/login/company-link/forget", {})
        self.assertEqual((status, body), (200, {"ok": True}))


if __name__ == "__main__":
    unittest.main()
