"""备份钥匙（约定 4.3）：命令和参数照 58b488e 上 backup_crypto 的写法，逐字钉住。

真的 /usr/bin/security 一次都不跑：所有函数都靠传进去的假 runner。
"""
from __future__ import annotations

import subprocess
import unittest

import _support  # noqa: F401  把 backend 加进 sys.path，并装好守门

import backup_crypto
import os_mac

KEY_TEXT = "ab" * 32
READ_ARGS = ["/usr/bin/security", "find-generic-password", "-s", "shiftkey-backup-key",
             "-a", "shiftkey", "-w"]
WRITE_ARGS = ["/usr/bin/security", "add-generic-password", "-s", "shiftkey-backup-key",
              "-a", "shiftkey", "-w", KEY_TEXT]


class Proc:
    def __init__(self, returncode=0, stdout=b"", stderr=b""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def recorder(reply):
    """假的 security：记下 (args, timeout)，按 reply 回话（reply 是异常就抛）。"""
    calls = []

    def runner(args, timeout):
        calls.append((list(args), timeout))
        if isinstance(reply, Exception):
            raise reply
        return reply

    runner.calls = calls
    return runner


class CommandTests(unittest.TestCase):
    def test_read_uses_the_same_command_as_before(self):
        runner = recorder(Proc(0, KEY_TEXT.encode() + b"\n"))
        os_mac.backup_key_read(runner=runner)
        self.assertEqual(runner.calls, [(READ_ARGS, 20)])

    def test_write_uses_the_same_command_as_before_and_no_force_flag(self):
        runner = recorder(Proc(0))
        os_mac.backup_key_write(KEY_TEXT, runner=runner)
        self.assertEqual(runner.calls, [(WRITE_ARGS, 20)])
        self.assertNotIn("-U", runner.calls[0][0])


class ReadStateTests(unittest.TestCase):
    def test_text_comes_back_without_the_trailing_newline(self):
        self.assertEqual(os_mac.backup_key_read(runner=recorder(Proc(0, KEY_TEXT.encode() + b"\n"))),
                         (KEY_TEXT, os_mac.OK, 0))

    def test_stdout_may_be_text(self):
        self.assertEqual(os_mac.backup_key_read(runner=recorder(Proc(0, KEY_TEXT + "\n"))),
                         (KEY_TEXT, os_mac.OK, 0))

    def test_blank_output_is_unavailable(self):
        self.assertEqual(os_mac.backup_key_read(runner=recorder(Proc(0, b"  \n"))),
                         (None, os_mac.UNAVAILABLE, 0))

    def test_the_not_found_code(self):
        self.assertEqual(os_mac.backup_key_read(runner=recorder(Proc(44, b""))),
                         (None, os_mac.NOT_FOUND, 44))

    def test_any_other_code_is_unavailable_with_the_code(self):
        self.assertEqual(os_mac.backup_key_read(runner=recorder(Proc(52, b""))),
                         (None, os_mac.UNAVAILABLE, 52))

    def test_a_runner_that_raises_is_unavailable(self):
        self.assertEqual(os_mac.backup_key_read(runner=recorder(RuntimeError("x"))),
                         (None, os_mac.UNAVAILABLE, None))

    def test_a_timeout_is_unavailable(self):
        self.assertEqual(
            os_mac.backup_key_read(runner=recorder(subprocess.TimeoutExpired("security", 20))),
            (None, os_mac.UNAVAILABLE, None))


class WriteStateTests(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(os_mac.backup_key_write(KEY_TEXT, runner=recorder(Proc(0))),
                         (os_mac.OK, 0))

    def test_already_there(self):
        self.assertEqual(os_mac.backup_key_write(KEY_TEXT, runner=recorder(Proc(45))),
                         (os_mac.EXISTS, 45))

    def test_other_codes_are_unavailable(self):
        self.assertEqual(os_mac.backup_key_write(KEY_TEXT, runner=recorder(Proc(1))),
                         (os_mac.UNAVAILABLE, 1))

    def test_a_runner_that_raises_is_unavailable(self):
        self.assertEqual(os_mac.backup_key_write(KEY_TEXT, runner=recorder(RuntimeError("x"))),
                         (os_mac.UNAVAILABLE, None))


class ConstantTests(unittest.TestCase):
    def test_the_names_match_the_crypto_module(self):
        self.assertEqual(os_mac.KEY_SERVICE, backup_crypto.KEY_SERVICE)
        self.assertEqual(os_mac.KEY_ACCOUNT, backup_crypto.KEY_ACCOUNT)
        self.assertEqual(os_mac.SECURITY, "/usr/bin/security")


class CryptoWiringTests(unittest.TestCase):
    """backup_crypto 的读写：状态和退出码和 58b488e 一样。"""

    def test_read_keeps_the_exit_code(self):
        self.assertEqual(backup_crypto.read_key_hex(runner=recorder(Proc(44))), (None, 44))
        self.assertEqual(backup_crypto.read_key_hex(runner=recorder(Proc(52))), (None, 52))
        self.assertEqual(
            backup_crypto.read_key_hex(runner=recorder(Proc(0, KEY_TEXT.encode() + b"\n"))),
            (KEY_TEXT, 0))

    def test_a_raising_runner_becomes_exit_code_one(self):
        self.assertEqual(backup_crypto.read_key_hex(runner=recorder(RuntimeError("x"))), (None, 1))

    def test_write_reports_success_and_the_exit_code(self):
        self.assertEqual(backup_crypto.write_key_hex(KEY_TEXT, runner=recorder(Proc(0))),
                         (True, 0))
        self.assertEqual(backup_crypto.write_key_hex(KEY_TEXT, runner=recorder(Proc(45))),
                         (False, 45))
        self.assertEqual(backup_crypto.write_key_hex(KEY_TEXT, runner=recorder(Proc(1))),
                         (False, 1))

    def test_a_raising_runner_becomes_a_failure_with_exit_code_one(self):
        self.assertEqual(backup_crypto.write_key_hex(KEY_TEXT, runner=recorder(RuntimeError("x"))),
                         (False, 1))


if __name__ == "__main__":
    unittest.main()
