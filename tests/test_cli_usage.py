"""命令行读额度：refresh、list/status 默认先刷新、--cached、watch 关着也读、save 不带名字。

读额度一律是假的（FakeRefresh 往池子里写读数或抛错），不联网。
"""
from __future__ import annotations

import time
from unittest import mock

import _support  # noqa: F401
from _support import EU_ARN, US_ARN

import cli
import pool_credits
import pool_state
import settings
from test_cli import CURRENT, OTHER, CliCase


def reading(used, limit=100):
    return {"used": used, "limit": limit, "remaining": limit - used, "percentage": used * 100 / limit,
            "overage": "disabled", "overage_used": 0}


def write_ok(fake):
    """两格都读成功：acct 用到 70，other 用到 20。"""
    fake.pool_state.record_pool([
        {"email": CURRENT, "profiles": [US_ARN], "readings": {US_ARN: reading(70)}, "errors": {}},
        {"email": OTHER, "profiles": [EU_ARN], "readings": {EU_ARN: reading(20)}, "errors": {}}], 2000)


def write_partial(fake):
    """acct 读成功，other 没读到（原因写进池子）。"""
    fake.pool_state.record_pool([
        {"email": CURRENT, "profiles": [US_ARN], "readings": {US_ARN: reading(70)}, "errors": {}},
        {"email": OTHER, "profiles": [EU_ARN], "readings": {},
         "errors": {EU_ARN: pool_credits.ErrorText("令牌过期，请重新登录", "auth")}}], 2000)


def write_none(fake):
    fake.pool_state.record_pool([
        {"email": CURRENT, "profiles": [US_ARN], "readings": {},
         "errors": {US_ARN: pool_credits.ErrorText("网络不通")}},
        {"email": OTHER, "profiles": [EU_ARN], "readings": {},
         "errors": {EU_ARN: pool_credits.ErrorText("网络不通")}}], 2000)


class RefreshTests(CliCase):
    def test_refresh_prints_every_slot_with_used_remaining_limit(self):
        self.credits.effect = write_ok
        code, lines = self.run_cli("refresh")
        self.assertEqual(code, 0, lines)
        text = "\n".join(lines)
        self.assertIn("已用 70", text)
        self.assertIn("剩余 30", text)
        self.assertIn("上限 100", text)
        self.assertIn("读到 2 格，共 2 格", lines[-1])

    def test_partial_failure_shows_the_reason_and_still_succeeds(self):
        self.credits.effect = write_partial
        code, lines = self.run_cli("refresh")
        self.assertEqual(code, 0, lines)
        self.assertIn("令牌过期，请重新登录", "\n".join(lines))
        self.assertIn("读到 1 格，共 2 格", lines[-1])

    def test_all_failed_exits_1_with_reasons(self):
        self.credits.effect = write_none
        code, lines = self.run_cli("refresh")
        self.assertEqual(code, 1, lines)
        self.assertIn("网络不通", "\n".join(lines))
        self.assertIn("都没读到", lines[-1])

    def test_someone_else_is_reading_uses_the_stored_readings(self):
        self.credits.result = None
        code, lines = self.run_cli("refresh")
        self.assertEqual(code, 0, lines)
        self.assertIn("别处正在读额度", "\n".join(lines))


