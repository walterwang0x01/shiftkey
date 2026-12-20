"""导出小脚本在 Linux、Windows 上的位置、提示文字和写文件标志（纯函数，不起进程）。

脚本按路径加载。这个文件的 setUpModule 把 subprocess.run / subprocess.Popen 换成一调用
就报错的假函数，所以这里不许造真数据库（make_db 会起 sqlite3 进程）；要跑假 kiro-cli
的往返测试在 test_export_login_xos_roundtrip.py。
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
import warnings
from unittest import mock

import _support  # noqa: F401  把 backend 加进 sys.path，并装好守门

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPT = os.path.join(ROOT, "extras", "shiftkey_export_login.py")

# Mac 的英文提示原文：从 BASE 版脚本（055c902 的 extras/shiftkey_export_login.py）里
# 原样抄下来，钉住「Mac 上的提示一个字都不许变」。这个文件 import 时只做赋值。
MAC_EN_TEXTS = {
    "venv_command": "/usr/bin/python3 -m venv ~/shiftkey-export-venv && "
                    "~/shiftkey-export-venv/bin/pip install --only-binary=:all: "
                    "cryptography=={version} && "
                    "~/shiftkey-export-venv/bin/python shiftkey_export_login.py",
    "python_too_old": "This needs Python 3.9 or newer. Install it from python.org, or run "
                      "\"brew install python\", then run this script again.",
    "no_login": "This Mac has no kiro-cli login: {path} does not exist. This needs a kiro-cli "
                "version that keeps the login in that database; it was not checked which "
                "version that started.",
    "no_login_rows": "The kiro-cli database holds no saved login. Sign in with kiro-cli on "
                     "this Mac first.",
    "no_region": "Pick a Kiro region on that Mac first: run \"kiro-cli profile\", choose a "
                 "region with the arrow keys and press return, then run this script again.",
    "no_token": "This login has no token. Sign in with kiro-cli on that Mac first.",
}

_REAL_RUN, _REAL_POPEN = subprocess.run, subprocess.Popen


def _no_process(*a, **k):
    raise AssertionError("真的起进程了")


def setUpModule():
    subprocess.run = _no_process
    subprocess.Popen = _no_process


def tearDownModule():
    subprocess.run = _REAL_RUN
    subprocess.Popen = _REAL_POPEN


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


def load_script():
    """按路径加载导出脚本；两个 kiro-cli 目录表都换成空，绝不找真的 kiro-cli。"""
    spec = importlib.util.spec_from_file_location("shiftkey_export_login_xos", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.SYSTEM_CLI_DIRS = ()
    module.LINUX_CLI_DIRS = ()
    return module


class GuardTest(unittest.TestCase):
    def test_module_guard_installed(self):
        """这个文件里真的起进程的入口都被换掉了。"""
        self.assertIs(subprocess.run, _no_process)
        self.assertIs(subprocess.Popen, _no_process)
        self.assertIsInstance(raised(_no_process, ["/nonexistent/sk-x"]), AssertionError)


class DataDirTest(unittest.TestCase):
    def setUp(self):
        self.module = load_script()

    def test_each_branch(self):
        """data_dir 每个分支一行：三个系统、每个环境变量分支。"""
        rows = [
            ("darwin 用 Library", "darwin", {}, "/h",
             "/h/Library/Application Support/kiro-cli"),
            ("linux 没有 XDG", "linux", {}, "/h", "/h/.local/share/kiro-cli"),
            ("linux XDG 是空串", "linux", {"XDG_DATA_HOME": ""}, "/h",
             "/h/.local/share/kiro-cli"),
            ("linux XDG 是相对路径", "linux", {"XDG_DATA_HOME": "rel"}, "/h",
             "/h/.local/share/kiro-cli"),
            ("linux XDG 是绝对路径", "linux", {"XDG_DATA_HOME": "/x/d"}, "/h",
             "/x/d/kiro-cli"),
            ("linux XDG 结尾有斜杠", "linux", {"XDG_DATA_HOME": "/x/d/"}, "/h",
             "/x/d/kiro-cli"),
            ("linux 不认小写的 xdg_data_home", "linux", {"xdg_data_home": "/x/d"}, "/h",
             "/h/.local/share/kiro-cli"),
            ("win32 没有 LOCALAPPDATA", "win32", {}, r"C:\Users\u",
             r"C:\Users\u\AppData\Local\kiro-cli"),
            ("win32 LOCALAPPDATA 是空串", "win32", {"LOCALAPPDATA": ""}, r"C:\Users\u",
             r"C:\Users\u\AppData\Local\kiro-cli"),
            ("win32 LOCALAPPDATA", "win32", {"LOCALAPPDATA": r"D:\L"}, r"C:\Users\u",
             r"D:\L\kiro-cli"),
            ("win32 LOCALAPPDATA 结尾有反斜杠", "win32", {"LOCALAPPDATA": "D:\\L\\"},
             r"C:\Users\u", r"D:\L\kiro-cli"),
            ("win32 键写成 LocalAppData", "win32", {"LocalAppData": r"D:\L"},
             r"C:\Users\u", r"D:\L\kiro-cli"),
            ("win32 键写成 localappdata", "win32", {"localappdata": r"D:\L"},
             r"C:\Users\u", r"D:\L\kiro-cli"),
        ]
        for name, platform, env, home, expected in rows:
            with self.subTest(name):
                self.assertEqual(call(self, self.module.data_dir, platform, env, home),
                                 expected)

    def test_env_dict_does_not_read_os_environ(self):
        """传了 env={} 就不许读 os.environ（linux、win32 各一行）。"""
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": r"C:\leak",
                                          "XDG_DATA_HOME": "/leak"}, clear=True):
            self.assertEqual(call(self, self.module.data_dir, "linux", {}, "/h"),
                             "/h/.local/share/kiro-cli")
            self.assertEqual(call(self, self.module.data_dir, "win32", {},
                                  r"C:\Users\u"),
                             r"C:\Users\u\AppData\Local\kiro-cli")

    def test_env_none_uses_os_environ(self):
        """env=None 时用 os.environ（linux、win32 各一行）。"""
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": "/x/d"}, clear=True):
            self.assertEqual(call(self, self.module.data_dir, "linux", None, "/h"),
                             "/x/d/kiro-cli")
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": r"D:\L"}, clear=True):
            self.assertEqual(call(self, self.module.data_dir, "win32", None,
                                  r"C:\Users\u"), r"D:\L\kiro-cli")

    @unittest.skipIf(os.name == "nt", "expects POSIX path joining")
    def test_home_none_uses_expanduser(self):
        """home=None 时用 os.path.expanduser("~")（linux 一行，期望值现算）。"""
        home = os.path.expanduser("~")
        self.assertEqual(call(self, self.module.data_dir, "linux", {}, None),
                         os.path.join(home, ".local", "share", "kiro-cli"))


class DatabasePathTest(unittest.TestCase):
    def setUp(self):
        self.module = load_script()

    def test_each_platform(self):
        """database_path 每个系统一行：data_dir 加 data.sqlite3，用对应系统的分隔符。"""
        rows = [
            ("darwin", "darwin", {}, "/h",
             "/h/Library/Application Support/kiro-cli/data.sqlite3"),
            ("linux", "linux", {}, "/h", "/h/.local/share/kiro-cli/data.sqlite3"),
            ("win32", "win32", {"LOCALAPPDATA": r"D:\L"}, r"C:\Users\u",
             r"D:\L\kiro-cli\data.sqlite3"),
        ]
        for name, platform, env, home, expected in rows:
            with self.subTest(name):
                self.assertEqual(call(self, self.module.database_path, platform, env, home),
                                 expected)

    @unittest.skipUnless(sys.platform == "darwin", "Mac 路径的断言，只在 Mac 上有意义")
    def test_no_arguments_is_the_mac_path(self):
        """不带参数调用就是 1.6.0 的 Mac 位置（这条在 Mac 上跑）。"""
        expected = os.path.join(os.path.expanduser("~"), "Library", "Application Support",
                                "kiro-cli", "data.sqlite3")
        self.assertEqual(call(self, self.module.database_path), expected)

    def test_win32_env_dict_does_not_read_os_environ(self):
        """win32 传 env={} 时不读 os.environ 里的 LOCALAPPDATA。"""
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": r"C:\leak"}, clear=True):
            got = call(self, self.module.database_path, "win32", {}, r"C:\Users\u")
        self.assertEqual(got, r"C:\Users\u\AppData\Local\kiro-cli\data.sqlite3")


class FindKiroCliTest(unittest.TestCase):
    def setUp(self):
        self.module = load_script()

    def find(self, *a, **k):
        return call(self, self.module.find_kiro_cli, *a, **k)

    def fail_from(self, *a, **k):
        """调一次，返回抛出的 _Fail（没抛就是 None）。"""
        return raised(self.module.find_kiro_cli, *a, **k)

    def test_which_wins_on_every_platform(self):
        """which 有结果就原样返回，isfile 一次都没被调用。"""
        def never(path):
            raise AssertionError("which 找到了就不该再看文件")

        for platform in ("darwin", "linux", "win32"):
            with self.subTest(platform):
                got = self.find(platform, {}, "/h", lambda name: "/from/path/kiro-cli", never)
                self.assertEqual(got, "/from/path/kiro-cli")

    def test_which_is_asked_once_by_name(self):
        """which 只被调用一次，参数是 "kiro-cli"。"""
        calls = []

        def which(name):
            calls.append(name)
            return None

        problem = self.fail_from("linux", {}, "/h", which, lambda path: False)
        self.assertIsInstance(problem, self.module._Fail)
        self.assertEqual(calls, ["kiro-cli"])

    def test_which_none_uses_shutil_which(self):
        """which=None 时用 shutil.which（三个系统各一行）。"""
        for platform in ("darwin", "linux", "win32"):
            with self.subTest(platform):
                with mock.patch.object(self.module.shutil, "which",
                                       return_value="/x/kiro-cli") as which:
                    got = self.find(platform, {}, "/h", None, lambda path: False)
                self.assertEqual(got, "/x/kiro-cli")
                which.assert_called_once_with("kiro-cli")

    def test_darwin_candidates(self):
        """darwin：~/.local/bin 先赢；只有系统目录里有就用它；都不在时报这两个位置。"""
        old = self.module.SYSTEM_CLI_DIRS
        self.module.SYSTEM_CLI_DIRS = ("/opt/a",)
        self.addCleanup(setattr, self.module, "SYSTEM_CLI_DIRS", old)
        home_cli = "/h/.local/bin/kiro-cli"
        system_cli = "/opt/a/kiro-cli"
        self.assertEqual(self.find("darwin", {}, "/h", lambda name: None,
                                   lambda path: path in (home_cli, system_cli)), home_cli)
        self.assertEqual(self.find("darwin", {}, "/h", lambda name: None,
                                   lambda path: path == system_cli), system_cli)
        problem = self.fail_from("darwin", {}, "/h", lambda name: None, lambda path: False)
        self.assertIsInstance(problem, self.module._Fail)
        self.assertEqual(problem.code, self.module.NO_CLI)
        self.assertEqual(problem.fields["places"], home_cli + ", " + system_cli)

    def test_linux_candidates(self):
        """linux：候选顺序 ~/.local/bin、/usr/local/bin；两个都在时第一个先赢。"""
        old = self.module.LINUX_CLI_DIRS
        self.module.LINUX_CLI_DIRS = ("/usr/local/bin",)
        self.addCleanup(setattr, self.module, "LINUX_CLI_DIRS", old)
        home_cli = "/h/.local/bin/kiro-cli"
        system_cli = "/usr/local/bin/kiro-cli"
        self.assertEqual(self.find("linux", {}, "/h", lambda name: None,
                                   lambda path: path in (home_cli, system_cli)), home_cli)
        self.assertEqual(self.find("linux", {}, "/h", lambda name: None,
                                   lambda path: path == system_cli), system_cli)
        problem = self.fail_from("linux", {}, "/h", lambda name: None, lambda path: False)
        self.assertIsInstance(problem, self.module._Fail)
        self.assertEqual(problem.code, self.module.NO_CLI)
        self.assertEqual(problem.fields["places"], home_cli + ", " + system_cli)

    def test_linux_does_not_use_homebrew(self):
        """linux 不认 /opt/homebrew/bin/kiro-cli（那是 Mac 的目录）。"""
        old = self.module.LINUX_CLI_DIRS
        self.module.LINUX_CLI_DIRS = ("/usr/local/bin",)
        self.addCleanup(setattr, self.module, "LINUX_CLI_DIRS", old)
        problem = self.fail_from("linux", {}, "/h", lambda name: None,
                                 lambda path: path == "/opt/homebrew/bin/kiro-cli")
        self.assertIsInstance(problem, self.module._Fail)
        self.assertEqual(problem.code, self.module.NO_CLI)

    def test_win32_candidates(self):
        """win32：LOCALAPPDATA 那个先赢；只有 Program Files 有就用它；都不在时报两个位置。"""
        local_cli = r"D:\L\Kiro-Cli\kiro-cli.exe"
        program_cli = r"C:\Program Files\Kiro-Cli\kiro-cli.exe"
        env = {"LOCALAPPDATA": r"D:\L"}
        self.assertEqual(self.find("win32", env, r"C:\Users\u", lambda name: None,
                                   lambda path: path in (local_cli, program_cli)), local_cli)
        self.assertEqual(self.find("win32", env, r"C:\Users\u", lambda name: None,
                                   lambda path: path == program_cli), program_cli)
        problem = self.fail_from("win32", env, r"C:\Users\u", lambda name: None,
                                 lambda path: False)
        self.assertIsInstance(problem, self.module._Fail)
        self.assertEqual(problem.code, self.module.NO_CLI)
        self.assertEqual(problem.fields["places"], local_cli + ", " + program_cli)

    def test_win32_env_name_case(self):
        """win32：环境变量名不分大小写，LocalAppData 也认（第一个候选还是 D:\\L 下那个）。"""
        asked = []

        def isfile(path):
            asked.append(path)
            return False

        problem = self.fail_from("win32", {"LocalAppData": r"D:\L"}, r"C:\Users\u",
                                 lambda name: None, isfile)
        self.assertIsInstance(problem, self.module._Fail)
        self.assertEqual(asked, [r"D:\L\Kiro-Cli\kiro-cli.exe",
                                 r"C:\Program Files\Kiro-Cli\kiro-cli.exe"])

    def test_win32_without_localappdata_asks_only_program_files(self):
        """win32：LOCALAPPDATA 没设、是空串时，只问 Program Files 那一个。"""
        for env in ({}, {"LOCALAPPDATA": ""}):
            with self.subTest(str(env)):
                asked = []

                def isfile(path):
                    asked.append(path)
                    return False

                problem = self.fail_from("win32", env, r"C:\Users\u", lambda name: None, isfile)
                self.assertIsInstance(problem, self.module._Fail)
                self.assertEqual(asked, [r"C:\Program Files\Kiro-Cli\kiro-cli.exe"])
                self.assertEqual(problem.fields["places"],
                                 r"C:\Program Files\Kiro-Cli\kiro-cli.exe")

    def test_win32_env_dict_does_not_read_os_environ(self):
        """win32：传 env={} 而 os.environ 里有 LOCALAPPDATA，也不许读它。"""
        asked = []

        def isfile(path):
            asked.append(path)
            return False

        with mock.patch.dict(os.environ, {"LOCALAPPDATA": r"D:\Real"}, clear=True):
            problem = self.fail_from("win32", {}, r"C:\Users\u", lambda name: None, isfile)
        self.assertIsInstance(problem, self.module._Fail)
        self.assertEqual(asked, [r"C:\Program Files\Kiro-Cli\kiro-cli.exe"])

    @unittest.skipIf(os.name == "nt", "Windows has no executable permission bit")
    def test_default_isfile_needs_execute_on_mac_and_linux(self):
        """darwin、linux 默认要「是文件而且能执行」：0o644 找不到，0o755 找到。"""
        home = tempfile.mkdtemp(prefix="shiftkey-xos-home-")
        self.addCleanup(shutil.rmtree, home, True)
        local = os.path.join(home, ".local", "bin")
        os.makedirs(local)
        cli = os.path.join(local, "kiro-cli")
        with open(cli, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\nexit 0\n")
        for platform in ("darwin", "linux"):
            with self.subTest(platform):
                os.chmod(cli, 0o644)
                problem = self.fail_from(platform, {}, home, lambda name: None, None)
                self.assertIsInstance(problem, self.module._Fail)
                self.assertEqual(problem.code, self.module.NO_CLI)
                os.chmod(cli, 0o755)
                self.assertEqual(self.find(platform, {}, home, lambda name: None, None), cli)

    def test_default_isfile_on_windows_only_checks_the_file(self):
        """win32 默认只看是不是文件，不查执行权限。"""
        with mock.patch.object(self.module.os.path, "isfile", return_value=True), \
                mock.patch.object(self.module.os, "access",
                                  side_effect=AssertionError("不该查执行权限")):
            got = self.find("win32", {"LOCALAPPDATA": r"D:\L"}, r"C:\Users\u",
                            lambda name: None, None)
        self.assertEqual(got, r"D:\L\Kiro-Cli\kiro-cli.exe")


class DbUriTest(unittest.TestCase):
    def setUp(self):
        self.module = load_script()

    def test_each_platform(self):
        """_db_uri 三个系统各一行（直接调函数，在这台 Mac 上跑）。"""
        rows = [
            ("darwin", "/Users/a b/Library/Application Support/kiro-cli/data.sqlite3",
             "file:/Users/a%20b/Library/Application%20Support/kiro-cli/data.sqlite3?mode=ro"),
            ("linux", "/home/u/.local/share/kiro-cli/data.sqlite3",
             "file:/home/u/.local/share/kiro-cli/data.sqlite3?mode=ro"),
            ("win32", r"C:\Users\u v\AppData\Local\kiro-cli\data.sqlite3",
             "file:///C:/Users/u%20v/AppData/Local/kiro-cli/data.sqlite3?mode=ro"),
        ]
        for platform, db_path, expected in rows:
            with self.subTest(platform):
                self.assertEqual(call(self, self.module._db_uri, db_path, platform), expected)

    def test_win32_uri_opens_real_database(self):
        """Windows 写法的数据库地址（file:///）真能被 sqlite3.connect 打开。"""
        tmpdir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmpdir, True)
        subdir = os.path.join(tmpdir, "a b#\u00fc")
        os.makedirs(subdir)
        db_path = os.path.join(subdir, "data.sqlite3")
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE auth_kv (key TEXT, value TEXT)")
        conn.execute("INSERT INTO auth_kv VALUES (?, ?)", ("k1", "v1"))
        conn.commit()
        conn.close()
        if os.name == "nt":
            uri_input = db_path
        else:
            uri_input = db_path.lstrip("/")
        uri = call(self, self.module._db_uri, uri_input, "win32")
        conn2 = None
        try:
            conn2 = sqlite3.connect(uri, uri=True)
            row = conn2.execute(
                "SELECT value FROM auth_kv WHERE key = ?", ("k1",)
            ).fetchone()
            self.assertEqual(row, ("v1",))
            conn2.close()
            conn2 = None
        except sqlite3.Error as exc:
            self.fail("sqlite3 无法打开 file:/// URI：" + str(exc))
        finally:
            if conn2 is not None:
                conn2.close()
        self.assertTrue(uri.startswith("file:///"), uri)
        self.assertNotIn(" ", uri)
        self.assertNotIn("#", uri)
        self.assertNotIn("\u00fc", uri)


