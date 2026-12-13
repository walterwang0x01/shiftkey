"""看进程（约定 4.6）：命令照 58b488e 上 process_check.scan 的写法钉住，拆行照搬。

真的 /usr/bin/pgrep 一次都不跑：所有函数都靠传进去的假 runner。
"""
from __future__ import annotations

import subprocess
import unittest
from unittest import mock

import _support  # noqa: F401  把 backend 加进 sys.path，并装好守门

import os_mac
import process_check

PGREP_ARGS = ["/usr/bin/pgrep", "-lf", "kiro-cli"]

SAMPLE = ("101 /Users/test/.local/bin/kiro-cli acp --agent-engine v2\n"
          "102 /Users/test/.local/bin/kiro-cli whoami\n"
          "103 grep kiro-cli chat\n")


class Proc:
    def __init__(self, returncode=0, stdout=b""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = b""


def recorder(reply):
    """假的 pgrep：记下 (args, timeout)，按 reply 回话（reply 是异常就抛）。"""
    calls = []

    def runner(args, timeout):
        calls.append((list(args), timeout))
        if isinstance(reply, Exception):
            raise reply
        return reply

    runner.calls = calls
    return runner


class CommandTests(unittest.TestCase):
    def test_the_command_and_timeout_are_the_same_as_before(self):
        runner = recorder(Proc(0, b""))
        os_mac.list_processes(runner=runner)
        self.assertEqual(runner.calls, [(PGREP_ARGS, 5)])


class StateTests(unittest.TestCase):
    def test_exit_one_is_seen_and_empty(self):
        self.assertEqual(os_mac.list_processes(runner=recorder(Proc(1))), (os_mac.OK, [], None))

    def test_another_exit_code_comes_back_with_the_code(self):
        self.assertEqual(os_mac.list_processes(runner=recorder(Proc(2))),
                         (os_mac.EXIT_CODE, [], 2))

    def test_a_timeout_is_its_own_state(self):
        self.assertEqual(
            os_mac.list_processes(runner=recorder(subprocess.TimeoutExpired("pgrep", 5))),
            (os_mac.TIMEOUT, [], None))

    def test_another_exception_is_failed(self):
        self.assertEqual(os_mac.list_processes(runner=recorder(RuntimeError("x"))),
                         (os_mac.FAILED, [], None))

    def test_exit_zero_with_no_output_is_empty(self):
        self.assertEqual(os_mac.list_processes(runner=recorder(Proc(0, b""))),
                         (os_mac.OK, [], None))


class ParseTests(unittest.TestCase):
    def test_the_three_sample_lines(self):
        status, procs, code = os_mac.list_processes(runner=recorder(Proc(0, SAMPLE.encode())))
        self.assertEqual((status, code), (os_mac.OK, None))
        self.assertEqual(procs, [
            (101, "/Users/test/.local/bin/kiro-cli", ["acp", "--agent-engine", "v2"]),
            (102, "/Users/test/.local/bin/kiro-cli", ["whoami"]),
            # 这一行里没有「空格后面紧跟 / 或 -」，_split 把整行当程序名（和 BASE 一样）；
            # 它靠 _is_chat_program 被排除，不算 chat 进程。
            (103, "grep kiro-cli chat", []),
        ])

    def test_text_stdout_is_taken_too(self):
        self.assertEqual(os_mac.list_processes(runner=recorder(Proc(0, SAMPLE))),
                         os_mac.list_processes(runner=recorder(Proc(0, SAMPLE.encode()))))

    def test_a_path_with_spaces_keeps_its_spaces(self):
        out = "104 /Applications/Kiro CLI.app/Contents/MacOS/kiro-cli chat\n"
        self.assertEqual(os_mac.list_processes(runner=recorder(Proc(0, out))),
                         (os_mac.OK, [(104, "/Applications/Kiro CLI.app/Contents/MacOS/kiro-cli",
                                       ["chat"])], None))

    def test_a_line_that_does_not_start_with_a_pid_is_skipped(self):
        out = "abc /usr/local/bin/kiro-cli chat\n"
        status, procs, _ = os_mac.list_processes(runner=recorder(Proc(0, out)))
        self.assertEqual((status, procs), (os_mac.OK, []))
        self.assertIs(process_check.chat_running(process_check.scan(runner=recorder(Proc(0, out)))),
                      False)


class SplitTests(unittest.TestCase):
    def test_a_plain_path_and_a_dash_argument(self):
        self.assertEqual(os_mac._split("4242 /usr/bin/grep -f /Users/test/kiro-cli"),
                         ("/usr/bin/grep", ["-f", "/Users/test/kiro-cli"]))

    def test_a_path_with_spaces(self):
        self.assertEqual(
            os_mac._split("101 /Applications/Kiro CLI.app/Contents/MacOS/kiro-cli chat"),
            ("/Applications/Kiro CLI.app/Contents/MacOS/kiro-cli", ["chat"]))


class WiringTests(unittest.TestCase):
    def test_process_check_reads_the_process_table_through_the_selected_module(self):
        fake = mock.Mock()
        fake.list_processes.return_value = ("ok", [(1, "/x/kiro-cli", ["chat"])], None)
        with mock.patch.object(process_check.os_select, "current", return_value=fake):
            result = process_check.scan()
        fake.list_processes.assert_called_once_with(runner=None)
        self.assertIs(process_check.chat_running(result), True)
        self.assertEqual(process_check.counts(result), (0, 1))


if __name__ == "__main__":
    unittest.main()
