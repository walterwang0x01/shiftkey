"""开浏览器登录（约定 4.7）：两段脚本原样搬过来，命令和超时照 58b488e 钉住。

真的 /usr/bin/osascript 一次都不跑：所有函数都靠传进去的假 runner。
"""
from __future__ import annotations

import subprocess
import unittest
from unittest import mock

import _support  # noqa: F401  把 backend 加进 sys.path，并装好守门

import i18n
import os_mac
import private_browser

URL = "https://device.sso.us-east-1.amazonaws.com/x"

# 58b488e 上 private_browser 里的两段脚本，逐字抄来当期望值
BASE_OPEN_SCRIPT = """\
on run argv
    set theUrl to item 1 of argv
    tell application "Google Chrome"
        set w to make new window with properties {mode:"incognito"}
        if mode of w is not "incognito" then
            close w
            error "shiftkey: not incognito"
        end if
        set URL of active tab of w to theUrl
        activate
        return id of w
    end tell
end run
"""

BASE_CLOSE_SCRIPT = """\
on run argv
    set wid to (item 1 of argv) as integer
    if application "Google Chrome" is running then
        tell application "Google Chrome"
            repeat with w in (every window whose id is wid)
                if mode of w is "incognito" then close w
            end repeat
        end tell
    end if
end run
"""


class Proc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def recorder(reply):
    """假的 osascript：记下 (args, timeout)，按 reply 回话（reply 是异常就抛）。"""
    calls = []

    def runner(args, timeout):
        calls.append((list(args), timeout))
        if isinstance(reply, Exception):
            raise reply
        return reply

    runner.calls = calls
    return runner


class CommandTests(unittest.TestCase):
    def test_open_command_and_timeout(self):
        runner = recorder(Proc(0, "1234567\n"))
        os_mac.open_private_window(URL, runner=runner)
        self.assertEqual(runner.calls, [(["/usr/bin/osascript", "-e", os_mac.OPEN_SCRIPT, URL], 90)])

    def test_close_command_and_timeout(self):
        runner = recorder(Proc(0))
        os_mac.close_private_window("1234567", runner=runner)
        self.assertEqual(runner.calls,
                         [(["/usr/bin/osascript", "-e", os_mac.CLOSE_SCRIPT, "1234567"], 15)])


class ScriptTests(unittest.TestCase):
    def test_the_open_script_is_the_same_as_before(self):
        self.assertEqual(os_mac.OPEN_SCRIPT, BASE_OPEN_SCRIPT)
        self.assertIn('make new window with properties {mode:"incognito"}', os_mac.OPEN_SCRIPT)
        self.assertIn('error "shiftkey: not incognito"', os_mac.OPEN_SCRIPT)

    def test_the_close_script_is_the_same_as_before(self):
        self.assertEqual(os_mac.CLOSE_SCRIPT, BASE_CLOSE_SCRIPT)
        self.assertIn("repeat with w in (every window whose id is wid)", os_mac.CLOSE_SCRIPT)


class OpenStateTests(unittest.TestCase):
    def test_a_window_id_comes_back(self):
        self.assertEqual(os_mac.open_private_window(URL, runner=recorder(Proc(0, "1234567\n"))),
                         (os_mac.OK, "1234567"))

    def test_no_window_id_is_an_empty_handle(self):
        self.assertEqual(os_mac.open_private_window(URL, runner=recorder(Proc(0, "ok"))),
                         (os_mac.OK, ""))

    def test_another_exit_code_is_failed(self):
        self.assertEqual(os_mac.open_private_window(URL, runner=recorder(Proc(1))),
                         (os_mac.FAILED, ""))

    def test_a_timeout_is_its_own_state(self):
        self.assertEqual(
            os_mac.open_private_window(
                URL, runner=recorder(subprocess.TimeoutExpired("osascript", 90))),
            (os_mac.TIMEOUT, ""))

    def test_another_exception_is_failed(self):
        self.assertEqual(os_mac.open_private_window(URL, runner=recorder(RuntimeError("x"))),
                         (os_mac.FAILED, ""))

    def test_bytes_stdout_is_taken_too(self):
        self.assertEqual(os_mac.open_private_window(URL, runner=recorder(Proc(0, b"1234567\n"))),
                         (os_mac.OK, "1234567"))


class CloseStateTests(unittest.TestCase):
    def test_exit_zero_is_ok(self):
        self.assertEqual(os_mac.close_private_window("1234567", runner=recorder(Proc(0))),
                         os_mac.OK)

    def test_another_exit_code_is_failed(self):
        self.assertEqual(os_mac.close_private_window("1234567", runner=recorder(Proc(1))),
                         os_mac.FAILED)

    def test_an_exception_is_failed(self):
        self.assertEqual(os_mac.close_private_window("1234567", runner=recorder(RuntimeError("x"))),
                         os_mac.FAILED)

    def test_a_handle_that_is_not_a_number_never_starts_a_process(self):
        for handle in ("", "abc"):
            with self.subTest(handle=handle):
                runner = recorder(Proc(0))
                self.assertEqual(os_mac.close_private_window(handle, runner=runner), os_mac.FAILED)
                self.assertEqual(runner.calls, [])


class WiringTests(unittest.TestCase):
    """private_browser 出的话和以前一样。"""

    def open(self, reply, runner_given=True):
        calls = []

        def runner(args):
            calls.append(args)
            if isinstance(reply, Exception):
                raise reply
            return reply

        if runner_given:
            return private_browser.open_private(URL, runner=runner,
                                                exists=lambda p: True, app_dirs=["/Applications"])
        return private_browser.open_private(URL, exists=lambda p: True,
                                            app_dirs=["/Applications"])

    def test_control_of_chrome_being_refused(self):
        reply = Proc(1, "", "execution error: Not authorized (-1743)")
        ok, msg, window = self.open(reply)
        self.assertFalse(ok)
        self.assertIsNone(window)
        self.assertEqual(msg, i18n.t("private_browser.automation_1")
                         + i18n.t("private_browser.automation_2",
                                  hint=private_browser.copy_hint()))

    def test_a_timeout(self):
        ok, msg, window = self.open(subprocess.TimeoutExpired("osascript", 90))
        self.assertFalse(ok)
        self.assertIsNone(window)
        self.assertEqual(msg, i18n.t("private_browser.slow_chrome",
                                     hint=private_browser.copy_hint()))

    def test_without_a_runner_the_guard_records_it_and_the_user_gets_cannot_open(self):
        ok, msg, window = self.open(None, runner_given=False)
        self.assertFalse(ok)
        self.assertIsNone(window)
        self.assertEqual(msg, i18n.t("private_browser.cannot_open",
                                     hint=private_browser.copy_hint()))
        self.assertEqual(_support.FORBIDDEN_OS_CALLS, ["os_mac: osascript"])
        _support.FORBIDDEN_OS_CALLS.clear()   # 故意触发的这条不让 TestCase.run 再报

    def test_the_window_is_closed_through_the_selected_module(self):
        calls = []
        self.assertTrue(private_browser.close_private(
            1234567, runner=lambda args: calls.append(args) or Proc(0)))
        self.assertEqual(calls, [["/usr/bin/osascript", "-e", os_mac.CLOSE_SCRIPT, "1234567"]])


if __name__ == "__main__":
    unittest.main()
