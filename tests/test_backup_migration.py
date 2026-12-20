"""备份加密的保存、迁移和恢复：迁移失败保住原文件，钥匙没了不删文件。"""
from __future__ import annotations

import os
import stat
import unittest
from unittest import mock

import _support  # noqa: F401
from _support import TempCase, make_db, whoami_text, EU_ARN, US_ARN

import account_store
import backup_crypto
import diagnose
import i18n

EMAIL = "test.user@example.com"


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


class MigrationTests(TempCase):
    def enable_key(self):
        """让假钥匙串走正常的备份钥匙流程（44 → 生成）。"""
        self.kc.backup_key_fail = 0

    def save_plain_backup(self):
        self.kc.backup_key_fail = 52     # 没有钥匙：照旧写明文（老版本的行为）
        ok, msg = self.store.save_account("acct")
        self.assertTrue(ok, msg)
        d = os.path.join(self.root, "acct")
        for filename in ("token.hex", "devreg.hex", "auth_kv.tsv"):
            blob = read_bytes(os.path.join(d, filename))
            self.assertFalse(blob.startswith(backup_crypto.MAGIC), filename)
        self.enable_key()
        return d

    def test_plain_backup_still_switches_before_migration(self):
        d = self.save_plain_backup()
        # 迁移前：明文的旧备份照常能切换
        ok, msg = self.store.use_account("acct")
        self.assertTrue(ok, msg)
        self.assertTrue(os.path.isfile(os.path.join(d, "token.hex")))

    def test_migration_encrypts_and_everything_still_works(self):
        d = self.save_plain_backup()
        results = self.store.migrate_backups_to_encrypted()
        self.assertEqual([r for r in results if not r[2]], [], "迁移不该有失败")
        # 迁移后三个文件都是加密格式，state.tsv / whoami.json 保持明文
        for filename in ("token.hex", "devreg.hex", "auth_kv.tsv"):
            blob = read_bytes(os.path.join(d, filename))
            self.assertTrue(blob.startswith(backup_crypto.MAGIC), filename)
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(os.stat(os.path.join(d, filename)).st_mode), 0o600)
        self.assertFalse(read_bytes(os.path.join(d, "state.tsv")).startswith(backup_crypto.MAGIC))
        # 切换照常能用
        ok, msg = self.store.use_account("acct")
        self.assertTrue(ok, msg)
        # 刷新额度要用的 auth_kv 那几行照常读得到
        self.assertTrue(self.store.login_rows("acct"), "login_rows 不该是空的")
        # 改名以后照常能用（AAD 不带账号名）
        ok, msg = self.store.rename_account("acct", "renamed")
        self.assertTrue(ok, msg)
        ok, msg = self.store.use_account("renamed")
        self.assertTrue(ok, msg)

    def test_relogin_replaces_backup_and_stays_encrypted(self):
        self.enable_key()
        ok, msg = self.store.save_account("acct")
        self.assertTrue(ok, msg)
        home = os.path.join(self.tmp, "staged-home")
        db = self.store.staged_db_path(home)
        os.makedirs(os.path.dirname(db))
        make_db(db)
        # staged 数据库默认的 Kiro 区域是 EU
        ok, msg = self.store.replace_from_home("acct", home,
                                               whoami_text(EMAIL, EU_ARN), EMAIL, EU_ARN)
        self.assertTrue(ok, msg)
        # 重新登录后的备份还是加密的，且能切换
        self.assertTrue(read_bytes(os.path.join(self.root, "acct", "token.hex"))
                        .startswith(backup_crypto.MAGIC))
        ok, msg = self.store.use_account("acct")
        self.assertTrue(ok, msg)

    def test_migration_keeps_file_when_readback_differs(self):
        d = self.save_plain_backup()
        before = {name: read_bytes(os.path.join(d, name))
                  for name in ("token.hex", "devreg.hex", "auth_kv.tsv")}
        real_encrypt = backup_crypto.encrypt

        def corrupt_encrypt(raw, filename, key):
            blob = real_encrypt(raw, filename, key)
            return blob[:-1] + bytes([blob[-1] ^ 0xFF])    # 模拟写坏一个字节

        with mock.patch.object(backup_crypto, "encrypt", side_effect=corrupt_encrypt):
            results = self.store.migrate_backups_to_encrypted()
        # 读回比对不上：一个都不替换，原文件一字节没动
        self.assertTrue(results and all(not ok for _n, _f, ok, _why in results))
        for filename in ("token.hex", "devreg.hex", "auth_kv.tsv"):
            self.assertEqual(read_bytes(os.path.join(d, filename)), before[filename])
        # 临时文件也清掉了
        self.assertEqual([n for n in os.listdir(d) if n.endswith(".migrating")], [])

    def test_migration_keeps_file_when_decrypted_differs_byte_wise(self):
        """decrypt 成功但解出来的内容和原文不一样：逐字节比对必须拦住。

        上面那条改坏的是密文（GCM 校验先报错，走不到逐字节比对）；这条让
        decrypt 正常返回、但内容和原文差一个字节，专门管住 if decrypted != raw。"""
        d = self.save_plain_backup()
        before = {name: read_bytes(os.path.join(d, name))
                  for name in ("token.hex", "devreg.hex", "auth_kv.tsv")}
        real_decrypt = backup_crypto.decrypt

        def lying_decrypt(blob, filename, key):
            raw = real_decrypt(blob, filename, key)
            return raw[:-1] + bytes([raw[-1] ^ 0xFF])    # 解开成功，内容却差一个字节

        with mock.patch.object(backup_crypto, "decrypt", side_effect=lying_decrypt):
            results = self.store.migrate_backups_to_encrypted()
        self.assertTrue(results)
        for _name, _filename, ok, why in results:
            self.assertFalse(ok)
            self.assertEqual(why, "account_store.migrate_verify_failed")
        # 原文件一字节没动，临时文件也清掉了
        for filename in ("token.hex", "devreg.hex", "auth_kv.tsv"):
            self.assertEqual(read_bytes(os.path.join(d, filename)), before[filename])
        self.assertEqual([n for n in os.listdir(d) if n.endswith(".migrating")], [])

    def test_write_refuses_to_downgrade_encrypted_backup(self):
        """目标是加密文件、钥匙串读不到：不写、返回失败，原文件一个字节没动；
        目标不在或本来就是明文时，照旧写明文。"""
        d = self.save_plain_backup()
        self.store.migrate_backups_to_encrypted()
        before = {name: read_bytes(os.path.join(d, name))
                  for name in ("token.hex", "devreg.hex", "auth_kv.tsv")}
        backup_crypto.reset_cached_key()
        self.kc.backup_key_fail = 52     # 钥匙串暂时读不到
        self.assertFalse(self.store._write_backup_file(d, "token.hex", "new-token-hex"))
        self.assertEqual(read_bytes(os.path.join(d, "token.hex")), before["token.hex"])
        self.assertFalse(self.store._write_backup_file(d, "auth_kv.tsv", "k\tv\n"))
        self.assertEqual(read_bytes(os.path.join(d, "auth_kv.tsv")), before["auth_kv.tsv"])
        # 目标不在 → 照旧写明文（老行为）
        os.unlink(os.path.join(d, "devreg.hex"))
        self.assertTrue(self.store._write_backup_file(d, "devreg.hex", "plain-devreg"))
        self.assertEqual(read_bytes(os.path.join(d, "devreg.hex")), b"plain-devreg")

    def test_resaving_encrypted_backup_without_key_fails_and_keeps_files(self):
        """重新备份一份已是加密的备份、钥匙串读不到：整个保存失败，文件原样。"""
        d = self.save_plain_backup()
        self.store.migrate_backups_to_encrypted()
        before = {name: read_bytes(os.path.join(d, name))
                  for name in ("token.hex", "devreg.hex", "auth_kv.tsv")}
        backup_crypto.reset_cached_key()
        self.kc.backup_key_fail = 52
        ok, msg = self.store.save_account("acct")
        self.assertFalse(ok)
        self.assertEqual(msg, i18n.t("account_store.save_needs_key"))
        for filename in ("token.hex", "devreg.hex", "auth_kv.tsv"):
            self.assertEqual(read_bytes(os.path.join(d, filename)), before[filename])

    def test_key_missing_marks_locked_and_keeps_files(self):
        d = self.save_plain_backup()
        self.store.migrate_backups_to_encrypted()
        # 钥匙「没了」：假钥匙串里没有这条（44），但现在有加密文件
        self.kc.backup_key_fail = backup_crypto.NOT_FOUND
        backup_crypto.reset_cached_key()
        self.kc.writes.clear()     # 只看这次有没有新生成
        ok, msg = self.store.use_account("acct")
        self.assertFalse(ok)
        self.assertEqual(msg, i18n.t("account_store.backup_locked"))
        # 文件不删、不生成新钥匙
        for filename in ("token.hex", "devreg.hex", "auth_kv.tsv"):
            self.assertTrue(os.path.isfile(os.path.join(d, filename)), filename)
        self.assertEqual([a for a in self.kc.writes if a[0] == backup_crypto.KEY_SERVICE], [])
        # 列表里这行带 backup_locked 标记
        accounts = self.store.list_accounts()["accounts"]
        me = [a for a in accounts if a["name"] == "acct"][0]
        self.assertTrue(me["backup_locked"])
        self.assertEqual(me["backup_state"], "missing")

    def test_keychain_unreachable_marks_state(self):
        d = self.save_plain_backup()
        self.store.migrate_backups_to_encrypted()
        backup_crypto.reset_cached_key()
        self.kc.backup_key_fail = 51     # 别的退出码：暂时读不到
        locked, state = self.store.backup_locked("acct")
        self.assertTrue(locked)
        self.assertEqual(state, "unavailable")
        ok, msg = self.store.use_account("acct")
        self.assertFalse(ok)
        self.assertIn("51", msg)

    def test_export_then_import_roundtrips_plaintext(self):
        d = self.save_plain_backup()
        # 导出的是明文内容（.skex 里不加密），先记下原样
        original = {name: read_bytes(os.path.join(d, name))
                    for name in ("token.hex", "devreg.hex", "auth_kv.tsv")}
        self.store.migrate_backups_to_encrypted()
        import export_import
        flow = export_import.ExportImport(self.store)
        out_dir = os.path.join(self.tmp, "out")
        path, _size = flow.export_to_file("unit-test-password", directory=out_dir)
        # 换一个没有钥匙的环境导入：那边写明文，内容和导出的明文一致
        backup_crypto.reset_cached_key()
        self.kc.backup_key_fail = 52
        other_root = os.path.join(self.tmp, "other-accounts")
        os.makedirs(other_root)
        other = account_store.AccountStore(
            root=other_root, db_path=self.db, cli_path="/fake/kiro-cli",
            cli_runner=self.cli, keychain_runner=self.kc)
        with open(path, "rb") as f:
            result = export_import.ExportImport(other).import_bytes(
                f.read(), "unit-test-password")
        self.assertEqual(result["imported"], ["acct"])
        for filename in ("token.hex", "devreg.hex", "auth_kv.tsv"):
            got = read_bytes(os.path.join(other_root, "acct", filename))
            self.assertEqual(got, original[filename], filename)


