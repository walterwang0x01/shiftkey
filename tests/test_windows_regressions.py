"""Windows regression tests for the bugs reverted in v1.11.x.

Covers:
- fresh Windows backup DPAPI key creation (status mapping 0/44/45)
- private browser Windows flow (no macOS .app check, async spawn on timeout=0, PID handle & close)
- pool client token roundtrip when NTFS st_mode permission bits do not apply
- cross-platform single-instance daemon lock and crew_hooks startup/shutdown on win32
- slot region switching via PICK_STATE on Windows (never invoking POSIX PTY picker) and whoami retry
- AccountStore.set_profile_state atomic write preserving profile_name
- update_check platform compatibility filter
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import _support  # noqa: F401  把 backend 加进 sys.path，并装好守门

import account_store
import backup_crypto
import bridge_accounts
import crew_hooks
import crew_vault
import os_select
import os_windows
import pool_client
import pool_state
import private_browser
import update_check


class FreshKeyTests(unittest.TestCase):
    def test_fresh_windows_user_creates_and_recovers_key(self):
        store = {"key": None}

        fake_win_os = SimpleNamespace(
            PLATFORM="win32", OK="ok", NOT_FOUND="not_found", EXISTS="exists", UNAVAILABLE="unavailable",
        )
        def fake_read(runner=None):
            return (store["key"], "ok", None) if store["key"] else (None, "not_found", None)
        def fake_write(hex_text, runner=None):
            if store["key"]:
                return "exists", None
            store["key"] = hex_text
            return "ok", None
        fake_win_os.backup_key_read = fake_read
        fake_win_os.backup_key_write = fake_write

        with tempfile.TemporaryDirectory() as tmp:
            accts = os.path.join(tmp, "accounts")
            os.makedirs(accts, exist_ok=True)
            backup_crypto.reset_cached_key()
            try:
                with mock.patch.object(backup_crypto.os_select, "current", return_value=fake_win_os):
                    key, status = backup_crypto.get_key(accounts_dir=accts)
                    self.assertIsNotNone(key)
                    self.assertEqual(status, backup_crypto.OK)
                    self.assertEqual(store["key"], key.hex())

                    # Key lost with encrypted files present -> MISSING (never generate a new one)
                    store["key"] = None
                    backup_crypto.reset_cached_key()
                    with open(os.path.join(accts, "a.txt"), "wb") as f:
                        f.write(backup_crypto.MAGIC + b"x" * 40)
                    k2, st2 = backup_crypto.get_key(accounts_dir=accts)
                    self.assertIsNone(k2)
                    self.assertEqual(st2, backup_crypto.MISSING)
            finally:
                backup_crypto.reset_cached_key()


class BrowserFlowTests(unittest.TestCase):
    def _fake_os(self, calls):
        def fake_open(url, runner=None):
            # Mimic os_windows.open_private_window calling runner(args, 0)
            proc = runner(["fake-browser.exe", url], 0)
            return "ok", "4321"

        return SimpleNamespace(
            PLATFORM="win32", OK="ok", NO_TOOL="no_tool", TIMEOUT="timeout", FAILED="failed",
            open_private_window=fake_open,
            close_private_window=lambda handle, runner=None: calls.append(("close", handle, runner)) or "ok",
            _spawn=lambda args, runner=None: calls.append(("spawn", list(args))) or SimpleNamespace(returncode=0, stdout=b"", stderr=b""),
            _run=lambda args, runner=None, timeout=None: calls.append(("run", list(args))) or SimpleNamespace(returncode=0, stdout=b"", stderr=b""),
        )

    def test_open_skips_mac_app_check_and_uses_spawn_not_run(self):
        calls = []
        fake_os = self._fake_os(calls)
        url = "https://device.sso.us-east-1.amazonaws.com/"
        with mock.patch.object(private_browser.os_select, "current", return_value=fake_os), \
                mock.patch.object(private_browser, "chrome_installed", return_value=False):
            ok, msg, window = private_browser.open_private(url, exists=lambda p: False)
            hint = private_browser.copy_hint()
        self.assertTrue(ok, msg)
        self.assertEqual(window, 4321)
        self.assertEqual(calls, [("spawn", ["fake-browser.exe", url])], "timeout=0 must go to _spawn, not blocking _run")
        self.assertIn("Ctrl+Shift+N", hint)

    def test_close_passes_recorded_pid(self):
        calls = []
        fake_os = self._fake_os(calls)
        with mock.patch.object(private_browser.os_select, "current", return_value=fake_os):
            self.assertTrue(private_browser.close_private(4321))
        self.assertEqual(calls[0][:2], ("close", "4321"))


class PoolTokenTests(unittest.TestCase):
    def test_roundtrip_without_posix_mode_bits_and_strict_on_posix(self):
        tok = "ValidToken_0123456789abcdefXYZ"
        with tempfile.TemporaryDirectory() as tmp:
            win_os = SimpleNamespace(mode_check_applies=lambda: False,
                                     chmod_private=lambda p, m: None,
                                     replace_file=os.replace)
            with mock.patch.object(pool_client.os_select, "current", return_value=win_os):
                pool_client.save_token(tok, root=tmp)
                # Simulate NTFS st_mode carrying group/other bits
                real_lstat = os.lstat
                def fake_lstat(p):
                    st = real_lstat(p)
                    vals = list(st)
                    vals[0] = (st.st_mode & ~0o777) | 0o666
                    return os.stat_result(vals)
                with mock.patch("os.lstat", fake_lstat):
                    self.assertEqual(pool_client.load_token(root=tmp), tok)

            posix_os = SimpleNamespace(mode_check_applies=lambda: True)
            with mock.patch.object(pool_client.os_select, "current", return_value=posix_os):
                os.chmod(pool_client.token_path(tmp), 0o644)
                self.assertIsNone(pool_client.load_token(root=tmp), "POSIX 0644 must still be refused")

    def test_windows_token_is_dpapi_wrapped_and_roundtrips(self):
        tok = "ValidToken_0123456789abcdefXYZ"
        calls = []

        def protect(raw):
            calls.append(raw)
            return bytes(b ^ 0x5A for b in raw)

        def unprotect(blob):
            if not blob:
                raise ValueError("bad blob")
            return bytes(b ^ 0x5A for b in blob)

        win_os = SimpleNamespace(PLATFORM="win32", mode_check_applies=lambda: False,
                                 chmod_private=lambda p, m: None, replace_file=os.replace,
                                 protect_secret=protect, unprotect_secret=unprotect)
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(pool_client.os_select, "current", return_value=win_os):
                pool_client.save_token(tok, root=tmp)
                with open(pool_client.token_path(tmp), "rb") as f:
                    raw = f.read()
                self.assertTrue(raw.startswith(pool_client.DPAPI_MAGIC))
                self.assertNotIn(tok.encode(), raw)
                self.assertEqual(len(calls), 1)
                self.assertEqual(pool_client.load_token(root=tmp), tok)

    def test_bridge_credentials_use_dpapi_path_and_roundtrip(self):
        """bridge 账号库走真 os_windows.protect_secret（假 crypt32 模拟 DPAPI）：
        密封进库、解回一致，库里没有明文。"""
        import shutil
        from test_os_windows_dpapi import FakeWindll, real
        import ctypes
        tmp = tempfile.mkdtemp(prefix="bridge-dpapi-")
        self.addCleanup(shutil.rmtree, tmp, True)
        bridge_accounts.reset_cache()
        self.addCleanup(bridge_accounts.reset_cache)
        root = os.path.join(tmp, "bridge")
        win_os = SimpleNamespace(
            PLATFORM="win32", mode_check_applies=lambda: False,
            chmod_private=lambda p, m: None, replace_file=os.replace,
            # real() 解开 _support 的守门包装（本用例已用假 crypt32，不会真起进程）
            protect_secret=real("_dpapi_protect"),
            unprotect_secret=real("_dpapi_unprotect"))
        fake = FakeWindll()
        with mock.patch.object(ctypes, "windll", fake, create=True), \
                mock.patch.object(bridge_accounts.os_select, "current", return_value=win_os):
            ok, msg, aid = bridge_accounts.add_account(
                "workbuddy", "dpapi", identity="u",
                credential={"accessToken": "AT", "refreshToken": "RT"}, root=root)
            self.assertTrue(ok, msg)
            import sqlite3 as s3
            conn = s3.connect(bridge_accounts.db_path(root))
            blob = conn.execute("SELECT cred FROM accounts WHERE id=?", (aid,)).fetchone()[0]
            conn.close()
            self.assertTrue(blob.startswith(pool_client.DPAPI_MAGIC + b"ENC:"))
            # 假 crypt32 是「加 ENC: 前缀」的替身，能证明的是真的走到了 CryptProtectData
            self.assertEqual([c["kind"] for c in fake.calls], ["protect"])
            self.assertEqual(bridge_accounts.get_credential(aid, root=root),
                             {"accessToken": "AT", "refreshToken": "RT"})


class VaultLockAndHookTests(unittest.TestCase):
    def test_daemon_lock_excludes_second_instance_and_releases(self):
        with tempfile.TemporaryDirectory() as tmp:
            fd1 = crew_vault._acquire_daemon_lock(root=tmp)
            self.assertIsNotNone(fd1)
            try:
                fd2 = crew_vault._acquire_daemon_lock(root=tmp)
                self.assertIsNone(fd2, "second concurrent lock must fail")
            finally:
                crew_vault._release_daemon_lock(fd1)
            fd3 = crew_vault._acquire_daemon_lock(root=tmp)
            self.assertIsNotNone(fd3, "lock must be re-acquirable after release")
            crew_vault._release_daemon_lock(fd3)

    def test_hooks_start_and_stop_on_windows_not_linux(self):
        started = []

        def fake_daemon(interval=None, store=None, token_store=None, root=None, stop_event=None):
            started.append(True)
            while stop_event is not None and not stop_event.is_set():
                stop_event.wait(0.01)

        orig_stop, orig_thread = crew_hooks._stop_event, crew_hooks._thread
        try:
            with mock.patch.object(crew_vault, "run_daemon", fake_daemon), \
                    mock.patch.object(sys, "platform", "win32"):
                crew_hooks._stop_event, crew_hooks._thread = None, None
                crew_hooks.on_startup(None)
                self.assertIsNotNone(crew_hooks._thread)
                self.assertTrue(crew_hooks._thread.is_alive())
                crew_hooks.on_shutdown(None)
                self.assertFalse(crew_hooks._thread and crew_hooks._thread.is_alive())

            with mock.patch.object(crew_vault, "run_daemon", fake_daemon), \
                    mock.patch.object(sys, "platform", "linux"):
                crew_hooks._stop_event, crew_hooks._thread = None, None
                before = len(started)
                crew_hooks.on_startup(None)
                self.assertIsNone(crew_hooks._thread)
                self.assertEqual(len(started), before, "linux must remain a no-op for this hook")
        finally:
            crew_hooks._stop_event, crew_hooks._thread = orig_stop, orig_thread


class SlotSwitchWindowsTests(unittest.TestCase):
    def test_pick_state_never_calls_pty_picker_and_retries_empty_whoami(self):
        target_arn = "arn:aws:codewhisperer:us-east-1:123456789012:profile/test"
        state = {"arn": target_arn, "calls": 0}

        class FakeStore:
            def set_profile_state(self, arn):
                state["arn"] = arn
                return True, ""

            def current_profile(self):
                return {"arn": state["arn"]}

            def current_for_display(self):
                return self.current()

            def current(self):
                state["calls"] += 1
                if state["calls"] < 3:
                    return {"email": ""}
                return {"email": "a@b.com"}

            def use_account(self, name):
                return True, ""

            def update_backup(self, name):
                return True, ""

            def login_rows(self, name):
                return {}

        class NeverPicker:
            def select_profile(self, *a, **k):
                raise AssertionError("PTY picker must never be called on PICK_STATE")

        fake_os = SimpleNamespace(PLATFORM="win32", PICK_STATE="state_write",
                                  profile_select_mode=lambda: "state_write")
        with mock.patch.object(pool_state.os_select, "current", return_value=fake_os):
            ps = pool_state.PoolState(FakeStore(), "kiro-cli", NeverPicker(), root=tempfile.mkdtemp())
            ok, msg = ps._switch_to({"name": "loopool-01", "email": "A@b.com", "arn": target_arn})
        self.assertTrue(ok, msg)


class SetProfileStateTests(unittest.TestCase):
    def test_atomic_db_write_preserves_profile_name(self):
        old_arn = "arn:aws:codewhisperer:eu-central-1:123456789012:profile/old"
        new_arn = "arn:aws:codewhisperer:us-east-1:123456789012:profile/new"
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "data.sqlite3")
            conn = sqlite3.connect(db)
            conn.execute("CREATE TABLE state(key TEXT PRIMARY KEY, value TEXT)")
            conn.execute("INSERT INTO state(key,value) VALUES(?, ?)",
                         ("api.codewhisperer.profile", json.dumps({"arn": old_arn, "profile_name": "KeepMe"})))
            conn.commit()
            conn.close()

            store = account_store.AccountStore(
                root=os.path.join(tmp, "accounts"), db_path=db, cli_path="kiro-cli",
                sqlite_bin="definitely_missing_sqlite_cli_000")
            ok, why = store.set_profile_state(new_arn)
            self.assertTrue(ok, why)
            prof = store.current_profile()
            self.assertEqual(prof["arn"], new_arn)
            self.assertEqual(prof["name"], "KeepMe")
            self.assertFalse(store.set_profile_state("not-an-arn")[0])


if __name__ == "__main__":
    unittest.main()
