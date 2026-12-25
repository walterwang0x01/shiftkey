"""新版切换兼容性修复的回归测试：

- macOS 以库里 auth_kv 的令牌为准，不被钥匙串旧副本污染（token.hex 与 auth_kv 一致）；
- 写后核对容忍切换瞬间 kiro-cli 并发刷新 token，但拒绝别的登录/写失败；
- 切后 whoami 偶发读不到邮箱先重试，明确查到别的账号才立即回滚；
- 号池短期令牌（无 refresh_token）备份不在区域不符时调 kiro-cli profile 清掉登录。
"""
from __future__ import annotations

import json
import unittest
from unittest import mock

import _support
from _support import (
    EU_ARN, US_ARN, cli_from_db, read_kv, save_backup, set_profile, set_token,
    whoami_text,
)

import i18n
import keychain
import kiro_db
import manual_switch
import pool_state


class DbFirstKeychainTests(_support.TempCase):
    def test_mac_save_and_switch_use_db_token_not_stale_keychain(self):
        # 模拟 macOS 真实现象：钥匙串留着几个月前过期的令牌，add 写 -a 项而 find 读另一条
        stale = b'{"access_token":"stale-oct","refresh_token":"r-old","expires_at":"2026-10-30T00:00:00Z"}'
        self.kc.items[keychain.SERVICE_TOKEN] = stale

        self.addCleanup(mock.patch.stopall)
        save_backup(self.store, self.db, "b", "TOKEN-B", whoami_text("b@example.com", US_ARN))
        set_profile(self.db, US_ARN)

        tok_saved = self.store.read_token_bytes("b")
        self.assertEqual(tok_saved.decode("utf-8"), "TOKEN-B",
                         "token.hex 必须来自 DB auth_kv 而不是钥匙串旧值")
        rows = dict(kiro_db.backup_kv_rows(
            self.store._read_backup_file(self.store.acct_dir("b"), "auth_kv.tsv")[0]))
        self.assertEqual(rows[keychain.SERVICE_TOKEN], tok_saved.hex())

        # 切过去后留底/核对用的 read_secret 也是库里的 TOKEN-B，不混旧钥匙串值
        self.who = {"TOKEN-B": whoami_text("b@example.com", US_ARN)}
        self.store.cli_runner = cli_from_db(self.db, self.who)
        ok, msg, reverted = manual_switch.use_account_checked(self.store, "b")
        self.assertTrue(ok, msg)
        self.assertFalse(reverted)


class TokenRefreshVerifyTests(unittest.TestCase):
    def test_wrote_backup_allows_concurrent_refresh_but_not_wrong_login(self):
        tok_a = json.dumps({"access_token": "at-1", "refresh_token": "rt-1",
                            "start_url": "https://id.example/start/", "region": "us-east-1",
                            "expires_at": "2026-12-25T10:00:00Z"})
        kv_text = f"{keychain.SERVICE_TOKEN}\t{tok_a.encode().hex()}\n"
        state_text = "api.codewhisperer.profile\thex:6162\n"
        state_keys = ["api.codewhisperer.profile"]
        st_rows = [("api.codewhisperer.profile", "6162")]

        # 同一身份被 kiro-cli 刷新后的新 token
        tok_refreshed = json.dumps({"access_token": "at-2", "refresh_token": "rt-2",
                                    "start_url": "https://id.example/start/", "region": "us-east-1",
                                    "expires_at": "2026-12-25T11:00:00Z"})
        kv_refreshed = [(keychain.SERVICE_TOKEN, tok_refreshed.encode().hex()),
                        ("kirocli:auth:last-forced-refresh-at", b"123".hex())]
        self.assertTrue(kiro_db.wrote_backup(kv_text, state_text, state_keys,
                                            (kv_refreshed, st_rows)))

        # 没写进去/变成了别的 start_url：仍然判失败
        tok_other = json.dumps({"access_token": "at-9", "refresh_token": "rt-9",
                                "start_url": "https://other.example/start/", "region": "us-east-1"})
        kv_other = [(keychain.SERVICE_TOKEN, tok_other.encode().hex())]
        self.assertFalse(kiro_db.wrote_backup(kv_text, state_text, state_keys,
                                             (kv_other, st_rows)))
        kv_messy = [(keychain.SERVICE_TOKEN, b"zzz".hex())]
        self.assertFalse(kiro_db.wrote_backup(kv_text, state_text, state_keys,
                                             (kv_messy, st_rows)))


class WhoamiRetryTests(unittest.TestCase):
    def test_empty_whoami_retries_then_accepts_target(self):
        calls = []

        class S:
            def current(self):
                calls.append(1)
                return {"email": ""} if len(calls) < 3 else {"email": "a@b.com", "startUrl": "s"}

            def backup_whoami(self, name):
                return {"email": "a@b.com", "startUrl": "s"}

        with mock.patch.object(manual_switch, "WHOAMI_RETRY_SLEEP", 0):
            self.assertEqual(manual_switch.login_taken(S(), "x"), "")
        self.assertEqual(len(calls), 3)

    def test_wrong_email_is_not_retried(self):
        calls = []

        class S:
            def current(self):
                calls.append(1)
                return {"email": "other@b.com", "startUrl": "s"}

            def backup_whoami(self, name):
                return {"email": "a@b.com", "startUrl": "s"}

        with mock.patch.object(manual_switch, "WHOAMI_RETRY_SLEEP", 0):
            self.assertEqual(manual_switch.login_taken(S(), "x"),
                             i18n.t("switch_check.why_other_login"))
        self.assertEqual(len(calls), 1)


class ShortTokenGuardTests(_support.TempCase):
    def test_region_mismatch_on_short_token_never_calls_profile_picker(self):
        short_json = json.dumps({"access_token": "short", "expires_at": "2099-01-01T00:00:00Z"})
        set_profile(self.db, US_ARN)
        save_backup(self.store, self.db, "poolb2", short_json,
                    whoami_text("pool@example.com", US_ARN))
        set_token(self.db, "CURRENT-HOME-TOKEN")
        self.store.cli_runner = cli_from_db(self.db, {})
        picker = mock.Mock()
        ps = pool_state.PoolState(self.store, "/fake/kiro-cli", picker,
                                  root=self.tmp, clock=lambda: 1000,
                                  today="2026-12-25", notifier=lambda t: None)
        ps.pool = mock.Mock(return_value=[{"name": "poolb2", "email": "pool@example.com",
                                          "arn": EU_ARN}])
        ok, msg = ps.use_slot("poolb2", EU_ARN)
        self.assertFalse(ok)
        self.assertIn(i18n.t("pool_state.short_token_region_mismatch"), str(msg))
        picker.select_profile.assert_not_called()
        self.assertEqual(read_kv(self.db)[keychain.SERVICE_TOKEN],
                         b"CURRENT-HOME-TOKEN".hex().upper())


if __name__ == "__main__":
    unittest.main()
