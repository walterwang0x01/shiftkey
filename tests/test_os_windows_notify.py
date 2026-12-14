"""os_windows 的通知：PowerShell 弹 Toast，标题和正文只以 base64 进脚本。"""
from __future__ import annotations

import base64
import os
import re
import subprocess
import unittest
from unittest import mock

import _support  # noqa: F401  把 backend 加进 sys.path，并装好守门
import os_windows


def real(name):
    """取没被守门换掉的原函数；没有守门时就是模块里的函数本身。"""
    saved = getattr(_support, "_REAL_OS_HELPERS", {}).get(("os_windows", name))
    fn = getattr(os_windows, name)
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


PS = r"C:\ps.exe"
STATES = (os_windows.OK, os_windows.NO_TOOL, os_windows.FAILED, os_windows.TIMEOUT)
CJK = re.compile("[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]")
BASE64_IN_SCRIPT = re.compile(r"FromBase64String\('([^']*)'\)")


class Res:
    """假的进程结果。"""

    def __init__(self, returncode=0):
        self.returncode = returncode


def never(args, timeout):
    """不许被调用的 runner。"""
    raise AssertionError("这里不该起进程")


def ok_runner(args, timeout):
    return Res(0)


class WhichTests(unittest.TestCase):
    def test_which_branches(self):
        rows = [
            ("which finds nothing", lambda name: None, os_windows.NO_TOOL, False),
            ("which returns empty", lambda name: "", os_windows.NO_TOOL, False),
            ("which finds powershell", lambda name: PS, os_windows.OK, True),
        ]
        for name, which, want, ran in rows:
            with self.subTest(name):
                calls = []

                def runner(args, timeout):
                    calls.append((list(args), timeout))
                    return Res(0)

                got = call(self, os_windows.notify_send, "t", "x", runner=runner, env={},
                           which=which)
                self.assertEqual(got, want)
                self.assertEqual(len(calls), 1 if ran else 0)

    def test_which_called_once_with_powershell(self):
        asked = []

        def which(name):
            asked.append(name)
            return None

        got = call(self, os_windows.notify_send, "t", "x", runner=never, env={}, which=which)
        self.assertEqual(got, os_windows.NO_TOOL)
        self.assertEqual(asked, ["powershell", "pwsh"])

    def test_pwsh_used_when_powershell_missing(self):
        calls = []

        def runner(args, timeout):
            calls.append(list(args))
            return Res(0)

        got = call(self, os_windows.notify_send, "t", "x", runner=runner, env={},
                   which=lambda name: r"C:\pwsh.exe" if name == "pwsh" else None)
        self.assertEqual(got, os_windows.OK)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], r"C:\pwsh.exe")

    def test_powershell_wins_over_pwsh(self):
        asked = []

        def which(name):
            asked.append(name)
            return PS

        got = call(self, os_windows.notify_send, "t", "x", runner=ok_runner, env={}, which=which)
        self.assertEqual(got, os_windows.OK)
        self.assertEqual(asked, ["powershell"])

    def test_which_none_uses_shutil_which(self):
        with mock.patch.object(os_windows.shutil, "which", return_value=None):
            self.assertEqual(call(self, os_windows.notify_send, "t", "x", runner=never, env={}),
                             os_windows.NO_TOOL)
        with mock.patch.object(os_windows.shutil, "which", return_value=PS):
            calls = []

            def runner(args, timeout):
                calls.append(args)
                return Res(0)

            self.assertEqual(call(self, os_windows.notify_send, "t", "x", runner=runner, env={}),
                             os_windows.OK)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], PS)
        self.assertEqual(calls[0][1:5], ["-NoLogo", "-NoProfile", "-NonInteractive", "-Command"])


