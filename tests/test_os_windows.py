"""os_windows 的路径、kiro-cli 位置和两个起进程的帮手。"""
from __future__ import annotations

import ntpath
import os
import subprocess
import tempfile
import unittest
from unittest import mock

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


HOME = r"C:\Users\u"
PF_CLI = r"C:\Program Files\Kiro-Cli\kiro-cli.exe"
L_CLI = r"D:\L\Kiro-Cli\kiro-cli.exe"


class RunSpawnTests(unittest.TestCase):
    def test_run_passes_args_and_timeout_to_runner(self):
        calls = []

        def runner(args, timeout):
            calls.append((args, timeout))
            return "R"

        self.assertEqual(call(self, real("_run"), ["a", "b"], runner, 7), "R")
        self.assertEqual(calls, [(["a", "b"], 7)])

    def test_run_without_runner_uses_subprocess_run(self):
        with mock.patch.object(os_windows.subprocess, "run", return_value="X") as fake:
            got = call(self, real("_run"), ["a"], None, 7)
        self.assertEqual(got, "X")
        fake.assert_called_once_with(["a"], capture_output=True, timeout=7,
                                     stdin=subprocess.DEVNULL,
                                     creationflags=0x08000000)

    def test_spawn_passes_args_and_zero_to_runner(self):
        calls = []

        def runner(args, timeout):
            calls.append((args, timeout))
            return "S"

        self.assertEqual(call(self, real("_spawn"), ["b"], runner), "S")
        self.assertEqual(calls, [(["b"], 0)])

    def test_spawn_without_runner_uses_popen_with_devnull(self):
        with mock.patch.object(os_windows.subprocess, "Popen", return_value="P") as fake:
            got = call(self, real("_spawn"), ["b"], None)
        self.assertEqual(got, "P")
        fake.assert_called_once_with(["b"], stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)


class KiroDataDirTests(unittest.TestCase):
    def test_kiro_data_dir_table(self):
        rows = [
            ("not set", {}, HOME, r"C:\Users\u\AppData\Local\kiro-cli"),
            ("empty string", {"LOCALAPPDATA": ""}, HOME, r"C:\Users\u\AppData\Local\kiro-cli"),
            ("absolute", {"LOCALAPPDATA": r"D:\L"}, HOME, r"D:\L\kiro-cli"),
            ("trailing backslash", {"LOCALAPPDATA": "D:\\L\\"}, HOME, r"D:\L\kiro-cli"),
            ("mixed case key", {"LocalAppData": r"D:\L"}, HOME, r"D:\L\kiro-cli"),
            ("lower case key", {"localappdata": r"D:\L"}, HOME, r"D:\L\kiro-cli"),
        ]
        for name, env, home, want in rows:
            with self.subTest(name):
                self.assertEqual(call(self, os_windows.kiro_data_dir, env=env, home=home), want)

    def test_kiro_data_dir_env_given_does_not_read_environ(self):
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": r"C:\leak"}, clear=True):
            got = call(self, os_windows.kiro_data_dir, env={}, home=HOME)
        self.assertNotIn("leak", got)
        self.assertEqual(got, r"C:\Users\u\AppData\Local\kiro-cli")

    def test_kiro_data_dir_env_none_uses_environ(self):
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": r"D:\E"}, clear=True):
            got = call(self, os_windows.kiro_data_dir, env=None, home=HOME)
        self.assertEqual(got, r"D:\E\kiro-cli")

    def test_kiro_data_dir_home_none_uses_expanduser(self):
        fake_home = r"C:\Users\h2"
        with mock.patch.dict(os.environ, {"HOME": fake_home, "USERPROFILE": fake_home},
                             clear=True):
            got = call(self, os_windows.kiro_data_dir, env={}, home=None)
            want = ntpath.join(os.path.expanduser("~"), "AppData", "Local", "kiro-cli")
        self.assertEqual(got, want)


class KiroDbPathTests(unittest.TestCase):
    def test_kiro_db_path_table(self):
        rows = [
            ("default", {}, r"C:\Users\u\AppData\Local\kiro-cli\data.sqlite3"),
            ("localappdata", {"LOCALAPPDATA": r"D:\L"}, r"D:\L\kiro-cli\data.sqlite3"),
        ]
        for name, env, want in rows:
            with self.subTest(name):
                self.assertEqual(call(self, os_windows.kiro_db_path, env=env, home=HOME), want)


