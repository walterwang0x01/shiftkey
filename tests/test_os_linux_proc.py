"""os_linux 的测试：看进程。

pgrep 全是假的：不起真进程。
"""
from __future__ import annotations

import subprocess
import unittest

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


class Proc:
    """假 CompletedProcess：returncode 有没有、是多少都由构造决定。"""

    def __init__(self, returncode=0, stdout=""):
        if returncode is not None:
            self.returncode = returncode
        if stdout is not None:
            self.stdout = stdout


def runner_for(outcome, seen=None):
    def runner(args, timeout):
        if seen is not None:
            seen.append((list(args), timeout))
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    return runner


class ListProcessesTests(unittest.TestCase):
    def test_args_and_timeout(self):
        seen = []
        got = call(self, os_linux.list_processes,
                   runner=runner_for(Proc(0, "1 /usr/bin/kiro-cli chat"), seen))
        self.assertEqual(got[0], os_linux.OK)
        self.assertEqual(seen, [(["pgrep", "-af", "kiro-cli"], 5)])

    def test_status_branches(self):
        rows = [
            ("exit_code_2", Proc(2, "x"), (os_linux.EXIT_CODE, [], 2)),
            ("exit_code_3", Proc(3, "x"), (os_linux.EXIT_CODE, [], 3)),
            ("no_returncode", Proc(None, "1 /k/kiro-cli"), (os_linux.FAILED, [], None)),
            ("timeout", subprocess.TimeoutExpired("pgrep", 5), (os_linux.TIMEOUT, [], None)),
            ("oserror", OSError("x"), (os_linux.FAILED, [], None)),
            ("rc0_empty_stdout", Proc(0, ""), (os_linux.FAILED, [], None)),
            ("rc0_none_stdout", Proc(0, None), (os_linux.FAILED, [], None)),
            ("rc0_junk_lines", Proc(0, "hello world\n\n789\n"), (os_linux.FAILED, [], None)),
        ]
        for name, outcome, want in rows:
            with self.subTest(name):
                got = call(self, os_linux.list_processes, runner=runner_for(outcome))
                self.assertEqual(got, want)

    def test_exit_code_1_is_empty_and_ignores_stdout(self):
        got = call(self, os_linux.list_processes,
                   runner=runner_for(Proc(1, "1 /usr/bin/kiro-cli chat")))
        self.assertEqual(got, (os_linux.OK, [], None))

    def test_parses_lines(self):
        text = ("123 /usr/bin/kiro-cli chat --flag\n"
                "456 /opt/My Apps/kiro-cli\n"
                "notapid /usr/bin/kiro-cli\n"
                "789\n"
                "\n"
                "  1010   /usr/bin/kiro-cli    login\n")
        got = call(self, os_linux.list_processes, runner=runner_for(Proc(0, text)))
        self.assertEqual(got, (os_linux.OK, [
            (123, "kiro-cli", ["chat", "--flag"]),
            # 路径里有空格：按空白拆，程序名取拆出来那一段的 basename
            (456, "My", ["Apps/kiro-cli"]),
            (1010, "kiro-cli", ["login"]),
        ], None))

    def test_bytes_stdout_is_decoded(self):
        got = call(self, os_linux.list_processes,
                   runner=runner_for(Proc(0, "7 /k/kiro-cli \u4f60\u597d".encode("utf-8"))))
        self.assertEqual(got, (os_linux.OK, [(7, "kiro-cli", ["\u4f60\u597d"])], None))

    def test_unicode_pid_is_skipped(self):
        got = call(self, os_linux.list_processes,
                   runner=runner_for(Proc(0, "\uff11\uff12 /k/kiro-cli\n5 /k/kiro-cli")))
        self.assertEqual(got, (os_linux.OK, [(5, "kiro-cli", [])], None))


if __name__ == "__main__":
    unittest.main()