class DefaultRefreshTests(CliCase):
    def test_list_refreshes_by_default(self):
        self.credits.effect = write_ok
        code, lines = self.run_cli("list")
        self.assertEqual(code, 0, lines)
        self.assertEqual(self.credits.calls, 1)
        self.assertTrue(any("70%" in line for line in lines), lines)

    def test_list_cached_does_not_refresh(self):
        code, lines = self.run_cli("list", "--cached")
        self.assertEqual(code, 0, lines)
        self.assertEqual(self.credits.calls, 0)
        self.assertTrue(any("40%" in line for line in lines), lines)

    def test_list_shows_the_email_after_the_name(self):
        _, lines = self.run_cli("list", "--cached")
        row = next(line for line in lines if line.startswith("acct\t"))
        self.assertEqual(row.split("\t")[1], CURRENT)

    def test_status_refreshes_by_default_and_cached_does_not(self):
        self.credits.effect = write_ok
        code, lines = self.run_cli("status")
        self.assertEqual(code, 0, lines)
        self.assertEqual(self.credits.calls, 1)
        self.assertIn("还剩 80", "\n".join(lines))
        self.run_cli("status", "--cached")
        self.assertEqual(self.credits.calls, 1)

    def test_refresh_that_raises_falls_back_to_stored_readings(self):
        def boom(fake):
            raise RuntimeError("断网了")
        self.credits.effect = boom
        for argv in (("list",), ("status",)):
            with self.subTest(argv=argv):
                code, lines = self.run_cli(*argv)
                self.assertEqual(code, 0, lines)
                text = "\n".join(lines)
                self.assertIn("没能刷新额度", text)
                self.assertIn("断网了", text)
        # 已存读数还在
        self.assertTrue(any("40%" in line for line in self.run_cli("list")[1]))

    def test_refresh_timeout_falls_back_without_hanging(self):
        self.credits.effect = lambda fake: time.sleep(2)
        with mock.patch.object(cli, "REFRESH_TIMEOUT", 0.05):
            code, lines = self.run_cli("list")
        self.assertEqual(code, 0, lines)
        self.assertIn("没能刷新额度", "\n".join(lines))
        self.assertTrue(any("40%" in line for line in lines), lines)

    def test_someone_else_reading_is_silent_and_uses_stored(self):
        self.credits.result = None
        code, lines = self.run_cli("list")
        self.assertEqual(code, 0, lines)
        self.assertNotIn("没能刷新额度", "\n".join(lines))


class StatusUnreadTests(CliCase):
    def clear_readings(self):
        data = pool_state.load(self.tmp)
        data["readings"] = {}
        pool_state.save(data, self.tmp)

    def test_no_reading_no_error_says_run_refresh_not_reading(self):
        self.clear_readings()
        code, lines = self.run_cli("status", "--cached")
        self.assertEqual(code, 0, lines)
        text = "\n".join(lines)
        self.assertIn("sk refresh", text)
        self.assertNotIn("正在读", text)

    def test_no_reading_with_error_shows_the_real_reason(self):
        self.credits.effect = write_none
        self.clear_readings()
        code, lines = self.run_cli("status")
        self.assertIn("网络不通", "\n".join(lines))
        self.assertNotIn("正在读", "\n".join(lines))


class WatchOffReadsTests(CliCase):
    def test_watch_off_still_reads_every_round_and_prints_credits(self):
        settings.save({"auto_switch": False}, self.tmp)
        self.credits.effect = write_ok
        lines = []
        with mock.patch.object(cli, "auto_instance", return_value=mock.Mock(root=self.tmp)):
            off = cli.watch_once(lines.append, False)
            cli.watch_once(lines.append, True)
        self.assertTrue(off)
        self.assertEqual(self.credits.calls, 2)
        credit_lines = [line for line in lines if "额度" in line]
        self.assertEqual(len(credit_lines), 2, lines)
        self.assertIn("已用 20", credit_lines[0])
        self.assertIn("剩余 80", credit_lines[0])


class SaveNameTests(CliCase):
    def test_save_without_a_name_uses_the_original_name(self):
        code, lines = self.run_cli("save")
        self.assertEqual(code, 0, lines)
        # 现在登着 other@example.com：邮箱 @ 前面那段
        self.assertTrue(self.store.exists("other"), lines)
        self.assertIn("「other」", lines[-1])

    def test_save_with_a_name_is_unchanged(self):
        code, lines = self.run_cli("save", "mine")
        self.assertEqual(code, 0, lines)
        self.assertTrue(self.store.exists("mine"))

    def test_save_without_a_name_and_without_a_login_fails(self):
        from _support import Proc
        self.store.cli_runner = lambda args, inp=None: Proc(0, "")
        code, lines = self.run_cli("save")
        self.assertEqual(code, 1, lines)
        self.assertTrue(lines[-1].startswith("失败"), lines)

    def test_usage_mentions_the_new_commands(self):
        _, lines = self.run_cli("boom")
        text = "\n".join(lines)
        for word in ("refresh", "--cached", "save [名字]"):
            self.assertIn(word, text)
