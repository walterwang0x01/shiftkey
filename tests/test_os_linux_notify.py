"""os_linux 的测试：桌面通知、无痕窗口、选区域的办法。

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
    if os.name == "nt":
        raise unittest.SkipTest("Linux system module tests run on POSIX hosts")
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


def only(names, calls=None):
    """只有列出的名字找得到；路径是 /b/<名字>。"""
    return which_from({n: "/b/" + n for n in names}, calls)


class Proc:
    """假 CompletedProcess：returncode 有没有、是多少都由构造决定。"""

    def __init__(self, returncode=0):
        if returncode is not None:
            self.returncode = returncode


class NotifyTests(unittest.TestCase):
    def test_which_missing_does_not_run(self):
        got = call(self, os_linux.notify_send, "T", "B", runner=never, env={},
                   which=which_from({}))
        self.assertEqual(got, os_linux.NO_TOOL)

    def test_which_called_with_program_name(self):
        calls = []
        call(self, os_linux.notify_send, "T", "B", runner=never, env={},
             which=which_from({}, calls))
        self.assertEqual(calls, ["notify-send"])

    def test_args_keep_title_and_text_apart(self):
        rows = [
            ("spaces", "ShiftKey \u63d0\u9192", "a b c"),
            ("quotes", 'say "hi"', "it's ok"),
            ("leading_dash", "-t", "-u critical"),
        ]
        for name, title, text in rows:
            with self.subTest(name):
                seen = []

                def runner(args, timeout):
                    seen.append((list(args), timeout))
                    return Proc(0)

                got = call(self, os_linux.notify_send, title, text, runner=runner, env={},
                           which=only(["notify-send"]))
                self.assertEqual(got, os_linux.OK)
                self.assertEqual(seen, [(["notify-send", title, text], 10)])

    def test_returns(self):
        rows = [
            ("rc0", Proc(0), os_linux.OK),
            ("rc1", Proc(1), os_linux.FAILED),
            ("rc2", Proc(2), os_linux.FAILED),
            ("no_returncode", Proc(None), os_linux.FAILED),
            ("timeout", subprocess.TimeoutExpired("x", 1), os_linux.TIMEOUT),
            ("file_not_found", FileNotFoundError("x"), os_linux.NO_TOOL),
            ("runtime", RuntimeError("x"), os_linux.FAILED),
        ]
        for name, outcome, want in rows:
            with self.subTest(name):
                def runner(args, timeout, _o=outcome):
                    if isinstance(_o, Exception):
                        raise _o
                    return _o

                got = call(self, os_linux.notify_send, "T", "B", runner=runner, env={},
                           which=only(["notify-send"]))
                self.assertEqual(got, want)

    def test_which_none_uses_shutil_which(self):
        with mock.patch.object(os_linux.shutil, "which", return_value=None):
            got = call(self, os_linux.notify_send, "T", "B", runner=never, env={})
        self.assertEqual(got, os_linux.NO_TOOL)

        seen = []
        with mock.patch.object(os_linux.shutil, "which", return_value="/usr/bin/notify-send"):
            got = call(self, os_linux.notify_send, "T", "B", env={},
                       runner=lambda args, timeout: seen.append(list(args)) or Proc(0))
        self.assertEqual(got, os_linux.OK)
        self.assertEqual(seen, [["notify-send", "T", "B"]])


class PrivateWindowTests(unittest.TestCase):
    NAMES = ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"]

    def test_each_browser_alone(self):
        for name in self.NAMES:
            with self.subTest(name):
                seen = []

                def runner(args, timeout):
                    seen.append((list(args), timeout))
                    return "P"

                got = call(self, os_linux.open_private_window, "http://x", runner=runner,
                           env={"DISPLAY": ":0"}, which=only([name]))
                self.assertEqual(got, (os_linux.OK, ""))
                self.assertEqual(seen, [(["/b/" + name, "--incognito", "http://x"], 0)])

    def test_first_wins_and_stops_asking(self):
        calls = []
        got = call(self, os_linux.open_private_window, "http://x",
                   runner=lambda args, timeout: "P", env={"DISPLAY": ":0"},
                   which=only(self.NAMES, calls))
        self.assertEqual(got, (os_linux.OK, ""))
        self.assertEqual(calls, ["google-chrome"])

    def test_asks_in_order_until_found(self):
        calls = []
        got = call(self, os_linux.open_private_window, "http://x",
                   runner=lambda args, timeout: "P", env={"DISPLAY": ":0"},
                   which=only(["chromium"], calls))
        self.assertEqual(got, (os_linux.OK, ""))
        self.assertEqual(calls, ["google-chrome", "google-chrome-stable", "chromium"])

    def test_none_found(self):
        calls = []
        got = call(self, os_linux.open_private_window, "http://x", runner=never,
                   env={"DISPLAY": ":0"}, which=only([], calls))
        self.assertEqual(got, (os_linux.NO_TOOL, ""))
        self.assertEqual(calls, self.NAMES)

    def test_url_kept_as_one_item(self):
        seen = []
        url = "http://x/a b?c=1&d=2';drop"

        def runner(args, timeout):
            seen.append(list(args))
            return "P"

        got = call(self, os_linux.open_private_window, url, runner=runner,
                   env={"DISPLAY": ":0"}, which=only(["google-chrome"]))
        self.assertEqual(got, (os_linux.OK, ""))
        self.assertEqual(seen, [["/b/google-chrome", "--incognito", url]])

    def test_spawn_errors(self):
        rows = [
            ("file_not_found", FileNotFoundError("x"), (os_linux.NO_TOOL, "")),
            ("runtime", RuntimeError("x"), (os_linux.FAILED, "")),
        ]
        for name, exc, want in rows:
            with self.subTest(name):
                def runner(args, timeout, _e=exc):
                    raise _e

                got = call(self, os_linux.open_private_window, "http://x", runner=runner,
                           env={"DISPLAY": ":0"}, which=only(["google-chrome"]))
                self.assertEqual(got, want)

    def test_handle_is_always_empty(self):
        rows = [
            ("ok", {"DISPLAY": ":0"}, only(["google-chrome"]), lambda a, t: "P"),
            ("no_tool", {}, only(["google-chrome"]), never),
            ("failed", {"DISPLAY": ":0"}, only(["google-chrome"]),
             lambda a, t: (_ for _ in ()).throw(RuntimeError("x"))),
        ]
        for name, env, which, runner in rows:
            with self.subTest(name):
                got = call(self, os_linux.open_private_window, "http://x", runner=runner,
                           env=env, which=which)
                self.assertEqual(got[1], "")

    def test_desktop_variables(self):
        rows = [
            ("display", {"DISPLAY": ":0"}, (os_linux.OK, "")),
            ("wayland", {"WAYLAND_DISPLAY": "wayland-0"}, (os_linux.OK, "")),
            ("none", {}, (os_linux.NO_TOOL, "")),
            ("both_empty", {"DISPLAY": "", "WAYLAND_DISPLAY": ""}, (os_linux.NO_TOOL, "")),
        ]
        for name, env, want in rows:
            with self.subTest(name):
                calls = []
                got = call(self, os_linux.open_private_window, "http://x",
                           runner=lambda args, timeout: "P", env=env,
                           which=only(["google-chrome"], calls))
                self.assertEqual(got, want)
                self.assertEqual(len(calls), 0 if want[0] == os_linux.NO_TOOL else 1)

    def test_no_desktop_does_not_ask_which(self):
        calls = []
        got = call(self, os_linux.open_private_window, "http://x", runner=never, env={},
                   which=only(["google-chrome"], calls))
        self.assertEqual(got, (os_linux.NO_TOOL, ""))
        self.assertEqual(calls, [])

    def test_env_none_reads_os_environ(self):
        with mock.patch.dict(os.environ, {"DISPLAY": ":0"}, clear=True):
            got = call(self, os_linux.open_private_window, "http://x",
                       runner=lambda args, timeout: "P", which=only(["google-chrome"]))
        self.assertEqual(got, (os_linux.OK, ""))

    def test_env_none_and_empty_os_environ(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            got = call(self, os_linux.open_private_window, "http://x", runner=never,
                       which=only(["google-chrome"]))
        self.assertEqual(got, (os_linux.NO_TOOL, ""))

    def test_env_given_does_not_read_os_environ(self):
        with mock.patch.dict(os.environ, {"DISPLAY": ":0"}, clear=True):
            got = call(self, os_linux.open_private_window, "http://x", runner=never,
                       env={}, which=only(["google-chrome"]))
        self.assertEqual(got, (os_linux.NO_TOOL, ""))

    def test_which_none_uses_shutil_which(self):
        with mock.patch.object(os_linux.shutil, "which", return_value="/c/chrome"):
            got = call(self, os_linux.open_private_window, "http://x",
                       runner=lambda args, timeout: "P", env={"DISPLAY": ":0"})
        self.assertEqual(got, (os_linux.OK, ""))


class WindowCloseTests(unittest.TestCase):
    def test_close_private_window_is_unsupported(self):
        for handle in ("", "123"):
            with self.subTest(handle):
                self.assertEqual(
                    call(self, os_linux.close_private_window, handle, runner=never),
                    os_linux.UNSUPPORTED)

    def test_profile_select_mode_is_state_write(self):
        got = call(self, os_linux.profile_select_mode)
        self.assertEqual(got, os_linux.PICK_STATE)
        self.assertNotEqual(got, os_linux.PICK_PTY)


if __name__ == "__main__":
    unittest.main()