class DiagnoseBackupTests(TempCase):
    """自检的「备份加密」一项：全加密=正常；有明文=不稳；钥匙串读不到=有问题。"""

    def item(self):
        return diagnose.check_backup_encryption(self.store)

    def test_all_encrypted_is_ok(self):
        self.kc.backup_key_fail = 0
        self.assertTrue(self.store.save_account("acct")[0])
        self.assertEqual(self.store.migrate_backups_to_encrypted(), [])
        item = self.item()
        self.assertEqual(item["status"], "ok")
        self.assertEqual(item["detail"], i18n.t("dg.backup_all_encrypted"))

    def test_plaintext_left_is_unstable_with_count(self):
        # 先在没有钥匙时保存（明文），再把钥匙接上（还没迁移过）
        self.kc.backup_key_fail = 52
        self.assertTrue(self.store.save_account("acct")[0])
        backup_crypto.reset_cached_key()
        self.kc.backup_key_fail = 0
        # fail=0 + backup_key=None 其实是「钥匙串 44 找不到」，自检只读时不算有钥匙；
        # 要测「有钥匙、还有明文」就得真的放一把钥匙
        self.kc.backup_key = bytes(range(32)).hex()
        item = self.item()
        self.assertEqual(item["status"], "unstable")
        self.assertEqual(item["detail"],
                         i18n.t("dg.backup_plain_left", count=3))
        self.assertEqual(item["advice"], i18n.t("dg.backup_migrate_hint"))

    def test_keychain_unreachable_is_a_problem_with_reason(self):
        self.kc.backup_key_fail = 51
        item = self.item()
        self.assertEqual(item["status"], "problem")
        self.assertEqual(item["detail"], i18n.t("dg.backup_unreadable", why=51))

    def test_key_missing_is_a_problem_pointing_at_relogin(self):
        self.kc.backup_key_fail = 0
        self.kc.backup_key = bytes(range(32)).hex()
        self.assertTrue(self.store.save_account("acct")[0])
        self.kc.backup_key = None                     # 钥匙「没了」
        self.kc.backup_key_fail = backup_crypto.NOT_FOUND
        backup_crypto.reset_cached_key()              # 内存里缓存的钥匙也一并清掉
        item = self.item()
        self.assertEqual(item["status"], "problem")
        self.assertEqual(item["detail"], i18n.t("dg.backup_key_missing"))
        self.assertEqual(item["advice"], diagnose.relogin_advice())

    def test_keychain_44_without_encrypted_files_never_writes_a_key(self):
        """新装机器（44、还没有加密文件）：自检只看，绝不生成钥匙写进钥匙串。"""
        # 先在没有钥匙时保存（备份全是明文），再让钥匙串回 44
        self.kc.backup_key_fail = 52
        self.assertTrue(self.store.save_account("acct")[0])
        backup_crypto.reset_cached_key()
        self.kc.backup_key_fail = backup_crypto.NOT_FOUND
        item = self.item()
        self.assertEqual(item["status"], "unstable")
        self.assertEqual(item["detail"], i18n.t("dg.backup_plain_left", count=3))
        self.assertEqual(item["advice"], i18n.t("dg.backup_encrypt_next_start"))
        # add-generic-password 一次都没调：自检里连备份钥匙都不许生成
        self.assertEqual([w for w in self.kc.writes if w[0] == backup_crypto.KEY_SERVICE], [])
        self.assertIsNone(self.kc.backup_key)

    def test_keychain_44_without_any_backup_is_ok(self):
        """44、一份备份都没有：正常，也不写钥匙串。"""
        self.kc.backup_key_fail = backup_crypto.NOT_FOUND
        item = self.item()
        self.assertEqual(item["status"], "ok")
        self.assertEqual(item["detail"], i18n.t("dg.backup_all_encrypted"))
        self.assertEqual([w for w in self.kc.writes if w[0] == backup_crypto.KEY_SERVICE], [])

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root 读得了 chmod 000 的文件")
    @unittest.skipIf(os.name == "nt", "chmod 000 does not make a file unreadable on Windows")
    def test_unreadable_files_with_44_is_a_problem(self):
        """accounts 下有读不了的文件（chmod 000，结束改回来）、钥匙串 44：
        说不准有没有加密备份，自检按「钥匙没了」报问题，也不写钥匙串。"""
        path = os.path.join(self.root, "acct", "token.hex")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(b"maybe-encrypted")
        os.chmod(path, 0o000)
        self.addCleanup(os.chmod, path, 0o644)
        self.kc.backup_key_fail = backup_crypto.NOT_FOUND
        item = self.item()
        self.assertEqual(item["status"], "problem")
        self.assertEqual(item["detail"], i18n.t("dg.backup_key_missing"))
        self.assertEqual([w for w in self.kc.writes if w[0] == backup_crypto.KEY_SERVICE], [])

    def test_the_item_is_part_of_the_self_check(self):
        # 边界：run() 组装的项里有「备份加密」
        seen = []

        def capture(specs, **kw):
            seen.extend(spec["key"] for spec in specs)
            return diagnose.run_checks(specs, **kw)

        diagnose.run(store=self.store, cli_runner=lambda *a: "",
                     connector=lambda host, timeout=5.0: (True, 0.01),
                     process_runner=lambda args, timeout: _support.Proc(1, ""),
                     runner=capture)
        self.assertIn("backup", seen)
        self.assertIn("processes", seen)


class PageBackupUiTests(unittest.TestCase):
    """页面检查：备份「解不开」的样子；自检「备份加密」的三种结果（见 ui_page_probe.mjs）。"""

    def probe(self, case):
        run = unittest.subprocess_run = __import__("subprocess").run(
            ["node", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                  "ui_page_probe.mjs"), case],
            cwd=os.path.dirname(os.path.abspath(__file__)),
            capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_locked_backup_row_is_marked_in_zh_and_en(self):
        self.probe("backup-locked")

    def test_diagnose_backup_item_renders_three_states(self):
        self.probe("backup-diagnose")


if __name__ == "__main__":
    unittest.main()
