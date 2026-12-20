"""os_linux 的测试：看进程。

pgrep 全是假的：不起真进程。样本文件是手写的假数据，不是真机抓的。
"""
from __future__ import annotations

import os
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
    if os.name == "nt":
        raise unittest.SkipTest("Linux system module tests run on POSIX hosts")
    subprocess.run = _no_process
    subprocess.Popen = _no_process


def tearDownModule():
    subprocess.run = _REAL_RUN
    subprocess.Popen = _REAL_POPEN


FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "fixtures", "linux", "pgrep_af.txt")

EXPECTED = [
    (9100, "kiro-cli", ["chat", "--tui"]),
    (4242, "kiro-cli-chat", ["acp", "--agent", "x"]),
    (777, "kiro-cli", []),
    (31, "kiro-cli-term", ["--pty", "3"]),
    (2200, "grep", ["--color", "kiro-cli"]),
]


class Proc:
    """假 CompletedProcess：returncode 有没有、是多少都由构造决定。"""

    def __init__(self, returncode=0, stdout=b""):
        if returncode is not None:
            self.returncode = returncode
        self.stdout = stdout


def runner_for(outcome, seen=None):
    def runner(args, timeout):
        if seen is not None:
            seen.append((list(args), timeout))
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    return runner


class FixtureTests(unittest.TestCase):
    def test_fixture_bytes(self):
        with open(FIXTURE, "rb") as f:
            raw = f.read()
        self.assertNotEqual(sorted(EXPECTED), EXPECTED)
        got = call(self, os_linux.list_processes, runner=runner_for(Proc(0, raw)))
        self.assertEqual(got, (os_linux.OK, EXPECTED, None))

    def test_fixture_str(self):
        with open(FIXTURE, "rb") as f:
            text = f.read().decode("utf-8")
        got = call(self, os_linux.list_processes, runner=runner_for(Proc(0, text)))
        self.assertEqual(got, (os_linux.OK, EXPECTED, None))


class ParseTests(unittest.TestCase):
    def test_bad_utf8_byte_is_replaced(self):
        got = call(self, os_linux.list_processes,
                   runner=runner_for(Proc(0, b"88 /x/kiro-cli ch\xffat\n")))
        self.assertEqual(got, (os_linux.OK, [(88, "kiro-cli", ["ch\ufffdat"])], None))

    def test_superscript_pid_is_skipped(self):
        raw = b"\xc2\xb2 /x/kiro-cli\n12 /x/kiro-cli chat\n"
        got = call(self, os_linux.list_processes, runner=runner_for(Proc(0, raw)))
        self.assertEqual(got, (os_linux.OK, [(12, "kiro-cli", ["chat"])], None))

    def test_path_with_space_takes_split_part(self):
        got = call(self, os_linux.list_processes,
                   runner=runner_for(Proc(0, "5 /opt/My Apps/kiro-cli x\n")))
        self.assertEqual(got, (os_linux.OK, [(5, "My", ["Apps/kiro-cli", "x"])], None))


class StatusTests(unittest.TestCase):
    def test_status_table(self):
        rows = [
            ("rc1_empty", Proc(1, b""), (os_linux.OK, [], None)),
            ("rc2", Proc(2, b""), (os_linux.EXIT_CODE, [], 2)),
            ("rc127", Proc(127, b""), (os_linux.EXIT_CODE, [], 127)),
            ("rc0_stdout_none", Proc(0, None), (os_linux.FAILED, [], None)),
            ("rc0_stdout_empty", Proc(0, b""), (os_linux.FAILED, [], None)),
            ("rc0_blank_lines", Proc(0, b"\n\n"), (os_linux.FAILED, [], None)),
            ("rc0_junk", Proc(0, b"abc x\n55\n"), (os_linux.FAILED, [], None)),
            ("no_returncode", Proc(None, b"1 /k/kiro-cli"), (os_linux.FAILED, [], None)),
            ("timeout", subprocess.TimeoutExpired("x", 1), (os_linux.TIMEOUT, [], None)),
            ("file_not_found", FileNotFoundError("x"), (os_linux.FAILED, [], None)),
            ("runtime", RuntimeError("x"), (os_linux.FAILED, [], None)),
        ]
        for name, outcome, want in rows:
            with self.subTest(name):
                got = call(self, os_linux.list_processes, runner=runner_for(outcome))
                self.assertEqual(got, want)

    def test_returncode_none_is_failed(self):
        got = call(self, os_linux.list_processes,
                   runner=runner_for(Proc(None, b"1 /k/kiro-cli")))
        self.assertEqual(got, (os_linux.FAILED, [], None))

    def test_procs_empty_list_not_none(self):
        rows = [Proc(1, b""), Proc(2, b""), Proc(0, b"")]
        for outcome in rows:
            with self.subTest(str(outcome.returncode)):
                got = call(self, os_linux.list_processes, runner=runner_for(outcome))
                self.assertEqual(got[1], [])
                self.assertIsInstance(got[1], list)


class ArgsTests(unittest.TestCase):
    def test_args_and_timeout(self):
        seen = []
        call(self, os_linux.list_processes,
             runner=runner_for(Proc(0, b"1 /k/kiro-cli"), seen))
        self.assertEqual(seen, [(["pgrep", "-af", "kiro-cli"], 5)])


if __name__ == "__main__":
    unittest.main()
