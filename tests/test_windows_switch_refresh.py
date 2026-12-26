"""切换前续期、短期令牌提示、Linux 区域选择回退和未登录回滚文案。"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock

import _support
from _support import EU_ARN, US_ARN, TempCase, fake_cli, read_kv, whoami_text

import account_store
import manual_switch
import pool_state
import switch_check

TOKEN = "kirocli:odic:token"
DEVREG = "kirocli:odic:device-registration"


def stamp(epoch):
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000000Z")


def write_backup(root, name, token, devreg, email="a@example.com", arn=US_ARN):
    d = os.path.join(root, name)
    os.makedirs(d)
    files = {
        "whoami.json": whoami_text(email, arn).strip(),
        "token.hex": json.dumps(token, separators=(",", ":")).encode().hex(),
        "devreg.hex": json.dumps(devreg, separators=(",", ":")).encode().hex(),
        "auth_kv.tsv": (f"{TOKEN}\t{json.dumps(token, separators=(',', ':')).encode().hex().upper()}\n"
                        f"{DEVREG}\t{json.dumps(devreg, separators=(',', ':')).encode().hex().upper()}\n"),
        "state.tsv": f"api.codewhisperer.profile\thex:{arn.encode().hex()}\n",
    }
    for fn, text in files.items():
        with open(os.path.join(d, fn), "w", encoding="utf-8") as f:
            f.write(text)


class UseAccountRefreshTests(TempCase):
    NOW = 1_800_000_000

    def setUp(self):
        super().setUp()
        self.token = {"access_token": "OLD", "refresh_token": "REF", "region": "us-east-1",
                      "expires_at": stamp(self.NOW - 60), "start_url": "https://example.awsapps.com/start/"}
        self.dev = {"client_id": "CID", "client_secret": "SEC", "region": "us-east-1"}
        write_backup(self.root, "acct", self.token, self.dev)

    def test_expired_token_is_refreshed_and_saved_before_use(self):
        got = {"access_token": "NEW", "expires_in": 3600, "refresh_token": "REF-2"}
        with mock.patch.object(account_store.kiro_api, "refresh", return_value=got) as rf, \
                mock.patch.object(account_store.time, "time", return_value=self.NOW):
            ok, msg = self.store.use_account("acct")
        self.assertTrue(ok, msg)
        rf.assert_called_once_with("us-east-1", "CID", "SEC", "REF")
        after = json.loads(self.store.login_rows("acct")[TOKEN])
        self.assertEqual((after["access_token"], after["refresh_token"]), ("NEW", "REF-2"))
        self.assertEqual(account_store._token_expiry(after), self.NOW + 3600)
        db_row = json.loads(bytes.fromhex(read_kv(self.db)[TOKEN]).decode())
        self.assertEqual(db_row["access_token"], "NEW")

    def test_expired_short_token_is_refused_with_clear_message(self):
        short = {"access_token": "OLD", "region": "us-east-1", "expires_at": stamp(self.NOW - 60)}
        write_backup(self.root, "short", short, self.dev)
        before = read_kv(self.db)
        with mock.patch.object(account_store.time, "time", return_value=self.NOW):
            ok, msg = self.store.use_account("short")
        self.assertFalse(ok)
        self.assertIn("短期令牌", msg)
        self.assertEqual(read_kv(self.db), before)

    def test_fresh_token_does_not_call_refresh(self):
        fresh = dict(self.token, expires_at=stamp(self.NOW + 3600))
        write_backup(self.root, "fresh", fresh, self.dev)
        with mock.patch.object(account_store.kiro_api, "refresh") as rf, \
                mock.patch.object(account_store.time, "time", return_value=self.NOW):
            ok, msg = self.store.use_account("fresh")
        self.assertTrue(ok, msg)
        rf.assert_not_called()


class LinuxPickerGateTests(unittest.TestCase):
    def test_linux_state_write_mode_still_uses_pty_picker(self):
        state = {"arn": EU_ARN, "picker_calls": 0}

        class FakeStore:
            def set_profile_state(self, arn):
                raise AssertionError("Linux must not write the profile state directly")

            def current_profile(self):
                return {"arn": state["arn"]}

            def current_for_display(self):
                return {"email": "a@example.com"}

            def current(self):
                return {"email": "a@example.com"}

            def use_account(self, name):
                return True, ""

            def update_backup(self, name):
                return True, ""

            def login_rows(self, name):
                return {}

        class Picker:
            def select_profile(self, cli_path, arn):
                state["picker_calls"] += 1
                state["arn"] = arn
                return True, ""

        fake_os = SimpleNamespace(PLATFORM="linux", PICK_STATE="state_write",
                                  profile_select_mode=lambda: "state_write")
        with mock.patch.object(pool_state.os_select, "current", return_value=fake_os):
            ps = pool_state.PoolState(FakeStore(), "kiro-cli", Picker(), root=tempfile.mkdtemp())
            ok, msg = ps._switch_to({"name": "x", "email": "a@example.com", "arn": US_ARN})
        self.assertTrue(ok, msg)
        self.assertEqual(state["picker_calls"], 1)


class LoggedOutRollbackTests(TempCase):
    def test_failed_switch_from_logged_out_says_restored_to_signed_out(self):
        self.store.save_account("acct", whoami_text=whoami_text("other.person@example.com", EU_ARN))
        subprocess.run(["sqlite3", self.db, "DELETE FROM auth_kv;"], check=True)
        self.store.cli_runner = fake_cli(output="")
        ok, msg, reverted = manual_switch.use_account_checked(self.store, "acct")
        self.assertFalse(ok)
        self.assertTrue(reverted)
        self.assertEqual(msg.kind, switch_check.REVERTED_FROM_LOGGED_OUT)
        self.assertIn("未登录", msg)
        self.assertEqual(read_kv(self.db), {})


if __name__ == "__main__":
    unittest.main()
