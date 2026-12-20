"""每个账号一句备注：写、读、删、改名和删除时跟着走，导出带上、导入时单独挑一遍。

数据全在临时目录里，钥匙串是假的。
"""
from __future__ import annotations

import os
import stat
import unittest
from unittest import mock

import _support
from _support import ServerCase, TempCase

import export_import
import i18n
import notes
from export_import import ExportImport


class NoteFileTests(TempCase):
    """notes.read / write：规则、权限和跟着备份走的几件事。"""

    def setUp(self):
        super().setUp()
        self.store.save_account("acct")

    def test_write_read_and_clear(self):
        ok, msg = notes.write(self.store, "acct", "  公司的主力号  ")
        self.assertTrue(ok, msg)
        self.assertEqual(msg, i18n.t("notes.saved"))
        self.assertEqual(notes.read(self.store, "acct"), "公司的主力号")
        path = os.path.join(self.root, "acct", "note.txt")
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)

        ok, msg = notes.write(self.store, "acct", "")

        self.assertTrue(ok, msg)
        self.assertEqual(msg, i18n.t("notes.cleared"))
        self.assertEqual(notes.read(self.store, "acct"), "")
        self.assertFalse(os.path.exists(path))

    def test_thirty_one_characters_is_rejected(self):
        ok, msg = notes.write(self.store, "acct", "字" * 31)

        self.assertFalse(ok)
        self.assertEqual(msg, i18n.t("notes.bad"))
        self.assertEqual(notes.read(self.store, "acct"), "")

    def test_thirty_characters_is_accepted(self):
        ok, _msg = notes.write(self.store, "acct", "字" * 30)

        self.assertTrue(ok)
        self.assertEqual(notes.read(self.store, "acct"), "字" * 30)

    def test_a_line_break_is_rejected(self):
        ok, msg = notes.write(self.store, "acct", "第一行\n第二行")

        self.assertFalse(ok)
        self.assertEqual(msg, i18n.t("notes.bad"))
        self.assertFalse(os.path.exists(os.path.join(self.root, "acct", "note.txt")))

    def test_a_control_character_is_rejected(self):
        ok, msg = notes.write(self.store, "acct", "abc\u200bdef")

        self.assertFalse(ok)
        self.assertEqual(msg, i18n.t("notes.bad"))

    def test_a_note_stays_with_the_backup_when_it_is_renamed(self):
        notes.write(self.store, "acct", "留着")

        ok, msg = self.store.rename_account("acct", "acct2")

        self.assertTrue(ok, msg)
        self.assertEqual(notes.read(self.store, "acct2"), "留着")

    def test_a_note_is_removed_with_the_backup(self):
        notes.write(self.store, "acct", "留着")

        self.store.remove_account("acct")

        self.assertFalse(os.path.exists(os.path.join(self.root, "acct", "note.txt")))

    def test_list_accounts_carries_the_note(self):
        notes.write(self.store, "acct", "备注一句话")

        accounts = self.store.list_accounts()["accounts"]

        self.assertEqual([a["note"] for a in accounts], ["备注一句话"])

    def test_read_and_list_give_an_empty_note_when_there_is_none(self):
        self.assertEqual(notes.read(self.store, "acct"), "")
        self.assertEqual(self.store.list_accounts()["accounts"][0]["note"], "")


class NoteRouteTests(ServerCase):
    """POST /api/note 的几种 400 和 200。"""

    def setUp(self):
        super().setUp()
        self.store.save_account("acct")

    def test_saving_a_note(self):
        status, body = self.post("/api/note", {"name": "acct", "note": "主力号"})

        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        self.assertEqual(body["msg"], i18n.t("notes.saved"))
        self.assertEqual(body["note"], "主力号")

    def test_clearing_a_note(self):
        self.post("/api/note", {"name": "acct", "note": "主力号"})

        status, body = self.post("/api/note", {"name": "acct", "note": "  "})

        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        self.assertEqual(body["msg"], i18n.t("notes.cleared"))
        self.assertEqual(body["note"], "")

    def test_a_bad_note_is_400(self):
        status, body = self.post("/api/note", {"name": "acct", "note": "字" * 31})

        self.assertEqual(status, 400)
        self.assertFalse(body["ok"])
        self.assertEqual(body["msg"], i18n.t("notes.bad"))

    def test_a_bad_name_is_400(self):
        status, body = self.post("/api/note", {"name": "../x", "note": "x"})

        self.assertEqual(status, 400)
        self.assertEqual(body["msg"], i18n.t("route.account_name_invalid"))

    def test_a_missing_backup_is_400(self):
        status, body = self.post("/api/note", {"name": "nope", "note": "x"})

        self.assertEqual(status, 400)
        self.assertEqual(body["msg"], i18n.t("login_flow.no_backup", name="nope"))

    def test_a_non_string_note_is_treated_as_empty(self):
        status, body = self.post("/api/note", {"name": "acct", "note": 42})

        self.assertEqual(status, 200)
        self.assertEqual(body["msg"], i18n.t("notes.cleared"))


class NoteExportTests(TempCase):
    """导出包里带上 note.txt；导入时备注单独挑一遍。"""

    def setUp(self):
        super().setUp()
        self.store.save_account("acct")
        notes.write(self.store, "acct", "导出也带上")
        self.exporter = ExportImport(self.store)

    def clear_accounts(self):
        names = list(self.store.names())
        for name in names:
            self.store.remove_account(name)
        self.assertEqual(self.store.names(), [])

    def test_the_export_carries_the_note(self):
        payload = self.exporter.build_payload()

        self.assertIn("note.txt", payload["accounts"]["acct"])

    def test_the_note_comes_back_after_an_import(self):
        blob = self.exporter.export_bytes("pw")
        self.clear_accounts()

        result = self.exporter.import_bytes(blob, "pw")

        self.assertEqual(result["imported"], ["acct"])
        self.assertEqual(notes.read(self.store, "acct"), "导出也带上")

    def test_a_bad_note_is_skipped_but_the_account_still_imports(self):
        blob = self.exporter.export_bytes("pw")
        self.clear_accounts()
        bad = "字" * 31
        import json
        import base64
        payload = json.loads(export_import.decrypt(blob, "pw"))
        payload["accounts"]["acct"]["note.txt"] = base64.b64encode(bad.encode()).decode()
        blob = export_import.encrypt(json.dumps(payload).encode(), "pw")

        result = self.exporter.import_bytes(blob, "pw")

        self.assertEqual(result["imported"], ["acct"])
        self.assertEqual(notes.read(self.store, "acct"), "")
        self.assertFalse(os.path.exists(os.path.join(self.root, "acct", "note.txt")))

    def test_an_old_export_without_the_note_imports_cleanly(self):
        blob = self.exporter.export_bytes("pw")
        self.clear_accounts()
        old_files = ("token.hex", "devreg.hex", "auth_kv.tsv", "state.tsv", "whoami.json")

        with mock.patch.object(export_import, "FILES", old_files):
            result = self.exporter.import_bytes(blob, "pw")

        self.assertEqual(result["imported"], ["acct"])
        self.assertEqual(notes.read(self.store, "acct"), "")
        self.assertTrue(os.path.isfile(os.path.join(self.root, "acct", "whoami.json")))


if __name__ == "__main__":
    unittest.main()
