"""用 Chrome 的 AppleScript 开无痕窗口：只开 AWS 登录页、网址不拼进脚本、各种失败说清楚、用完关掉。"""
from __future__ import annotations

import json
import subprocess
import time
import unittest
from unittest import mock

import _support  # noqa: F401  先把 backend 放进 sys.path，再导入 backend 模块

import login_settings
import private_browser

from _support import ServerCase

import login_flow
import private_browser
import server

DEVICE_URL = "https://d-1234567890.awsapps.com/start/#/device?user_code=QRST-5678"


def chrome(installed=True):
    """假的「Chrome.app 在不在」。"""
    return lambda path: installed and path.endswith("/Google Chrome.app")


class AllowedUrlTests(unittest.TestCase):
    def test_aws_login_pages_are_allowed(self):
        for url in (DEVICE_URL,
                    "https://view.awsapps.com/start/#/device?user_code=AB12-CD34",
                    "https://device.sso.us-east-1.amazonaws.com/?user_code=AB12-CD34"):
            with self.subTest(url=url):
                self.assertTrue(private_browser.allowed_url(url))

    def test_instance_portal_urls_are_allowed_like_normalize(self):
        # 实例门户放行，区域只限 Kiro 能用的商业区；门户主机和
        # login_settings.normalize 的规则一致
        for url in ("https://ssoins-1234567890abcdef.portal.us-east-1.app.aws",
                    "https://ssoins-1234567890abcdef.eu-central-1.portal.amazonaws.com",
                    "https://ssoins-1234567890abcdef.portal.ap-southeast-1.app.aws",
                    "https://ssoins-111111h2222j33pp.portal.eu-west-1.app.aws",
                    "https://ssoins-111111h2222j33pp.eu-west-1.portal.amazonaws.com"):
            with self.subTest(url=url):
                self.assertTrue(private_browser.allowed_url(url))
        # 验证页不是公司登录链接，normalize 拒收它是对的；门户本身两边都要认
        for url in ("https://ssoins-111111h2222j33pp.portal.eu-west-1.app.aws",
                    "https://ssoins-111111h2222j33pp.eu-west-1.portal.amazonaws.com"):
            url2, err = login_settings.normalize(url)
            self.assertEqual(err, "", url)
            self.assertTrue(private_browser.allowed_url(url2))

    def test_portal_lookalikes_are_refused(self):
        # device.sso.<区域>.api.aws 不在 Sign-In 文档的放行清单里（双栈清单只有
        # oidc/sso/portal.sso.<区域>.api.aws），拒绝；GovCloud 和中国区的门户、
        # 设备码验证页用不了 Kiro，也拒绝
        for url in ("https://x.portal.us-east-1.app.aws.evil.com",
                    "https://evil-ssoins.portal.us-east-1.app.aws",
                    "https://ssoins-x.eu-west-1.portal.amazonaws.com.evil.example",
                    "https://x.eu-west-1.portal.amazonaws.com",
                    "https://sso.us-east-1.api.aws/",                # *.api.aws 不全放
                    "https://device.sso.eu-west-1.api.aws/?user_code=AB12-CD34",
                    "https://ssoins-1234567890abcdef.portal.us-gov-west-1.app.aws",
                    "https://ssoins-1234567890abcdef.cn-north-1.portal.amazonaws.com",
                    "https://device.sso.us-gov-west-1.amazonaws.com/?user_code=AB12-CD34",
                    "https://device.sso.us-east-1.amazonaws.com.evil.example/api.aws"):
            with self.subTest(url=url):
                self.assertFalse(private_browser.allowed_url(url))

    def test_everything_else_is_refused(self):
        for url in ("http://d-1234567890.awsapps.com/start/",      # 不是 https
                    "https://evil.example.com/awsapps.com",
                    "https://awsapps.com.evil.example.com/",
                    "https://user:pw@d-1.awsapps.com/start/",
                    "https://device.sso.us-east-1.amazonaws.com.evil.example/",
                    "file:///etc/passwd",
                    "javascript:alert(1)",
                    "", None):
            with self.subTest(url=url):
                self.assertFalse(private_browser.allowed_url(url))


class OpenPrivateTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.reply = _support.Proc(0, "1234567\n")

    def runner(self, args):
        self.calls.append(args)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    def open(self, url=DEVICE_URL, installed=True):
        return private_browser.open_private(url, runner=self.runner, exists=chrome(installed),
                                            app_dirs=["/Applications"])

    def test_opens_an_incognito_window_in_chrome_and_returns_its_id(self):
        ok, msg, window = self.open()
        self.assertTrue(ok, msg)
        self.assertEqual(window, 1234567)
        self.assertIn("无痕窗口", msg)
        self.assertEqual(self.calls, [["/usr/bin/osascript", "-e", private_browser.OPEN_SCRIPT, DEVICE_URL]])
        self.assertIn('make new window with properties {mode:"incognito"}', private_browser.OPEN_SCRIPT)

    def test_url_is_an_argument_never_part_of_the_script(self):
        self.open(url=DEVICE_URL + "&x=%22%20end%20tell")
        script = self.calls[0][2]
        self.assertNotIn("awsapps.com", script)
        self.assertEqual(self.calls[0][3], DEVICE_URL + "&x=%22%20end%20tell")

    def test_a_window_that_is_not_incognito_is_closed_by_the_script(self):
        script = private_browser.OPEN_SCRIPT
        self.assertLess(script.index('if mode of w is not "incognito"'), script.index("set URL of"),
                        "不是无痕窗口时，要在打开网址之前就关掉")
        self.reply = _support.Proc(1, "", "execution error: shiftkey: not incognito (-2700)")
        ok, msg, window = self.open()
        self.assertFalse(ok)
        self.assertIsNone(window)
        self.assertIn("公司策略", msg)

    def test_not_allowed_to_control_chrome(self):
        self.reply = _support.Proc(1, "", "execution error: Not authorized to send Apple events to Google Chrome. (-1743)")
        ok, msg, _ = self.open()
        self.assertFalse(ok)
        self.assertIn("自动化", msg)
        self.assertIn("复制链接", msg)

    def test_other_failures_and_timeouts_suggest_copying_the_link(self):
        for reply in (_support.Proc(1, "", "execution error: something (-600)"),
                      subprocess.TimeoutExpired("osascript", 90),
                      OSError("no osascript")):
            with self.subTest(reply=type(reply).__name__):
                self.reply = reply
                ok, msg, window = self.open()
                self.assertFalse(ok)
                self.assertIsNone(window)
                self.assertIn("复制链接", msg)

    def test_no_chrome(self):
        ok, msg, _ = self.open(installed=False)
        self.assertFalse(ok)
        self.assertIn("没找到 Chrome", msg)
        self.assertEqual(self.calls, [])

    def test_bad_url_is_never_opened(self):
        ok, msg, _ = self.open(url="https://evil.example.com/")
        self.assertFalse(ok)
        self.assertIn("不在 ShiftKey 认识的 AWS 登录页里", msg)
        self.assertIn("复制链接", msg, "说不认识也要告诉用户还能自己打开")
        self.assertEqual(self.calls, [])

    def test_opened_but_no_window_id(self):
        self.reply = _support.Proc(0, "\n")
        ok, _, window = self.open()
        self.assertTrue(ok)
        self.assertIsNone(window)


class ClosePrivateTests(unittest.TestCase):
    def setUp(self):
        self.calls = []

    def runner(self, args):
        self.calls.append(args)
        return _support.Proc(0, "")

    def test_closes_only_that_incognito_window(self):
        self.assertTrue(private_browser.close_private(1234567, runner=self.runner))
        self.assertEqual(self.calls, [["/usr/bin/osascript", "-e", private_browser.CLOSE_SCRIPT, "1234567"]])
        script = private_browser.CLOSE_SCRIPT
        self.assertIn("every window whose id is wid", script)
        self.assertIn('if mode of w is "incognito" then close w', script, "只关无痕窗口")

    def test_never_starts_chrome_just_to_close_a_window(self):
        script = private_browser.CLOSE_SCRIPT
        self.assertLess(script.index('if application "Google Chrome" is running'),
                        script.index('tell application "Google Chrome"'))

    def test_nothing_to_close(self):
        for window in (None, 0, -3, True, "12"):
            with self.subTest(window=window):
                self.assertFalse(private_browser.close_private(window, runner=self.runner))
        self.assertEqual(self.calls, [])

    def test_close_failure_is_quiet(self):
        def boom(args):
            raise OSError("no osascript")

        self.assertFalse(private_browser.close_private(5, runner=boom))
        self.assertFalse(private_browser.close_private(5, runner=lambda a: _support.Proc(1, "", "x")))


