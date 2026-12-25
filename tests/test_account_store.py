"""凭证存取：原始字节不丢尾、备份↔还原逐字节一致、老格式仍可读。"""
from __future__ import annotations

import os
import stat
import subprocess
import threading
import time
import unittest
from unittest import mock

import _support
from _support import FakeKeychain, TempCase, read_kv, read_state, fake_cli, set_token

import account_store
import backup_files
import diagnose
import keychain
import server


class SaveTests(TempCase):
    def test_save_keeps_every_trailing_byte(self):
        raw = b'{"token":"abc"} \t\n'
        set_token(self.db, raw.decode("utf-8"))
        self.kc.items[keychain.SERVICE_TOKEN] = b"stale-in-keychain"
        ok, msg = self.store.save_account("acct")
        self.assertTrue(ok, msg)
        path = os.path.join(self.root, "acct", "token.hex")
        with open(path, encoding="utf-8") as f:
            stored = f.read()
        self.assertEqual(stored, raw.hex())
        self.assertEqual(bytes.fromhex(stored), raw)

    def test_save_does_not_truncate_a_whitespace_only_tail(self):
        set_token(self.db, "payload\n")
        self.store.save_account("acct")
        with open(os.path.join(self.root, "acct", "token.hex"), encoding="utf-8") as f:
            self.assertEqual(f.read(), b"payload\n".hex())

    def test_save_writes_all_four_blocks(self):
        ok, _ = self.store.save_account("acct")
        self.assertTrue(ok)
        d = os.path.join(self.root, "acct")
        for name in ("token.hex", "devreg.hex", "auth_kv.tsv", "state.tsv", "whoami.json"):
            self.assertTrue(os.path.isfile(os.path.join(d, name)), name)

        with open(os.path.join(d, "auth_kv.tsv"), encoding="utf-8") as f:
            kv = dict(line.split("\t", 1) for line in f.read().splitlines() if "\t" in line)
        self.assertEqual(set(kv), {k for k, _ in _support.AUTH_KV_ROWS})
        self.assertEqual(kv["kirocli:odic:token"], b"TOKEN-IN-DB".hex().upper())

        with open(os.path.join(d, "state.tsv"), encoding="utf-8") as f:
            st = dict(line.split("\t", 1) for line in f.read().splitlines() if "\t" in line)
        self.assertEqual(st["auth.idc.region"], "hex:" + b'"us-east-1"'.hex().upper())

    def test_save_without_login_refuses(self):
        self.store.cli_runner = fake_cli(output="")
        ok, msg = self.store.save_account("acct")
        self.assertFalse(ok)
        self.assertIn("没有登录", msg)

    def test_save_without_token_refuses(self):
        self.kc.items.pop(keychain.SERVICE_TOKEN)
        subprocess.run(["sqlite3", self.db,
                        "DELETE FROM auth_kv WHERE key='kirocli:odic:token';"], check=True)
        ok, msg = self.store.save_account("acct")
        self.assertFalse(ok)
        self.assertIn("取不到登录令牌", msg)
        self.assertFalse(os.path.isdir(os.path.join(self.root, "acct")))

    def test_save_rejects_bad_name(self):
        ok, msg = self.store.save_account("../etc")
        self.assertFalse(ok)
        self.assertIn("账号名", msg)


