"""通知（约定 4.5）：命令照 58b488e 上 pool_state.notify 的写法钉住，标题改成第二个 argv。

真的 osascript 一次都不跑：所有函数都靠传进去的假 runner。
"""
from __future__ import annotations

import subprocess
import unittest
from unittest import mock

import _support  # noqa: F401  把 backend 加进 sys.path，并装好守门

import os_mac
import pool_state

NOTIFY_ARGS = ["osascript", "-e", "on run argv", "-e",
               "display notification (item 1 of argv) with title (item 2 of argv)",
               "-e", "end run", "low balance", "ShiftKey"]


class Proc:
    def __init__(self, returncode=0, stdout=b""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = b""


def recorder(reply):
    """假的 osascript：记下 (args, timeout)，按 reply 回话（reply 是异常就抛）。"""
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
        runner = recorder(Proc(0))
        os_mac.notify_send("ShiftKey", "low balance", runner=runner)
        self.assertEqual(runner.calls, [(NOTIFY_ARGS, 10)])

    def test_the_title_and_the_text_never_go_into_the_script(self):
        runner = recorder(Proc(0))
        os_mac.notify_send('a"b', "low balance", runner=runner)
        args = runner.calls[0][0]
        # 三段脚本文字和第 1 条一模一样；标题和正文只在最后两项
        self.assertEqual(args[1:8], NOTIFY_ARGS[1:8])
        self.assertEqual(args[-2:], ["low balance", 'a"b'])
        self.assertEqual(len(args), len(NOTIFY_ARGS))


class StateTests(unittest.TestCase):
    def test_exit_zero_is_ok(self):
        self.assertEqual(os_mac.notify_send("ShiftKey", "low balance", runner=recorder(Proc(0))),
                         os_mac.OK)

    def test_another_exit_code_is_failed(self):
        self.assertEqual(os_mac.notify_send("ShiftKey", "low balance", runner=recorder(Proc(1))),
                         os_mac.FAILED)

    def test_a_timeout_is_its_own_state(self):
        self.assertEqual(
            os_mac.notify_send("ShiftKey", "low balance",
                               runner=recorder(subprocess.TimeoutExpired("osascript", 10))),
            os_mac.TIMEOUT)

    def test_another_exception_is_failed(self):
        self.assertEqual(
            os_mac.notify_send("ShiftKey", "low balance", runner=recorder(RuntimeError("x"))),
            os_mac.FAILED)


class PoolWiringTests(unittest.TestCase):
    """pool_state.notify 走选中的模块，弹不出来不抛。"""

    def setUp(self):
        self.fake = mock.Mock()
        self.fake.notify_send = mock.Mock(return_value="ok")
        patcher = mock.patch.object(pool_state.os_select, "current", return_value=self.fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_title_is_filled_in_and_the_text_is_passed_on(self):
        _support._REAL_POOL_NOTIFY("文字")
        self.fake.notify_send.assert_called_once_with("ShiftKey", "文字")

    def test_a_failure_never_raises(self):
        self.fake.notify_send.side_effect = RuntimeError("x")
        _support._REAL_POOL_NOTIFY("文字")
        self.fake.notify_send.assert_called_once_with("ShiftKey", "文字")


if __name__ == "__main__":
    unittest.main()
