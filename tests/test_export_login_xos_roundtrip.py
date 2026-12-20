"""跨系统往返：在 Linux、Windows 的库位置下跑导出脚本，导入回来和 save_from_home 一样。

这个文件要真的起假 kiro-cli 和 sqlite3，所以不加 `test_export_login_xos.py` 里那套把
`subprocess.run` 换成报错的守门。
"""
from __future__ import annotations

import json
import os
import shutil
import struct
import sys
import unittest
from unittest import mock
from urllib.parse import quote

import _support  # noqa: F401  把 backend 加进 sys.path，并装好守门
from _support import EU_ARN, TempCase, make_db, whoami_text

import account_store
import export_import
import keychain
from export_import import ExportImport

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPT = os.path.join(ROOT, "extras", "shiftkey_export_login.py")

FIXED_TS = 1765432109          # 固定「现在」，好算出同名文件的第二个名字
PASSWORD = "test password 1"
TOKEN_TEXT = "FAKE-TOKEN-0123456789"
DEVREG_TEXT = "FAKE-DEVREG-0123456789"
EMAIL = "test.user@example.com"
NAME = "test.user"

AUTH_ROWS = [
    ("kirocli:odic:token", TOKEN_TEXT),
    ("aaa.early-key", "AAAA"),
    ("kirocli:odic:device-registration", DEVREG_TEXT),
    ("zzz.bad key", "BBBB"),          # 键里有空格，要被丢掉
]
STATE_ROWS = [
    ("api.codewhisperer.profile",
     json.dumps({"arn": EU_ARN, "profile_name": "KiroProfile-eu-central-1"})),
    ("auth.idc.region", '"us-east-1"'),
    ("zzz.not-in-state-keys", "unused"),   # 不在 STATE_KEYS 里，要被丢掉
    ("auth.idc.start-url", "https://d-1234567890.awsapps.com/start/"),
]