class UseTests(TempCase):
    def test_round_trip_is_byte_identical(self):
        before_kv = read_kv(self.db)
        before_state = read_state(self.db)
        before_kc = dict(self.kc.items)

        self.store.save_account("acct")

        # 破坏现场：换掉钥匙串、改掉库里的值
        self.kc.items[keychain.SERVICE_TOKEN] = b"other"
        self.kc.items[keychain.SERVICE_DEVREG] = b"other"
        subprocess.run(["sqlite3", self.db,
                        "UPDATE auth_kv SET value='zzz';"
                        "UPDATE state SET value='zzz';"], check=True)

        ok, msg = self.store.use_account("acct")
        self.assertTrue(ok, msg)
        self.assertEqual(self.kc.items, before_kc)
        self.assertEqual(read_kv(self.db), before_kv)
        self.assertEqual(read_state(self.db), before_state)

    def test_use_records_last_switch(self):
        self.store.save_account("acct")
        self.store.use_account("acct")
        info = self.store.last_switch()
        self.assertEqual(info["name"], "acct")
        self.assertEqual(info["email"], "test.user@example.com")

    def test_use_missing_token_does_not_touch_keychain(self):
        self.store.save_account("acct")
        os.remove(os.path.join(self.root, "acct", "token.hex"))
        self.kc.writes.clear()
        ok, msg = self.store.use_account("acct")
        self.assertFalse(ok)
        self.assertIn("令牌缺失", msg)
        self.assertEqual(self.kc.writes, [])

    def test_use_reports_keychain_write_failure(self):
        self.store.save_account("acct")
        self.kc.fail_write = True
        ok, msg = self.store.use_account("acct")
        self.assertFalse(ok)
        self.assertIn("钥匙串", msg)

    def test_use_unknown_account(self):
        ok, msg = self.store.use_account("nope")
        self.assertFalse(ok)
        self.assertIn("没有叫", msg)

    def test_reads_legacy_state_tsv_plain_values(self):
        self.store.save_account("acct")
        with open(os.path.join(self.root, "acct", "state.tsv"), "w", encoding="utf-8") as f:
            f.write("auth.idc.region\tap-southeast-1\n")
        ok, _ = self.store.use_account("acct")
        self.assertTrue(ok)
        self.assertEqual(read_state(self.db)["auth.idc.region"], b"ap-southeast-1".hex().upper())

    def test_reads_legacy_token_hex_with_file_newline(self):
        self.store.save_account("acct")
        path = os.path.join(self.root, "acct", "token.hex")
        with open(path, encoding="utf-8") as f:
            hexval = f.read()
        with open(path, "w", encoding="utf-8") as f:
            f.write(hexval + "\n")     # 老备份文件尾部有换行
        self.assertEqual(self.store.read_token_bytes("acct"), bytes.fromhex(hexval))

    def test_corrupt_token_hex_is_rejected(self):
        self.store.save_account("acct")
        with open(os.path.join(self.root, "acct", "token.hex"), "w", encoding="utf-8") as f:
            f.write("zz-not-hex")
        self.assertIsNone(self.store.read_token_bytes("acct"))


class ListTests(TempCase):
    def test_list_marks_current_account(self):
        self.store.save_account("acct")
        data = self.store.list_accounts()
        self.assertEqual(data["current_email"], "test.user@example.com")
        self.assertEqual(len(data["accounts"]), 1)
        row = data["accounts"][0]
        self.assertTrue(row["current"])
        self.assertEqual(row["region"], "us-east-1")
        self.assertEqual(row["uin"], "123456789012")
        self.assertEqual(row["profile"], "KiroProfile-eu-central-1")

    def test_rename_and_remove(self):
        self.store.save_account("acct")
        ok, _ = self.store.rename_account("acct", "renamed")
        self.assertTrue(ok)
        self.assertEqual(self.store.names(), ["renamed"])
        ok, _ = self.store.rename_account("renamed", "renamed")
        self.assertFalse(ok)
        ok, _ = self.store.remove_account("renamed")
        self.assertTrue(ok)
        self.assertEqual(self.store.names(), [])


OTHER_EMAIL = "other.person@example.com"


