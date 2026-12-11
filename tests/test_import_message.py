"""导入结果的文字：五类各接半句、同名同号的提示只加一次、没有新四类时和以前一样。"""
from __future__ import annotations

import base64
import json
import os
import re
import unittest
from unittest import mock

import _support

import export_import
import i18n
from i18n_zh import ZH
from i18n_en import EN

EMAIL = "test.user@example.com"
OTHER = "other.user@example.com"
THIRD = "third.user@example.com"
START = _support.START_URL

BACKEND_KEYS = ("server.import_renamed", "server.import_rename_pair",
                "server.import_already", "server.import_already_other",
                "server.import_already_hint", "server.import_invalid",
                "server.import_not_written")


def b64(raw):
    return base64.b64encode(raw).decode("ascii")


def files_of(email, start=START):
    """一个账号在导出文件里的 files。"""
    return {
        "token.hex": b64(b'{"t":"fake"}'),
        "whoami.json": b64(_support.whoami_text(email, start_url=start).encode("utf-8")),
    }


def make_blob(accounts, password="pw"):
    payload = {"v": 1, "exported_at": 1, "accounts": accounts}
    return export_import.encrypt(json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                                 password)


def expected(result, file_name=""):
    """照后台的写法，用 i18n.t 逐段拼出期望的文字。"""
    joiner = i18n.t("server.name_joiner")
    text = i18n.t("server.imported_count", count=len(result["imported"]))
    if result["skipped"]:
        text += (i18n.t("server.skipped_same_name", count=len(result["skipped"]))
                 + joiner.join(result["skipped"]))
    if result.get("renamed"):
        pairs = [i18n.t("server.import_rename_pair", old=old, new=new)
                 for old, new in result["renamed"]]
        text += i18n.t("server.import_renamed", count=len(pairs)) + joiner.join(pairs)
    if result.get("already"):
        items = [name if name == local else
                 i18n.t("server.import_already_other", name=name, local=local)
                 for name, local in result["already"]]
        text += i18n.t("server.import_already", count=len(items)) + joiner.join(items)
        if any(name == local for name, local in result["already"]):
            text += i18n.t("server.import_already_hint")
    for key, names in (("server.import_invalid", result.get("invalid")),
                       ("server.import_not_written", result.get("failed"))):
        if names:
            text += i18n.t(key, count=len(names)) + joiner.join(names)
    if file_name:
        text = i18n.t("server.imported_from", name=file_name, msg=text)
    return text


class MessageCase(_support.ServerCase):
    ROUTE = "/api/import"

    def save_local(self, name, email=EMAIL, start=START):
        self.store.cli_runner = _support.fake_cli(
            _support.whoami_text(email, start_url=start))
        ok, msg = self.store.save_account(name)
        self.assertTrue(ok, msg)

    def post_blob(self, accounts, file_name=""):
        payload = {"password": "pw",
                   "file_b64": b64(make_blob(accounts))}
        if file_name:
            payload["file_name"] = file_name
        return self.post(self.ROUTE, payload)


