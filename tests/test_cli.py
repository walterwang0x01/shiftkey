"""命令行 cli.py：四个子命令各走一遍正常和失败，数据、钥匙串、kiro-cli 全是假的。

现在的假现场：acct 是美国、other 是欧洲，kiro-cli 正登着 other；两格都有读数。
"""
from __future__ import annotations

import os
import unittest
from unittest import mock

import _support
from _support import (EU_ARN, Proc, TempCase, US_ARN, cli_from_db, read_kv, set_profile,
                      set_token, whoami_text)

import account_store
import cli
import keychain
import pool_credits
import pool_state
import settings

CURRENT = "test.user@example.com"
OTHER = "other@example.com"


def token_in_db(db):
    """数据库里现在那一行登录令牌（明文）。"""
    raw = read_kv(db).get(keychain.SERVICE_TOKEN, "")
    return bytes.fromhex(raw).decode("utf-8", "replace")


class CliPicker:
    """假的区域选择：只把库里的 Kiro 区域改掉，记下选过哪些。"""

    def __init__(self, db):
        self.db = db
        self.selected = []

    def select_profile(self, cli_path, arn):
        self.selected.append(arn)
        set_profile(self.db, arn)
        return True, ""


class FakeRefresh:
    """代替 PoolCredits：refresh_all 只记次数，需要时按 effect 往池子里写读数；不联网。"""

    def __init__(self, store, pool, effect=None, result=()):
        self.store = store
        self.pool_state = pool
        self.effect = effect
        self.result = result
        self.calls = 0

    def refresh_all(self):
        self.calls += 1
        if self.effect:
            self.effect(self)
        return self.result

    def read_current(self):
        return False, "fake", None