class DisplayCacheTests(TempCase):
    """页面显示用的当前账号：登录那几行没变就不再跑 whoami（它要联网，慢时 20 秒），变了才跑。"""

    def setUp(self):
        super().setUp()
        self.whoami_runs = 0
        self.during_whoami = None                 # 想在 whoami 跑的时候做点什么，就放这里
        # 假 kiro-cli：像真的一样，按数据库里现在的令牌报邮箱
        self.emails = {"TOKEN-IN-DB": "test.user@example.com", "OTHER-TOKEN": OTHER_EMAIL}
        self.store.cli_runner = self.cli_by_db

    def cli_by_db(self, args, inp=None):
        self.whoami_runs += 1
        if self.during_whoami:
            self.during_whoami()
        token = read_kv(self.db).get("kirocli:odic:token", "")
        email = self.emails.get(bytes.fromhex(token).decode() if token else "", "")
        if not email:
            return _support.Proc(0, '{"account":null}\n')
        return _support.Proc(0, _support.WHOAMI.replace("test.user@example.com", email))

    def set_token(self, value):
        subprocess.run(["sqlite3", self.db,
                        f"UPDATE auth_kv SET value='{value}' WHERE key='kirocli:odic:token';"], check=True)

    def test_looking_again_reuses_the_last_whoami(self):
        self.assertEqual(self.store.list_accounts()["current_email"], "test.user@example.com")
        self.assertEqual(self.store.current_for_display()["email"], "test.user@example.com")
        self.assertEqual(self.store.list_accounts()["current_email"], "test.user@example.com")
        self.assertEqual(self.whoami_runs, 1)

    def test_a_new_login_runs_whoami_again(self):
        self.store.current_for_display()
        self.set_token("OTHER-TOKEN")
        self.assertEqual(self.store.current_for_display()["email"], OTHER_EMAIL)
        self.assertEqual(self.whoami_runs, 2)

    def test_identity_rows_count_too(self):
        self.store.current_for_display()
        subprocess.run(["sqlite3", self.db, "UPDATE state SET value='https://d-0000000000.awsapps.com/start/'"
                        " WHERE key='auth.idc.start-url';"], check=True)
        self.store.current_for_display()
        self.assertEqual(self.whoami_runs, 2)

    def test_switching_back_and_forth_always_shows_the_right_account(self):
        self.assertTrue(self.store.save_account("me")[0])
        self.set_token("OTHER-TOKEN")
        self.assertTrue(self.store.save_account("other")[0])
        for name, email in (("me", "test.user@example.com"), ("other", OTHER_EMAIL),
                            ("me", "test.user@example.com"), ("other", OTHER_EMAIL)):
            with self.subTest(switch_to=name):
                self.assertTrue(self.store.use_account(name)[0])
                data = self.store.list_accounts()
                self.assertEqual(data["current_email"], email)
                self.assertEqual([a["name"] for a in data["accounts"] if a["current"]], [name])

    def test_whoami_without_an_email_is_not_remembered(self):
        self.emails.clear()                       # 网络出错或没登录：whoami 报不出邮箱
        self.assertEqual(self.store.current_for_display()["email"], "")
        self.emails["TOKEN-IN-DB"] = "test.user@example.com"
        self.assertEqual(self.store.current_for_display()["email"], "test.user@example.com")
        self.assertEqual(self.whoami_runs, 2)

    def test_a_login_change_while_whoami_runs_is_not_remembered(self):
        self.during_whoami = lambda: self.set_token("OTHER-TOKEN")
        self.store.current_for_display()          # 跑的时候换了号：这次结果不能记
        self.during_whoami = None
        self.set_token("TOKEN-IN-DB")             # 又换回来了，和跑之前那一刻一模一样
        self.assertEqual(self.store.current_for_display()["email"], "test.user@example.com")
        self.assertEqual(self.whoami_runs, 2, "跑的时候登录变了，结果就不能拿来用")

    def test_without_login_rows_nothing_is_remembered(self):
        os.remove(self.db)
        _support.make_db(self.db, auth_rows=[])
        self.store.current_for_display()
        self.store.current_for_display()
        self.assertEqual(self.whoami_runs, 2)

    def test_current_still_runs_whoami_every_time(self):
        self.store.current()
        self.store.current()
        self.store.current_for_display()          # 刚才那次记下来了，这次不用再跑
        self.assertEqual(self.whoami_runs, 2)

    def test_looks_at_the_same_time_run_whoami_once(self):
        started, release = threading.Event(), threading.Event()

        def slow():
            started.set()
            release.wait(5)

        self.during_whoami = slow
        results = []
        threads = [threading.Thread(target=lambda: results.append(self.store.current_for_display()))
                   for _ in range(3)]
        threads[0].start()
        self.assertTrue(started.wait(5))
        for t in threads[1:]:
            t.start()
        time.sleep(0.1)                           # 另外两个都在等第一个
        release.set()
        for t in threads:
            t.join(5)
        self.assertEqual([r["email"] for r in results], ["test.user@example.com"] * 3)
        self.assertEqual(self.whoami_runs, 1)


class ParseTests(unittest.TestCase):
    def test_parse_whoami_full_output(self):
        info = account_store.parse_whoami(_support.WHOAMI)
        self.assertEqual(info["email"], "test.user@example.com")
        self.assertEqual(info["region"], "us-east-1")
        self.assertEqual(info["accountType"], "IamIdentityCenter")
        self.assertEqual(info["profile"], "KiroProfile-eu-central-1")
        self.assertEqual(info["uin"], "123456789012")

    def test_parse_whoami_first_line_only(self):
        info = account_store.parse_whoami(_support.WHOAMI.splitlines()[0])
        self.assertEqual(info["email"], "test.user@example.com")
        self.assertEqual(info["uin"], "")

    def test_parse_whoami_garbage(self):
        self.assertEqual(account_store.parse_whoami("nope")["email"], "")


EMAIL = "test.user@example.com"
EU_ARN = _support.EU_ARN
US_ARN = _support.US_ARN
whoami_text = _support.whoami_text