class ArgsTests(unittest.TestCase):
    def test_args_and_timeout(self):
        calls = []

        def runner(args, timeout):
            calls.append((list(args), timeout))
            return Res(0)

        got = call(self, os_windows.notify_send, "T", "X", runner=runner, env={},
                   which=lambda name: PS)
        self.assertEqual(got, os_windows.OK)
        self.assertEqual(len(calls), 1)
        args, timeout = calls[0]
        self.assertEqual(args[:5], [PS, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command"])
        self.assertEqual(args[5], os_windows._toast_script("T", "X"))
        self.assertEqual(len(args), 6)
        self.assertEqual(timeout, 10)

    def test_does_not_use_spawn(self):
        with mock.patch.object(os_windows, "_spawn", side_effect=AssertionError):
            self.assertEqual(call(self, os_windows.notify_send, "t", "x", runner=ok_runner,
                                  env={}, which=lambda name: PS), os_windows.OK)


class StatusTests(unittest.TestCase):
    def test_status_table(self):
        class NoCode:
            pass

        rows = [
            ("returncode 0", lambda a, t: Res(0), os_windows.OK),
            ("returncode 1", lambda a, t: Res(1), os_windows.FAILED),
            ("returncode 5", lambda a, t: Res(5), os_windows.FAILED),
            ("no returncode", lambda a, t: NoCode(), os_windows.FAILED),
            ("returncode None", lambda a, t: Res(None), os_windows.FAILED),
            ("returncode True", lambda a, t: Res(True), os_windows.FAILED),
            ("returncode False", lambda a, t: Res(False), os_windows.FAILED),
            ("runner timeout", raising(subprocess.TimeoutExpired("x", 1)), os_windows.TIMEOUT),
            ("runner file not found", raising(FileNotFoundError("gone")), os_windows.NO_TOOL),
            ("runner runtime error", raising(RuntimeError("x")), os_windows.FAILED),
        ]
        for name, runner, want in rows:
            with self.subTest(name):
                got = call(self, os_windows.notify_send, "t", "x", runner=runner, env={},
                           which=lambda n: PS)
                self.assertEqual(got, want)
                self.assertIn(got, STATES)


def raising(exc):
    def runner(args, timeout):
        raise exc
    return runner


class TextTests(unittest.TestCase):
    TITLE = "TTLMARK'q\"d$v`b\n通知"
    BODY = "BODYMARK'q\"d$v`b\n正文"

    def _script(self, title, text):
        return os_windows._toast_script(title, text)

    def test_text_never_lands_in_script(self):
        script = self._script(self.TITLE, self.BODY)
        for word in ("TTLMARK", "BODYMARK", "通知", "正文"):
            with self.subTest(word):
                self.assertNotIn(word, script)
        self.assertNotIn('"', script)
        self.assertNotIn("`", script)
        self.assertNotIn("\n", script)
        found = BASE64_IN_SCRIPT.findall(script)
        self.assertEqual(len(found), 2)
        self.assertEqual(base64.b64decode(found[0]).decode("utf-8"), self.TITLE)
        self.assertEqual(base64.b64decode(found[1]).decode("utf-8"), self.BODY)
        self.assertIn("CreateTextNode($t)", script)
        self.assertIn("CreateTextNode($x)", script)
        self.assertNotIn("InnerXml", script)

    def test_text_only_changes_two_places(self):
        hostile = self._script(self.TITLE, self.BODY)
        plain = self._script("a", "b")
        hostile_parts = BASE64_IN_SCRIPT.findall(hostile)
        plain_parts = BASE64_IN_SCRIPT.findall(plain)
        self.assertEqual(len(hostile_parts), 2)
        self.assertEqual(len(plain_parts), 2)
        self.assertNotEqual(hostile_parts, plain_parts)
        self.assertEqual(hostile.replace(hostile_parts[0], "T1").replace(hostile_parts[1], "T2"),
                         plain.replace(plain_parts[0], "T1").replace(plain_parts[1], "T2"))
        self.assertEqual(hostile.count("$"), plain.count("$"))
        self.assertEqual(hostile.count("'"), plain.count("'"))

    def test_more_texts(self):
        rows = [
            ("empty", "", ""),
            ("long chinese", "测" * 2000, "试" * 2000),
            ("non bmp", "\U0001F514", "\U0001F514"),
        ]
        for name, title, text in rows:
            with self.subTest(name):
                got = call(self, os_windows.notify_send, title, text, runner=ok_runner, env={},
                           which=lambda n: PS)
                self.assertEqual(got, os_windows.OK)
                parts = BASE64_IN_SCRIPT.findall(
                    call(self, os_windows._toast_script, title, text))
                self.assertEqual(len(parts), 2)
                self.assertEqual(base64.b64decode(parts[0]).decode("utf-8"), title)
                self.assertEqual(base64.b64decode(parts[1]).decode("utf-8"), text)

    def test_lone_surrogate_is_replaced(self):
        got = call(self, os_windows.notify_send, "\ud800", "\ud800", runner=ok_runner, env={},
                   which=lambda n: PS)
        self.assertEqual(got, os_windows.OK)
        parts = BASE64_IN_SCRIPT.findall(
            call(self, os_windows._toast_script, "\ud800", "\ud800"))
        self.assertEqual(len(parts), 2)
        self.assertEqual(base64.b64decode(parts[0]).decode("utf-8"), "?")
        self.assertEqual(base64.b64decode(parts[1]).decode("utf-8"), "?")

    def test_title_not_str_is_failed(self):
        got = call(self, os_windows.notify_send, None, "x", runner=never, env={},
                   which=lambda n: PS)
        self.assertEqual(got, os_windows.FAILED)


class B64Tests(unittest.TestCase):
    def test_b64(self):
        self.assertEqual(os_windows._b64("中"), "5Lit")
        self.assertEqual(os_windows._b64(""), "")


class FixedPartTests(unittest.TestCase):
    def test_script_starts_with_stop_and_has_fixed_parts(self):
        script = os_windows._toast_script("a", "b")
        self.assertTrue(script.startswith("$ErrorActionPreference='Stop'"))
        self.assertIn(
            r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe",
            script)
        self.assertIn("[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String(", script)
        self.assertIn("[void][Windows.UI.Notifications.ToastNotification, "
                      "Windows.UI.Notifications, ContentType=WindowsRuntime]; ", script)

    def test_fixed_constants_are_clean(self):
        for name in ("_PS_TOAST_HEAD", "_PS_TOAST_TAIL", "_NOTIFY_AUMID"):
            with self.subTest(name):
                self.assertNotIn('"', getattr(os_windows, name))
        for name in ("_PS_TOAST_HEAD", "_PS_TOAST_TAIL"):
            with self.subTest(name):
                self.assertIsNone(CJK.search(getattr(os_windows, name)))


class GuardTests(unittest.TestCase):
    def test_module_guard_installed(self):
        self.assertIs(subprocess.run, _no_process)
        self.assertIs(subprocess.Popen, _no_process)
        self.assertIsInstance(raised(_no_process, ["/nonexistent/sk-x"]), AssertionError)


if __name__ == "__main__":
    unittest.main()
