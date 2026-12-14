"""os_windows 用 PowerShell 取 kiro-cli 进程表。

样本是手写的，不是真机抓的（见 tests/fixtures/windows/README.txt）。
"""
from __future__ import annotations

import json
import os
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


FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "windows")


def fixture(name):
    """把样本文件读成 bytes，当 runner 的 stdout 用。"""
    with open(os.path.join(FIXTURES, name), "rb") as f:
        return f.read()


class Res:
    """假的进程结果。"""

    def __init__(self, returncode=0, stdout=b""):
        self.returncode = returncode
        self.stdout = stdout


class Bare:
    """没有 returncode 属性的假结果。"""

    stdout = b"[]"


def result(code=0, out=b""):
    """返回固定结果的假 runner。"""
    def runner(args, timeout):
        return Res(code, out)
    return runner


def raising(error):
    """一调用就抛 error 的假 runner。"""
    def runner(args, timeout):
        raise error
    return runner


def never(args, timeout):
    """不许被调用的 runner。"""
    raise AssertionError("这里不该起进程")


PS_LIST = (
    "$ErrorActionPreference='Stop'; "
    "[Console]::OutputEncoding=New-Object System.Text.UTF8Encoding($false); "
    "$p=@(Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'kiro-cli*' "
    "-and $_.ProcessId -ne $PID } | Select-Object ProcessId,Name,CommandLine); "
    "if ($p.Count -eq 0) { '[]' } else { ConvertTo-Json -InputObject $p -Compress }"
)

ARRAY_PROCS = [
    (9100, "kiro-cli", ["chat", "--tui"]),
    (4242, "kiro-cli-chat", [r"Files\Kiro-Cli\kiro-cli-chat.exe", "acp", "--agent", "x"]),
    (777, "Kiro-Cli", []),
    (5150, "kiro-cli-term", ["--pty", "3 4"]),
]

STATUS_ROWS = [
    ("exit 1", result(1), (os_windows.EXIT_CODE, [], 1)),
    ("exit 5", result(5), (os_windows.EXIT_CODE, [], 5)),
    ("stdout none", result(0, None), (os_windows.FAILED, [], None)),
    ("stdout empty", result(0, b""), (os_windows.FAILED, [], None)),
    ("stdout not json", result(0, b"not json"), (os_windows.FAILED, [], None)),
    ("stdout number", result(0, b"123"), (os_windows.FAILED, [], None)),
    ("stdout string", result(0, b'"x"'), (os_windows.FAILED, [], None)),
    ("all items unreadable", result(0, b'[1,"a",{"ProcessId":"x"}]'),
     (os_windows.FAILED, [], None)),
    ("only the querying powershell",
     result(0, b'[{"ProcessId":31,"Name":"powershell.exe","CommandLine":"x"}]'),
     (os_windows.OK, [], None)),
    ("no returncode attribute", lambda a, t: Bare(), (os_windows.FAILED, [], None)),
    ("returncode none", result(None), (os_windows.FAILED, [], None)),
    ("returncode true", result(True), (os_windows.FAILED, [], None)),
    ("timeout", raising(subprocess.TimeoutExpired("x", 1)), (os_windows.TIMEOUT, [], None)),
    ("file not found", raising(FileNotFoundError("x")), (os_windows.FAILED, [], None)),
    ("runtime error", raising(RuntimeError("x")), (os_windows.FAILED, [], None)),
]