class CheckEnvironmentTest(unittest.TestCase):
    def setUp(self):
        self.module = load_script()

    def check(self, platform, version=(3, 11, 0), has_crypto=True, lang="en"):
        """跑一次 check_environment，返回 (退出码, stderr 全文)。"""
        with mock.patch("sys.stderr") as err:
            code = call(self, self.module.check_environment, platform, version,
                        has_crypto, lang)
        return code, "".join(call[0][0] for call in err.write.call_args_list)

    def test_supported_systems_pass(self):
        """darwin、linux、win32 都返回 0，什么都不打印。"""
        for platform in ("darwin", "linux", "win32"):
            with self.subTest(platform):
                self.assertEqual(self.check(platform), (0, ""))

    def test_unsupported_systems(self):
        """freebsd、cygwin、空串都返回 NOT_MACOS，中英两份都写了三个系统名。"""
        for platform in ("freebsd", "cygwin", ""):
            for lang in ("en", "zh"):
                with self.subTest(repr(platform) + " " + lang):
                    code, written = self.check(platform, lang=lang)
                    self.assertEqual(code, self.module.NOT_MACOS)
                    self.assertIn(self.module.MESSAGES[lang]["not_macos"], written)
                    for word in ("macOS", "Linux", "Windows"):
                        self.assertIn(word, written)

    def test_unsupported_system_wins_over_python_version(self):
        """不支持的系统加 Python 3.8：还是 NOT_MACOS（系统检查在 Python 版本前面）。"""
        code, written = self.check("freebsd", version=(3, 8, 9))
        self.assertEqual(code, self.module.NOT_MACOS)
        self.assertIn(self.module.MESSAGES["en"]["not_macos"], written)

    def test_python_too_old_on_each_system(self):
        """三个系统 Python 3.8 都返回 NO_PYTHON，用各自的提示，不出现 pip install。"""
        for platform in ("darwin", "linux", "win32"):
            with self.subTest(platform):
                code, written = self.check(platform, version=(3, 8, 9))
                self.assertEqual(code, self.module.NO_PYTHON)
                key = call(self, self.module._message_key, "python_too_old", platform)
                self.assertIn(self.module.MESSAGES["en"][key], written)
                self.assertNotIn("pip install", written)

    def test_missing_cryptography_on_each_system(self):
        """三个系统没有 cryptography 都返回 NO_PYTHON，打印各自的 venv 命令和提示。"""
        version = self.module.PINNED_CRYPTOGRAPHY
        for platform in ("darwin", "linux", "win32"):
            with self.subTest(platform):
                code, written = self.check(platform, has_crypto=False)
                self.assertEqual(code, self.module.NO_PYTHON)
                venv_key = call(self, self.module._message_key, "venv_command", platform)
                hint_key = call(self, self.module._message_key, "command_hint", platform)
                venv = self.module.MESSAGES["en"][venv_key].format(version=version)
                self.assertIn(venv, written)
                self.assertIn(self.module.MESSAGES["en"]["uv_command"].format(version=version),
                              written)
                self.assertIn(self.module.MESSAGES["en"][hint_key], written)
                lines = [line for line in written.splitlines() if line == venv]
                self.assertEqual(len(lines), 1, written)
                self.assertIn("--only-binary=:all:", lines[0])

    def test_linux_hint_mentions_python3_venv(self):
        """linux 的提示里有 python3-venv 那一句；darwin、win32 没有。"""
        _, written = self.check("linux", has_crypto=False)
        self.assertIn("python3-venv", written)
        for platform in ("darwin", "win32"):
            with self.subTest(platform):
                _, written = self.check(platform, has_crypto=False)
                self.assertNotIn("python3-venv", written)