def load_script():
    """按路径加载导出脚本；两个 kiro-cli 目录表都换成空，绝不找真的 kiro-cli。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location("shiftkey_export_login_rt", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.SYSTEM_CLI_DIRS = ()
    module.LINUX_CLI_DIRS = ()
    return module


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


def setUpModule():
    if os.name == "nt":
        raise unittest.SkipTest("fixture uses POSIX shell scripts as fake kiro-cli")


class XosCase(TempCase):
    """每个用例一套临时 HOME、一个假 kiro-cli；环境变量只留 HOME、PATH、LANG、LC_ALL。"""

    def setUp(self):
        super().setUp()
        self.home = os.path.join(self.tmp, "home")
        self.bin = os.path.join(self.tmp, "bin")
        self.downloads = os.path.join(self.home, "Downloads")
        for path in (self.home, self.bin, self.downloads):
            os.makedirs(path, exist_ok=True)
        self.who = whoami_text(EMAIL, EU_ARN)
        self.cli = self.make_cli()
        env = mock.patch.dict(os.environ, {"HOME": self.home,
                                           "PATH": self.bin + ":/usr/bin:/bin",
                                           "LANG": "en_US.UTF-8", "LC_ALL": ""}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.module = load_script()

    def make_cli(self):
        """在临时 bin 目录里写一个假的 kiro-cli，固定输出 self.who。"""
        out_file = os.path.join(self.bin, "whoami.txt")
        with open(out_file, "w", encoding="utf-8") as f:
            f.write(self.who)
        path = os.path.join(self.bin, "kiro-cli")
        with open(path, "w", encoding="utf-8") as f:
            f.write('#!/bin/sh\ncat "%s"\nexit 0\n' % out_file)
        os.chmod(path, 0o755)
        return path

    def run_main(self, platform=None):
        """跑一次脚本，密码和时钟都用假的；stdout 不落到测试输出里。"""
        with mock.patch("sys.stdout"):
            return self.module.main([], ask=lambda prompt: PASSWORD,
                                    clock=lambda: FIXED_TS, platform=platform)

    def make_db_at(self, path):
        """在指定位置造假库（目录先建好），并记在 self.db 上。"""
        os.makedirs(os.path.dirname(path), exist_ok=True)
        make_db(path, auth_rows=AUTH_ROWS, state_rows=STATE_ROWS)
        self.db = path
        return path

    def db_path_for(self, platform):
        """这个系统会用的库路径（win32 用假的 LOCALAPPDATA）。"""
        if platform == "win32":
            env = dict(os.environ, LOCALAPPDATA=os.path.join(self.home, "L"))
            return self.module.database_path("win32", env, self.home)
        return self.module.database_path(platform, dict(os.environ), self.home)

    def patch_win32(self):
        """win32 的两处补丁：假的 LOCALAPPDATA，和换掉 _db_uri。

        库路径的名字里带反斜杠（在 Mac 上就是一个普通文件名），走不了
        file:///C:/... 那种写法；_db_uri 自己在第 1 步测过，这里换成 Mac 的写法。
        """
        patches = [mock.patch.dict(os.environ,
                                   {"LOCALAPPDATA": os.path.join(self.home, "L")}),
                   mock.patch.object(self.module, "_db_uri",
                                     lambda db_path, platform: "file:" + quote(db_path)
                                     + "?mode=ro")]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def export_blob(self, platform):
        """按某个系统的库位置造库、跑一次 main，返回导出的字节（读完把 .skex 删掉）。"""
        path = self.make_db_at(self.db_path_for(platform))
        patches = [mock.patch("sys.stdout"), mock.patch("sys.stderr")]
        if platform == "win32":
            self.patch_win32()
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        code = call(self, self.run_main, platform)
        self.assertEqual(code, 0, path)
        names = [n for n in os.listdir(self.downloads) if n.endswith(".skex")]
        self.assertEqual(len(names), 1, names)
        export_path = os.path.join(self.downloads, names[0])
        with open(export_path, "rb") as f:
            blob = f.read()
        os.remove(export_path)
        return blob

    def reference_store(self, tag="ref"):
        """参考账号：另一个 HOME 里放同一份库，用 save_from_home 存一份。

        save_from_home 只认 Mac 的库位置，所以 Linux、Windows 的库要先拷进一个
        Mac 形状的 HOME 才存得下来。
        """
        refhome = os.path.join(self.tmp, "refhome-" + tag)
        ref_db = os.path.join(refhome, "Library", "Application Support", "kiro-cli",
                              "data.sqlite3")
        os.makedirs(os.path.dirname(ref_db), exist_ok=True)
        shutil.copy(self.db, ref_db)
        other = account_store.AccountStore(
            root=os.path.join(self.tmp, "other-" + tag), db_path=ref_db,
            cli_path="/fake/kiro-cli", cli_runner=self.cli, keychain_runner=self.kc)
        ok, said = other.save_from_home(NAME, refhome, self.who)
        self.assertTrue(ok, said)
        return other

    def new_store(self, tag):
        """一套新的临时 ShiftKey 目录，用来导入。"""
        return account_store.AccountStore(
            root=os.path.join(self.tmp, "accounts-" + tag), db_path=self.db,
            cli_path="/fake/kiro-cli", cli_runner=self.cli, keychain_runner=self.kc)

    def only_export(self):
        """输出目录里唯一那个 .skex 的路径。"""
        names = [n for n in os.listdir(self.downloads) if n.endswith(".skex")]
        self.assertEqual(len(names), 1, names)
        return os.path.join(self.downloads, names[0])

    def assert_matches_reference(self, store, other):
        """导入回来的备份和 save_from_home 存的逐字节一样。"""
        for filename in export_import.ENCRYPTED_FILES:
            self.assertEqual(store.read_backup_raw(NAME, filename),
                             other.read_backup_raw(NAME, filename), filename)
        for filename in ("state.tsv", "whoami.json"):
            with open(os.path.join(store.acct_dir(NAME), filename), "rb") as f:
                ours = f.read()
            with open(os.path.join(other.acct_dir(NAME), filename), "rb") as f:
                theirs = f.read()
            self.assertEqual(ours, theirs, filename)


class LinuxRoundTripTest(XosCase):
    def test_linux_round_trip(self):
        """linux：库在 ~/.local/share 下，导出、导入、和 save_from_home 逐字节一样。"""
        self.make_db_at(os.path.join(self.home, ".local", "share", "kiro-cli",
                                     "data.sqlite3"))
        self.assertEqual(call(self, self.run_main, "linux"), 0)
        with open(self.only_export(), "rb") as f:
            blob = f.read()
        self.assertTrue(blob.startswith(export_import.MAGIC))

        store = self.new_store("linux")
        self.assertEqual(ExportImport(store).import_bytes(blob, PASSWORD)["imported"], [NAME])
        self.assertEqual(store.read_backup_raw(NAME, "token.hex"),
                         TOKEN_TEXT.encode("utf-8").hex().encode("utf-8"))
        self.assertEqual(store.read_backup_raw(NAME, "devreg.hex"),
                         DEVREG_TEXT.encode("utf-8").hex().encode("utf-8"))
        self.assert_matches_reference(store, self.reference_store("linux"))

    def test_linux_round_trip_with_xdg_data_home(self):
        """linux：XDG_DATA_HOME 设了，库就在它下面。"""
        xdg = os.path.join(self.home, "xdg")
        self.make_db_at(os.path.join(xdg, "kiro-cli", "data.sqlite3"))
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": xdg}):
            self.assertEqual(call(self, self.run_main, "linux"), 0)
        with open(self.only_export(), "rb") as f:
            blob = f.read()
        store = self.new_store("xdg")
        self.assertEqual(ExportImport(store).import_bytes(blob, PASSWORD)["imported"], [NAME])
        self.assertEqual(store.read_backup_raw(NAME, "token.hex"),
                         TOKEN_TEXT.encode("utf-8").hex().encode("utf-8"))
        self.assert_matches_reference(store, self.reference_store("xdg"))

    def test_linux_with_xdg_set_looks_only_there(self):
        """linux：XDG_DATA_HOME 设了，库却还在默认位置 → 找不到库，NOT_LOGGED_IN。"""
        self.make_db_at(os.path.join(self.home, ".local", "share", "kiro-cli",
                                     "data.sqlite3"))
        xdg = os.path.join(self.home, "xdg")
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": xdg}):
            with mock.patch("sys.stdout"), mock.patch("sys.stderr"):
                code = call(self, self.run_main, "linux")
        self.assertEqual(code, self.module.NOT_LOGGED_IN)
        self.assertEqual([n for n in os.listdir(self.downloads) if n.endswith(".skex")], [])


class WindowsRoundTripTest(XosCase):
    def test_win32_round_trip(self):
        """win32：库位置由 ntpath 算出来，导出、导入、和 save_from_home 逐字节一样。"""
        path = self.db_path_for("win32")
        self.assertTrue(path.startswith(self.home + os.sep), path)
        self.assertIn("\\kiro-cli\\data.sqlite3", path)
        self.make_db_at(path)
        self.patch_win32()
        self.assertEqual(call(self, self.run_main, "win32"), 0)
        with open(self.only_export(), "rb") as f:
            blob = f.read()
        self.assertTrue(blob.startswith(export_import.MAGIC))

        store = self.new_store("win32")
        self.assertEqual(ExportImport(store).import_bytes(blob, PASSWORD)["imported"], [NAME])
        self.assertEqual(store.read_backup_raw(NAME, "token.hex"),
                         TOKEN_TEXT.encode("utf-8").hex().encode("utf-8"))
        self.assert_matches_reference(store, self.reference_store("win32"))


@unittest.skipUnless(sys.platform == "darwin", "Mac 路径的断言，只在 Mac 上有意义")
class DarwinPlatformArgumentTest(XosCase):
    def test_explicit_darwin_is_the_same_as_the_default(self):
        """显式传 platform="darwin" 和不传，解密后的内容一模一样。"""
        self.make_db_at(os.path.join(self.home, "Library", "Application Support",
                                     "kiro-cli", "data.sqlite3"))
        with mock.patch("sys.stdout"), mock.patch("sys.stderr"):
            self.assertEqual(call(self, self.run_main), 0)
            first = self.only_export()
            with open(first, "rb") as f:
                default_blob = f.read()
            os.remove(first)
            self.assertEqual(call(self, self.run_main, "darwin"), 0)
            second = self.only_export()
            with open(second, "rb") as f:
                explicit_blob = f.read()

        left = json.loads(export_import.decrypt(default_blob, PASSWORD))["accounts"]
        right = json.loads(export_import.decrypt(explicit_blob, PASSWORD))["accounts"]
        self.assertEqual(sorted(left), [NAME])
        self.assertEqual(sorted(right), [NAME])
        self.assertEqual(sorted(left[NAME]), sorted(right[NAME]))
        for filename, value in left[NAME].items():
            self.assertEqual(right[NAME][filename], value, filename)


class HeaderTest(XosCase):
    def header(self, blob):
        """取出文件里的头部 JSON。"""
        self.assertTrue(blob.startswith(export_import.MAGIC))
        rest = blob[len(export_import.MAGIC):]
        (length,) = struct.unpack(">I", rest[:4])
        return json.loads(rest[4:4 + length])

    def test_every_platform_writes_the_same_header(self):
        """三个系统的头部都对；期望值一律用 export_import 的常量。"""
        for platform in ("darwin", "linux", "win32"):
            with self.subTest(platform):
                header = self.header(self.export_blob(platform))
                self.assertEqual(header["v"], 1)
                self.assertEqual(header["cipher"], "AES-256-GCM")
                self.assertEqual(header["kdf"], "scrypt")
                self.assertEqual(header["n"], export_import.KDF_N)
                self.assertEqual(header["r"], export_import.KDF_R)
                self.assertEqual(header["p"], export_import.KDF_P)
                self.assertEqual(len(header["salt"]), 2 * export_import.SALT_BYTES)
                self.assertEqual(len(header["nonce"]), 2 * export_import.NONCE_BYTES)


class FailureTest(XosCase):
    def run_collect(self, platform):
        """跑一次，返回 (退出码, stderr 全文)。"""
        with mock.patch("sys.stdout"), mock.patch("sys.stderr") as err:
            code = call(self, self.run_main, platform)
        return code, "".join(c[0][0] for c in err.write.call_args_list)

    def no_cli_env(self):
        """一个只有空 bin 的 PATH，外加让默认的 isfile 一个文件都找不到。"""
        empty = os.path.join(self.tmp, "empty-bin")
        os.makedirs(empty, exist_ok=True)
        patcher = mock.patch.dict(os.environ, {"PATH": empty + ":/usr/bin:/bin"})
        patcher.start()
        self.addCleanup(patcher.stop)
        guard = mock.patch.object(self.module, "_default_isfile",
                                  return_value=lambda path: False)
        guard.start()
        self.addCleanup(guard.stop)

    def test_linux_without_a_database(self):
        """linux：库不存在 → NOT_LOGGED_IN，文字是 no_login_other，带上算出来的路径。"""
        expected = os.path.join(self.home, ".local", "share", "kiro-cli", "data.sqlite3")
        code, written = self.run_collect("linux")
        self.assertEqual(code, self.module.NOT_LOGGED_IN)
        self.assertIn(self.module.MESSAGES["en"]["no_login_other"].format(path=expected),
                      written)

    def test_win32_without_a_database(self):
        """win32：库不存在 → NOT_LOGGED_IN，文字是 no_login_other。"""
        expected = self.db_path_for("win32")
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": os.path.join(self.home, "L")}):
            code, written = self.run_collect("win32")
        self.assertEqual(code, self.module.NOT_LOGGED_IN)
        self.assertIn(self.module.MESSAGES["en"]["no_login_other"].format(path=expected),
                      written)

    def test_linux_without_kiro_cli(self):
        """linux：找不到 kiro-cli → NO_CLI，文字里两个候选位置都列出来。"""
        self.no_cli_env()
        restore = mock.patch.object(self.module, "LINUX_CLI_DIRS", ("/usr/local/bin",))
        restore.start()
        self.addCleanup(restore.stop)
        code, written = self.run_collect("linux")
        self.assertEqual(code, self.module.NO_CLI)
        self.assertIn(os.path.join(self.home, ".local", "bin", "kiro-cli"), written)
        self.assertIn("/usr/local/bin/kiro-cli", written)

    def test_win32_without_kiro_cli(self):
        """win32：找不到 kiro-cli → NO_CLI，文字里有 Program Files 那个位置。"""
        self.no_cli_env()
        code, written = self.run_collect("win32")
        self.assertEqual(code, self.module.NO_CLI)
        self.assertIn("Program Files", written)
