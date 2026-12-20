"""Windows 支持：manifest、无痕窗口的进程号与关闭、备份钥匙映射、平台路由。"""
from __future__ import annotations

import base64
import json
import ntpath
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import _support  # noqa: F401  把 backend 加进 sys.path，并装好守门

import account_store
import backup_crypto
import diagnose
import export_import
import i18n
import login_flow
import notes
import os_select
import os_windows
import pool_state
import private_browser
import process_check
import usage_history

URL = "https://d-1234567890.awsapps.com/start/#/device?user_code=QRST-5678"
PF = r"C:\PF"


class FakePopen:
    """只带进程号的假 Popen。"""

    def __init__(self, pid):
        self.pid = pid
        self.stdout = None
        self.stderr = None


class WindowsCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="shiftkey-win-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self._lang = i18n.get_ui_lang()
        i18n.set_ui_lang("zh")
        self.addCleanup(i18n.set_ui_lang, self._lang)

    def fake_windows(self):
        """选中 Windows 模块，返回 context manager。"""
        return mock.patch.object(os_select, "current", return_value=os_windows)


class ManifestTests(unittest.TestCase):
    def test_shiftkey_supports_both_macos_and_windows(self):
        with open(os.path.join(_support.ROOT, "app.json"), encoding="utf-8") as f:
            data = json.load(f)
        self.assertIn("macos", data["platform"]["os"])
        self.assertIn("windows", data["platform"]["os"])


class WindowHandleTests(WindowsCase):
    def test_open_returns_the_started_pid(self):
        calls = []

        def runner(args, timeout):
            calls.append((list(args), timeout))
            return FakePopen(4321)

        with mock.patch.dict(os.environ, {"ProgramFiles": PF}, clear=True):
            got = os_windows.open_private_window(
                URL, runner=runner, env={"ProgramFiles": PF},
                which=lambda name: None, isfile=lambda p: p.endswith("chrome.exe"))
        self.assertEqual(got, (os_windows.OK, "4321"))
        self.assertEqual(calls, [(
            [ntpath.join(PF, "Google", "Chrome", "Application", "chrome.exe"),
             "--incognito", URL], 0)])

    def test_open_without_a_pid_keeps_empty_handle(self):
        got = os_windows.open_private_window(
            URL, runner=lambda a, t: "P", env={"ProgramFiles": PF},
            which=lambda name: None, isfile=lambda p: p.endswith("chrome.exe"))
        self.assertEqual(got, (os_windows.OK, ""))

    def test_private_browser_uses_windows_module_and_returns_int_pid(self):
        calls = []

        def runner(args):
            calls.append(list(args))
            return FakePopen(4321)

        with self.fake_windows(), \
                mock.patch.dict(os.environ, {"ProgramFiles": PF}, clear=True), \
                mock.patch.object(os_windows, "_is_file",
                                  side_effect=lambda p: p.endswith("chrome.exe")):
            ok, msg, window = private_browser.open_private(URL, runner=runner,
                                                            exists=lambda p: False)
        self.assertTrue(ok, msg)
        self.assertEqual(window, 4321)
        self.assertIn("无痕窗口", msg)
        self.assertEqual(calls, [[ntpath.join(
            PF, "Google", "Chrome", "Application", "chrome.exe"), "--incognito", URL]])

    def test_private_browser_falls_back_to_edge_inprivate(self):
        calls = []

        def runner(args):
            calls.append(list(args))
            return FakePopen(77)

        with self.fake_windows(), \
                mock.patch.dict(os.environ, {"ProgramFiles": PF}, clear=True), \
                mock.patch.object(os_windows, "_is_file",
                                  side_effect=lambda p: p.endswith("msedge.exe")):
            ok, msg, window = private_browser.open_private(URL, runner=runner,
                                                            exists=lambda p: False)
        self.assertTrue(ok, msg)
        self.assertEqual(window, 77)
        self.assertIn("InPrivate", msg)
        self.assertEqual(calls, [[ntpath.join(
            PF, "Microsoft", "Edge", "Application", "msedge.exe"), "--inprivate", URL]])

    def test_private_browser_says_chrome_or_edge_when_neither_exists(self):
        def never(args):
            raise AssertionError("这里不该起进程")

        with self.fake_windows(), \
                mock.patch.dict(os.environ, {"ProgramFiles": PF}, clear=True), \
                mock.patch.object(os_windows, "_is_file", return_value=False):
            ok, msg, window = private_browser.open_private(URL, runner=never,
                                                            exists=lambda p: False)
        self.assertFalse(ok)
        self.assertIsNone(window)
        self.assertIn("Chrome 或 Edge", msg)
        self.assertIn("Ctrl+Shift+N", msg)

    def test_private_browser_close_sends_the_recorded_pid(self):
        calls = []

        def runner(args):
            calls.append(args)
            return _support.Proc(0)

        with self.fake_windows():
            self.assertTrue(private_browser.close_private(4321, runner=runner))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][:5], ["powershell", "-NoLogo", "-NoProfile",
                                        "-NonInteractive", "-Command"])
        self.assertIn("Stop-Process -Id 4321", calls[0][5])

    def test_private_browser_close_failure_is_quiet(self):
        with self.fake_windows():
            self.assertFalse(private_browser.close_private(
                4321, runner=lambda a: _support.Proc(1)))