class FindKiroCliTests(unittest.TestCase):
    def test_which_result_returned_without_isfile(self):
        def never_isfile(path):
            raise AssertionError("which 有结果时不该问 isfile")

        got = call(self, os_windows.find_kiro_cli, env={"LOCALAPPDATA": r"D:\L"}, home=HOME,
                   which=lambda n: r"C:\x\kiro-cli.exe", isfile=never_isfile)
        self.assertEqual(got, r"C:\x\kiro-cli.exe")

    def test_both_candidates_exist_first_wins(self):
        got = call(self, os_windows.find_kiro_cli, env={"LOCALAPPDATA": r"D:\L"}, home=HOME,
                   which=lambda n: None, isfile=lambda p: p in (L_CLI, PF_CLI))
        self.assertEqual(got, L_CLI)

    def test_only_program_files_candidate_exists(self):
        got = call(self, os_windows.find_kiro_cli, env={"LOCALAPPDATA": r"D:\L"}, home=HOME,
                   which=lambda n: None, isfile=lambda p: p == PF_CLI)
        self.assertEqual(got, PF_CLI)

    def test_mixed_case_env_key_still_first_candidate(self):
        got = call(self, os_windows.find_kiro_cli, env={"LocalAppData": r"D:\L"}, home=HOME,
                   which=lambda n: None, isfile=lambda p: p in (L_CLI, PF_CLI))
        self.assertEqual(got, L_CLI)

    def test_nothing_found_returns_none(self):
        got = call(self, os_windows.find_kiro_cli, env={"LOCALAPPDATA": r"D:\L"}, home=HOME,
                   which=lambda n: None, isfile=lambda p: False)
        self.assertIsNone(got)

    def test_asked_paths_when_localappdata_missing(self):
        asked = []
        call(self, os_windows.find_kiro_cli, env={}, home=HOME, which=lambda n: None,
             isfile=lambda p: asked.append(p) or False)
        self.assertEqual(asked, [PF_CLI])

    def test_asked_paths_when_localappdata_empty(self):
        asked = []
        call(self, os_windows.find_kiro_cli, env={"LOCALAPPDATA": ""}, home=HOME,
             which=lambda n: None, isfile=lambda p: asked.append(p) or False)
        self.assertEqual(asked, [PF_CLI])

    def test_which_called_once_with_name(self):
        seen = []
        call(self, os_windows.find_kiro_cli, env={}, home=HOME,
             which=lambda n: seen.append(n) or None, isfile=lambda p: False)
        self.assertEqual(seen, ["kiro-cli"])

    def test_which_none_uses_shutil_which(self):
        with mock.patch.object(os_windows.shutil, "which", return_value=r"C:\x\kiro-cli.exe"):
            got = call(self, os_windows.find_kiro_cli, env={}, home=HOME, isfile=lambda p: False)
        self.assertEqual(got, r"C:\x\kiro-cli.exe")

    def test_isfile_none_uses_module_helper(self):
        with mock.patch.object(os_windows, "_is_file", side_effect=lambda p: True):
            got = call(self, os_windows.find_kiro_cli, env={"LOCALAPPDATA": r"D:\L"},
                       home=HOME, which=lambda n: None)
        self.assertEqual(got, L_CLI)


class IsFileTests(unittest.TestCase):
    def test_is_file_table(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "f")
            with open(path, "w", encoding="utf-8") as f:
                f.write("x")
            rows = [
                ("real file", path, True),
                ("directory", d, False),
                ("missing", os.path.join(d, "nope"), False),
            ]
            for name, given, want in rows:
                with self.subTest(name):
                    self.assertEqual(call(self, os_windows._is_file, given), want)


class GuardTests(unittest.TestCase):
    def test_module_guard_installed(self):
        self.assertIs(subprocess.run, _no_process)
        self.assertIs(subprocess.Popen, _no_process)
        self.assertIsInstance(raised(_no_process, ["/nonexistent/sk-x"]), AssertionError)


if __name__ == "__main__":
    unittest.main()
