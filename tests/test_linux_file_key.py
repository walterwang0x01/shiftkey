"""Linux 没有钥匙环时的本机密钥文件：读、建、cli 的 file-key 命令。

全部用临时 HOME 和假的 secret service，不碰真钥匙串，不起进程。
"""
from __future__ import annotations

import os
import unittest
from unittest import mock

import _support
from _support import TempCase

import cli
import os_linux

KEY = "ab" * 32


def no_keyring(op, value=None):
    raise ConnectionError("no secret service")


def has_keyring(op, value=None):
    return None

def setUpModule():
    if os.name == "nt":
        raise unittest.SkipTest("Linux-only file key with POSIX permission bits")


class FileKeyReadTests(TempCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(os_linux, "_secret_service", no_keyring)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.path = os_linux.key_file_path(self.tmp)

    def put(self, text, mode=0o600):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w") as f:
            f.write(text)
        os.chmod(self.path, mode)

    def test_no_file_keeps_the_old_answer(self):
        self.assertEqual(os_linux.backup_key_read(home=self.tmp), (None, os_linux.NO_KEYRING, None))

    def test_good_file_is_read(self):
        self.put(KEY + "\n")
        self.assertEqual(os_linux.backup_key_read(home=self.tmp), (KEY, os_linux.OK, None))

    def test_wide_permissions_are_refused(self):
        self.put(KEY + "\n", 0o644)
        self.assertEqual(os_linux.backup_key_read(home=self.tmp), (None, os_linux.UNAVAILABLE, None))

    def test_bad_content_is_refused(self):
        for text in ("zz" * 32, "ab" * 31, ""):
            self.put(text)
            self.assertEqual(os_linux.backup_key_read(home=self.tmp),
                             (None, os_linux.UNAVAILABLE, None), text)

    def test_file_is_ignored_when_a_keyring_exists(self):
        self.put(KEY + "\n")
        with mock.patch.object(os_linux, "_secret_service", has_keyring):
            self.assertEqual(os_linux.backup_key_read(home=self.tmp),
                             (None, os_linux.NOT_FOUND, None))

    def test_write_never_creates_the_file(self):
        self.assertEqual(os_linux.backup_key_write(KEY, home=self.tmp), (os_linux.NO_KEYRING, None))
        self.assertFalse(os.path.exists(self.path))


class FileKeyCliTests(TempCase):
    def setUp(self):
        super().setUp()
        for target, name, value in ((cli, "_os", lambda: os_linux),
                                    (os_linux, "_secret_service", no_keyring)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.path = os_linux.key_file_path()

    def run_cli(self, *argv):
        lines = []
        return cli.run(list(argv), out=lines.append), lines

    def test_enable_creates_a_0600_file_and_status_never_prints_the_key(self):
        code, lines = self.run_cli("file-key", "enable")
        self.assertEqual(code, 0, lines)
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        with open(self.path) as f:
            key = f.read().strip()
        self.assertEqual(len(key), 64)
        code, lines = self.run_cli("file-key", "status")
        self.assertEqual(code, 0, lines)
        self.assertIn("600", "\n".join(lines))
        self.assertNotIn(key, "\n".join(lines))
        self.assertEqual(os_linux.backup_key_read()[0], key)

    def test_enable_does_not_overwrite(self):
        self.run_cli("file-key", "enable")
        with open(self.path) as f:
            before = f.read()
        code, lines = self.run_cli("file-key", "enable")
        self.assertEqual(code, 1, lines)
        with open(self.path) as f:
            self.assertEqual(f.read(), before)

    def test_enable_refuses_when_a_keyring_exists(self):
        with mock.patch.object(os_linux, "_secret_service", has_keyring):
            code, lines = self.run_cli("file-key", "enable")
        self.assertEqual(code, 1, lines)
        self.assertFalse(os.path.exists(self.path))

    def test_status_with_nothing_says_none(self):
        code, lines = self.run_cli("file-key", "status")
        self.assertEqual(code, 0, lines)
        self.assertFalse(os.path.exists(self.path))

    def test_bad_usage_is_exit_2(self):
        self.assertEqual(self.run_cli("file-key")[0], 2)
        self.assertEqual(self.run_cli("file-key", "drop")[0], 2)

    def test_not_linux_fails(self):
        with mock.patch.object(cli, "_os", lambda: object()):
            code, lines = self.run_cli("file-key", "enable")
        self.assertEqual(code, 1, lines)


if __name__ == "__main__":
    unittest.main()