class OpenPrivateEndpointTests(ServerCase):
    def setUp(self):
        super().setUp()
        self.store.cli_runner = _support.fake_cli(_support.WHOAMI)
        self.output = ["Code: QRST-5678\nOpen this URL: " + DEVICE_URL + "\n"]
        self.closed = []

        def spawn(args, env=None):
            return _support.FakeProc(self.output[0])

        def runner(args, inp=None, env=None):
            return _support.Proc(0, '{"account":null}\n')

        self.flow = login_flow.LoginFlow(self.store, "/fake/kiro-cli", spawn=spawn,
                                         runner=runner, window_closer=self.closed.append)
        patcher = mock.patch.object(server, "LOGIN_FLOW", self.flow)
        patcher.start()
        self.addCleanup(patcher.stop)

    def start(self, mode="add"):
        ok, msg, session = self.flow.start(mode=mode)
        self.assertTrue(ok, msg)
        for _ in range(40):                        # 等读输出的线程读到链接
            if self.flow.waiting_url(session["id"]):
                break
            time.sleep(0.01)
        return session["id"]

    def test_opens_the_sessions_own_link_and_remembers_the_window(self):
        sid = self.start()
        with mock.patch.object(private_browser, "open_private",
                               return_value=(True, "已在 Chrome 里开了一个无痕窗口", 77)) as op:
            status, body = self.post("/api/login/open-private",
                                     {"id": sid, "url": "https://evil.example.com/"})
        self.assertEqual(status, 200, body)
        self.assertTrue(body["ok"])
        op.assert_called_once_with(DEVICE_URL)       # 用登录流程自己的链接，不是页面传来的
        self.assertEqual(self.flow._sessions[sid]["_windows"], [77])
        self.assertEqual(self.closed, [])

    def test_ending_the_login_closes_the_window(self):
        sid = self.start()
        with mock.patch.object(private_browser, "open_private", return_value=(True, "ok", 77)):
            self.post("/api/login/open-private", {"id": sid})
        self.flow.cancel(sid)
        self.assertEqual(self.closed, [77])

    def test_login_that_ended_while_the_window_was_opening_closes_it_at_once(self):
        sid = self.start()

        def open_while_cancelled(url):
            self.flow.cancel(sid)                    # 开窗口那几秒里，登录被取消了
            return True, "ok", 88

        with mock.patch.object(private_browser, "open_private", side_effect=open_while_cancelled):
            status, _ = self.post("/api/login/open-private", {"id": sid})
        self.assertEqual(status, 200)
        self.assertEqual(self.closed, [88])

    def test_failure_is_reported_and_nothing_is_remembered(self):
        sid = self.start()
        with mock.patch.object(private_browser, "open_private",
                               return_value=(False, "macOS 没允许 KiroCrew 控制 Chrome", None)):
            status, body = self.post("/api/login/open-private", {"id": sid})
        self.assertEqual(status, 400)
        self.assertIn("控制 Chrome", body["msg"])
        self.assertEqual(self.flow._sessions[sid]["_windows"], [])

    def test_a_login_that_has_ended_cannot_open_private(self):
        sid = self.start()
        self.flow.cancel(sid)
        with mock.patch.object(private_browser, "open_private") as op:
            status, _ = self.post("/api/login/open-private", {"id": sid})
        self.assertEqual(status, 400)
        op.assert_not_called()

    def test_unknown_session_is_404(self):
        with mock.patch.object(private_browser, "open_private") as op:
            status, _ = self.post("/api/login/open-private", {"id": "999"})
        self.assertEqual(status, 404)
        op.assert_not_called()

    def test_no_link_yet_is_400(self):
        self.output[0] = "Logging in...\n"
        ok, _, session = self.flow.start(mode="add")
        self.assertTrue(ok)
        with mock.patch.object(private_browser, "open_private") as op:
            status, body = self.post("/api/login/open-private", {"id": session["id"]})
        self.assertEqual(status, 400)
        self.assertIn("还没拿到", body["msg"])
        op.assert_not_called()

    def test_finished_session_is_400(self):
        sid = self.start()
        self.flow.cancel(sid)
        with mock.patch.object(private_browser, "open_private") as op:
            status, _ = self.post("/api/login/open-private", {"id": sid})
        self.assertEqual(status, 400)
        op.assert_not_called()

    def test_unsigned_request_is_401(self):
        with mock.patch.object(private_browser, "open_private") as op:
            status, _ = self.request("POST", "/api/login/open-private",
                                     body=json.dumps({"id": "1"}).encode())
        self.assertEqual(status, 401)
        op.assert_not_called()


if __name__ == "__main__":
    unittest.main()
