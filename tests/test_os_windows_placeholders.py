"""os_windows 测试文件共用的进程守门检查（占位测试在 D2 已全部换掉）。"""
from __future__ import annotations

import subprocess
import unittest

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


def never(args, timeout):
    """不许被调用的 runner。"""
    raise AssertionError("这里不该起进程")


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


class GuardTests(unittest.TestCase):
    def test_module_guard_installed(self):
        self.assertIs(subprocess.run, _no_process)
        self.assertIs(subprocess.Popen, _no_process)
        self.assertIsInstance(raised(_no_process, ["/nonexistent/sk-x"]), AssertionError)


if __name__ == "__main__":
    unittest.main()