class KiroRegionParseTests(unittest.TestCase):
    """Kiro 区域写在 Kiro 配置的 ARN 里，和登录区域（whoami 里的 region）是两回事。"""

    def test_whoami_carries_the_kiro_region(self):
        self.assertEqual(account_store.parse_whoami(_support.WHOAMI)["kiro_region"], "eu-central-1")
        self.assertEqual(account_store.parse_whoami(whoami_text(EMAIL, US_ARN))["kiro_region"], "us-east-1")
        info = account_store.parse_whoami(whoami_text(EMAIL))
        self.assertEqual(info["kiro_region"], "")
        self.assertEqual(info["region"], "us-east-1", "登录区域照旧")

    def test_profile_value_new_and_old_forms(self):
        new = '{"arn":"%s","profile_name":"KiroProfile-us-east-1","device_code_disabled":false}' % US_ARN
        self.assertEqual(account_store.parse_profile(new),
                         {"arn": US_ARN, "name": "KiroProfile-us-east-1", "region": "us-east-1"})
        self.assertEqual(account_store.parse_profile(EU_ARN),
                         {"arn": EU_ARN, "name": "", "region": "eu-central-1"})
        self.assertEqual(account_store.parse_profile('"%s"' % EU_ARN)["region"], "eu-central-1")
        for junk in ("", "nope", '{"arn":"arn:aws:s3:::bucket"}', '{"profile_name":"x"}', "[1,2]"):
            self.assertEqual(account_store.parse_profile(junk), account_store.EMPTY_PROFILE, junk)

    def test_login_key(self):
        a = account_store.login_key({"email": "A.B@Example.com", "startUrl": "https://d-1.awsapps.com/start/"})
        b = account_store.login_key({"email": "a.b@example.com", "startUrl": "https://d-1.awsapps.com/start"})
        self.assertEqual(a, b)
        self.assertNotEqual(a, account_store.login_key(
            {"email": "a.b@example.com", "startUrl": "https://d-2.awsapps.com/start/"}))
        self.assertIsNone(account_store.login_key({"email": "", "startUrl": "x"}))


class KiroRegionStoreTests(TempCase):
    def test_current_profile_reads_the_database_row(self):
        _support.set_profile(self.db, US_ARN)
        self.assertEqual(self.store.current_profile(),
                         {"arn": US_ARN, "name": "KiroProfile-us-east-1", "region": "us-east-1"})
        self.assertEqual(self.cli.calls, [], "读区域不用联网跑 whoami")

    def test_current_profile_old_plain_row_and_no_row(self):
        self.assertEqual(self.store.current_profile()["region"], "eu-central-1")
        _support.set_profile(self.db, "")
        self.assertEqual(self.store.current_profile(), account_store.EMPTY_PROFILE)

    def test_current_login_region_reads_the_state_row(self):
        self.assertEqual(self.store.current_login_region(), "us-east-1")
        self.assertEqual(self.cli.calls, [], "读登录区域只查数据库，不跑命令")
        self.store.db_path = os.path.join(self.tmp, "missing.sqlite3")
        self.assertEqual(self.store.current_login_region(), "")

    def test_current_login_region_unquotes_json_and_rejects_junk(self):
        _support.set_state_region(self.db, '"ap-southeast-1"')
        self.assertEqual(self.store.current_login_region(), "ap-southeast-1")
        for junk in ("not a region", '"unterminated'):
            _support.set_state_region(self.db, junk)
            self.assertEqual(self.store.current_login_region(), "", junk)

    def test_backup_region_comes_from_the_saved_state_row(self):
        _support.set_profile(self.db, US_ARN)
        self.store.save_account("a", whoami_text(EMAIL, EU_ARN))
        self.assertEqual(self.store.backup_profile("a")["arn"], US_ARN,
                         "切换时写回的是 state 那一行，以它为准")

    def test_backup_region_falls_back_to_whoami(self):
        self.store.save_account("a", whoami_text(EMAIL, EU_ARN))
        with open(os.path.join(self.root, "a", "state.tsv"), "w", encoding="utf-8") as f:
            f.write("auth.idc.region\thex:" + b"us-east-1".hex() + "\n")
        prof = self.store.backup_profile("a")
        self.assertEqual(prof["region"], "eu-central-1")
        self.assertEqual(prof["name"], "KiroProfile-eu-central-1")

    def test_backup_without_any_region(self):
        _support.set_profile(self.db, "")
        self.store.save_account("a", whoami_text(EMAIL))
        self.assertEqual(self.store.backup_profile("a"), account_store.EMPTY_PROFILE)


