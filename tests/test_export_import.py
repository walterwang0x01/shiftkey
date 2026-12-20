"""导出 / 导入：加密往返逐字节一致，密码错就什么都不写。"""
from __future__ import annotations

import base64
import json
import os
import shutil
import unittest
from unittest import mock

import _support
from _support import ServerCase, TempCase

import export_import
from export_import import ExportError, ExportImport


def snapshot(root):
    out = {}
    for name in sorted(os.listdir(root)):
        d = os.path.join(root, name)
        if not os.path.isdir(d):
            continue
        out[name] = {}
        for filename in sorted(os.listdir(d)):
            with open(os.path.join(d, filename), "rb") as f:
                out[name][filename] = f.read()
    return out


class RoundTripTests(TempCase):
    def setUp(self):
        super().setUp()
        self.store.save_account("work")
        self.kc.items["kirocli:odic:token"] = b'{"token":"second"} \t'
        # 第二份是另一个号（另一个邮箱），否则导入时会按「这台已经有了」跳过
        self.store.cli_runner = _support.fake_cli(
            _support.whoami_text("home.user@example.com"))
        self.store.save_account("home")
        self.exporter = ExportImport(self.store)

    def test_round_trip_is_byte_identical(self):
        before = snapshot(self.root)
        blob = self.exporter.export_bytes("correct horse battery")

        shutil.rmtree(self.root)
        os.makedirs(self.root)
        self.assertEqual(self.store.names(), [])

        result = self.exporter.import_bytes(blob, "correct horse battery")
        self.assertEqual(result["imported"], ["home", "work"])
        self.assertEqual(result["skipped"], [])
        self.assertEqual(snapshot(self.root), before)

    @unittest.skipIf(os.name == "nt", "POSIX permission bits do not exist on Windows")
    def test_imported_files_are_private(self):
        blob = self.exporter.export_bytes("pw-123")
        shutil.rmtree(self.root)
        os.makedirs(self.root)
        os.chmod(self.root, 0o700)
        old = os.umask(0o022)
        try:
            self.exporter.import_bytes(blob, "pw-123")
        finally:
            os.umask(old)
        for name in os.listdir(self.root):
            d = os.path.join(self.root, name)
            self.assertEqual(os.stat(d).st_mode & 0o777, 0o700, d)
            for filename in os.listdir(d):
                p = os.path.join(d, filename)
                self.assertEqual(os.stat(p).st_mode & 0o777, 0o600, p)
        import diagnose
        self.assertEqual(diagnose.check_permissions(self.root)["status"], "ok")

    def test_export_contains_no_plaintext_password(self):
        blob = self.exporter.export_bytes("hunter2-secret")
        self.assertNotIn(b"hunter2-secret", blob)
        self.assertTrue(blob.startswith(export_import.MAGIC))

    def test_two_exports_differ(self):
        a = self.exporter.export_bytes("pw")
        b = self.exporter.export_bytes("pw")
        self.assertNotEqual(a, b, "每次导出都要用新的 salt 和 nonce")

    def test_wrong_password_writes_nothing(self):
        blob = self.exporter.export_bytes("right")
        shutil.rmtree(self.root)
        os.makedirs(self.root)
        with self.assertRaises(ExportError):
            self.exporter.import_bytes(blob, "wrong")
        self.assertEqual(os.listdir(self.root), [])

    def test_tampered_blob_is_rejected(self):
        blob = bytearray(self.exporter.export_bytes("pw"))
        blob[-1] ^= 0x01
        with self.assertRaises(ExportError):
            self.exporter.import_bytes(bytes(blob), "pw")

    def test_tampered_header_is_rejected(self):
        blob = bytearray(self.exporter.export_bytes("pw"))
        offset = len(export_import.MAGIC) + 4 + 20
        blob[offset] ^= 0x01
        with self.assertRaises(ExportError):
            self.exporter.import_bytes(bytes(blob), "pw")

    def test_not_an_export_file(self):
        with self.assertRaises(ExportError):
            self.exporter.import_bytes(b"hello", "pw")

    def test_empty_password_is_refused(self):
        with self.assertRaises(ExportError):
            self.exporter.export_bytes("")
        with self.assertRaises(ExportError):
            self.exporter.import_bytes(b"whatever", "")


class ImportRulesTests(TempCase):
    def setUp(self):
        super().setUp()
        self.store.save_account("work")
        self.exporter = ExportImport(self.store)

    def test_duplicate_name_is_already_here_and_kept(self):
        blob = self.exporter.export_bytes("pw")
        original = snapshot(self.root)
        result = self.exporter.import_bytes(blob, "pw")
        self.assertEqual(result["imported"], [])
        self.assertEqual(result["skipped"], [])
        self.assertEqual(result["already"], [["work", "work"]])
        self.assertEqual(snapshot(self.root), original)

    def test_path_traversal_name_is_ignored(self):
        payload = {"v": 1, "accounts": {"../evil": {"token.hex": base64.b64encode(b"x").decode()}}}
        blob = export_import.encrypt(json.dumps(payload).encode(), "pw")
        result = self.exporter.import_bytes(blob, "pw")
        self.assertEqual(result["imported"], [])
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.root), "evil")))

    def test_name_starting_with_a_dot_is_ignored(self):
        payload = {"v": 1, "accounts": {".hidden": {
            "token.hex": base64.b64encode(b"x").decode()}}}
        blob = export_import.encrypt(json.dumps(payload).encode(), "pw")
        result = self.exporter.import_bytes(blob, "pw")
        self.assertEqual(result["imported"], [])
        self.assertEqual(result["skipped"], [])
        self.assertFalse(os.path.exists(os.path.join(self.root, ".hidden")),
                         "点开头的名字不能存成备份")

    def test_unknown_files_are_ignored(self):
        payload = {"v": 1, "accounts": {"new": {
            "token.hex": base64.b64encode(b"abc").decode(),
            "passwd": base64.b64encode(b"bad").decode()}}}
        blob = export_import.encrypt(json.dumps(payload).encode(), "pw")
        self.exporter.import_bytes(blob, "pw")
        self.assertTrue(os.path.isfile(os.path.join(self.root, "new", "token.hex")))
        self.assertFalse(os.path.exists(os.path.join(self.root, "new", "passwd")))