class MessageKeyTest(unittest.TestCase):
    def setUp(self):
        self.module = load_script()

    def key_for(self, key, platform):
        return call(self, self.module._message_key, key, platform)

    def test_each_branch(self):
        """_message_key 每个分支一行。"""
        rows = [
            ("darwin", "no_login", "no_login"),
            ("linux", "no_login", "no_login_other"),
            ("win32", "no_login", "no_login_other"),
            ("linux", "python_too_old", "python_too_old_linux"),
            ("win32", "python_too_old", "python_too_old_win32"),
            ("linux", "venv_command", "venv_command_linux"),
            ("win32", "venv_command", "venv_command_win32"),
            ("linux", "uv_command", "uv_command"),
            ("darwin", "command_hint", "command_hint"),
            ("linux", "command_hint", "command_hint_linux"),
            ("win32", "command_hint", "command_hint"),
        ]
        for platform, key, expected in rows:
            with self.subTest(platform + " " + key):
                self.assertEqual(self.key_for(key, platform), expected)

    def test_shared_other_keys(self):
        """no_token、no_region、no_login_rows 三个系统各一行。"""
        for key in ("no_token", "no_region", "no_login_rows"):
            self.assertEqual(self.key_for(key, "darwin"), key)
            for platform in ("linux", "win32"):
                self.assertEqual(self.key_for(key, platform), key + "_other")

    def test_no_new_key_is_left_unused(self):
        """新加的 _linux、_win32、_other 键都能被某个 _message_key 结果用到。"""
        suffixes = ("_linux", "_win32", "_other")
        base_keys = [key for key in self.module.MESSAGES["en"] if not key.endswith(suffixes)]
        used = set()
        for key in base_keys:
            for platform in ("darwin", "linux", "win32"):
                used.add(self.key_for(key, platform))
        new_keys = {key for key in self.module.MESSAGES["en"] if key.endswith(suffixes)}
        self.assertTrue(new_keys, "至少要有几个新键")
        self.assertEqual(sorted(new_keys - used), [])


