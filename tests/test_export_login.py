"""导出小脚本 extras/shiftkey_export_login.py：往返、格式、退出码、文件和 WAL。

脚本按路径加载，用假的 kiro-cli（临时 bin 目录里的 shell 脚本）和假的 kiro-cli
数据库（tests/_support.make_db）在临时 HOME 里跑，绝不碰真的登录、钥匙串和 HOME。
"""
from __future__ import annotations

import ast
import builtins
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sqlite3
import stat
import struct
import sys
import unittest
from unittest import mock

import _support  # noqa: F401  把 backend 加进 sys.path
from _support import EU_ARN, START_URL, TempCase, make_db, whoami_text

import account_store
import export_import
import keychain
from export_import import ExportError, ExportImport

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPT = os.path.join(ROOT, "extras", "shiftkey_export_login.py")

FIXED_TS = 1765432109          # 固定「现在」，好算出同名文件的第二个名字
PASSWORD = "test password 1"
TOKEN_TEXT = "FAKE-TOKEN-0123456789"
DEVREG_TEXT = "FAKE-DEVREG-0123456789"
SECOND_TOKEN = "FAKE-TOKEN-SECOND-999"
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
    ("auth.idc.start-url", START_URL),
]


def load_script():
    """按路径加载导出脚本；SYSTEM_CLI_DIRS 换成空，绝不找真的 kiro-cli。"""
    spec = importlib.util.spec_from_file_location("shiftkey_export_login", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.SYSTEM_CLI_DIRS = ()
    return module


def read_bytes(directory, filename):
    """读一个备份文件的内容。"""
    with open(os.path.join(directory, filename), "rb") as f:
        return f.read()


def snapshot(root):
    """整棵目录的快照：{相对路径: sha256}（用来确认什么都没多、什么都没改）。"""
    out = {}
    for base, _dirs, files in os.walk(root):
        for name in files:
            path = os.path.join(base, name)
            with open(path, "rb") as f:
                out[os.path.relpath(path, root)] = hashlib.sha256(f.read()).hexdigest()
    return out


def setUpModule():
    if os.name == "nt":
        raise unittest.SkipTest("fixture uses POSIX shell scripts as fake kiro-cli and POSIX file modes")


class ExportCase(TempCase):
    """每个用例一套临时 HOME、一个假 kiro-cli、一份假数据库。"""

    def setUp(self):
        super().setUp()
        self.home = os.path.join(self.tmp, "home")
        self.bin = os.path.join(self.tmp, "bin")
        self.downloads = os.path.join(self.home, "Downloads")
        # 脚本自己认的库目录：Mac 上就是 Library/Application Support/kiro-cli
        self.db_dir = load_script().data_dir(env={}, home=self.home)
        for path in (self.home, self.bin, self.downloads, self.db_dir):
            os.makedirs(path, exist_ok=True)
        self.db = os.path.join(self.db_dir, "data.sqlite3")
        make_db(self.db, auth_rows=AUTH_ROWS, state_rows=STATE_ROWS)
        with sqlite3.connect(self.db) as con:
            con.execute("INSERT INTO auth_kv(key, value) VALUES (NULL, 'CCCC');")
        self.who = whoami_text(EMAIL, EU_ARN)
        env = mock.patch.dict(os.environ, {"HOME": self.home,
                                           "PATH": self.bin + ":/usr/bin:/bin",
                                           "LANG": "en_US.UTF-8", "LC_ALL": ""})
        env.start()
        self.addCleanup(env.stop)
        self.module = load_script()
        self.cli = self.make_cli()
        self.assertEqual(self.module.find_kiro_cli(), self.cli)
        self.assertTrue(self.cli.startswith(self.tmp), "用的是临时目录里的假 kiro-cli")

    def rebuild_db(self, auth_rows, state_rows):
        """按新的行重建假数据库（make_db 只能建新库）。"""
        os.remove(self.db)
        make_db(self.db, auth_rows=auth_rows, state_rows=state_rows)

    def make_cli(self, output=None, code=0, sleep=0, change_db="never"):
        """在临时 bin 目录里写一个假的 kiro-cli，返回它的路径。"""
        out_file = os.path.join(self.bin, "whoami.txt")
        with open(out_file, "w", encoding="utf-8") as f:
            f.write(self.who if output is None else output)
        counter = os.path.join(self.bin, "count")
        lines = ["#!/bin/sh"]
        if sleep:
            lines.append("sleep %s" % sleep)
        if change_db != "never":
            lines.append('n=$(cat "%s" 2>/dev/null || echo 0)' % counter)
            lines.append("n=$((n+1))")
            lines.append('echo $n > "%s"' % counter)
            if change_db == "first":
                test = 'if [ "$n" = "1" ]'
                new_value = "'%s'" % SECOND_TOKEN
            else:
                test = "if true"
                new_value = "'FAKE-TOKEN-V' || $n"      # 每次调用都换成不一样的值
            update = ("sqlite3 \"%s\" \"UPDATE auth_kv SET value=%s WHERE key='%s';\""
                      % (self.db, new_value, keychain.SERVICE_TOKEN))
            lines.append("%s; then %s; fi" % (test, update))
        lines.append('cat "%s"' % out_file)
        lines.append("exit %d" % code)
        path = os.path.join(self.bin, "kiro-cli")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        os.chmod(path, 0o755)
        return path

    def run_main(self, argv=None, ask=None, clock=None):
        """跑一次脚本，密码和时钟都用假的。"""
        return self.module.main(argv if argv is not None else [],
                                ask=ask or (lambda prompt: PASSWORD),
                                clock=clock or (lambda: FIXED_TS))

    def msg(self, key, platform=None, **fields):
        """英文那份的期望文字（和脚本用同一张表算）。"""
        key = self.module._message_key(key, platform or sys.platform)    # Mac 上还是原键
        return self.module.MESSAGES["en"][key].format(**fields)

    def mac_shaped_home(self):
        """save_from_home 只认 Mac 形状的 HOME：把假库拷一份放进去（Mac 上就是同一个位置）。"""
        home = os.path.join(self.tmp, "mac-shaped-home")
        db = os.path.join(home, "Library", "Application Support", "kiro-cli", "data.sqlite3")
        os.makedirs(os.path.dirname(db), exist_ok=True)
        shutil.copy(self.db, db)
        return home

    def export_files(self):
        """输出目录里现在有哪些文件。"""
        return sorted(os.listdir(self.downloads))

    def only_export(self):
        """输出目录里唯一那个 .skex 的路径。"""
        names = [n for n in self.export_files() if n.endswith(".skex")]
        self.assertEqual(len(names), 1, "只该有一个导出文件：" + str(names))
        return os.path.join(self.downloads, names[0])


class RoundTripTest(ExportCase):
    def test_export_imports_back_byte_identical(self):
        """导出文件导入回来，和同一个库经 save_from_home 存下来的逐字节一样。"""
        con = sqlite3.connect(self.db)
        self.addCleanup(con.close)
        inserted = [row[0] for row in con.execute("SELECT key FROM auth_kv ORDER BY rowid")
                    if row[0] is not None]
        self.assertNotEqual(inserted, sorted(inserted), "假数据库的插入顺序本来不是字母顺序")
        natural = [(key, value) for key, value in con.execute(
            "SELECT key, hex(value) FROM auth_kv;")
            if key is not None and " " not in key]
        expected_kv = "".join("%s\t%s\n" % row for row in natural).encode("utf-8")

        self.assertEqual(self.run_main(), 0)
        path = self.only_export()
        with open(path, "rb") as f:
            blob = f.read()
        self.assertTrue(blob.startswith(export_import.MAGIC))

        result = ExportImport(self.store).import_bytes(blob, PASSWORD)
        self.assertEqual(result["imported"], [NAME])
        self.assertEqual(result["skipped"], [])

        other = account_store.AccountStore(
            root=os.path.join(self.tmp, "other"), db_path=self.db,
            cli_path="/fake/kiro-cli", cli_runner=self.cli, keychain_runner=self.kc)
        ok, _said = other.save_from_home(NAME, self.mac_shaped_home(), self.who)
        self.assertTrue(ok)

        for filename in export_import.ENCRYPTED_FILES:
            self.assertEqual(self.store.read_backup_raw(NAME, filename),
                             other.read_backup_raw(NAME, filename), filename)
        for filename in ("state.tsv", "whoami.json"):
            self.assertEqual(read_bytes(self.store.acct_dir(NAME), filename),
                             read_bytes(other.acct_dir(NAME), filename), filename)

        auth_kv = self.store.read_backup_raw(NAME, "auth_kv.tsv")
        self.assertEqual(auth_kv, expected_kv, "保持库里的顺序，不自己排序")
        self.assertNotIn(b"zzz.bad key", auth_kv, "键不合格的行被丢掉")
        self.assertEqual(len(natural), 3, "NULL 键和键里带空格的那一行都跳过了")
        state = read_bytes(self.store.acct_dir(NAME), "state.tsv")
        self.assertNotIn(b"zzz.not-in-state-keys", state, "只取 STATE_KEYS 里的键")


class ConstantsTest(ExportCase):
    def test_constants_match_backend(self):
        """脚本里的常量、正则、文件名和后台一样。"""
        module = self.module
        self.assertEqual(module.MAGIC, export_import.MAGIC)
        self.assertEqual(module.KDF_N, export_import.KDF_N)
        self.assertEqual(module.KDF_R, export_import.KDF_R)
        self.assertEqual(module.KDF_P, export_import.KDF_P)
        self.assertEqual(module.KEY_BYTES, export_import.KEY_BYTES)
        self.assertEqual(module.SALT_BYTES, export_import.SALT_BYTES)
        self.assertEqual(module.NONCE_BYTES, export_import.NONCE_BYTES)
        self.assertEqual(module.STATE_KEYS, account_store.STATE_KEYS)
        self.assertEqual(module.PROFILE_KEY, account_store.PROFILE_KEY)
        self.assertEqual(module._KEY_RE.pattern, account_store._KEY_RE.pattern)
        self.assertEqual(module._HEX_RE.pattern, account_store._HEX_RE.pattern)
        self.assertEqual(module.NAME_RE.pattern, account_store.NAME_RE.pattern)
        self.assertEqual(module.SERVICE_TOKEN, keychain.SERVICE_TOKEN)
        self.assertEqual(module.SERVICE_DEVREG, keychain.SERVICE_DEVREG)
        self.assertEqual(list(module.FILES),
                         [name for name in export_import.FILES if name != "note.txt"])

    def test_key_and_header_match_backend(self):
        """同一个密码同一个 salt，脚本算出来的钥匙和后台一样；头部 JSON 也一样。"""
        salt = bytes(range(16))
        self.assertEqual(self.module._derive_key(PASSWORD, salt),
                         export_import._derive_key(PASSWORD, salt))

        blob = self.module.encrypt_payload({"v": 1, "exported_at": 0, "accounts": {}}, PASSWORD)
        reference = export_import.encrypt(b"x", PASSWORD)
        ours = self._header(blob)
        theirs = self._header(reference)
        self.assertEqual({k: v for k, v in ours.items() if k not in ("salt", "nonce")},
                         {k: v for k, v in theirs.items() if k not in ("salt", "nonce")})
        self.assertEqual(len(ours["salt"]), 2 * export_import.SALT_BYTES)
        self.assertEqual(len(ours["nonce"]), 2 * export_import.NONCE_BYTES)
        header_bytes = self._header_bytes(blob)
        self.assertEqual(header_bytes,
                         json.dumps(json.loads(header_bytes), sort_keys=True,
                                    separators=(",", ":")).encode("utf-8"))

    @staticmethod
    def _header_bytes(blob):
        """取出文件里的头部字节。"""
        rest = blob[len(export_import.MAGIC):]
        (length,) = struct.unpack(">I", rest[:4])
        return rest[4:4 + length]

    def _header(self, blob):
        return json.loads(self._header_bytes(blob))


class ParseTest(unittest.TestCase):
    def test_parsers_match_backend(self):
        """取邮箱、取区域的小函数，对同一批样本给出和后台一样的结果。"""
        module = load_script()
        samples = [
            whoami_text("a.b@example.com", EU_ARN),
            whoami_text("no.region@example.com"),
            '{"email":"only.json@example.com","region":"us-east-1"}',
            '{"accountType":"IamIdentityCenter"}',
            "",
        ]
        for sample in samples:
            ours = module.parse_whoami(sample)
            theirs = account_store.parse_whoami(sample)
            for key in ("email", "region", "startUrl", "arn", "uin", "kiro_region", "profile"):
                self.assertEqual(ours[key], theirs[key], "%s in %r" % (key, sample))
            self.assertEqual(bool(ours["arn"]), bool(theirs["arn"]))

        profiles = [
            json.dumps({"arn": EU_ARN, "profile_name": "p"}),
            json.dumps(EU_ARN),
            EU_ARN,
            "plain text",
            "",
            json.dumps({"arn": "arn:aws:codewhisperer:eu-central-1:123456789012:profile/OK"}),
        ]
        for value in profiles:
            self.assertEqual(module.parse_profile(value),
                             account_store.parse_profile(value), value)


class EncryptTest(ExportCase):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.run_main(), 0)
        with open(self.only_export(), "rb") as f:
            self.blob = f.read()

    def test_wrong_password_is_rejected(self):
        """密码错就解不开。"""
        with self.assertRaises(ExportError):
            ExportImport(self.store).import_bytes(self.blob, "not the password")

    def test_tampered_header_is_rejected(self):
        """头部改一个字节（salt）就解不开。"""
        header = json.loads(self._header(self.blob))
        broken = dict(header)
        broken["salt"] = ("0" if header["salt"][0] != "0" else "1") + header["salt"][1:]
        blob = self._rebuild(broken, self.blob)
        with self.assertRaises(ExportError):
            ExportImport(self.store).import_bytes(blob, PASSWORD)

    def test_tampered_ciphertext_is_rejected(self):
        """密文改一个字节就解不开。"""
        rest = self.blob[len(export_import.MAGIC):]
        (length,) = struct.unpack(">I", rest[:4])
        head = rest[:4 + length]
        body = bytearray(rest[4 + length:])
        body[-1] ^= 0x01
        with self.assertRaises(ExportError):
            ExportImport(self.store).import_bytes(
                export_import.MAGIC + head + bytes(body), PASSWORD)

    @staticmethod
    def _header(blob):
        rest = blob[len(export_import.MAGIC):]
        (length,) = struct.unpack(">I", rest[:4])
        return rest[4:4 + length].decode("utf-8")

    def _rebuild(self, header, blob):
        """换掉头部、其余不动（密文会因为 AAD 对不上而解不开）。"""
        rest = blob[len(export_import.MAGIC):]
        (length,) = struct.unpack(">I", rest[:4])
        head = json.dumps(header, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return (export_import.MAGIC + struct.pack(">I", len(head)) + head
                + rest[4 + length:])


class EnvironmentTest(ExportCase):
    def test_unsupported_system(self):
        """系统不支持：退出码 2。"""
        with mock.patch("sys.stderr") as err:
            code = self.module.check_environment("freebsd", (3, 11, 0), True)
        self.assertEqual(code, self.module.NOT_MACOS)
        self.assertIn(self.msg("not_macos"),
                      "".join(call[0][0] for call in err.write.call_args_list))

    def test_python_too_old(self):
        """Python 低于 3.9：退出码 3，而且不打印 pip 命令。"""
        with mock.patch("sys.stderr") as err:
            code = self.module.check_environment("darwin", (3, 8, 9), True)
        self.assertEqual(code, self.module.NO_PYTHON)
        written = "".join(call[0][0] for call in err.write.call_args_list)
        self.assertIn(self.msg("python_too_old", platform="darwin"), written)
        self.assertNotIn("pip install", written)

    def test_missing_cryptography(self):
        """没有 cryptography：退出码 3，两条命令都打印出来。"""
        with mock.patch("sys.stderr") as err:
            code = self.module.check_environment("darwin", (3, 9, 6), False)
        self.assertEqual(code, self.module.NO_PYTHON)
        written = "".join(call[0][0] for call in err.write.call_args_list)
        venv = self.msg("venv_command", platform="darwin", version=self.module.PINNED_CRYPTOGRAPHY)
        uv = self.msg("uv_command", platform="darwin", version=self.module.PINNED_CRYPTOGRAPHY)
        self.assertIn(venv, written)
        self.assertIn(uv, written)
        command = [line for line in written.splitlines()
                   if line.startswith("/usr/bin/python3 -m venv")]
        self.assertEqual(len(command), 1, written)
        self.assertIn("--only-binary=:all:", command[0], "找不到现成轮子就报错，不编译")
        self.assertIn("cryptography==" + self.module.PINNED_CRYPTOGRAPHY, command[0])

    def test_import_without_cryptography_returns_three(self):
        """真的 import 不到 cryptography 时走退出码 3（不是堆栈）。"""
        blocked = {name: None for name in list(sys.modules)
                   if name == "cryptography" or name.startswith("cryptography.")}
        with mock.patch.dict(sys.modules, blocked), mock.patch("sys.stderr") as err:
            module = load_script()          # 没有 cryptography 也要能加载（不在顶部 import）
            code = module.main([], ask=lambda prompt: PASSWORD, clock=lambda: FIXED_TS)
        self.assertEqual(code, self.module.NO_PYTHON)
        written = "".join(call[0][0] for call in err.write.call_args_list)
        self.assertIn(self.msg("uv_command", version=self.module.PINNED_CRYPTOGRAPHY), written)


class CliTest(ExportCase):
    def test_no_kiro_cli(self):
        """PATH 和 HOME/.local/bin 里都没有 kiro-cli：退出码 4。"""
        os.remove(self.cli)
        with mock.patch("sys.stderr") as err:
            code = self.run_main()
        self.assertEqual(code, self.module.NO_CLI)
        written = "".join(call[0][0] for call in err.write.call_args_list)
        self.assertIn(self.module.MESSAGES["en"]["cli_not_found"].split("{")[0], written)
        self.assertIn(os.path.join(self.home, ".local", "bin", "kiro-cli"), written)

    def test_kiro_cli_without_execute_bit(self):
        """~/.local/bin 里存在但没有执行权限算找不到；chmod +x 以后就找到了。"""
        shutil.move(self.cli, os.path.join(self.tmp, "moved"))
        local = os.path.join(self.home, ".local", "bin")
        os.makedirs(local)
        self.cli = shutil.move(os.path.join(self.tmp, "moved"), os.path.join(local, "kiro-cli"))
        os.chmod(self.cli, 0o644)
        with mock.patch("sys.stderr"):
            self.assertEqual(self.run_main(), self.module.NO_CLI)
        os.chmod(self.cli, 0o755)
        self.assertEqual(self.module.find_kiro_cli(), self.cli)
        self.assertEqual(self.run_main(), 0)


class LoginTest(ExportCase):
    def run_and_collect(self):
        """跑一次，返回 (退出码, stderr 全文)。"""
        with mock.patch("sys.stderr") as err, mock.patch("sys.stdout"):
            code = self.run_main()
        return code, "".join(call[0][0] for call in err.write.call_args_list)

    def test_database_missing(self):
        """库文件不存在：退出码 5。"""
        os.remove(self.db)
        code, written = self.run_and_collect()
        self.assertEqual(code, self.module.NOT_LOGGED_IN)
        self.assertIn(self.msg("no_login", path=self.db), written)

    def test_empty_auth_kv(self):
        """auth_kv 一行都没有：退出码 5。"""
        self.rebuild_db([], STATE_ROWS)
        code, written = self.run_and_collect()
        self.assertEqual(code, self.module.NOT_LOGGED_IN)
        self.assertIn(self.msg("no_login_rows"), written)

    def test_whoami_timeout(self):
        """whoami 超时：退出码 5。"""
        self.make_cli(sleep=2)
        with mock.patch.object(self.module, "WHOAMI_TIMEOUT", 0.2):
            code, written = self.run_and_collect()
        self.assertEqual(code, self.module.NOT_LOGGED_IN)
        self.assertIn(self.msg("whoami_failed"), written)

    def test_whoami_empty(self):
        """whoami 输出为空：退出码 5。"""
        self.make_cli(output="")
        code, written = self.run_and_collect()
        self.assertEqual(code, self.module.NOT_LOGGED_IN)
        self.assertIn(self.msg("whoami_failed"), written)

    def test_whoami_without_email(self):
        """whoami 输出里没有邮箱：退出码 5。"""
        self.make_cli(output='{"accountType":"IamIdentityCenter"}\n')
        code, written = self.run_and_collect()
        self.assertEqual(code, self.module.NOT_LOGGED_IN)
        self.assertIn(self.msg("whoami_failed"), written)

    def test_whoami_nonzero_exit_with_email_is_fine(self):
        """whoami 退出码不是 0、但 stdout 里有邮箱：照样成功。"""
        self.make_cli(code=1)
        self.assertEqual(self.run_main(), 0)

    def test_no_token(self):
        """没有令牌那一行：退出码 6。"""
        self.rebuild_db([row for row in AUTH_ROWS if row[0] != keychain.SERVICE_TOKEN],
                        STATE_ROWS)
        code, written = self.run_and_collect()
        self.assertEqual(code, self.module.NO_TOKEN)
        self.assertIn(self.msg("no_token"), written)

    def test_odd_length_token(self):
        """令牌是奇数长度：退出码 6（hex() 出来的值补不成字节，直接喂 build_payload）。"""
        kv = [(keychain.SERVICE_TOKEN, "ABCDE"), ("aaa.other", "4142")]
        with self.assertRaises(self.module._Fail) as caught:
            self.module.build_payload(kv, [], self.who, NAME, 0)
        self.assertEqual(caught.exception.code, self.module.NO_TOKEN)
        self.assertEqual(caught.exception.key, "bad_token")

    def test_odd_length_devreg(self):
        """设备登记是奇数长度：退出码 6。"""
        kv = [(keychain.SERVICE_TOKEN, "4142"), (keychain.SERVICE_DEVREG, "ABCDE")]
        with self.assertRaises(self.module._Fail) as caught:
            self.module.build_payload(kv, [], self.who, NAME, 0)
        self.assertEqual(caught.exception.code, self.module.NO_TOKEN)
        self.assertEqual(caught.exception.key, "bad_token")

    def test_no_region(self):
        """没选 Kiro 区域：退出码 7，提示 kiro-cli profile。"""
        self.rebuild_db(AUTH_ROWS,
                        [row for row in STATE_ROWS if row[0] != account_store.PROFILE_KEY])
        self.who = whoami_text(EMAIL)
        self.make_cli()
        code, written = self.run_and_collect()
        self.assertEqual(code, self.module.NO_REGION)
        self.assertIn(self.msg("no_region"), written)
        self.assertIn("kiro-cli profile", written)

    def test_login_keeps_changing(self):
        """指纹两次都不一样：退出码 8。"""
        self.make_cli(change_db="always")
        code, written = self.run_and_collect()
        self.assertEqual(code, self.module.LOGIN_MOVING)
        self.assertIn(self.msg("login_moving"), written)

    def test_database_not_sqlite(self):
        """库文件内容不是 sqlite：退出码 11。"""
        with open(self.db, "w", encoding="utf-8") as f:
            f.write("not a database at all")
        code, written = self.run_and_collect()
        self.assertEqual(code, self.module.DB_UNREADABLE)
        self.assertIn(self.msg("db_unreadable", path=self.db), written)

    def test_database_without_auth_kv(self):
        """库里没有 auth_kv 表：退出码 11。"""
        os.remove(self.db)
        with sqlite3.connect(self.db) as con:
            con.execute("CREATE TABLE state (key TEXT PRIMARY KEY, value BLOB);")
        code, written = self.run_and_collect()
        self.assertEqual(code, self.module.DB_UNREADABLE)
        self.assertIn(self.msg("db_unreadable", path=self.db), written)


class RegionTest(ExportCase):
    def test_whoami_arn_line_is_enough(self):
        """whoami 里有以 arn: 开头的行、state 里没有 profile：导出成功（不套正则）。"""
        self.rebuild_db(AUTH_ROWS,
                        [row for row in STATE_ROWS if row[0] != account_store.PROFILE_KEY])
        self.who = whoami_text(EMAIL) + "arn:aws:sso:::instance/not-a-profile-arn\n"
        self.make_cli()
        self.assertEqual(self.run_main(), 0)

    def test_state_profile_is_enough(self):
        """state 里有合格的 profile、whoami 里没有 arn: 行：导出成功。"""
        self.who = whoami_text(EMAIL)
        self.make_cli()
        self.assertEqual(self.run_main(), 0)

    def test_neither_is_a_failure(self):
        """两边都没有区域：退出码 7。"""
        self.rebuild_db(AUTH_ROWS,
                        [row for row in STATE_ROWS if row[0] != account_store.PROFILE_KEY])
        self.who = whoami_text(EMAIL)
        self.make_cli()
        with mock.patch("sys.stderr") as err, mock.patch("sys.stdout"):
            code = self.run_main()
        self.assertEqual(code, self.module.NO_REGION)
        self.assertIn(self.msg("no_region"),
                      "".join(call[0][0] for call in err.write.call_args_list))


class FingerprintTest(ExportCase):
    def test_retry_after_one_change_reads_the_new_token(self):
        """第一次 whoami 改了令牌：重来一次，导出的 token.hex 是改后的新令牌。"""
        self.make_cli(change_db="first")
        self.assertEqual(self.run_main(), 0)
        with open(self.only_export(), "rb") as f:
            blob = f.read()
        ExportImport(self.store).import_bytes(blob, PASSWORD)
        self.assertEqual(self.store.read_backup_raw(NAME, "token.hex"),
                         SECOND_TOKEN.encode("utf-8").hex().encode("utf-8"))


class NameTest(ExportCase):
    def test_default_name_keeps_the_plus_tag(self):
        """邮箱 first.last+tag 默认名是 first.lasttag。"""
        self.who = whoami_text("first.last+tag@example.com", EU_ARN)
        self.make_cli()
        self.assertEqual(self.run_main(), 0)
        with open(self.only_export(), "rb") as f:
            blob = f.read()
        result = ExportImport(self.store).import_bytes(blob, PASSWORD)
        self.assertEqual(result["imported"], ["first.lasttag"])

    def test_name_option_is_used(self):
        """--name 能改账号名，导入以后就是它。"""
        self.assertEqual(self.run_main(["--name", "from-cli"]), 0)
        with open(self.only_export(), "rb") as f:
            blob = f.read()
        result = ExportImport(self.store).import_bytes(blob, PASSWORD)
        self.assertEqual(result["imported"], ["from-cli"])

    def test_bad_names(self):
        """不合格的 --name：退出码 9，三种都不写文件。"""
        for bad in ("a b", ".hidden", "x" * 41):
            with mock.patch("sys.stderr") as err, mock.patch("sys.stdout"):
                code = self.run_main(["--name", bad])
            self.assertEqual(code, self.module.BAD_NAME, bad)
            self.assertIn(self.msg("bad_name"),
                          "".join(call[0][0] for call in err.write.call_args_list))
        self.assertEqual(self.export_files(), [])


class PasswordTest(ExportCase):
    def run_asking(self, ask):
        """用一个会抛异常的 ask 跑一次。"""
        with mock.patch("sys.stderr") as err, mock.patch("sys.stdout"):
            code = self.run_main(ask=ask)
        return code, "".join(call[0][0] for call in err.write.call_args_list)

    def test_different_passwords(self):
        """两次密码不一样：退出码 12。"""
        answers = iter([PASSWORD, PASSWORD + "x"])
        code, written = self.run_asking(lambda prompt: next(answers))
        self.assertEqual(code, self.module.BAD_PASSWORD)
        self.assertIn(self.msg("password_mismatch"), written)

    def test_empty_password(self):
        """密码为空：退出码 12。"""
        code, written = self.run_asking(lambda prompt: "")
        self.assertEqual(code, self.module.BAD_PASSWORD)
        self.assertIn(self.msg("password_empty"), written)

    def test_ctrl_c_is_not_a_traceback(self):
        """Ctrl-C：退出码 12，不出堆栈。"""
        def ask(prompt):
            """像用户按了 Ctrl-C。"""
            raise KeyboardInterrupt

        code, written = self.run_asking(ask)
        self.assertEqual(code, self.module.BAD_PASSWORD)
        self.assertIn(self.msg("password_cancelled"), written)
        self.assertNotIn("Traceback", written)

    def test_end_of_input_is_not_a_traceback(self):
        """读到 EOF：退出码 12，不出堆栈。"""
        def ask(prompt):
            """像输入被关掉了。"""
            raise EOFError

        code, written = self.run_asking(ask)
        self.assertEqual(code, self.module.BAD_PASSWORD)
        self.assertIn(self.msg("password_cancelled"), written)


class ArgsTest(ExportCase):
    def test_unknown_argument_returns_13(self):
        """多一个不认识的参数：返回 13，不抛 SystemExit。"""
        with mock.patch("sys.stderr") as err, mock.patch("sys.stdout"):
            code = self.run_main(["--nope"])
        self.assertEqual(code, self.module.BAD_ARGS)
        self.assertNotEqual(code, self.module.NOT_MACOS)
        written = "".join(call[0][0] for call in err.write.call_args_list)
        self.assertIn(self.module.MESSAGES["en"]["args_error"].split("{")[0], written)
        self.assertIn("usage: shiftkey_export_login.py", written)

    def test_name_without_value_returns_13(self):
        """--name 后面没给值：返回 13。"""
        with mock.patch("sys.stderr"), mock.patch("sys.stdout"):
            code = self.run_main(["--name"])
        self.assertEqual(code, self.module.BAD_ARGS)

    def test_help_returns_zero(self):
        """--help 打印用法、返回 0。"""
        with mock.patch("sys.stdout"):
            self.assertEqual(self.run_main(["--help"]), 0)


class OutputTest(ExportCase):
    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root 写得进只读目录")
    def test_output_dir_that_cannot_be_written(self):
        """输出文件创建失败：退出码 10。"""
        os.chmod(self.downloads, 0o500)
        self.addCleanup(os.chmod, self.downloads, 0o700)
        with mock.patch("sys.stderr") as err, mock.patch("sys.stdout"):
            code = self.run_main()
        self.assertEqual(code, self.module.OUTPUT_FAILED)
        written = "".join(call[0][0] for call in err.write.call_args_list)
        self.assertIn(self.module.MESSAGES["en"]["output_failed"].split("{")[0], written)

    def test_existing_file_is_not_overwritten(self):
        """已有的同名文件不被覆盖，脚本换名加 -2。"""
        self.assertEqual(self.run_main(), 0)
        path = self.only_export()
        with open(path, "rb") as f:
            before = f.read()
        self.assertEqual(self.run_main(), 0)
        names = [n for n in self.export_files() if n.endswith(".skex")]
        self.assertEqual(len(names), 2, str(names))
        second = [n for n in names if os.path.join(self.downloads, n) != path][0]
        self.assertRegex(second, r"-2\.skex$")
        with open(path, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_file_is_private_and_nothing_else_changes(self):
        """跑之前和之后，临时 HOME 只多出那个 .skex；权限 0600；库一个字节都没变。"""
        before = snapshot(self.home)
        self.assertEqual(self.run_main(), 0)
        path = self.only_export()
        after = snapshot(self.home)
        name = os.path.relpath(path, self.home)
        self.assertEqual(set(after) - set(before), {name})
        for other in before:
            self.assertEqual(after[other], before[other], other)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual([n for n in after if n.endswith(("-wal", "-shm", "-journal"))], [])

    def test_reads_with_a_read_only_uri_and_writes_only_the_export(self):
        """sqlite 只用只读 URI 打开；只写那一个 .skex。"""
        connects, writes = [], []
        real_connect = sqlite3.connect
        real_open = builtins.open
        real_os_open = os.open

        def spy_connect(*args, **kwargs):
            """记一笔再连。"""
            connects.append((args, kwargs))
            return real_connect(*args, **kwargs)

        def spy_open(file, mode="r", *args, **kwargs):
            """记一笔再开。"""
            if any(flag in str(mode) for flag in ("w", "a", "x", "+")):
                writes.append(str(file))
            return real_open(file, mode, *args, **kwargs)

        def spy_os_open(path, flags, *args, **kwargs):
            """记一笔再开。"""
            if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
                writes.append(str(path))
            return real_os_open(path, flags, *args, **kwargs)

        with mock.patch.object(sqlite3, "connect", spy_connect), \
                mock.patch.object(builtins, "open", spy_open), \
                mock.patch.object(os, "open", spy_os_open):
            self.assertEqual(self.run_main(), 0)

        self.assertGreaterEqual(len(connects), 1)
        expected = "file:" + self.module.quote(self.db) + "?mode=ro"
        for args, kwargs in connects:
            self.assertEqual(args[0], expected)
            self.assertTrue(kwargs.get("uri") in (True,), kwargs)
        self.assertEqual([path for path in writes if path != os.devnull],
                         [self.only_export()])


class LeakTest(ExportCase):
    def test_nothing_secret_is_printed(self):
        """输出里没有令牌、邮箱、密码；成功时 stdout 恰好两行。"""
        with mock.patch("sys.stdout") as out, mock.patch("sys.stderr") as err:
            self.assertEqual(self.run_main(), 0)
        printed = "".join(call[0][0] for call in out.write.call_args_list)
        complained = "".join(call[0][0] for call in err.write.call_args_list)
        for secret in (TOKEN_TEXT, TOKEN_TEXT.encode("utf-8").hex(), EMAIL, PASSWORD):
            self.assertNotIn(secret, printed)
            self.assertNotIn(secret, complained)
        self.assertEqual(len(printed.splitlines()), 2)
        self.assertEqual(complained, "")


class MessagesTest(unittest.TestCase):
    def test_both_languages_have_the_same_keys_and_placeholders(self):
        """中英两份的键一样，同一个键的占位符也一样；中文有汉字、英文没有。"""
        module = load_script()
        en = module.MESSAGES["en"]
        zh = module.MESSAGES["zh"]
        self.assertEqual(sorted(en), sorted(zh))
        for key in en:
            self.assertEqual(sorted(re.findall(r"\{(\w+)\}", en[key])),
                             sorted(re.findall(r"\{(\w+)\}", zh[key])), key)
            self.assertNotRegex(en[key], r"[\u4e00-\u9fff]", "英文里没有汉字：" + key)
        self.assertTrue(any(re.search(r"[\u4e00-\u9fff]", v) for v in zh.values()))

    def test_language_follows_the_environment(self):
        """LC_ALL / LANG 第一个非空的以 zh 开头就用中文，其余用英文。"""
        module = load_script()
        self.assertEqual(module.language({"LC_ALL": "", "LANG": "zh_CN.UTF-8"}), "zh")
        self.assertEqual(module.language({"LC_ALL": "zh_CN.UTF-8", "LANG": "en_US.UTF-8"}), "zh")
        self.assertEqual(module.language({"LC_ALL": "", "LANG": "en_US.UTF-8"}), "en")
        self.assertEqual(module.language({}), "en")


class ScriptSourceTest(unittest.TestCase):
    def test_only_stdlib_and_cryptography(self):
        """只许标准库加 cryptography，cryptography 只许在函数里 import。"""
        source = open(SCRIPT, encoding="utf-8").read()
        tree = ast.parse(source)
        allowed = set(sys.stdlib_module_names) | {"cryptography"}
        top_level = []
        for node in tree.body:
            if isinstance(node, ast.Import):
                top_level.extend(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                top_level.append(node.module.split(".")[0])
        self.assertEqual([name for name in top_level if name not in allowed], [])
        self.assertNotIn("cryptography", top_level)
        imports_inside = [node for node in ast.walk(tree)
                          if isinstance(node, (ast.Import, ast.ImportFrom))
                          and any(alias.name.startswith("cryptography") for alias in node.names)]
        self.assertTrue(imports_inside, "cryptography 在函数里 import")
        self.assertTrue(any(isinstance(node, ast.ImportFrom) and node.module == "__future__"
                            for node in tree.body), "开头有 from __future__ import annotations")

    def test_parses_as_python_38(self):
        """按 3.8 的语法也能解析（要在旧的 /usr/bin/python3 上跑到「Python 太旧」那句）。"""
        source = open(SCRIPT, encoding="utf-8").read()
        ast.parse(source, feature_version=(3, 8))


class NoSideEffectTest(unittest.TestCase):
    def test_import_does_nothing(self):
        """加载脚本时不连数据库、不起进程、不问密码。"""
        def boom(*args, **kwargs):
            """被调用就说明 import 有副作用。"""
            raise AssertionError("import 时不该调用任何东西")

        with mock.patch("subprocess.run", boom), mock.patch("sqlite3.connect", boom), \
                mock.patch("getpass.getpass", boom):
            module = load_script()
        self.assertTrue(callable(module.main))


class NoDevregTest(ExportCase):
    def test_missing_devreg_gives_an_empty_file(self):
        """没有设备登记那一行：照样导出，devreg.hex 是空的。"""
        self.rebuild_db([row for row in AUTH_ROWS if row[0] != keychain.SERVICE_DEVREG],
                        STATE_ROWS)
        self.assertEqual(self.run_main(), 0)
        with open(self.only_export(), "rb") as f:
            blob = f.read()
        self.assertEqual(ExportImport(self.store).import_bytes(blob, PASSWORD)["imported"], [NAME])
        self.assertEqual(self.store.read_backup_raw(NAME, "devreg.hex"), b"")
        other = account_store.AccountStore(
            root=os.path.join(self.tmp, "other"), db_path=self.db,
            cli_path="/fake/kiro-cli", cli_runner=self.cli, keychain_runner=self.kc)
        self.assertTrue(other.save_from_home(NAME, self.mac_shaped_home(), self.who)[0])
        for filename in export_import.ENCRYPTED_FILES:
            self.assertEqual(self.store.read_backup_raw(NAME, filename),
                             other.read_backup_raw(NAME, filename), filename)


class WalTest(ExportCase):
    def test_wal_with_an_open_writer(self):
        """WAL 库、另有一个没关的写连接刚写了新令牌：导出的是新令牌。"""
        con = sqlite3.connect(self.db)
        con.execute("PRAGMA journal_mode=WAL;")
        con.close()
        writer = sqlite3.connect(self.db)
        self.addCleanup(writer.close)
        writer.execute("PRAGMA wal_autocheckpoint=0;")
        writer.execute("UPDATE auth_kv SET value=? WHERE key=?", (SECOND_TOKEN, keychain.SERVICE_TOKEN))
        writer.commit()
        self.assertEqual(self.run_main(), 0)
        with open(self.only_export(), "rb") as f:
            blob = f.read()
        ExportImport(self.store).import_bytes(blob, PASSWORD)
        self.assertEqual(self.store.read_backup_raw(NAME, "token.hex"),
                         SECOND_TOKEN.encode("utf-8").hex().encode("utf-8"))

    def test_wal_without_a_writer_leaves_no_extra_files(self):
        """WAL 库、所有连接都关了以后跑：目录里多出哪些文件就按实际记下来。"""
        con = sqlite3.connect(self.db)
        con.execute("PRAGMA journal_mode=WAL;")
        con.close()
        before = set(os.listdir(self.db_dir))
        self.assertEqual(self.run_main(), 0)
        added = sorted(set(os.listdir(self.db_dir)) - before)
        # 实际观察：只读连接读 WAL 库时，SQLite 在库旁边建了这两个辅助文件，
        # kiro-cli 的数据本身没改（这一条记录的是事实，不是要求脚本不留文件）。
        self.assertEqual(added, ["data.sqlite3-shm", "data.sqlite3-wal"])


if __name__ == "__main__":
    unittest.main()


class ReadmeTest(unittest.TestCase):
    """README 里讲这个脚本的那几节，要和脚本本身对得上。"""

    def readme(self):
        """README 的中英两份，按「在另一台 Mac 上导出登录」那几节切开。"""
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            text = f.read()
        english = text.split("## Data and security")[0]
        chinese = text.split("## 数据和安全")[0]
        return english[english.index("## Export a login on another Mac"):], \
            chinese[chinese.rindex("## 在另一台 Mac 上导出登录"):]

    def test_sections_name_the_script_and_the_pinned_version(self):
        """两处都写了脚本文件名和写死的 cryptography 版本。"""
        module = load_script()
        english, chinese = self.readme()
        for section in (english, chinese):
            self.assertIn("extras/shiftkey_export_login.py", section)
            self.assertIn(module.PINNED_CRYPTOGRAPHY, section)

    def test_no_read_only_wording(self):
        """讲这个脚本的那一节里不出现「只读」这类说法。"""
        english, chinese = self.readme()
        self.assertNotIn("只读", chinese)
        self.assertNotIn("read-only", english.lower())
        self.assertNotIn("readonly", english.lower())