class ListProcessesSampleTests(unittest.TestCase):
    def test_cim_array_sample(self):
        pids = [9100, 4242, 777, 5150]
        self.assertNotEqual(sorted(pids), pids)
        got = call(self, os_windows.list_processes, runner=result(0, fixture("cim_array.json")))
        self.assertEqual(got, (os_windows.OK, ARRAY_PROCS, None))
        self.assertEqual([item[0] for item in got[1]], pids)

    def test_same_sample_as_str_and_with_bom(self):
        raw = fixture("cim_array.json")
        as_str = call(self, os_windows.list_processes, runner=result(0, raw.decode("utf-8")))
        self.assertEqual(as_str, (os_windows.OK, ARRAY_PROCS, None))
        with_bom = call(self, os_windows.list_processes,
                        runner=result(0, b"\xef\xbb\xbf" + raw))
        self.assertEqual(with_bom, (os_windows.OK, ARRAY_PROCS, None))

    def test_querying_powershell_dropped(self):
        got = call(self, os_windows.list_processes, runner=result(0, fixture("cim_array.json")))
        self.assertNotIn(31, [item[0] for item in got[1]])

    def test_name_not_starting_with_kiro_cli_dropped(self):
        got = call(self, os_windows.list_processes, runner=result(0, fixture("cim_array.json")))
        self.assertNotIn(2200, [item[0] for item in got[1]])

    def test_string_process_id_skipped(self):
        got = call(self, os_windows.list_processes, runner=result(0, fixture("cim_array.json")))
        self.assertNotIn(88, [item[0] for item in got[1]])

    def test_null_command_line_gives_empty_args(self):
        got = call(self, os_windows.list_processes, runner=result(0, fixture("cim_array.json")))
        self.assertIn((777, "Kiro-Cli", []), got[1])

    def test_upper_case_exe_suffix_stripped(self):
        got = call(self, os_windows.list_processes, runner=result(0, fixture("cim_array.json")))
        names = [item[1] for item in got[1] if item[0] == 777]
        self.assertEqual(names, ["Kiro-Cli"])

    def test_unquoted_program_path_with_space_split_by_rule(self):
        got = call(self, os_windows.list_processes, runner=result(0, fixture("cim_array.json")))
        row = [item for item in got[1] if item[0] == 4242]
        self.assertEqual(row, [(4242, "kiro-cli-chat",
                                [r"Files\Kiro-Cli\kiro-cli-chat.exe", "acp", "--agent", "x"])])

    def test_single_object_sample(self):
        got = call(self, os_windows.list_processes, runner=result(0, fixture("cim_single.json")))
        self.assertEqual(got, (os_windows.OK, [(9100, "kiro-cli", ["chat", "--tui"])], None))

    def test_empty_array_sample(self):
        got = call(self, os_windows.list_processes, runner=result(0, fixture("cim_empty.json")))
        self.assertEqual(got, (os_windows.OK, [], None))


class SplitCmdlineTests(unittest.TestCase):
    def test_split_table(self):
        rows = [
            (r'"C:\a b\k.exe" x y', (r"C:\a b\k.exe", ["x", "y"])),
            (r'C:\x\k.exe chat "a b" c\"d "e\\" f',
             (r"C:\x\k.exe", ["chat", "a b", 'c"d', "e\\", "f"])),
            (r'"C:\p\k.exe"', (r"C:\p\k.exe", [])),
            ("k.exe   x", ("k.exe", ["x"])),
            (r'"C:\p\k.exe" "" y', (r"C:\p\k.exe", ["", "y"])),
            (r'"C:\p\k.exe" a\\b "c d\\\"e"', (r"C:\p\k.exe", [r"a\\b", r'c d\"e'])),
            ("k.exe\tx\ty", ("k.exe", ["x", "y"])),
            (r'"C:\p\k.exe', (r"C:\p\k.exe", [])),
            ("", ("", [])),
            ('k.exe --k="a b" c', ("k.exe", ["--k=a b", "c"])),
        ]
        for text, want in rows:
            with self.subTest(text):
                self.assertEqual(call(self, os_windows._split_cmdline, text), want)


