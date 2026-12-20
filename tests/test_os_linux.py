"""os_linux 的测试：路径、kiro-cli 位置、加账号用的环境。

全用假的：不碰真文件系统，不起真进程，不联网。
"""
from __future__ import annotations

import copy
import os
import subprocess
import tempfile
import unittest
from unittest import mock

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


class RunSpawnTests(unittest.TestCase):
    def test_run_uses_runner_args_and_timeout(self):
        seen = []

        def runner(args, timeout):
            seen.append((list(args), timeout))
            return "R"

        got = call(self, real("_run"), ["a", "b"], runner, 7)
        self.assertEqual(got, "R")
        self.assertEqual(seen, [(["a", "b"], 7)])

    def test_run_without_runner_calls_subprocess_run(self):
        with mock.patch.object(os_linux.subprocess, "run", return_value="X") as fake:
            got = call(self, real("_run"), ["a"], None, 7)
        self.assertEqual(got, "X")
        self.assertEqual(fake.call_args, mock.call(["a"], capture_output=True, timeout=7))

    def test_spawn_uses_runner_with_zero_timeout(self):
        seen = []

        def runner(args, timeout):
            seen.append((list(args), timeout))
            return "S"

        got = call(self, real("_spawn"), ["b"], runner)
        self.assertEqual(got, "S")
        self.assertEqual(seen, [(["b"], 0)])

    def test_spawn_without_runner_calls_popen_with_devnull(self):
        with mock.patch.object(os_linux.subprocess, "Popen", return_value="P") as fake:
            got = call(self, real("_spawn"), ["b"], None)
        self.assertEqual(got, "P")
        self.assertEqual(fake.call_args, mock.call(["b"], stdin=subprocess.DEVNULL,
                                                   stdout=subprocess.DEVNULL,
                                                   stderr=subprocess.DEVNULL))


class DataDirTests(unittest.TestCase):
    def test_kiro_data_dir_branches(self):
        rows = [
            ("no_xdg", {}, "/h", "/h/.local/share/kiro-cli"),
            ("empty_xdg", {"XDG_DATA_HOME": ""}, "/h", "/h/.local/share/kiro-cli"),
            ("relative_xdg", {"XDG_DATA_HOME": "rel/dir"}, "/h", "/h/.local/share/kiro-cli"),
            ("absolute_xdg", {"XDG_DATA_HOME": "/x"}, "/h", "/x/kiro-cli"),
            ("absolute_xdg_trailing_slash", {"XDG_DATA_HOME": "/x/"}, "/h", "/x/kiro-cli"),
            ("home_given", {"XDG_DATA_HOME": "/x"}, "/h", "/x/kiro-cli"),
        ]
        for name, env, home, want in rows:
            with self.subTest(name):
                self.assertEqual(call(self, os_linux.kiro_data_dir, env=env, home=home), want)

    def test_home_given_is_used(self):
        got = call(self, os_linux.kiro_data_dir, env={}, home="/h")
        self.assertEqual(got, "/h/.local/share/kiro-cli")

    def test_env_given_does_not_read_os_environ(self):
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": "/leak"}, clear=True):
            got = call(self, os_linux.kiro_data_dir, env={}, home="/h")
        self.assertEqual(got, "/h/.local/share/kiro-cli")
        self.assertNotIn("/leak", got)

    def test_env_none_reads_os_environ(self):
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": "/fromenv"}, clear=True):
            got = call(self, os_linux.kiro_data_dir, home="/h")
        self.assertEqual(got, "/fromenv/kiro-cli")

    def test_home_none_uses_expanduser(self):
        with mock.patch.dict(os.environ, {"HOME": "/h2"}, clear=True):
            got = call(self, os_linux.kiro_data_dir, env={})
        self.assertEqual(got, "/h2/.local/share/kiro-cli")


class DbPathTests(unittest.TestCase):
    def test_kiro_db_path_branches(self):
        rows = [
            ("default", {}, "/h", "/h/.local/share/kiro-cli/data.sqlite3"),
            ("xdg", {"XDG_DATA_HOME": "/x"}, "/h", "/x/kiro-cli/data.sqlite3"),
        ]
        for name, env, home, want in rows:
            with self.subTest(name):
                self.assertEqual(call(self, os_linux.kiro_db_path, env=env, home=home), want)