class OutputFlagsTest(unittest.TestCase):
    """write_output 传给 os.open 的标志（Windows 上要带 O_BINARY，Mac 上不能带）。"""

    def setUp(self):
        self.module = load_script()
        self.home = tempfile.mkdtemp(prefix="shiftkey-xos-out-")
        self.addCleanup(shutil.rmtree, self.home, True)

    def run_write(self, blob):
        """在临时 HOME 里跑一次 write_output，返回 (写出来的路径, os.open 收到的标志)。"""
        seen = []
        real_open = os.open

        def spy_open(path, flags, *args, **kwargs):
            """记下标志再照常开。"""
            seen.append(flags)
            return real_open(path, flags, *args, **kwargs)

        env = mock.patch.dict(os.environ, {"HOME": self.home})
        env.start()
        self.addCleanup(env.stop)
        with mock.patch.object(os, "open", spy_open):
            path = call(self, self.module.write_output, blob, lambda: 1765432109)
        return path, seen

    def test_output_flags_without_o_binary(self):
        """没有 O_BINARY 时标志正好是那三个（和 1.6.0 一样）。"""
        had = hasattr(os, "O_BINARY")
        saved = getattr(os, "O_BINARY", None)
        if had:
            del os.O_BINARY
        try:
            path, seen = self.run_write(b"abc")
        finally:
            if had:
                os.O_BINARY = saved
        self.assertEqual(seen, [os.O_WRONLY | os.O_CREAT | os.O_EXCL])
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"abc")

    def test_output_flags_with_o_binary(self):
        """有 O_BINARY（0x8000）时多加这一位，写出来的字节一个都不变。"""
        blob = b"a\r\nb\nc\x00d\r\n"
        with mock.patch.object(os, "O_BINARY", 0x8000, create=True):
            path, seen = self.run_write(blob)
        self.assertEqual(seen, [os.O_WRONLY | os.O_CREAT | os.O_EXCL | 0x8000])
        with open(path, "rb") as f:
            self.assertEqual(f.read(), blob, "换行和 NUL 都原样写进去")
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)


