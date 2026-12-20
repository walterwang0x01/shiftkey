"""文件替换和权限（约定 4.8、4.9）：Mac 上只试一次、chmod 失败吞掉、权限位检查有意义。

os_mac 的部分用真临时目录；接线部分用假模块，看参数是不是原样传下去。
"""
from __future__ import annotations

import os
import stat
import tempfile
import types
import unittest
from unittest import mock

import _support  # noqa: F401  把 backend 加进 sys.path，并装好守门

import account_store
import backup_files
import diagnose
import os_mac


def mode_of(path):
    return stat.S_IMODE(os.stat(path).st_mode)


class ConstantTests(unittest.TestCase):
    def test_the_mac_uses_a_pty_and_checks_the_mode_bits(self):
        self.assertEqual(os_mac.profile_select_mode(), os_mac.PICK_PTY)
        self.assertIs(os_mac.mode_check_applies(), True)


class ReplaceFileTests(_support.TempCase):
    def test_the_new_content_wins(self):
        src = os.path.join(self.tmp, "src")
        dst = os.path.join(self.tmp, "dst")
        with open(src, "w", encoding="utf-8") as f:
            f.write("new")
        with open(dst, "w", encoding="utf-8") as f:
            f.write("old")

        os_mac.replace_file(src, dst)

        with open(dst, encoding="utf-8") as f:
            self.assertEqual(f.read(), "new")
        self.assertFalse(os.path.exists(src))

    def test_it_tries_exactly_once(self):
        slept = []
        with mock.patch.object(os_mac.os, "replace",
                               side_effect=PermissionError("busy")) as replace:
            with self.assertRaises(PermissionError):
                os_mac.replace_file("a", "b", sleep=slept.append)
        self.assertEqual(replace.call_count, 1, "Mac 只试一次，不重试")
        self.assertEqual(slept, [])


class ChmodPrivateTests(_support.TempCase):
    def test_it_sets_the_mode(self):
        path = os.path.join(self.tmp, "f")
        with open(path, "w", encoding="utf-8") as f:
            f.write("x")
        os.chmod(path, 0o644)

        os_mac.chmod_private(path, 0o600)

        if os.name != "nt":
                self.assertEqual(mode_of(path), 0o600)

    def test_a_missing_path_never_raises(self):
        try:
            os_mac.chmod_private(os.path.join(self.tmp, "nope"), 0o600)
        except Exception as exc:            # noqa: BLE001
            self.fail(str(exc))

    def test_a_chmod_that_fails_never_raises(self):
        try:
            with mock.patch.object(os_mac.os, "chmod", side_effect=OSError("x")):
                os_mac.chmod_private("whatever", 0o600)
        except Exception as exc:            # noqa: BLE001
            self.fail(str(exc))


class StoreWiringTests(_support.TempCase):
    def test_the_file_comes_out_private(self):
        path = os.path.join(self.tmp, "f.json")
        account_store._replace_file(path, "x")
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), "x")
        if os.name != "nt":
                self.assertEqual(mode_of(path), 0o600)

    def test_a_chmod_that_fails_still_writes_the_file(self):
        path = os.path.join(self.tmp, "f.json")
        with mock.patch.object(os_mac.os, "chmod", side_effect=OSError("x")):
            account_store._replace_file(path, "x")
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), "x")
        if os.name != "nt":
                self.assertEqual(mode_of(path), 0o600, "mkstemp 建的就是 0600")

    def test_both_steps_go_through_the_selected_module(self):
        fake = mock.Mock()
        path = os.path.join(self.tmp, "f.json")

        with mock.patch.object(account_store.os_select, "current", return_value=fake):
            account_store._replace_file(path, "x")

        self.assertTrue(fake.chmod_private.called, "chmod_private 一次都没被调")
        self.assertTrue(fake.replace_file.called, "replace_file 一次都没被调")
        chmod_args = fake.chmod_private.call_args[0]
        replace_args = fake.replace_file.call_args[0]
        self.assertEqual(chmod_args[1], 0o600)
        self.assertEqual(chmod_args[0], replace_args[0], "改权限和换文件是同一个临时文件")
        self.assertEqual(replace_args[1], path)

    def test_a_replace_that_fails_cleans_up_and_raises(self):
        fake = mock.Mock()
        fake.replace_file.side_effect = OSError("x")
        path = os.path.join(self.tmp, "f.json")

        with mock.patch.object(account_store.os_select, "current", return_value=fake):
            with self.assertRaises(OSError):
                account_store._replace_file(path, "x")

        self.assertEqual([n for n in os.listdir(self.tmp) if n.startswith(".kf-")], [])
        self.assertFalse(os.path.exists(path))


class BackupWiringTests(_support.TempCase):
    def setUp(self):
        super().setUp()
        self.store = types.SimpleNamespace(root=self.tmp, keychain_runner=None)

    def test_the_backup_file_comes_out_private(self):
        with mock.patch.object(backup_files, "_backup_key", return_value=(None, "ok")):
            self.assertTrue(backup_files._write_backup_file(
                self.store, self.tmp, "whoami.json", "hi"))
        path = os.path.join(self.tmp, "whoami.json")
        if os.name != "nt":
                self.assertEqual(mode_of(path), 0o600)

    def test_a_replace_that_fails_cleans_up_and_raises(self):
        fake = mock.Mock()
        fake.replace_file.side_effect = OSError("x")
        with mock.patch.object(backup_files, "_backup_key", return_value=(None, "ok")):
            with mock.patch.object(backup_files.os_select, "current", return_value=fake):
                with self.assertRaises(OSError):
                    backup_files._write_backup_file(self.store, self.tmp, "whoami.json", "hi")
        self.assertEqual([n for n in os.listdir(self.tmp) if n.startswith(".bk-")], [])


class DiagnoseTests(_support.TempCase):
    def test_a_loose_dir_is_a_problem_on_the_mac(self):
        root = os.path.join(self.tmp, "d")
        os.makedirs(root)
        os.chmod(root, 0o755)

        item = diagnose.check_permissions(root=root)

        self.assertEqual(item["status"], "problem")

    def test_a_system_where_the_mode_bits_do_not_matter_says_ok(self):
        root = os.path.join(self.tmp, "d")
        os.makedirs(root)
        os.chmod(root, 0o755)
        fake = mock.Mock()
        fake.mode_check_applies.return_value = False

        with mock.patch.object(diagnose.os_select, "current", return_value=fake):
            item = diagnose.check_permissions(root=root)

        self.assertEqual(item["status"], "ok")


if __name__ == "__main__":
    unittest.main()
