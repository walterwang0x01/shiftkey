"""os_windows 里留给 D2 的占位：钉住它们现在的返回值和「什么都不做」。"""
from __future__ import annotations

import inspect
import os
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


HOME = r"C:\Users\u"
KEY_HEX = "ab" * 32


def never(args, timeout):
    """不许被调用的 runner。"""
    raise AssertionError("这里不该起进程")


def no_dpapi():
    """把两个 DPAPI 占位换成「一调就失败」的假函数。"""
    return (mock.patch.object(os_windows, "_dpapi_protect", side_effect=AssertionError),
            mock.patch.object(os_windows, "_dpapi_unprotect", side_effect=AssertionError))


class BackupKeyPlaceholderTests(unittest.TestCase):
    def test_read_returns_unsupported_and_touches_nothing(self):
        protect, unprotect = no_dpapi()
        with protect, unprotect, \
                mock.patch.object(os_windows.os, "makedirs") as makedirs, \
                mock.patch("builtins.open") as opened:
            got = call(self, os_windows.backup_key_read, runner=never, env={}, home=HOME)
            self.assertEqual(got, (None, os_windows.UNSUPPORTED, None))
            makedirs.assert_not_called()
            opened.assert_not_called()

    def test_write_returns_unsupported_and_touches_nothing(self):
        protect, unprotect = no_dpapi()
        with protect, unprotect, \
                mock.patch.object(os_windows.os, "makedirs") as makedirs, \
                mock.patch("builtins.open") as opened:
            got = call(self, os_windows.backup_key_write, KEY_HEX, runner=never, env={},
                       home=HOME)
            self.assertEqual(got, (os_windows.UNSUPPORTED, None))
            makedirs.assert_not_called()
            opened.assert_not_called()


class NotifyPlaceholderTests(unittest.TestCase):
    def test_returns_no_tool_for_both_which_answers(self):
        rows = [
            ("which finds powershell", lambda n: r"C:\ps.exe"),
            ("which finds nothing", lambda n: None),
        ]
        for name, which in rows:
            with self.subTest(name):
                self.assertEqual(call(self, os_windows.notify_send, "t", "x", runner=never,
                                      env={}, which=which), os_windows.NO_TOOL)

    def test_does_not_ask_which(self):
        def never_which(name):
            raise AssertionError("占位不该调 which")

        self.assertEqual(call(self, os_windows.notify_send, "t", "x", runner=never, env={},
                              which=never_which), os_windows.NO_TOOL)


class DpapiPlaceholderTests(unittest.TestCase):
    def test_both_raise_not_implemented(self):
        rows = [("_dpapi_protect", b"x"), ("_dpapi_unprotect", b"x")]
        for name, arg in rows:
            with self.subTest(name):
                self.assertIsInstance(raised(real(name), arg), NotImplementedError)

    def test_parameter_names(self):
        self.assertEqual(list(inspect.signature(real("_dpapi_protect")).parameters), ["data"])
        self.assertEqual(list(inspect.signature(real("_dpapi_unprotect")).parameters), ["blob"])


class PlaceholderStatusSetsTests(unittest.TestCase):
    def test_statuses_are_within_contract_sets(self):
        read = call(self, os_windows.backup_key_read, runner=never, env={}, home=HOME)
        self.assertIn(read[1], (os_windows.OK, os_windows.NOT_FOUND, os_windows.UNAVAILABLE,
                                os_windows.NO_KEYRING, os_windows.UNSUPPORTED))
        wrote = call(self, os_windows.backup_key_write, KEY_HEX, runner=never, env={},
                     home=HOME)
        self.assertIn(wrote[0], (os_windows.OK, os_windows.EXISTS, os_windows.UNAVAILABLE,
                                 os_windows.NO_KEYRING, os_windows.UNSUPPORTED))
        sent = call(self, os_windows.notify_send, "t", "x", runner=never, env={},
                    which=lambda n: None)
        self.assertIn(sent, (os_windows.OK, os_windows.NO_TOOL, os_windows.FAILED,
                             os_windows.TIMEOUT))


class SourceTests(unittest.TestCase):
    def test_no_windows_only_modules(self):
        path = os.path.join(_support.BACKEND, "os_windows.py")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        # D2 要用 ctypes 时改这一条
        for word in ("ctypes", "winreg", "msvcrt", "windll"):
            with self.subTest(word):
                self.assertNotIn(word, text)


class GuardTests(unittest.TestCase):
    def test_module_guard_installed(self):
        self.assertIs(subprocess.run, _no_process)
        self.assertIs(subprocess.Popen, _no_process)
        self.assertIsInstance(raised(_no_process, ["/nonexistent/sk-x"]), AssertionError)


if __name__ == "__main__":
    unittest.main()