class SameAccountTests(TempCase):
    """同一个账号存了三份，现在用的是美国区域。"""

    def build(self, last_switch="alice-2"):
        self.store.save_account("alice", whoami_text(EMAIL, EU_ARN))
        self.store.save_account("alice-2", whoami_text(EMAIL, EU_ARN))
        _support.set_profile(self.db, "")                       # 登上了、还没选区域时存的
        self.store.save_account("alice-us", whoami_text(EMAIL))
        _support.set_profile(self.db, US_ARN)                   # 后来在终端选了美国
        self.store.cli_runner = fake_cli(whoami_text(EMAIL, US_ARN))
        for i, name in enumerate(("alice", "alice-2", "alice-us")):
            path = os.path.join(self.root, name, "whoami.json")
            os.utime(path, (1_700_000_000 + i, 1_700_000_000 + i))
        if last_switch:
            with open(self.store.last_switch_path(), "w", encoding="utf-8") as f:
                f.write('{"name": "%s", "email": "%s", "region": "us-east-1"}' % (last_switch, EMAIL))

    def rows(self):
        return {a["name"]: a for a in self.store.list_accounts()["accounts"]}

    def test_only_one_row_is_in_use(self):
        self.build()
        rows = self.rows()
        self.assertEqual([n for n, a in rows.items() if a["current"]], ["alice-2"])
        self.assertEqual(rows["alice"]["duplicate_of"], "alice-2")
        self.assertEqual(rows["alice-us"]["duplicate_of"], "alice-2")
        self.assertEqual(rows["alice-2"]["duplicate_of"], "")
        self.assertTrue(all(a["same_login"] for a in rows.values()))

    def test_rows_show_the_kiro_region_not_the_login_region(self):
        self.build()
        data = self.store.list_accounts()
        rows = {a["name"]: a for a in data["accounts"]}
        self.assertEqual(rows["alice-2"]["kiro_label"], "美国 us-east-1", "使用中那一行显示现在真正用的区域")
        self.assertEqual(rows["alice"]["kiro_label"], "欧洲 eu-central-1")
        self.assertEqual(rows["alice"]["region"], "us-east-1", "登录区域还在，只是页面不显示")
        self.assertEqual(data["current_kiro_label"], "美国 us-east-1")
        self.assertEqual(rows["alice-2"]["uin"], "123456789012")

    def test_backup_without_a_region_is_flagged(self):
        self.build()
        row = self.rows()["alice-us"]
        self.assertTrue(row["no_region"])
        self.assertEqual(row["kiro_label"], "")
        self.assertFalse(self.rows()["alice"]["no_region"])

    def test_without_a_last_switch_the_newest_backup_with_a_region_counts(self):
        self.build(last_switch="")
        rows = self.rows()
        self.assertEqual([n for n, a in rows.items() if a["current"]], ["alice-2"],
                         "alice-us 最新，但没选区域")

    def test_duplicates_of_the_login_in_use_cannot_relogin(self):
        self.build()
        self.store.save_account("other", whoami_text("other.person@example.com", EU_ARN))
        rows = self.rows()
        self.assertFalse(rows["alice-2"]["can_relogin"], "使用中的那一行不从这里重新登录")
        self.assertFalse(rows["alice"]["can_relogin"], "同一登录的重复备份也点不了")
        self.assertFalse(rows["alice-us"]["can_relogin"])
        self.assertTrue(rows["other"]["can_relogin"])

    def test_other_accounts_are_neither_duplicates_nor_in_use(self):
        self.build()
        self.store.save_account("other", whoami_text("other.person@example.com", EU_ARN))
        row = self.rows()["other"]
        self.assertFalse(row["current"])
        self.assertFalse(row["same_login"])
        self.assertEqual(row["duplicate_of"], "")

    def test_same_email_at_another_company_login_is_another_account(self):
        self.build()
        self.store.save_account("elsewhere", whoami_text(EMAIL, EU_ARN, start_url="https://d-9.awsapps.com/start/"))
        row = self.rows()["elsewhere"]
        self.assertFalse(row["same_login"])
        self.assertEqual(row["duplicate_of"], "")


class SaveCurrentTests(TempCase):
    """「备份当前」：同一个账号只存一份。"""

    def live_us(self):
        _support.set_profile(self.db, US_ARN)
        self.store.cli_runner = fake_cli(whoami_text(EMAIL, US_ARN))

    def test_existing_account_is_updated_not_copied(self):
        self.store.save_account("alice", whoami_text(EMAIL, EU_ARN))
        self.live_us()
        ok, msg, name = self.store.save_current()
        self.assertTrue(ok, msg)
        self.assertEqual(name, "alice")
        self.assertIn("已更新「alice」", msg)
        self.assertEqual(self.store.names(), ["alice"])
        self.assertEqual(self.store.backup_profile("alice")["arn"], US_ARN)

    def test_new_account_gets_its_own_backup(self):
        ok, msg, name = self.store.save_current()
        self.assertTrue(ok, msg)
        self.assertEqual((name, self.store.names()), ("test.user", ["test.user"]))

    def test_a_name_taken_by_another_account_is_not_overwritten(self):
        other = whoami_text("someone.else@example.com", EU_ARN)
        self.store.save_account("test.user", other)
        ok, msg, name = self.store.save_current()
        self.assertTrue(ok, msg)
        self.assertEqual(name, "test.user-2")
        self.assertEqual(self.store.backup_email("test.user"), "someone.else@example.com")

    def test_a_login_without_a_region_is_refused(self):
        _support.set_profile(self.db, "")
        self.store.cli_runner = fake_cli(whoami_text(EMAIL))
        ok, msg, name = self.store.save_current()
        self.assertFalse(ok)
        self.assertIn("还没选 Kiro 区域", msg)
        self.assertEqual(self.store.names(), [])

    def test_not_logged_in_is_refused(self):
        self.store.cli_runner = fake_cli("")
        ok, msg, _ = self.store.save_current()
        self.assertFalse(ok)
        self.assertIn("没有登录", msg)