class BackupKeyMappingTests(WindowsCase):
    def test_dpapi_key_lifecycle_uses_windows_status_mapping(self):
        path = os.path.join(self.tmp, ".shiftkey", "backup-key.dpapi")
        backup_crypto.reset_cached_key()
        self.addCleanup(backup_crypto.reset_cached_key)

        def protect(data):
            return b"ENC:" + data

        def unprotect(blob):
            if not blob.startswith(b"ENC:"):
                raise OSError("bad")
            return blob[4:]

        with self.fake_windows(), \
                mock.patch.object(os_windows, "_key_path", return_value=path), \
                mock.patch.object(os_windows, "_dpapi_protect", side_effect=protect), \
                mock.patch.object(os_windows, "_dpapi_unprotect", side_effect=unprotect):
            self.assertEqual(backup_crypto.read_key_hex(), (None, backup_crypto.NOT_FOUND))
            key, state = backup_crypto.get_key(accounts_dir=os.path.join(self.tmp, "none"))
            self.assertEqual(state, backup_crypto.OK)
            self.assertEqual(len(key), backup_crypto.KEY_BYTES)
            self.assertEqual(backup_crypto.read_key_hex(), (key.hex(), 0))
            self.assertEqual(backup_crypto.write_key_hex(key.hex()),
                             (False, backup_crypto.ALREADY_EXISTS))
        self.assertTrue(os.path.isfile(path))

    def test_corrupt_key_file_reads_as_unavailable(self):
        path = os.path.join(self.tmp, "bad.dpapi")
        with open(path, "wb") as f:
            f.write(b"not protected")
        backup_crypto.reset_cached_key()
        self.addCleanup(backup_crypto.reset_cached_key)
        with self.fake_windows(), \
                mock.patch.object(os_windows, "_key_path", return_value=path), \
                mock.patch.object(os_windows, "_dpapi_unprotect",
                                  side_effect=OSError("bad")):
            self.assertEqual(backup_crypto.read_key_hex(), (None, 1))


