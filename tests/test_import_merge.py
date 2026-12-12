"""导入按「是不是同一个号」合并：同号跳过、同名不同号改名、认不出按名字、写失败清目录。

导出包用 export_import.encrypt 真的造，「同一个号」靠真的 whoami.json 里的邮箱和
公司登录地址。本机的备份都在临时目录里，kiro-cli 是假的。
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import unittest
from unittest import mock

import _support

import daily
import export_import
import i18n
import pool_state
import settings

EMAIL = "test.user@example.com"
OTHER = "other.user@example.com"
THIRD = "third.user@example.com"
START = _support.START_URL
OTHER_START = "https://d-9999999999.awsapps.com/start/"


def b64(raw):
    """bytes -> base64 文字（导出文件里每个文件的格式）。"""
    return base64.b64encode(raw).decode("ascii")


def files_of(email, start=START, token=b'{"t":"fake-token"}', note=None):
    """造一个账号在导出文件里的 files。email 为空就造一份没有邮箱的 whoami.json。"""
    files = {
        "token.hex": b64(token),
        "devreg.hex": b64(b'{"dev":"fake"}'),
        "auth_kv.tsv": b64(b"key\thexvalue"),
        "state.tsv": b64(b"key\thex:00"),
        "whoami.json": b64(_support.whoami_text(email, start_url=start).encode("utf-8")),
    }
    if note is not None:
        files["note.txt"] = b64(note.encode("utf-8"))
    return files


def make_blob(accounts, password="pw"):
    """把 {名字: files} 包成真的导出文件（保持 dict 的插入顺序）。"""
    payload = {"v": 1, "exported_at": 1, "accounts": accounts}
    return export_import.encrypt(json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                                 password)


def snapshot(root):
    """目录下每个文件的名字和字节内容。"""
    out = {}
    for name in sorted(os.listdir(root)):
        path = os.path.join(root, name)
        if not os.path.isdir(path):
            continue
        out[name] = {}
        for filename in sorted(os.listdir(path)):
            with open(os.path.join(path, filename), "rb") as f:
                out[name][filename] = f.read()
    return out


def home_snapshot(home, skip):
    """临时 HOME 里除备份目录以外每个文件的路径 -> 内容。"""
    out = {}
    for base, _dirs, names in os.walk(home):
        if os.path.abspath(base).startswith(os.path.abspath(skip)):
            continue
        for name in names:
            path = os.path.join(base, name)
            with open(path, "rb") as f:
                out[os.path.relpath(path, home)] = f.read()
    return out


class MergeHelpers:
    """本机存几份备份、再造几个导出包的工具（TempCase 和 ServerCase 都能用）。"""

    def save_local(self, name, email=EMAIL, start=START):
        """按指定的邮箱和登录地址在本机存一份备份。"""
        self.store.cli_runner = _support.fake_cli(
            _support.whoami_text(email, start_url=start))
        ok, msg = self.store.save_account(name)
        self.assertTrue(ok, msg)

    def write_raw(self, name, filename, raw, email=""):
        """不跑 kiro-cli，直接在本机目录里放一份备份文件。"""
        target = self.store.acct_dir(name)
        os.makedirs(target, exist_ok=True)
        with open(os.path.join(target, filename), "wb") as f:
            f.write(raw)
        if email:
            self.save_local(name, email=email)

    def importer(self):
        return export_import.ExportImport(self.store)

    def run_import(self, accounts, password="pw"):
        return self.importer().import_bytes(make_blob(accounts, password), password)


class MergeCase(MergeHelpers, _support.TempCase):
    """临时目录 + 假钥匙串 + 假 kiro-cli。"""


class HintMessageTests(MergeHelpers, _support.ServerCase):
    """同名同号时，结果文字里那一句提示只出现一次；同号不同名时不出现。"""

    def post_blob(self, accounts):
        blob = make_blob(accounts)
        return self.post("/api/import", {"password": "pw",
                                         "file_b64": b64(blob)})

    def test_r2b_the_hint_is_there_once_when_the_name_is_the_same(self):
        self.save_local("work", EMAIL, START)
        status, body = self.post_blob({"work": files_of(EMAIL, START)})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["already"], [["work", "work"]])
        hint = i18n.t("server.import_already_hint")
        self.assertIn(hint, body["msg"])
        self.assertEqual(body["msg"].count(hint), 1)

    def test_r2b_the_hint_is_there_once_with_several_already_items(self):
        self.save_local("work", EMAIL, START)
        status, body = self.post_blob({"work": files_of(EMAIL, START),
                                       "work-alt": files_of(EMAIL, START)})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["already"], [["work", "work"], ["work-alt", "work"]])
        hint = i18n.t("server.import_already_hint")
        self.assertEqual(body["msg"].count(hint), 1)

    def test_r2_the_hint_is_not_there_when_only_the_name_differs(self):
        self.save_local("work", EMAIL, START)
        status, body = self.post_blob({"other-name": files_of(EMAIL, START)})
        self.assertEqual(status, 200, body)
        self.assertNotIn(i18n.t("server.import_already_hint"), body["msg"])


class NewAccountTests(MergeCase):
    def test_r1_a_new_account_with_a_new_name_is_imported(self):
        result = self.run_import({"alpha": files_of(EMAIL)})
        self.assertEqual(result, {"imported": ["alpha"], "skipped": []})
        self.assertEqual(sorted(os.listdir(self.store.acct_dir("alpha"))),
                         ["auth_kv.tsv", "devreg.hex", "state.tsv", "token.hex",
                          "whoami.json"])


class SameAccountTests(MergeCase):
    def test_r2_the_same_account_under_another_name_is_not_imported(self):
        self.save_local("work", EMAIL, START)
        before = snapshot(self.root)
        result = self.run_import({"other-name": files_of(EMAIL, START)})
        self.assertEqual(result["already"], [["other-name", "work"]])
        self.assertEqual(result["imported"], [])
        self.assertNotIn("renamed", result)
        self.assertEqual(snapshot(self.root), before)

    def test_r2b_the_same_account_with_the_same_name_is_already_here(self):
        self.save_local("work", EMAIL, START)
        before = snapshot(self.root)
        result = self.run_import({"work": files_of(EMAIL, START)})
        self.assertEqual(result["already"], [["work", "work"]])
        self.assertEqual(result["imported"], [])
        self.assertEqual(result["skipped"], [])
        self.assertEqual(snapshot(self.root), before)

    def test_r2c_case_and_the_trailing_slash_do_not_make_another_account(self):
        self.save_local("work", EMAIL, START)
        before = snapshot(self.root)
        result = self.run_import({
            "other-name": files_of("TEST.User@Example.COM",
                                   "https://d-1234567890.awsapps.com/start/")})
        self.assertEqual(result["already"], [["other-name", "work"]])
        self.assertEqual(snapshot(self.root), before)

    def test_r3_same_name_other_email_is_imported_under_a_new_name(self):
        self.save_local("work", EMAIL, START)
        before = snapshot(self.root)
        result = self.run_import({"work": files_of(OTHER, START)})
        self.assertEqual(result["renamed"], [["work", "work-2"]])
        self.assertEqual(result["imported"], ["work-2"])
        self.assertEqual(result["skipped"], [])
        self.assertEqual(snapshot(self.root)["work"], before["work"])
        with open(os.path.join(self.store.acct_dir("work-2"), "whoami.json"),
                  encoding="utf-8") as f:
            self.assertIn(OTHER, f.read())

    def test_r3_same_email_other_start_url_is_another_account(self):
        self.save_local("work", EMAIL, START)
        result = self.run_import({"work": files_of(EMAIL, OTHER_START)})
        self.assertEqual(result["renamed"], [["work", "work-2"]])

    def test_r3b_the_note_follows_the_new_name(self):
        self.save_local("work", EMAIL, START)
        result = self.run_import({"work": files_of(OTHER, START, note="公司号")})
        self.assertEqual(result["renamed"], [["work", "work-2"]])
        with open(os.path.join(self.store.acct_dir("work-2"), "note.txt"),
                  encoding="utf-8") as f:
            self.assertEqual(f.read(), "公司号")

    def test_r3c_the_next_free_suffix_is_taken(self):
        self.save_local("work", EMAIL, START)
        self.save_local("work-2", OTHER, START)
        result = self.run_import({"work": files_of(THIRD, START)})
        self.assertEqual(result["renamed"], [["work", "work-3"]])

    def test_r3d_a_name_in_the_file_counts_as_taken(self):
        self.save_local("work", EMAIL, START)
        result = self.run_import({"work": files_of(THIRD, START),
                                  "work-2": files_of(OTHER, START)})
        self.assertEqual(result["renamed"], [["work", "work-3"]])
        self.assertEqual(result["imported"], ["work-2", "work-3"])

    def test_r3e_a_long_name_is_cut_so_the_new_name_stays_40(self):
        name = "a" * 40
        self.save_local(name, EMAIL, START)
        before = snapshot(self.root)
        result = self.run_import({name: files_of(OTHER, START)})
        new = result["renamed"][0][1]
        self.assertEqual(new, name[:40 - len("-2")] + "-2")
        self.assertTrue(self.store.valid_user_name(new))
        self.assertEqual(len(new), 40)
        self.assertEqual(snapshot(self.root)[name], before[name])
        self.assertEqual(result["imported"], [new])

    def test_r3e_a_39_char_name_with_2_taken_goes_to_3(self):
        name = "b" * 39
        self.save_local(name, EMAIL, START)
        self.save_local(name[:38] + "-2", THIRD, START)
        result = self.run_import({name: files_of(OTHER, START)})
        new = result["renamed"][0][1]
        self.assertEqual(new, name[:40 - len("-3")] + "-3")
        self.assertEqual(len(new), 40)

    def test_r3f_two_long_names_with_one_prefix_do_not_collide(self):
        first, second = "a" * 38 + "xx", "a" * 38 + "yy"
        self.save_local(first, EMAIL, START)
        self.save_local(second, OTHER, START)
        result = self.run_import({first: files_of(THIRD, START),
                                  second: files_of("four.user@example.com", START)})
        new_names = [pair[1] for pair in result["renamed"]]
        self.assertEqual(len(new_names), 2)
        self.assertEqual(len(set(new_names)), 2, new_names)
        self.assertEqual(sorted(new_names),
                         sorted(["a" * 38 + "-2", "a" * 38 + "-3"]))


class UnreadableTests(MergeCase):
    def test_r4a_the_file_side_has_no_whoami(self):
        self.save_local("work", EMAIL, START)
        files = files_of(EMAIL, START)
        del files["whoami.json"]
        before = snapshot(self.root)
        result = self.run_import({"work": files})
        self.assertEqual(result["skipped"], ["work"])
        self.assertEqual(result["imported"], [])
        self.assertEqual(snapshot(self.root), before)

    def test_r4b_the_file_side_has_no_email(self):
        self.save_local("work", EMAIL, START)
        before = snapshot(self.root)
        result = self.run_import({"work": files_of("", START)})
        self.assertEqual(result["skipped"], ["work"])
        self.assertEqual(snapshot(self.root), before)

    def test_r4c_the_local_side_has_no_whoami(self):
        os.makedirs(self.store.acct_dir("work"))
        with open(os.path.join(self.store.acct_dir("work"), "token.hex"), "wb") as f:
            f.write(b"abc")
        before = snapshot(self.root)
        result = self.run_import({"work": files_of(EMAIL, START)})
        self.assertEqual(result["skipped"], ["work"])
        self.assertEqual(result["imported"], [])
        self.assertEqual(snapshot(self.root), before)

    def test_r4d_unreadable_under_a_new_name_is_imported(self):
        files = files_of(EMAIL, START)
        del files["whoami.json"]
        result = self.run_import({"fresh": files})
        self.assertEqual(result["imported"], ["fresh"])


class BadNameTests(MergeCase):
    def test_r5a_names_that_are_not_allowed_are_reported(self):
        long_name = "c" * 41
        result = self.run_import({"../evil": files_of(EMAIL), "a b": files_of(EMAIL),
                                  long_name: files_of(EMAIL), "": files_of(EMAIL),
                                  ".hidden": files_of(EMAIL)})
        self.assertEqual(sorted(result["invalid"]),
                         sorted(["../evil", "a b", long_name, "", ".hidden"]))
        self.assertEqual(result["imported"], [])
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.root), "evil")))
        self.assertFalse(os.path.exists(self.store.acct_dir(".hidden")))

    def test_r5b_entries_that_are_not_objects_are_reported(self):
        result = self.run_import({"str": "not-a-dict", "list": ["x"], "null": None})
        self.assertEqual(sorted(result["invalid"]), ["list", "null", "str"])
        self.assertEqual(result["imported"], [])
        self.assertEqual(os.listdir(self.root), [])

    def test_r5c_invalid_and_skipped_do_not_mix(self):
        self.save_local("work", EMAIL, START)
        before = snapshot(self.root)
        files = files_of(EMAIL, START)
        del files["whoami.json"]
        result = self.run_import({"work": files, "a b": files_of(OTHER, START)})
        self.assertEqual(result["skipped"], ["work"])
        self.assertEqual(result["invalid"], ["a b"])
        self.assertEqual(snapshot(self.root), before)


class WriteFailureTests(MergeCase):
    def test_r6a_write_backup_raw_says_false(self):
        with mock.patch.object(self.store, "write_backup_raw", return_value=False):
            result = self.run_import({"alpha": files_of(EMAIL),
                                      "beta": files_of(OTHER, START)})
        self.assertEqual(result["failed"], ["alpha", "beta"])
        self.assertEqual(result["imported"], [])
        self.assertEqual(os.listdir(self.root), [])

    def test_r6b_write_backup_raw_raises(self):
        def boom(*args, **kwargs):
            raise OSError("disk full")

        with mock.patch.object(self.store, "write_backup_raw", boom):
            result = self.run_import({"alpha": files_of(EMAIL)})
        self.assertEqual(result["failed"], ["alpha"])
        self.assertFalse(os.path.exists(self.store.acct_dir("alpha")))

    def test_r6c_a_plain_file_write_fails(self):
        real = os.open

        def picky(path, flags, mode=0o777, **kwargs):
            if str(path).endswith(os.sep + "whoami.json"):
                raise OSError("nope")
            return real(path, flags, mode, **kwargs)

        with mock.patch.object(export_import.os, "open", picky):
            result = self.run_import({"alpha": files_of(EMAIL)})
        self.assertEqual(result["failed"], ["alpha"])
        self.assertEqual(os.listdir(self.root), [])

    def test_r6d_only_the_new_directory_is_removed(self):
        os.makedirs(self.store.acct_dir("acct"))
        with open(os.path.join(self.store.acct_dir("acct"), "token.hex"), "wb") as f:
            f.write(b"keep-me")
        before = snapshot(self.root)
        with mock.patch.object(self.store, "write_backup_raw", return_value=False):
            result = self.run_import({"acct": files_of(EMAIL, START),
                                      "beta": files_of(OTHER, START)})
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(result["failed"], ["beta"])
        self.assertEqual(result["skipped"], ["acct"])

    def test_r6e_a_plain_file_at_the_target_is_not_removed(self):
        with open(self.store.acct_dir("alpha"), "wb") as f:
            f.write(b"not a dir")
        result = self.run_import({"alpha": files_of(EMAIL)})
        self.assertEqual(result["failed"], ["alpha"])
        with open(self.store.acct_dir("alpha"), "rb") as f:
            self.assertEqual(f.read(), b"not a dir")

    def test_r6f_a_failed_rename_leaves_no_half_written_account(self):
        # 改名导入写失败：原名进 failed，新名字的目录整个删掉，本机原来那份不动
        self.save_local("work", EMAIL, START)
        before = snapshot(self.root)
        with mock.patch.object(self.store, "write_backup_raw", return_value=False):
            result = self.run_import({"work": files_of(OTHER, START)})
        self.assertEqual(result.get("failed"), ["work"])
        self.assertEqual(result.get("imported"), [])
        self.assertIsNone(result.get("renamed"))
        self.assertFalse(os.path.exists(self.store.acct_dir("work-2")))
        self.assertEqual(sorted(os.listdir(self.root)), ["work"])
        self.assertEqual(snapshot(self.root), before)


class OneFileTests(MergeCase):
    def test_r7_two_entries_with_one_account_in_one_file(self):
        accounts = {"zed": files_of(EMAIL, START), "amy": files_of(EMAIL, START)}
        self.assertNotEqual(list(accounts), sorted(accounts),
                            "文件里的顺序和排序后的不一样")
        result = self.run_import(accounts)
        self.assertEqual(result["imported"], ["amy"])
        self.assertEqual(result["already"], [["zed", "amy"]])

    def test_r7b_the_second_entry_is_imported_when_the_first_fails(self):
        accounts = {"zed": files_of(EMAIL, START), "amy": files_of(EMAIL, START)}
        real = self.store.write_backup_raw

        def picky(name, filename, raw):
            if name == "amy":
                return False
            return real(name, filename, raw)

        with mock.patch.object(self.store, "write_backup_raw", picky):
            result = self.run_import(accounts)
        self.assertEqual(result["failed"], ["amy"])
        self.assertEqual(result["imported"], ["zed"])
        self.assertNotIn("already", result)

    def test_r7c_a_renamed_account_is_known_for_the_next_entry(self):
        # 改名以后要把新名字记进索引：同一个文件里同号的第二条走 already，不再写一份
        self.save_local("work", EMAIL, START)
        before = snapshot(self.root)
        result = self.run_import({"work": files_of(OTHER, START),
                                  "zz-work": files_of(OTHER, START)})
        self.assertEqual(result.get("renamed"), [["work", "work-2"]])
        self.assertEqual(result.get("imported"), ["work-2"])
        self.assertEqual(result.get("already"), [["zz-work", "work-2"]])
        self.assertIsNone(result.get("failed"))
        self.assertFalse(os.path.exists(self.store.acct_dir("zz-work")))
        self.assertEqual(snapshot(self.root)["work"], before["work"])

    def test_r8_the_result_does_not_depend_on_the_file_order(self):
        # 两个都要改名，改名清单是按处理顺序记的：不排序就会跟文件里的顺序走
        self.save_local("work", EMAIL, START)
        self.save_local("home", OTHER, START)
        one = {"work": files_of(THIRD, START), "home": files_of(EMAIL, OTHER_START)}
        two = {"home": files_of(EMAIL, OTHER_START), "work": files_of(THIRD, START)}
        self.assertNotEqual(list(one), list(two), "两种插入顺序真的不同")
        first = self.run_import(one)
        for name in first["imported"]:
            shutil.rmtree(self.store.acct_dir(name))
        second = self.run_import(two)
        self.assertEqual(first, second)
        self.assertEqual(first["renamed"],
                         [["home", "home-2"], ["work", "work-2"]])
        self.assertEqual(first["imported"], ["home-2", "work-2"])

    def test_r9_importing_the_same_file_twice_writes_nothing_new(self):
        accounts = {"alpha": files_of(EMAIL, START), "beta": files_of(OTHER, START)}
        raw = files_of(THIRD, START)
        del raw["whoami.json"]
        accounts["plain"] = raw
        first = self.run_import(accounts)
        self.assertEqual(first["imported"], ["alpha", "beta", "plain"])
        before = snapshot(self.root)
        second = self.run_import(accounts)
        self.assertEqual(second["already"], [["alpha", "alpha"], ["beta", "beta"]])
        self.assertEqual(second["skipped"], ["plain"])
        self.assertEqual(second["imported"], [])
        self.assertEqual(snapshot(self.root), before)

    def test_r10_the_four_keys_show_up_only_when_used(self):
        result = self.run_import({"alpha": files_of(EMAIL, START)})
        self.assertEqual(set(result), {"imported", "skipped"})
        self.save_local("work", EMAIL, START)
        renamed = self.run_import({"work": files_of(OTHER, START)})
        self.assertEqual(set(renamed), {"imported", "skipped", "renamed"})
        self.assertEqual(set(self.run_import({"a b": files_of(EMAIL)})),
                         {"imported", "skipped", "invalid"})


class SideEffectTests(MergeCase):
    def test_r11_no_kiro_cli_is_run(self):
        calls = []

        def record(args, inp=None):
            # kiro_cli() 会吞掉异常，所以靠这张调用清单判断有没有真的跑
            calls.append(list(args))
            raise AssertionError("导入不该跑 kiro-cli")

        self.store.cli_runner = record
        result = self.run_import({"alpha": files_of(EMAIL, START)})
        self.assertEqual(result["imported"], ["alpha"])
        self.assertEqual(calls, [], "导入不该调 list_accounts 或 whoami")

    def test_r12_the_export_shape_is_unchanged(self):
        self.save_local("work", EMAIL, START)
        blob = self.importer().export_bytes("pw")
        self.assertTrue(blob.startswith(export_import.MAGIC))
        self.assertEqual(export_import.MAGIC, b"SHIFTKEY1\n")
        header_len = int.from_bytes(blob[len(export_import.MAGIC):][:4], "big")
        header = json.loads(blob[len(export_import.MAGIC) + 4:
                                len(export_import.MAGIC) + 4 + header_len])
        self.assertEqual(sorted(header),
                         ["cipher", "kdf", "n", "nonce", "p", "r", "salt", "v"])

    def test_r13_the_import_touches_no_other_file(self):
        settings.save({"threshold": 91}, root=self.tmp)
        pool_state.save({"order": ["work"], "skip": []}, root=self.tmp)
        data = daily.load(self.tmp)
        data["days"] = {"2026-12-01": {"test.user@example.com|arn": {"used": 1}}}
        daily.save(data, self.tmp)
        before = home_snapshot(self.tmp, self.root)
        self.assertGreaterEqual(len(before), 3, sorted(before))
        self.run_import({"alpha": files_of(EMAIL, START)})
        after = home_snapshot(self.tmp, self.root)
        self.assertEqual(after, before)


if __name__ == "__main__":
    unittest.main()