class UpdateBackupTests(TempCase):
    """「更新备份」只能用同一个账号的当前登录。"""

    def test_another_accounts_backup_is_refused_and_left_alone(self):
        self.store.save_account("other", whoami_text("other.person@example.com", EU_ARN))
        path = os.path.join(self.root, "other", "whoami.json")
        with open(path, encoding="utf-8") as f:
            before = f.read()
        ok, msg = self.store.update_backup("other")
        self.assertFalse(ok)
        self.assertIn("另一个账号", msg)
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), before)

    def test_same_account_is_updated(self):
        self.store.save_account("me", whoami_text(EMAIL, EU_ARN))
        _support.set_profile(self.db, US_ARN)
        self.store.cli_runner = fake_cli(whoami_text(EMAIL, US_ARN))
        ok, msg = self.store.update_backup("me")
        self.assertTrue(ok, msg)
        self.assertEqual(self.store.backup_profile("me")["arn"], US_ARN)

    def test_missing_backup(self):
        ok, msg = self.store.update_backup("nope")
        self.assertFalse(ok)
        self.assertIn("没有叫", msg)


class ReplaceLoginRowTests(TempCase):
    """刷新令牌写回备份：两个文件先都确认能写，有一个不能写就两个都不写。"""

    OLD = "TOKEN-IN-DB"
    NEW = "NEW-TOKEN-TEXT"

    def setUp(self):
        super().setUp()
        # auth_kv 里那行和钥匙串里那条是同一个令牌，两个文件才有同一个旧值
        self.kc.items[keychain.SERVICE_TOKEN] = b"TOKEN-IN-DB"
        self.store.save_account("acct")
        self.d = self.store.acct_dir("acct")

    def read(self, name):
        with open(os.path.join(self.d, name), "rb") as handle:
            return handle.read()

    def test_nothing_changes_when_one_target_cannot_be_written(self):
        before_kv = self.read("auth_kv.tsv")
        before_token = self.read("token.hex")
        real = backup_files.can_write

        def can_write(store, d, filename):
            return filename != "token.hex" and real(store, d, filename)

        with mock.patch.object(backup_files, "can_write", can_write):
            ok = self.store.replace_login_row("acct", keychain.SERVICE_TOKEN, self.OLD, self.NEW)
        self.assertFalse(ok)
        self.assertEqual(self.read("auth_kv.tsv"), before_kv)
        self.assertEqual(self.read("token.hex"), before_token)

    def test_both_targets_are_replaced_when_both_can_be_written(self):
        self.assertTrue(self.store.replace_login_row("acct", keychain.SERVICE_TOKEN,
                                                     self.OLD, self.NEW))
        kv = self.read("auth_kv.tsv").decode("utf-8")
        self.assertIn(self.NEW.encode().hex(), kv.lower())
        self.assertEqual(self.read("token.hex").decode("ascii"), self.NEW.encode().hex())


class SwitchRegionSafetyTests(TempCase):
    def test_backup_without_a_region_cannot_be_switched_to(self):
        _support.set_profile(self.db, "")
        self.store.save_account("broken", whoami_text(EMAIL))
        self.kc.writes.clear()
        ok, msg = self.store.use_account("broken")
        self.assertFalse(ok)
        self.assertIn("没选 Kiro 区域", msg)
        self.assertEqual(self.kc.writes, [], "不许动钥匙串")

    def test_last_switch_records_the_login_and_region(self):
        self.store.save_account("acct")
        self.store.use_account("acct")
        last = self.store.last_switch()
        self.assertEqual(last["start_url"], _support.START_URL)
        self.assertEqual(last["arn"], EU_ARN)

    def test_rename_keeps_the_last_switch_pointing_at_it(self):
        self.store.save_account("acct")
        self.store.use_account("acct")
        self.store.rename_account("acct", "renamed")
        self.assertEqual(self.store.last_switch()["name"], "renamed")