class ListProcessesBehaviourTests(unittest.TestCase):
    def test_chinese_path_kept(self):
        item = {"ProcessId": 5, "Name": "kiro-cli.exe",
                "CommandLine": '"C:\\用户\\u\\kiro-cli.exe" chat --p C:\\用户\\x'}
        raw = json.dumps([item], separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        got = call(self, os_windows.list_processes, runner=result(0, raw))
        self.assertEqual(got, (os_windows.OK, [(5, "kiro-cli", ["chat", "--p", "C:\\用户\\x"])],
                              None))

    def test_invalid_utf8_becomes_replacement_char(self):
        raw = b'[{"ProcessId":1,"Name":"kiro-cli.exe","CommandLine":"a \xff b"}]'
        got = call(self, os_windows.list_processes, runner=result(0, raw))
        self.assertEqual(got[0], os_windows.OK)
        self.assertEqual(got[1], [(1, "kiro-cli", ["\ufffd", "b"])])

    def test_status_table(self):
        for name, runner, want in STATUS_ROWS:
            with self.subTest(name):
                self.assertEqual(call(self, os_windows.list_processes, runner=runner), want)

    def test_non_ok_procs_are_empty_list(self):
        for name, runner, want in STATUS_ROWS:
            if want[0] == os_windows.OK:
                continue
            with self.subTest(name):
                got = call(self, os_windows.list_processes, runner=runner)
                self.assertEqual(got[1], [])

    def test_runner_gets_fixed_args_and_timeout(self):
        seen = []

        def runner(args, timeout):
            seen.append((list(args), timeout))
            return Res(0, b"[]")

        call(self, os_windows.list_processes, runner=runner)
        self.assertEqual(seen, [(["powershell", "-NoLogo", "-NoProfile", "-NonInteractive",
                                  "-Command", PS_LIST], 5)])

    def test_command_text_is_fixed(self):
        self.assertEqual(os_windows._PS_LIST, PS_LIST)
        self.assertNotIn('"', os_windows._PS_LIST)
        self.assertIn("$PID", os_windows._PS_LIST)
        self.assertIn("-like 'kiro-cli*'", os_windows._PS_LIST)

    def test_null_name_is_unreadable(self):
        rows = [
            ("only null name", b'[{"ProcessId":1,"Name":null,"CommandLine":"x"}]',
             (os_windows.FAILED, [], None)),
            ("null name then good",
             b'[{"ProcessId":1,"Name":null,"CommandLine":"x"},'
             b'{"ProcessId":2,"Name":"kiro-cli.exe","CommandLine":"y"}]',
             (os_windows.OK, [(2, "kiro-cli", [])], None)),
        ]
        for name, raw, want in rows:
            with self.subTest(name):
                self.assertEqual(call(self, os_windows.list_processes, runner=result(0, raw)),
                                 want)

    def test_numeric_command_line_gives_empty_args(self):
        raw = b'[{"ProcessId":5,"Name":"kiro-cli.exe","CommandLine":12}]'
        got = call(self, os_windows.list_processes, runner=result(0, raw))
        self.assertEqual(got, (os_windows.OK, [(5, "kiro-cli", [])], None))

    def test_same_pid_kept_twice(self):
        raw = (b'[{"ProcessId":7,"Name":"kiro-cli.exe","CommandLine":"a x"},'
               b'{"ProcessId":7,"Name":"kiro-cli.exe","CommandLine":"b y"}]')
        got = call(self, os_windows.list_processes, runner=result(0, raw))
        self.assertEqual(got, (os_windows.OK, [(7, "kiro-cli", ["x"]), (7, "kiro-cli", ["y"])],
                               None))

    def test_value_count_shape(self):
        rows = [
            ("sample", fixture("cim_value_count.json"),
             (os_windows.OK, [(9100, "kiro-cli", ["chat", "--tui"])], None)),
            ("value not a list", b'{"value":5,"Count":1}', (os_windows.FAILED, [], None)),
            ("empty value list", b'{"value":[],"Count":0}', (os_windows.OK, [], None)),
        ]
        for name, raw, want in rows:
            with self.subTest(name):
                self.assertEqual(call(self, os_windows.list_processes, runner=result(0, raw)),
                                 want)

    def test_bool_process_id_is_unreadable(self):
        raw = b'[{"ProcessId":true,"Name":"kiro-cli.exe","CommandLine":"x"}]'
        got = call(self, os_windows.list_processes, runner=result(0, raw))
        self.assertEqual(got, (os_windows.FAILED, [], None))


class GuardTests(unittest.TestCase):
    def test_module_guard_installed(self):
        self.assertIs(subprocess.run, _no_process)
        self.assertIs(subprocess.Popen, _no_process)
        self.assertIsInstance(raised(_no_process, ["/nonexistent/sk-x"]), AssertionError)


if __name__ == "__main__":
    unittest.main()
