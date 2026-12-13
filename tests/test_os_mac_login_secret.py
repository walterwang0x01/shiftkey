"""登录令牌的读和旧副本的写（约定 4.4）：命令照 58b488e 上 keychain 的写法钉住。

真的 /usr/bin/security 一次都不跑：所有函数都靠传进去的假 runner。
"""
from __future__ import annotations

import subprocess
import unittest
from unittest import mock

import _support  # noqa: F401  把 backend 加进 sys.path，并装好守门

import keychain
import os_mac

TOKEN = "kirocli:odic:token"
READ_ARGS = ["/usr/bin/security", "find-generic-password", "-s", TOKEN, "-w"]
WRITE_ARGS = ["/usr/bin/security", "add-generic-password", "-s", TOKEN,
              "-a", "kiro-switch", "-U", "-X", "01ff"]


class Proc:
    def __init__(self, returncode=0, stdout=b""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = b""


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
        runner = recorder(Proc(0, b"x"))
        os_mac.login_secret_read(TOKEN, runner=runner)
        self.assertEqual(runner.calls, [(READ_ARGS, 20)])

    def test_write_uses_the_same_command_as_before(self):
        runner = recorder(Proc(0))
        os_mac.legacy_copy_write(TOKEN, b"\x01\xff", runner=runner)
        self.assertEqual(runner.calls, [(WRITE_ARGS, 20)])


class ReadStateTests(unittest.TestCase):
    def test_the_bytes_come_back_untouched(self):
        self.assertEqual(os_mac.login_secret_read(TOKEN, runner=recorder(Proc(0, b'{"t":1} \n'))),
                         (b'{"t":1} \n', os_mac.OK), "末尾空白和换行原样保留")

    def test_text_stdout_is_encoded(self):
        self.assertEqual(os_mac.login_secret_read(TOKEN, runner=recorder(Proc(0, '{"t":1} \n'))),
                         (b'{"t":1} \n', os_mac.OK))

    def test_the_not_found_code(self):
        self.assertEqual(os_mac.login_secret_read(TOKEN, runner=recorder(Proc(44))),
                         (b"", os_mac.NOT_FOUND))

    def test_other_codes_are_unavailable(self):
        self.assertEqual(os_mac.login_secret_read(TOKEN, runner=recorder(Proc(36))),
                         (b"", os_mac.UNAVAILABLE))

    def test_a_runner_that_raises_is_unavailable(self):
        self.assertEqual(os_mac.login_secret_read(TOKEN, runner=recorder(RuntimeError("x"))),
                         (b"", os_mac.UNAVAILABLE))

    def test_a_timeout_is_unavailable(self):
        self.assertEqual(
            os_mac.login_secret_read(TOKEN,
                                     runner=recorder(subprocess.TimeoutExpired("security", 20))),
            (b"", os_mac.UNAVAILABLE))


class WriteStateTests(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(os_mac.legacy_copy_write(TOKEN, b"x", runner=recorder(Proc(0))),
                         os_mac.OK)

    def test_other_codes_are_failed(self):
        self.assertEqual(os_mac.legacy_copy_write(TOKEN, b"x", runner=recorder(Proc(1))),
                         os_mac.FAILED)

    def test_a_runner_that_raises_is_failed(self):
        self.assertEqual(os_mac.legacy_copy_write(TOKEN, b"x", runner=recorder(RuntimeError("x"))),
                         os_mac.FAILED)

    def test_empty_bytes_are_never_written(self):
        runner = recorder(Proc(0))
        self.assertEqual(os_mac.legacy_copy_write(TOKEN, b"", runner=runner), os_mac.FAILED)
        self.assertEqual(runner.calls, [])


class ConstantTests(unittest.TestCase):
    def test_the_account_label_matches_the_keychain(self):
        self.assertEqual(os_mac.LEGACY_ACCOUNT, keychain.KEYCHAIN_ACCOUNT)


class KeychainWiringTests(unittest.TestCase):
    """keychain 的两个函数：行为和 58b488e 一样。"""

    def test_read_secret_gives_the_stdout_bytes(self):
        self.assertEqual(keychain.read_secret(TOKEN, runner=recorder(Proc(0, b"raw\n"))), b"raw\n")
        for reply in (Proc(44), Proc(1), RuntimeError("x")):
            with self.subTest(reply=type(reply).__name__):
                self.assertEqual(keychain.read_secret(TOKEN, runner=recorder(reply)), b"")

    def test_write_secret_reports_success(self):
        self.assertTrue(keychain.write_secret(TOKEN, b"x", runner=recorder(Proc(0))))
        self.assertFalse(keychain.write_secret(TOKEN, b"x", runner=recorder(Proc(1))))
        self.assertFalse(keychain.write_secret(TOKEN, b"x", runner=recorder(RuntimeError("x"))))

    def test_write_secret_with_nothing_to_write_never_starts_a_process(self):
        runner = recorder(Proc(0))
        self.assertFalse(keychain.write_secret(TOKEN, b"", runner=runner))
        self.assertEqual(runner.calls, [])

    def test_write_secret_follows_the_selected_module(self):
        fake = mock.Mock()
        fake.OK = os_mac.OK
        fake.legacy_copy_write.return_value = os_mac.FAILED
        with mock.patch.object(keychain.os_select, "current", return_value=fake):
            self.assertFalse(keychain.write_secret(TOKEN, b"x", runner=recorder(Proc(0))))
        fake.legacy_copy_write.return_value = os_mac.OK
        with mock.patch.object(keychain.os_select, "current", return_value=fake):
            self.assertTrue(keychain.write_secret(TOKEN, b"x", runner=recorder(Proc(0))))


if __name__ == "__main__":
    unittest.main()
