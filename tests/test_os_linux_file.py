"""os_linux 的测试：替换文件、改权限位。

文件都建在临时目录里，跑完自动删掉。
"""
from __future__ import annotations

import os
import subprocess
import tempfile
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


class ReplaceFileTests(unittest.TestCase):
    def test_really_replaces_file(self):
        with tempfile.TemporaryDirectory(prefix="shiftkey-oslinux-") as d:
            src = os.path.join(d, "src")
            dst = os.path.join(d, "dst")
            with open(src, "w", encoding="utf-8") as f:
                f.write("new")
            with open(dst, "w", encoding="utf-8") as f:
                f.write("old")
            call(self, os_linux.replace_file, src, dst)
            self.assertTrue(os.path.exists(dst))
            with open(dst, encoding="utf-8") as f:
                self.assertEqual(f.read(), "new")
            self.assertFalse(os.path.exists(src))

    def test_error_propagates_and_only_once(self):
        rows = [("busy", PermissionError("busy")), ("other", OSError("x"))]
        for name, exc in rows:
            with self.subTest(name):
                slept = []
                with mock.patch.object(os_linux.os, "replace", side_effect=exc) as fake:
                    got = raised(real("replace_file"), "/t/a", "/t/b", sleep=slept.append)
                self.assertIsInstance(got, type(exc))
                self.assertEqual(fake.call_count, 1)
                self.assertEqual(fake.call_args, mock.call("/t/a", "/t/b"))
                self.assertEqual(slept, [])


class ChmodTests(unittest.TestCase):
    def test_really_changes_mode(self):
        with tempfile.TemporaryDirectory(prefix="shiftkey-oslinux-") as d:
            path = os.path.join(d, "f")
            with open(path, "w", encoding="utf-8") as f:
                f.write("x")
            call(self, os_linux.chmod_private, path, 0o600)
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
            call(self, os_linux.chmod_private, path, 0o644)
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o644)

    def test_missing_path_does_not_raise(self):
        got = call(self, os_linux.chmod_private, "/nonexistent/sk-x", 0o600)
        self.assertIsNone(got)

    def test_non_integer_mode_does_not_raise(self):
        with tempfile.TemporaryDirectory(prefix="shiftkey-oslinux-") as d:
            path = os.path.join(d, "f")
            with open(path, "w", encoding="utf-8") as f:
                f.write("x")
            got = call(self, os_linux.chmod_private, path, "x")
        self.assertIsNone(got)

    def test_calls_os_chmod_with_mode(self):
        with mock.patch.object(os_linux.os, "chmod") as fake:
            got = call(self, os_linux.chmod_private, "/t/a", 0o640)
        self.assertIsNone(got)
        self.assertEqual(fake.call_args, mock.call("/t/a", 0o640))


class ModeCheckTests(unittest.TestCase):
    def test_mode_check_applies(self):
        self.assertIs(call(self, os_linux.mode_check_applies), True)


if __name__ == "__main__":
    unittest.main()