class ExportFileTests(TempCase):
    def setUp(self):
        super().setUp()
        self.store.save_account("work")
        self.exporter = ExportImport(self.store)
        self.out = os.path.join(self.tmp, "out")
        os.makedirs(self.out)

    def test_writes_private_file_and_never_overwrites(self):
        path1, size1 = self.exporter.export_to_file("pw", self.out)
        self.assertTrue(os.path.isfile(path1))
        self.assertGreater(size1, 0)
        if os.name != "nt":
            self.assertEqual(os.stat(path1).st_mode & 0o777, 0o600)

        path2, _ = self.exporter.export_to_file("pw", self.out)
        self.assertNotEqual(path1, path2)


class EndpointTests(ServerCase):
    def setUp(self):
        super().setUp()
        self.store.save_account("work")
        self.out = os.path.join(self.tmp, "out")
        os.makedirs(self.out)
        patcher = mock.patch.object(export_import, "default_export_dir", return_value=self.out)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_export_then_import(self):
        status, body = self.post("/api/export", {"password": "pw-123"})
        self.assertEqual(status, 200, body)
        path = body["path"]
        self.assertTrue(os.path.isfile(path))

        shutil.rmtree(self.root)
        os.makedirs(self.root)

        status, body = self.post("/api/import", {"password": "pw-123", "path": path})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["imported"], ["work"])

    def test_import_with_wrong_password_writes_nothing(self):
        status, body = self.post("/api/export", {"password": "pw-123"})
        path = body["path"]
        shutil.rmtree(self.root)
        os.makedirs(self.root)
        status, body = self.post("/api/import", {"password": "nope", "path": path})
        self.assertEqual(status, 400)
        self.assertIn("密码不对", body["msg"])
        self.assertEqual(os.listdir(self.root), [])

    def test_export_needs_password(self):
        status, body = self.post("/api/export", {"password": ""})
        self.assertEqual(status, 400)

    def test_import_missing_file(self):
        status, body = self.post("/api/import", {"password": "pw", "path": "/nope/x.skex"})
        self.assertEqual(status, 400)

    # ---------- 选文件导入（file_b64）----------
    def export_blob(self, password="pw-123"):
        status, body = self.post("/api/export", {"password": password})
        self.assertEqual(status, 200, body)
        with open(body["path"], "rb") as f:
            return f.read()

    def test_import_from_base64_is_byte_identical(self):
        before = snapshot(self.root)
        blob = self.export_blob()
        payload = base64.b64encode(blob).decode("ascii")

        shutil.rmtree(self.root)
        os.makedirs(self.root)

        status, body = self.post("/api/import", {
            "password": "pw-123", "file_b64": payload, "file_name": "backup.skex"})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["imported"], ["work"])
        self.assertIn("backup.skex", body["msg"])
        self.assertEqual(snapshot(self.root), before)

    def test_bad_base64_is_400_and_writes_nothing(self):
        shutil.rmtree(self.root)
        os.makedirs(self.root)
        status, body = self.post("/api/import", {"password": "pw-123", "file_b64": "!!not-base64!!"})
        self.assertEqual(status, 400)
        self.assertIn("文件内容不对", body["msg"])
        self.assertEqual(os.listdir(self.root), [])

    def test_too_large_is_400_and_writes_nothing(self):
        shutil.rmtree(self.root)
        os.makedirs(self.root)
        big = base64.b64encode(b"\x00" * (2 * 1024 * 1024 + 1)).decode("ascii")
        status, body = self.post("/api/import", {"password": "pw-123", "file_b64": big})
        self.assertEqual(status, 400)
        self.assertIn("文件太大", body["msg"])
        self.assertEqual(os.listdir(self.root), [])

    def test_base64_with_wrong_password_writes_nothing(self):
        blob = self.export_blob()
        payload = base64.b64encode(blob).decode("ascii")
        shutil.rmtree(self.root)
        os.makedirs(self.root)
        status, body = self.post("/api/import", {"password": "wrong", "file_b64": payload})
        self.assertEqual(status, 400)
        self.assertIn("密码不对", body["msg"])
        self.assertEqual(os.listdir(self.root), [])

    def test_neither_file_nor_path_is_400(self):
        status, body = self.post("/api/import", {"password": "pw-123"})
        self.assertEqual(status, 400)
        self.assertIn("请选择文件或填写路径", body["msg"])

    def test_file_b64_wins_over_path(self):
        blob = self.export_blob()
        payload = base64.b64encode(blob).decode("ascii")
        shutil.rmtree(self.root)
        os.makedirs(self.root)
        status, body = self.post("/api/import", {
            "password": "pw-123", "file_b64": payload, "path": "/nope/x.skex"})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["imported"], ["work"])


if __name__ == "__main__":
    unittest.main()