class SwitchStateTests(TempCase):
    """「切换已生效」比的是账号，不比区域。"""

    def test_never_switched(self):
        self.assertEqual(self.store.switch_state(), "")

    def test_same_account_in_another_region_is_still_in_effect(self):
        self.store.save_account("acct")
        self.store.use_account("acct")
        _support.set_profile(self.db, US_ARN)
        self.store.cli_runner = fake_cli(whoami_text(EMAIL, US_ARN))
        self.assertEqual(self.store.switch_state(), "ok")

    def test_another_account_is_drift(self):
        self.store.save_account("acct")
        self.store.use_account("acct")
        subprocess.run(["sqlite3", self.db,
                        "UPDATE auth_kv SET value='OTHER' WHERE key='kirocli:odic:token';"], check=True)
        self.store.cli_runner = fake_cli(whoami_text("other.person@example.com", EU_ARN))
        self.assertEqual(self.store.switch_state(), "drift")

    def test_old_record_without_a_login_address_compares_email(self):
        with open(self.store.last_switch_path(), "w", encoding="utf-8") as f:
            f.write('{"name": "acct", "email": "%s", "region": "us-east-1"}' % EMAIL)
        self.assertEqual(self.store.switch_state(), "ok")


class NameTests(TempCase):
    def test_unique_name(self):
        self.assertEqual(self.store.unique_name("test.user"), "test.user")
        self.store.save_account("test.user")
        self.assertEqual(self.store.unique_name("test.user"), "test.user-2")
        self.store.save_account("test.user-2")
        self.assertEqual(self.store.unique_name("test.user"), "test.user-3")

    def test_dot_and_dotdot_are_not_account_names(self):
        self.assertFalse(self.store.valid_name("."))
        self.assertFalse(self.store.valid_name(".."))
        ok, msg = self.store.save_account(".", whoami_text=_support.WHOAMI)
        self.assertFalse(ok)
        self.assertIn("账号名", msg)
        self.store.save_account("test.user")
        ok, msg = self.store.rename_account("test.user", "..")
        self.assertFalse(ok)
        self.assertIn("新名字", msg)
        # 内部重新登录用的临时名照常能用
        self.assertTrue(self.store.valid_name(".relogin-abc123"))
        self.assertTrue(self.store.valid_name(".relogin-old-expired-deadbeef"))

    def test_a_user_name_cannot_start_with_a_dot(self):
        self.assertFalse(self.store.valid_user_name(".x"))
        self.assertTrue(self.store.valid_user_name("x.y"))
        self.assertTrue(self.store.valid_name(".relogin-abc123"), "内部临时名照旧")
        self.assertFalse(self.store.valid_user_name(".relogin-abc123"))
        ok, msg = self.store.save_account(".hidden", whoami_text=_support.WHOAMI)
        self.assertFalse(ok)
        self.assertIn("点开头", msg)
        self.assertFalse(os.path.exists(os.path.join(self.root, ".hidden")))
        self.store.save_account("visible")
        ok, msg = self.store.rename_account("visible", ".x")
        self.assertFalse(ok)
        self.assertIn("点开头", msg)
        self.assertTrue(self.store.exists("visible"))
        self.assertEqual(self.store.name_from_email(".dot@example.com"), "dot")

    def test_name_from_email(self):
        self.assertEqual(self.store.name_from_email("a.b+c@example.com"), "a.bc")
        self.assertEqual(self.store.name_from_email(""), "account")
        self.assertEqual(self.store.name_from_email("not-an-email"), "account")
        self.assertEqual(self.store.name_from_email(".leading.dot"), "account")


