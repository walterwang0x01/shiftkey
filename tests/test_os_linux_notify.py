"""os_linux 的测试：桌面通知、无痕窗口、选账号的办法。

不起真进程，不弹真通知，不连真桌面。
"""
from __future__ import annotations

import os
import subprocess
import unittest
from unittest import mock

import _support  # noqa: F401  把 backend 加进 sys.path，并装好守门

import os_linux


def real(name):
    """取没被守门换掉的原函数；没有守门时就是模块里的函数本身。"""
    saved = getattr(_support, "_REAL_OS_HELPERS", {}).get(("os_linux", name))
    fn = getattr(os_linux, name)
    return saved or getattr(fn, "__wrapped__", fn)


def call(test, fn, *a, **k):
    """调被测函数；意外抛异常就记为失败（FAIL），不是 ERROR。"""
    try:
        return fn(*a, **k)
    except AssertionError:
        raise
    except Exception as e:
        test.fail("意外异常 " + type(e).__name__)


def raised(fn, *a, **k):
    """返回抛出的异常对象，没抛就返回 None。"""
    try:
        fn(*a, **k)
    except Exception as e:
        return e
    return None


_REAL_RUN, _REAL_POPEN = subprocess.run, subprocess.Popen


def _no_process(*a, **k):
    raise AssertionError("真的起进程了")


def setUpModule():
    subprocess.run = _no_process
    subprocess.Popen = _no_process


def tearDownModule():
    subprocess.run = _REAL_RUN
    subprocess.Popen = _REAL_POPEN


def never(args, timeout):
    """不许被调用的 runner。"""
    raise AssertionError("这里不该起进程")


def which_from(mapping, calls=None):
    """按字典回话的假 which；calls 给了就记下问了哪些名字。"""

    def which(name):
        if calls is not None:
            calls.append(name)
        return mapping.get(name)

    return which


class Proc:
    """假 CompletedProcess：returncode 有没有、是多少都由构造决定。"""

    def __init__(self, returncode=0, stdout=""):
        if returncode is not None:
            self.returncode = returncode
        self.stdout = stdout


class NotifyTests(unittest.TestCase):
    def test_notify_send_returns(self):
        rows = [
            ("ok", Proc(0), os_linux.OK),
            ("rc1", Proc(1), os_linux.FAILED),
            ("rc2", Proc(2), os_linux.FAILED),
            ("timeout", subprocess.TimeoutExpired("notify-send", 10), os_linux.TIMEOUT),
            ("file_not_found", FileNotFoundError("x"), os_linux.NO_TOOL),
            ("other", OSError("x"), os_linux.FAILED),
            ("no_returncode", Proc(None), os_linux.FAILED),
        ]
        for name, outcome, want in rows:
            with self.subTest(name):
                seen = []

                def runner(args, timeout, _o=outcome):
                    seen.append((list(args), timeout))
                    if isinstance(_o, Exception):
                        raise _o
                    return _o

                got = call(self, os_linux.notify_send, "T", "B", runner=runner,
                           env={}, which=which_from({"notify-send": "/usr/bin/notify-send"}))
                self.assertEqual(got, want)
                self.assertEqual(seen, [(["notify-send", "T", "B"], 10)])

    def test_notify_send_without_tool_does_not_run(self):
        calls = []
        got = call(self, os_linux.notify_send, "T", "B", runner=never, env={},
                   which=which_from({}, calls))
        self.assertEqual(got, os_linux.NO_TOOL)
        self.assertEqual(calls, ["notify-send"])

    def test_notify_send_which_none_uses_shutil(self):
        with mock.patch.object(os_linux.shutil, "which", return_value=None):
            got = call(self, os_linux.notify_send, "T", "B", runner=never, env={})
        self.assertEqual(got, os_linux.NO_TOOL)