class MacTextsTest(unittest.TestCase):
    def test_mac_english_texts_are_unchanged(self):
        """Mac 的英文提示原文一个字都没变（从 BASE 版脚本里抄下来的）。"""
        module = load_script()
        for key, value in MAC_EN_TEXTS.items():
            self.assertEqual(module.MESSAGES["en"][key], value, key)


class Win32CommandTest(unittest.TestCase):
    def setUp(self):
        self.module = load_script()

    def test_win32_command_has_single_backslashes_and_quotes(self):
        """venv_command_win32 里是单个反斜杠、路径带双引号、没有 ~。"""
        text = self.module.MESSAGES["en"]["venv_command_win32"]
        for part in (r'"%USERPROFILE%\shiftkey-export-venv"',
                     r'"%USERPROFILE%\shiftkey-export-venv\Scripts\pip"',
                     r'"%USERPROFILE%\shiftkey-export-venv\Scripts\python"'):
            self.assertIn(part, text)
        self.assertNotIn("~", text)
        self.assertIn("{version}", text)
        self.assertIn("--only-binary=:all:", text)
        self.assertEqual(text.count("\\\\"), 0, "真实字符串里不该有双反斜杠")

    def test_script_has_no_invalid_escape_sequences(self):
        """脚本里没有无效转义序列：Windows 路径那几行必须写成 raw 字符串。"""
        with open(SCRIPT, encoding="utf-8") as handle:
            source = handle.read()
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            compile(source, SCRIPT, "exec")
        bad = [str(item.message) for item in caught
               if "invalid escape sequence" in str(item.message)]
        self.assertEqual(bad, [])

    def test_linux_command(self):
        """venv_command_linux 以 python3 -m venv 开头，没有 /usr/bin/python3，带 {version}。"""
        text = self.module.MESSAGES["en"]["venv_command_linux"]
        self.assertTrue(text.startswith("python3 -m venv"))
        self.assertNotIn("/usr/bin/python3", text)
        self.assertIn("{version}", text)
        self.assertIn("--only-binary=:all:", text)