class CliCase(TempCase):
    def setUp(self):
        super().setUp()
        self.who = {}
        set_profile(self.db, US_ARN)
        self.save("acct", "TOKEN-A", CURRENT, US_ARN)
        set_profile(self.db, EU_ARN)
        self.save("other", "TOKEN-B", OTHER, EU_ARN)
        # 现在用的是 other（欧洲）
        set_token(self.db, "TOKEN-B")
        set_profile(self.db, EU_ARN)
        self.seed_pool()
        self.picker = CliPicker(self.db)
        self.pool = pool_state.PoolState(
            self.store, "/fake/kiro-cli", self.picker, root=self.tmp,
            clock=lambda: 1000, today="2026-11-25", notifier=lambda text: None)
        # 默认的假读额度：什么都不写（命令行默认会刷新，不能让测试联网）
        self.credits = FakeRefresh(self.store, self.pool)
        for target, name, value in ((cli, "STORE", self.store), (cli, "POOL", self.pool),
                                    (cli, "CREDITS", self.credits)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def save(self, name, token, email, arn):
        text = whoami_text(email, arn)
        _support.save_backup(self.store, self.db, name, token, text)
        self.who[token] = text
        self.store.cli_runner = cli_from_db(self.db, self.who)

    def seed_pool(self):
        data = pool_state.load(self.tmp)
        data["profiles"][CURRENT] = [US_ARN]
        data["profiles"][OTHER] = [EU_ARN]
        data["readings"][pool_state.slot_key(CURRENT, US_ARN)] = {
            "used": 40, "limit": 100, "remaining": 60, "percentage": 40,
            "overage": "disabled", "overage_used": 0, "seen_at": 900}
        data["readings"][pool_state.slot_key(OTHER, EU_ARN)] = {
            "used": 105, "limit": 100, "remaining": 0, "percentage": 105,
            "overage": "enabled", "overage_used": 5, "seen_at": 900}
        pool_state.save(data, self.tmp)

    def run_cli(self, *argv):
        lines = []
        code = cli.run(list(argv), out=lines.append)
        return code, lines


class ListTests(CliCase):
    def test_every_slot_is_listed_and_the_current_one_is_marked(self):
        code, lines = self.run_cli("list")
        self.assertEqual(code, 0, lines)
        acct = [line for line in lines if line.startswith("acct\t")]
        other = [line for line in lines if line.startswith("other")]
        self.assertEqual(len(acct), 1, lines)
        self.assertEqual(len(other), 1, lines)
        # 现在用的是 other（欧洲）：只有它带「当前」，区域也对得上
        self.assertIn("美国", acct[0])
        self.assertIn("40%", acct[0])
        self.assertIn("没超额", acct[0])
        self.assertNotIn("当前", acct[0])
        self.assertIn("当前", other[0])
        self.assertIn("欧洲", other[0])
        self.assertIn("105%", other[0])
        self.assertIn("超额 5", other[0])
        self.assertIn("共 2 个账号", lines[-1])

    def test_no_backup_at_all_fails_with_a_reason(self):
        empty = os.path.join(self.tmp, "empty")
        os.makedirs(empty)
        bare = account_store.AccountStore(
            root=empty, db_path=self.db, cli_path="/fake/kiro-cli",
            cli_runner=self.store.cli_runner, keychain_runner=self.kc)
        bare_pool = pool_state.PoolState(
            bare, "/fake/kiro-cli", self.picker, root=self.tmp,
            clock=lambda: 1000, today="2026-11-25", notifier=lambda text: None)
        with mock.patch.object(cli, "STORE", bare), mock.patch.object(cli, "POOL", bare_pool):
            code, lines = self.run_cli("list")
        self.assertEqual(code, 1)
        self.assertTrue(lines[-1].startswith("失败"), lines)
        self.assertIn("还没有保存任何账号", lines[-1])


class StatusTests(CliCase):
    def test_status_says_who_is_current_and_what_is_left(self):
        code, lines = self.run_cli("status")
        self.assertEqual(code, 0, lines)
        text = "\n".join(lines)
        self.assertIn("现在用的是：other（欧洲 eu-central-1）", text)
        self.assertIn("还剩 0（用了 105 / 100）", text)
        self.assertTrue(lines[-1].startswith("成功"), lines)

    def test_status_without_a_login_fails_with_a_reason(self):
        self.store.cli_runner = lambda args, inp=None: Proc(0, "")
        code, lines = self.run_cli("status")
        self.assertEqual(code, 1)
        self.assertTrue(lines[-1].startswith("失败"), lines)
        self.assertIn("没有登录", lines[-1])


class UseTests(CliCase):
    def test_use_switches_and_says_who_it_was_before(self):
        code, lines = self.run_cli("use", "acct")
        self.assertEqual(code, 0, lines)
        self.assertIn("已切到「acct」", lines[-1])
        self.assertIn(OTHER, lines[-1])          # 切换前核对的是 other
        self.assertEqual(token_in_db(self.db), "TOKEN-A")
        self.assertEqual(self.store.current_for_display()["email"], CURRENT)

    def test_a_switch_that_does_not_take_says_it_was_reverted(self):
        # 假的 whoami 一直回 other：切到 acct 以后核对不上备份里的邮箱，照留底换回
        self.store.cli_runner = lambda args, inp=None: Proc(0, whoami_text(OTHER, EU_ARN))
        code, lines = self.run_cli("use", "acct")
        self.assertEqual(code, 1)
        self.assertTrue(lines[-1].startswith("失败"), lines)
        self.assertIn("已换回原来的账号", lines[-1])
        self.assertEqual(token_in_db(self.db), "TOKEN-B")

    def test_use_of_a_missing_backup_fails_and_leaves_the_login_alone(self):
        before = read_kv(self.db)
        code, lines = self.run_cli("use", "nosuch")
        self.assertEqual(code, 1)
        self.assertTrue(lines[-1].startswith("失败"), lines)
        self.assertIn("没有叫「nosuch」的备份", lines[-1])
        self.assertEqual(read_kv(self.db), before)


class UseSlotTests(CliCase):
    def test_use_slot_switches_account_and_region_in_one_go(self):
        code, lines = self.run_cli("use-slot", "acct", US_ARN)
        self.assertEqual(code, 0, lines)
        self.assertIn("已切到「acct」美国", lines[-1])
        self.assertIn(OTHER, lines[-1])
        self.assertEqual(token_in_db(self.db), "TOKEN-A")
        self.assertEqual(self.store.current_profile()["arn"], US_ARN)

    def test_switching_only_the_region_goes_through_the_picker(self):
        data = pool_state.load(self.tmp)
        data["profiles"][CURRENT] = [US_ARN, EU_ARN]
        pool_state.save(data, self.tmp)
        self.assertEqual(self.run_cli("use", "acct")[0], 0)     # 先切到 acct（美国）
        code, lines = self.run_cli("use-slot", "acct", EU_ARN)
        self.assertEqual(code, 0, lines)
        self.assertIn("已切到「acct」欧洲", lines[-1])
        self.assertEqual(self.picker.selected, [EU_ARN])
        self.assertEqual(self.store.current_profile()["arn"], EU_ARN)

    def test_slot_outside_the_pool_fails_without_switching(self):
        before = read_kv(self.db)
        missing = "arn:aws:codewhisperer:eu-central-1:123456789012:profile/NOPE"
        code, lines = self.run_cli("use-slot", "acct", missing)
        self.assertEqual(code, 1)
        self.assertTrue(lines[-1].startswith("失败"), lines)
        self.assertIn("不在账号池", lines[-1])
        self.assertEqual(self.picker.selected, [])
        self.assertEqual(read_kv(self.db), before)

    def test_the_slot_already_in_use_is_a_success_without_touching_anything(self):
        code, lines = self.run_cli("use-slot", "other", EU_ARN)
        self.assertEqual(code, 0, lines)
        self.assertIn("已经是这一格", lines[-1])
        self.assertEqual(self.picker.selected, [])
        self.assertEqual(token_in_db(self.db), "TOKEN-B")


class CliGateTests(CliCase):
    """manual_switch_gate：和 tests/test_api_use.py 的门禁四条对应，use 和 use-slot 都要拦。"""

    def gate_on(self):
        settings.save({"manual_switch_gate": True})

    def patch_reading(self, result):
        patcher = mock.patch.object(pool_credits.PoolCredits, "read_current",
                                    side_effect=result if isinstance(result, Exception) else None,
                                    return_value=None if isinstance(result, Exception) else result)
        patcher.start()
        self.addCleanup(patcher.stop)

    def both(self):
        return (("use", "acct"), ("use-slot", "acct", US_ARN))

    def test_gate_off_does_not_read_or_block(self):
        self.patch_reading(AssertionError("关着时不该读用量"))
        for argv in self.both():
            with self.subTest(argv=argv):
                self.assertEqual(self.run_cli(*argv)[0], 0)

    def test_gate_on_below_threshold_is_blocked_with_text(self):
        self.gate_on()
        self.patch_reading((True, "", {"percentage": 40.5}))
        before = read_kv(self.db)
        for argv in self.both():
            with self.subTest(argv=argv):
                code, lines = self.run_cli(*argv)
                self.assertEqual(code, 1, lines)
                self.assertIn("40.5", lines[-1])
                self.assertIn("95", lines[-1])
                self.assertEqual(read_kv(self.db), before)

    def test_gate_on_unreadable_reading_does_not_block(self):
        self.gate_on()
        for result in ((False, "读不到额度", None), (True, "", {"percentage": None}),
                       (True, "", None)):
            with self.subTest(result=result):
                self.patch_reading(result)
                self.assertEqual(self.run_cli("use", "acct")[0], 0)
                set_token(self.db, "TOKEN-B")       # 切回 other，下一轮再切
                set_profile(self.db, EU_ARN)

    def test_gate_on_at_threshold_lets_it_switch(self):
        self.gate_on()
        self.patch_reading((True, "", {"percentage": 95}))
        code, lines = self.run_cli("use-slot", "acct", US_ARN)
        self.assertEqual(code, 0, lines)
        self.assertEqual(token_in_db(self.db), "TOKEN-A")


class UsageTests(unittest.TestCase):
    def test_no_command_prints_the_usage_and_returns_2(self):
        lines = []
        self.assertEqual(cli.run([], out=lines.append), 2)
        self.assertIn("python3 cli.py", "\n".join(lines))

    def test_unknown_command_returns_2(self):
        lines = []
        self.assertEqual(cli.run(["boom"], out=lines.append), 2)
        self.assertIn("python3 cli.py", "\n".join(lines))


if __name__ == "__main__":
    unittest.main()