class ReloginLeftoverTests(TempCase):
    def leftover(self, name, suffix="deadbeef", marker="old backup"):
        path = os.path.join(self.root, f".relogin-old-{name}-{suffix}")
        os.makedirs(path)
        with open(os.path.join(path, "whoami.json"), "w", encoding="utf-8") as f:
            f.write(marker)
        return path

    def test_name_with_hyphens_is_recovered_without_losing_files(self):
        old = self.leftover("team-name")
        recovered = self.store.recover_relogin_leftovers()
        self.assertEqual(recovered, ["team-name"])
        self.assertFalse(os.path.exists(old))
        with open(os.path.join(self.store.acct_dir("team-name"), "whoami.json"),
                  encoding="utf-8") as f:
            self.assertEqual(f.read(), "old backup")
        self.assertEqual(self.store.names(), ["team-name"])

    def test_existing_name_is_left_alone(self):
        old = self.leftover("taken")
        target = self.store.acct_dir("taken")
        os.makedirs(target)
        with open(os.path.join(target, "whoami.json"), "w", encoding="utf-8") as f:
            f.write("current backup")
        self.assertEqual(self.store.recover_relogin_leftovers(), [])
        self.assertTrue(os.path.isdir(old))
        with open(os.path.join(target, "whoami.json"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "current backup")


class KeychainTests(unittest.TestCase):
    def test_read_returns_raw_bytes(self):
        kc = FakeKeychain({keychain.SERVICE_TOKEN: b"abc \n"})
        self.assertEqual(keychain.read_secret(keychain.SERVICE_TOKEN, kc), b"abc \n")

    def test_read_missing_returns_empty(self):
        self.assertEqual(keychain.read_secret("nope", FakeKeychain()), b"")

    def test_write_uses_account_and_hex(self):
        kc = FakeKeychain()
        raw = b"a\x00b\n"
        self.assertTrue(keychain.write_secret(keychain.SERVICE_TOKEN, raw, kc))
        self.assertEqual(kc.writes, [(keychain.SERVICE_TOKEN, raw.hex())])
        self.assertEqual(kc.items[keychain.SERVICE_TOKEN], raw)

    def test_write_empty_is_noop(self):
        kc = FakeKeychain()
        self.assertFalse(keychain.write_secret(keychain.SERVICE_TOKEN, b"", kc))
        self.assertEqual(kc.writes, [])


@unittest.skipIf(os.name == "nt", "POSIX permission bits do not exist on Windows")
class PermissionTests(TempCase):
    """数据目录和文件的权限：目录 0700、文件 0600。机器 umask 是多少都要成立。"""

    FILES = ("token.hex", "devreg.hex", "auth_kv.tsv", "state.tsv", "whoami.json")

    def setUp(self):
        super().setUp()
        # 机器 umask 是 077 时，普通 open 建出来也是 0600，就抓不到「没按 0600 写」的问题
        previous = os.umask(0o022)
        self.addCleanup(os.umask, previous)

    @staticmethod
    def mode(path):
        return stat.S_IMODE(os.stat(path).st_mode)

    def assert_private_files(self, d):
        self.assertEqual(self.mode(d), 0o700, d)
        for name in self.FILES:
            path = os.path.join(d, name)
            self.assertEqual(self.mode(path), 0o600, name)

    def test_prepare_data_dirs_makes_both_dirs_private(self):
        root = os.path.join(self.tmp, "dot-dir")
        store_dir = os.path.join(root, "accounts")
        server.prepare_data_dirs(root, store_dir)
        self.assertEqual(self.mode(root), 0o700)
        self.assertEqual(self.mode(store_dir), 0o700)

    def test_prepare_data_dirs_tightens_an_existing_loose_root(self):
        root = os.path.join(self.tmp, "loose")
        os.makedirs(root)
        os.chmod(root, 0o755)
        server.prepare_data_dirs(root, os.path.join(root, "accounts"))
        self.assertEqual(self.mode(root), 0o700)

    def test_saved_account_dir_and_files_are_private(self):
        ok, msg = self.store.save_account("acct")
        self.assertTrue(ok, msg)
        self.assert_private_files(os.path.join(self.root, "acct"))

    def test_account_saved_from_a_staged_home_is_private(self):
        home = os.path.join(self.tmp, "staged-home")
        db = self.store.staged_db_path(home)
        os.makedirs(os.path.dirname(db))
        _support.make_db(db)
        ok, msg = self.store.save_from_home("fresh", home, _support.whoami_text(EMAIL, US_ARN))
        self.assertTrue(ok, msg)
        self.assert_private_files(os.path.join(self.root, "fresh"))

    def test_last_switch_file_is_private(self):
        self.assertTrue(self.store.save_account("acct")[0])
        ok, msg = self.store.use_account("acct")
        self.assertTrue(ok, msg)
        self.assertEqual(self.mode(self.store.last_switch_path()), 0o600)

    def test_permission_check_passes_on_the_dirs_this_code_creates(self):
        root = os.path.join(self.tmp, "dot-dir")
        store_dir = os.path.join(root, "accounts")
        server.prepare_data_dirs(root, store_dir)
        store = account_store.AccountStore(
            root=store_dir, db_path=self.db, cli_path="/fake/kiro-cli",
            cli_runner=self.cli, keychain_runner=self.kc)
        ok, msg = store.save_account("acct")
        self.assertTrue(ok, msg)
        self.assertEqual(diagnose.check_permissions(root)["status"], "ok")


if __name__ == "__main__":
    unittest.main()