class OnlyOneKindTests(MessageCase):
    def test_m1_only_renamed(self):
        self.save_local("work", EMAIL)
        status, body = self.post_blob({"work": files_of(OTHER)}, "shiftkey-x.skex")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["renamed"], [["work", "work-2"]])
        self.assertEqual(body["msg"], expected(body, "shiftkey-x.skex"))

    def test_m1_only_already_with_the_hint(self):
        self.save_local("work", EMAIL)
        self.save_local("home", OTHER)
        status, body = self.post_blob({"work": files_of(EMAIL), "homed": files_of(OTHER)})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["already"], [["homed", "home"], ["work", "work"]])
        self.assertEqual(body["msg"], expected(body))
        self.assertEqual(body["msg"].count(i18n.t("server.import_already_hint")), 1)

    def test_m1_only_already_without_the_hint(self):
        self.save_local("home", OTHER)
        status, body = self.post_blob({"homed": files_of(OTHER)})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["already"], [["homed", "home"]])
        self.assertEqual(body["msg"], expected(body))
        self.assertNotIn(i18n.t("server.import_already_hint"), body["msg"])

    def test_m1_only_invalid(self):
        status, body = self.post_blob({"a b": files_of(EMAIL)})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["invalid"], ["a b"])
        self.assertEqual(body["msg"], expected(body))

    def test_m1_only_failed(self):
        with mock.patch.object(self.store, "write_backup_raw", return_value=False):
            status, body = self.post_blob({"fresh": files_of(EMAIL)})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["failed"], ["fresh"])
        self.assertEqual(body["msg"], expected(body))

    def test_m1_all_five_kinds_at_once(self):
        self.save_local("work", EMAIL)
        self.save_local("home", OTHER)
        real = self.store.write_backup_raw

        def picky(name, filename, raw):
            if name == "bad":
                return False
            return real(name, filename, raw)

        with mock.patch.object(self.store, "write_backup_raw", picky):
            status, body = self.post_blob({"work": files_of(THIRD),
                                           "homed": files_of(OTHER),
                                           "a b": files_of(EMAIL),
                                           "bad": files_of("bad.user@example.com")})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["renamed"], [["work", "work-2"]])
        self.assertEqual(body["already"], [["homed", "home"]])
        self.assertEqual(body["invalid"], ["a b"])
        self.assertEqual(body["failed"], ["bad"])
        self.assertEqual(body["imported"], ["work-2"])
        self.assertEqual(body["msg"], expected(body))

    def test_m1_nothing_imported_at_all(self):
        self.save_local("work", EMAIL)
        status, body = self.post_blob({"work": files_of(EMAIL), "a b": files_of(OTHER)})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["imported"], [])
        self.assertEqual(body["msg"], expected(body))
        self.assertNotIn("，，", body["msg"])
        self.assertNotIn("：，", body["msg"])


class UnchangedMessageTests(MessageCase):
    def test_m2_without_the_new_kinds_the_text_is_the_old_one(self):
        status, body = self.post_blob({"fresh": files_of(EMAIL)})
        self.assertEqual(status, 200, body)
        self.assertEqual(set(body), {"ok", "msg", "imported", "skipped"})
        self.assertEqual(body["msg"], i18n.t("server.imported_count", count=1))

        raw = files_of(OTHER)
        del raw["whoami.json"]
        self.save_local("work", EMAIL)
        status, body = self.post_blob({"newbie": files_of(OTHER), "work": raw})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["skipped"], ["work"])
        self.assertEqual(body["imported"], ["newbie"])
        want = (i18n.t("server.imported_count", count=1)
                + i18n.t("server.skipped_same_name", count=1)
                + i18n.t("server.name_joiner").join(["work"]))
        self.assertEqual(body["msg"], want)
        self.assertNotIn("renamed", body)

    def test_m3_the_file_name_wraps_the_whole_text(self):
        status, body = self.post_blob({"fresh": files_of(EMAIL)}, "shiftkey-x.skex")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["msg"],
                         i18n.t("server.imported_from", name="shiftkey-x.skex",
                                msg=i18n.t("server.imported_count", count=1)))

    def test_m4_the_new_keys_are_only_in_the_body_when_used(self):
        status, body = self.post_blob({"fresh": files_of(EMAIL)})
        self.assertEqual(status, 200, body)
        for key in ("renamed", "already", "invalid", "failed"):
            self.assertNotIn(key, body)
        self.save_local("work", EMAIL)
        status, body = self.post_blob({"work": files_of(OTHER)})
        self.assertIn("renamed", body)
        for key in ("already", "invalid", "failed"):
            self.assertNotIn(key, body)


class TableTests(unittest.TestCase):
    def test_m5_both_backend_tables_have_the_seven_keys(self):
        for key in BACKEND_KEYS:
            self.assertIn(key, ZH)
            self.assertIn(key, EN)
            self.assertTrue(ZH[key].strip(), key)
            self.assertTrue(EN[key].strip(), key)

    def test_m6_the_dialog_uses_import_hint(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(here, "ui", "dist", "modals.mjs"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn('t("import.hint")', src)
        # 旧的提示键：拼出来，免得这一行自己成了 git grep 的命中
        old_key = "md" + "232"
        self.assertNotIn(old_key, src)
        for name in ("i18n-zh.mjs", "i18n-en.mjs"):
            with open(os.path.join(here, "ui", "dist", name), encoding="utf-8") as f:
                text = f.read()
            self.assertNotIn(old_key, text, name)
            hit = re.search(r'"import\.hint":\s*"((?:[^"\\]|\\.)*)"', text)
            self.assertIsNotNone(hit, name)
            self.assertTrue(hit.group(1).strip(), name)


if __name__ == "__main__":
    unittest.main()