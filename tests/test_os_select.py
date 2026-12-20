"""选系统模块，以及 server 接线以后 Mac 上的旧值：数据目录、库、kiro-cli 位置。

LoadTests 用假 import_module；ServerWiringTests 直接看 server 里定下来的常量；
FindKiroCliTests 在临时目录里造一个真的可执行文件。
"""
from __future__ import annotations

import os
import sys
import tempfile
import types
import unittest
from unittest import mock

import _support

import os_mac
import os_select
import server


class LoadTests(unittest.TestCase):
    def test_darwin_gives_os_mac(self):
        self.assertEqual(os_select.load("darwin"), (os_mac, "ok"))

    def test_a_missing_module_is_unsupported(self):
        for platform, name in (("linux", "os_linux"), ("win32", "os_windows"),
                               ("linux2", "os_linux")):
            with mock.patch.object(os_select.importlib, "import_module",
                                   side_effect=ModuleNotFoundError(name=name)) as fake:
                got = os_select.load(platform)
            self.assertEqual(got, (None, "unsupported"), platform)
            self.assertEqual(fake.call_args[0], (name,), platform)

    def test_an_unknown_platform_is_not_imported(self):
        with mock.patch.object(os_select.importlib, "import_module") as fake:
            self.assertEqual(os_select.load("freebsd"), (None, "unsupported"))
        self.assertEqual(fake.call_count, 0)

    def test_a_module_that_needs_a_missing_package_raises(self):
        with mock.patch.object(os_select.importlib, "import_module",
                               side_effect=ModuleNotFoundError(name="secretstorage")):
            with self.assertRaises(ModuleNotFoundError):
                os_select.load("linux")

    def test_a_plain_import_error_raises(self):
        with mock.patch.object(os_select.importlib, "import_module",
                               side_effect=ImportError("x", name="somethingelse")):
            with self.assertRaises(ImportError):
                os_select.load("linux")


def fake_module(**funcs):
    """造一个只有几个函数的假系统模块。"""
    mod = types.ModuleType("os_fake")
    for name, func in funcs.items():
        setattr(mod, name, func)
    return mod


class ServerWiringTests(unittest.TestCase):
    def test_unsupported_falls_back_to_os_mac(self):
        with mock.patch.object(server.os_select, "load", return_value=(None, "unsupported")):
            self.assertIs(server._os_module(), os_mac)

    def test_a_selected_module_is_used(self):
        fake = fake_module()
        with mock.patch.object(server.os_select, "load", return_value=(fake, "ok")):
            self.assertIs(server._os_module(), fake)

    @unittest.skipUnless(sys.platform == "darwin", "Mac 路径的断言，只在 Mac 上有意义")
    def test_the_mac_paths_are_the_old_ones(self):
        want = os.path.join(_support.PROCESS_TMP_HOME, "Library", "Application Support",
                            "kiro-cli")
        self.assertEqual(server.APP_SUPPORT, want)
        self.assertEqual(server.DB, os.path.join(want, "data.sqlite3"))

    def test_the_cli_location_falls_back_to_the_name(self):
        with mock.patch.object(server, "OS", fake_module(find_kiro_cli=lambda **kw: None)):
            self.assertEqual(server._kiro_cli(), "kiro-cli")
        with mock.patch.object(server, "OS",
                               fake_module(find_kiro_cli=lambda **kw: "/x/kiro-cli")):
            self.assertEqual(server._kiro_cli(), "/x/kiro-cli")


class FindKiroCliTests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "Windows has no executable permission bit")
    def test_the_home_candidate_needs_the_exec_bit(self):
        home = tempfile.mkdtemp(prefix="sk-os-home-")
        self.addCleanup(_rmtree, home)
        os.makedirs(os.path.join(home, ".local", "bin"))
        cli = os.path.join(home, ".local", "bin", "kiro-cli")
        with open(cli, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\n")
        os.chmod(cli, 0o755)
        self.assertEqual(os_mac.find_kiro_cli(home=home, which=lambda n: None), cli)
        os.chmod(cli, 0o644)
        self.assertNotEqual(os_mac.find_kiro_cli(home=home, which=lambda n: None), cli)


def _rmtree(path):
    import shutil
    shutil.rmtree(path, ignore_errors=True)