class PrivateWindowTests(unittest.TestCase):
    def test_no_display_and_no_wayland(self):
        calls = []
        got = call(self, os_linux.open_private_window, "http://x", runner=never,
                   env={}, which=which_from({"google-chrome": "/c"}, calls))
        self.assertEqual(got, (os_linux.NO_TOOL, ""))
        self.assertEqual(calls, [])

    def test_empty_display_counts_as_none(self):
        got = call(self, os_linux.open_private_window, "http://x", runner=never,
                   env={"DISPLAY": "", "WAYLAND_DISPLAY": ""},
                   which=which_from({"google-chrome": "/c"}))
        self.assertEqual(got, (os_linux.NO_TOOL, ""))

    def test_first_browser_wins(self):
        seen = []

        def runner(args, timeout):
            seen.append((list(args), timeout))
            return "P"

        got = call(self, os_linux.open_private_window, "http://x", runner=runner,
                   env={"DISPLAY": ":0"},
                   which=which_from({"google-chrome": "/c/chrome", "chromium": "/c/chromium"}))
        self.assertEqual(got, (os_linux.OK, ""))
        self.assertEqual(seen, [(["/c/chrome", "--incognito", "http://x"], 0)])

    def test_second_browser_used_when_first_missing(self):
        seen = []

        def runner(args, timeout):
            seen.append(list(args))
            return "P"

        got = call(self, os_linux.open_private_window, "http://x", runner=runner,
                   env={"DISPLAY": ":0"},
                   which=which_from({"chromium": "/c/chromium"}))
        self.assertEqual(got, (os_linux.OK, ""))
        self.assertEqual(seen, [["/c/chromium", "--incognito", "http://x"]])

    def test_wayland_only_still_opens(self):
        got = call(self, os_linux.open_private_window, "http://x",
                   runner=lambda args, timeout: "P",
                   env={"WAYLAND_DISPLAY": "wayland-0"},
                   which=which_from({"chromium-browser": "/c/cb"}))
        self.assertEqual(got, (os_linux.OK, ""))

    def test_no_browser_at_all(self):
        calls = []
        got = call(self, os_linux.open_private_window, "http://x", runner=never,
                   env={"DISPLAY": ":0"}, which=which_from({}, calls))
        self.assertEqual(got, (os_linux.NO_TOOL, ""))
        self.assertEqual(calls, ["google-chrome", "google-chrome-stable", "chromium",
                                 "chromium-browser"])

    def test_spawn_file_not_found(self):
        def runner(args, timeout):
            raise FileNotFoundError("x")

        got = call(self, os_linux.open_private_window, "http://x", runner=runner,
                   env={"DISPLAY": ":0"}, which=which_from({"google-chrome": "/c/chrome"}))
        self.assertEqual(got, (os_linux.NO_TOOL, ""))

    def test_spawn_other_error(self):
        def runner(args, timeout):
            raise PermissionError("x")

        got = call(self, os_linux.open_private_window, "http://x", runner=runner,
                   env={"DISPLAY": ":0"}, which=which_from({"google-chrome": "/c/chrome"}))
        self.assertEqual(got, (os_linux.FAILED, ""))

    def test_env_given_does_not_read_os_environ(self):
        with mock.patch.dict(os.environ, {"DISPLAY": ":9"}, clear=True):
            got = call(self, os_linux.open_private_window, "http://x", runner=never,
                       env={}, which=which_from({"google-chrome": "/c/chrome"}))
        self.assertEqual(got, (os_linux.NO_TOOL, ""))

    def test_env_none_uses_os_environ(self):
        with mock.patch.dict(os.environ, {"DISPLAY": ":9"}, clear=True):
            got = call(self, os_linux.open_private_window, "http://x",
                       runner=lambda args, timeout: "P",
                       which=which_from({"chromium": "/c/chromium"}))
        self.assertEqual(got, (os_linux.OK, ""))


class WindowCloseTests(unittest.TestCase):
    def test_close_private_window_is_unsupported(self):
        self.assertEqual(call(self, os_linux.close_private_window, "h", runner=never),
                         os_linux.UNSUPPORTED)

    def test_profile_select_mode_is_state_write(self):
        self.assertEqual(call(self, os_linux.profile_select_mode), os_linux.PICK_STATE)


if __name__ == "__main__":
    unittest.main()