class FileRoutingTests(WindowsCase):
    def fake_os(self):
        fake = mock.Mock(PLATFORM="win32")
        fake.replace_file.side_effect = lambda src, dst: os.replace(src, dst)
        return fake

    def test_pool_state_save_uses_platform_helpers(self):
        fake = self.fake_os()
        with mock.patch.object(os_select, "current", return_value=fake):
            pool_state.save(pool_state._blank(), self.tmp)
        self.assertTrue(fake.chmod_private.called)
        self.assertTrue(fake.replace_file.called)
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, "pool.json")))

    def test_notes_write_uses_platform_helpers(self):
        fake = self.fake_os()
        d = os.path.join(self.tmp, "acct")
        os.makedirs(d)
        store = type("Store", (), {"acct_dir": lambda _self, name: d})()
        with mock.patch.object(os_select, "current", return_value=fake):
            ok, _msg = notes.write(store, "acct", "hi")
        self.assertTrue(ok)
        self.assertTrue(fake.chmod_private.called)
        self.assertTrue(fake.replace_file.called)
        with open(os.path.join(d, "note.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "hi")

    def test_usage_history_save_uses_platform_helpers(self):
        fake = self.fake_os()
        with mock.patch.object(os_select, "current", return_value=fake):
            usage_history._save(self.tmp, {"version": 1, "slots": {}})
        self.assertTrue(fake.chmod_private.called)
        self.assertTrue(fake.replace_file.called)

    def test_export_import_write_account_uses_platform_helpers(self):
        fake = self.fake_os()
        store = type("Store", (), {
            "acct_dir": lambda _self, name: os.path.join(self.tmp, name)})()
        payload = base64.b64encode(b"hello").decode("ascii")
        with mock.patch.object(os_select, "current", return_value=fake):
            ok = export_import._write_account(store, "acct", {"note.txt": payload})
        self.assertTrue(ok)
        modes = [c.args[1] for c in fake.chmod_private.call_args_list]
        self.assertIn(0o700, modes)
        self.assertIn(0o600, modes)
        with open(os.path.join(self.tmp, "acct", "note.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "hello")

    def test_login_flow_staging_root_uses_platform_chmod(self):
        root = os.path.join(self.tmp, "accounts")
        os.makedirs(root)
        fake = self.fake_os()
        store = type("Store", (), {"root": root})()
        flow = login_flow.LoginFlow(store, "kiro-cli")
        with mock.patch.object(os_select, "current", return_value=fake):
            home = flow._new_staging_home()
        self.assertTrue(fake.chmod_private.called)
        self.assertEqual(os.path.dirname(home), flow.staging_root)
        self.assertTrue(os.path.isdir(home))


class DiagnoseAndProcessTests(WindowsCase):
    def test_permissions_check_says_not_applicable(self):
        with self.fake_windows():
            item = diagnose.check_permissions(self.tmp)
        self.assertEqual(item["status"], "ok")
        self.assertIn("不适用", item["detail"])

    def test_fresh_windows_backup_check_is_ok_with_missing_key(self):
        store = mock.Mock()
        store.root = self.tmp
        store.keychain_runner = None
        store.names.return_value = []
        with self.fake_windows(), \
                mock.patch.object(backup_crypto, "read_key_hex",
                                  return_value=(None, backup_crypto.NOT_FOUND)), \
                mock.patch.object(backup_crypto, "has_encrypted_files", return_value=False):
            item = diagnose.check_backup_encryption(store)
        self.assertEqual(item["status"], "ok")

    def test_process_check_understands_windows_names_and_wording(self):
        with self.fake_windows():
            self.assertTrue(process_check._is_chat_program("Kiro-Cli"))
            self.assertTrue(process_check._is_chat_program("Kiro-Cli.exe"))
            self.assertFalse(process_check._is_chat_program("grep"))
            why = process_check.why(process_check.Scan(process_check.KIND_TIMEOUT))
        self.assertIn("超时", why)
        self.assertNotIn("pgrep", why)


class NotificationFallbackTests(WindowsCase):
    def test_push_failure_log_does_not_mention_osascript_on_windows(self):
        state = pool_state.PoolState(mock.Mock(), "kiro-cli", mock.Mock(), root=self.tmp)
        with self.fake_windows():
            state._log_push_failures([{"text": "额度提醒：测试"}], ["接口失败"])
        logs = [entry["text"] for entry in pool_state.load(self.tmp)["log"]]
        self.assertTrue(any("系统通知" in text for text in logs), logs)
        self.assertFalse(any("osascript" in text for text in logs), logs)


if __name__ == "__main__":
    unittest.main()