class FindCliTests(unittest.TestCase):
    def test_which_result_wins_without_isfile(self):
        def boom(path):
            raise AssertionError("which 有结果时不该问 isfile")

        got = call(self, os_linux.find_kiro_cli, env={}, home="/h",
                   which=lambda n: "/w/kiro-cli", isfile=boom)
        self.assertEqual(got, "/w/kiro-cli")

    def test_first_candidate_wins(self):
        got = call(self, os_linux.find_kiro_cli, env={}, home="/h", which=lambda n: None,
                   isfile=lambda p: True)
        self.assertEqual(got, "/h/.local/bin/kiro-cli")

    def test_only_usr_local_exists(self):
        got = call(self, os_linux.find_kiro_cli, env={}, home="/h", which=lambda n: None,
                   isfile=lambda p: p == "/usr/local/bin/kiro-cli")
        self.assertEqual(got, "/usr/local/bin/kiro-cli")

    def test_none_when_nothing_found(self):
        got = call(self, os_linux.find_kiro_cli, env={}, home="/h", which=lambda n: None,
                   isfile=lambda p: False)
        self.assertIsNone(got)

    def test_which_called_once_with_name(self):
        seen = []

        def which(name):
            seen.append(name)
            return None

        call(self, os_linux.find_kiro_cli, env={}, home="/h", which=which,
             isfile=lambda p: False)
        self.assertEqual(seen, ["kiro-cli"])

    def test_which_none_uses_shutil_which(self):
        with mock.patch.object(os_linux.shutil, "which", return_value="/x/kiro-cli"):
            got = call(self, os_linux.find_kiro_cli, env={}, home="/h")
        self.assertEqual(got, "/x/kiro-cli")

    def test_isfile_none_accepts_executable(self):
        with tempfile.TemporaryDirectory(prefix="shiftkey-oslinux-") as d:
            path = os.path.join(d, ".local", "bin", "kiro-cli")
            os.makedirs(os.path.dirname(path))
            with open(path, "w", encoding="utf-8") as f:
                f.write("x")
            os.chmod(path, 0o755)
            got = call(self, os_linux.find_kiro_cli, env={}, home=d, which=lambda n: None)
        self.assertEqual(got, path)

    def test_isfile_none_rejects_not_executable(self):
        with tempfile.TemporaryDirectory(prefix="shiftkey-oslinux-") as d:
            path = os.path.join(d, ".local", "bin", "kiro-cli")
            os.makedirs(os.path.dirname(path))
            with open(path, "w", encoding="utf-8") as f:
                f.write("x")
            os.chmod(path, 0o644)
            got = call(self, os_linux.find_kiro_cli, env={}, home=d, which=lambda n: None)
        self.assertNotEqual(got, path)

    def test_isfile_none_rejects_directory(self):
        with tempfile.TemporaryDirectory(prefix="shiftkey-oslinux-") as d:
            path = os.path.join(d, ".local", "bin", "kiro-cli")
            os.makedirs(path)
            got = call(self, os_linux.find_kiro_cli, env={}, home=d, which=lambda n: None)
        self.assertNotEqual(got, path)


class StagedTests(unittest.TestCase):
    def test_staged_env_rewrites_keys(self):
        env = {"PATH": "p", "KEEP": "1", "XDG_DATA_HOME": "/real/x"}
        before = copy.deepcopy(env)
        got = call(self, os_linux.staged_env, "/s", env)
        self.assertEqual(got.get("HOME"), "/s")
        self.assertEqual(got.get("XDG_DATA_HOME"), "/s/.local/share")
        self.assertEqual((got.get("PATH"), got.get("KEEP")), ("p", "1"))
        self.assertEqual(env, before)
        self.assertIsNot(got, env)

    def test_staged_env_none_uses_os_environ_without_writing_it(self):
        with mock.patch.dict(os.environ, {"SK_MARK": "1"}, clear=True):
            got = call(self, os_linux.staged_env, "/s")
            self.assertEqual(got.get("SK_MARK"), "1")
            self.assertNotIn("XDG_DATA_HOME", os.environ)
            self.assertEqual(os.environ.get("HOME"), None)
        self.assertEqual(got.get("HOME"), "/s")
        self.assertEqual(got.get("XDG_DATA_HOME"), "/s/.local/share")

    def test_staged_db_path(self):
        self.assertEqual(call(self, os_linux.staged_db_path, "/s"),
                         "/s/.local/share/kiro-cli/data.sqlite3")


class ModuleStubTests(unittest.TestCase):
    def test_no_process_stub_is_installed(self):
        self.assertIs(subprocess.run, _no_process)
        self.assertIs(subprocess.Popen, _no_process)
        exc = raised(_no_process, ["/nonexistent/sk-x"])
        self.assertIsInstance(exc, AssertionError)
        self.assertEqual(str(exc), "真的起进程了")


if __name__ == "__main__":
    unittest.main()