class ReadmeXosTest(unittest.TestCase):
    """README 里讲 Linux、Windows 的两小节（只读文件，不起进程）。"""

    def setUp(self):
        self.module = load_script()
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            self.text = f.read()

    def english_section(self):
        """英文那一节：从 `## Export a login on another Mac` 到 `## Data and security`。"""
        start = self.text.index("## Export a login on another Mac")
        return self.text[start:self.text.index("## Data and security", start)]

    def chinese_section(self):
        """中文那一节：从最后一次出现的标题到 `## 数据和安全`。"""
        start = self.text.rindex("## 在另一台 Mac 上导出登录")
        return self.text[start:self.text.index("## 数据和安全", start)]

    def subsection(self, section, heading):
        """切出一个小节：从标题那一行到下一个以 # 开头的行之前。"""
        start = section.index(heading)
        body = []
        for line in section[start + len(heading):].splitlines(True):
            if line.startswith("#"):
                break
            body.append(line)
        return "".join(body)

    def body(self, section, heading):
        """subsection 的包装：标题不在时算失败，不算错误。"""
        return call(self, self.subsection, section, heading)

    def sections_and_headings(self):
        """中英各一份：(小节全文, Linux 标题, Windows 标题)。"""
        return [(call(self, self.english_section), "### On Linux", "### On Windows"),
                (call(self, self.chinese_section), "### 在 Linux 上", "### 在 Windows 上")]

    def test_headings_exist(self):
        """四个标题都在（中英各两份）。"""
        english = call(self, self.english_section)
        chinese = call(self, self.chinese_section)
        self.assertIn("## Export a login on another Mac", english)
        self.assertIn("### On Linux", english)
        self.assertIn("### On Windows", english)
        self.assertIn("## 在另一台 Mac 上导出登录", chinese)
        self.assertIn("### 在 Linux 上", chinese)
        self.assertIn("### 在 Windows 上", chinese)

    def test_subsections_name_the_command_and_the_version(self):
        """Linux 小节有版本号和 python3 -m venv；Windows 小节有 %USERPROFILE% 和 python -m venv。"""
        version = self.module.PINNED_CRYPTOGRAPHY
        for section, linux_head, windows_head in self.sections_and_headings():
            with self.subTest(linux_head):
                linux = self.body(section, linux_head)
                self.assertIn(version, linux)
                self.assertIn("python3 -m venv", linux)
                self.assertIn("--only-binary=:all:", linux)
            with self.subTest(windows_head):
                windows = self.body(section, windows_head)
                self.assertIn(version, windows)
                self.assertIn("%USERPROFILE%", windows)
                self.assertIn("python -m venv", windows)
                self.assertIn("--only-binary=:all:", windows)

    def test_no_read_only_wording_in_the_new_subsections(self):
        """两个新小节里没有「只读」这类说法，也没有「只有你能读」。"""
        for section, linux_head, windows_head in self.sections_and_headings():
            for head in (linux_head, windows_head):
                with self.subTest(head):
                    body = self.body(section, head)
                    low = body.lower()
                    self.assertNotIn("只读", body)
                    self.assertNotIn("read-only", low)
                    self.assertNotIn("readonly", low)
                    self.assertNotIn("只有你能读", body)
                    self.assertNotIn("only you can read", low)

    def test_venv_commands_appear_verbatim(self):
        """两个小节的命令和脚本里的 venv_command_linux、venv_command_win32 一字不差。"""
        version = self.module.PINNED_CRYPTOGRAPHY
        linux_cmd = self.module.MESSAGES["en"]["venv_command_linux"].format(version=version)
        windows_cmd = self.module.MESSAGES["en"]["venv_command_win32"].format(version=version)
        for section, linux_head, windows_head in self.sections_and_headings():
            with self.subTest(linux_head):
                self.assertIn(linux_cmd, self.body(section, linux_head))
            with self.subTest(windows_head):
                self.assertIn(windows_cmd, self.body(section, windows_head))


class MainPlatformTest(unittest.TestCase):
    def test_platform_is_passed_down(self):
        """main 把自己那个系统名传给 find_kiro_cli 和 read_login（两个都换成假的）。"""
        module = load_script()
        seen = []

        def fake_find(platform=None):
            seen.append(("find_kiro_cli", platform))
            raise module._Fail(module.NO_CLI, "cli_not_found", places="x")

        def fake_read(cli_path, platform=None):
            seen.append(("read_login", platform))
            raise module._Fail(module.NOT_LOGGED_IN, "no_login", path="x")

        with mock.patch("sys.stderr"):
            with mock.patch.object(module, "find_kiro_cli", fake_find):
                self.assertEqual(call(self, module.main, [], ask=lambda prompt: "x",
                                      clock=lambda: 0, platform="linux"), module.NO_CLI)
            with mock.patch.object(module, "find_kiro_cli",
                                   lambda platform=None: "/x/kiro-cli"), \
                    mock.patch.object(module, "read_login", fake_read):
                self.assertEqual(call(self, module.main, [], ask=lambda prompt: "x",
                                      clock=lambda: 0, platform="linux"),
                                 module.NOT_LOGGED_IN)
        self.assertEqual(seen, [("find_kiro_cli", "linux"), ("read_login", "linux")])

    def test_failure_message_uses_the_platform_key(self):
        """main 在 linux 上出错时用 linux 那一份文字（no_login_other，不是 Mac 那句）。"""
        module = load_script()

        def fake_read(cli_path, platform=None):
            raise module._Fail(module.NOT_LOGGED_IN, "no_login", path="/x/data.sqlite3")

        with mock.patch.object(module, "find_kiro_cli", lambda platform=None: "/x/kiro-cli"), \
                mock.patch.object(module, "read_login", fake_read), \
                mock.patch.dict(os.environ, {"LANG": "en_US.UTF-8", "LC_ALL": ""}), \
                mock.patch("sys.stderr") as err:
            code = call(self, module.main, [], ask=lambda prompt: "x", clock=lambda: 0,
                        platform="linux")
        written = "".join(call[0][0] for call in err.write.call_args_list)
        self.assertEqual(code, module.NOT_LOGGED_IN)
        self.assertIn(module.MESSAGES["en"]["no_login_other"].format(path="/x/data.sqlite3"),
                      written)

    def test_unsupported_platform_stops_before_any_work(self):
        """main 传 freebsd：返回 NOT_MACOS，后面几步一个都没被调用。"""
        module = load_script()
        for name in ("find_kiro_cli", "read_login", "write_output"):
            patcher = mock.patch.object(module, name,
                                        side_effect=AssertionError("不该调用 " + name))
            patcher.start()
            self.addCleanup(patcher.stop)
        with mock.patch("sys.stderr"):
            code = call(self, module.main, [], ask=lambda prompt: "x", clock=lambda: 0,
                        platform="freebsd")
        self.assertEqual(code, module.NOT_MACOS)
