"""需重新登录的号自动恢复：失败计数（recover_fail_n / recover_fail_why / recover_fail_at）在每个把号设回
available 的地方都清零；dead 的复验间隔 1h、2h、4h……封顶 24h，按库里的值算（内存里的下次时间清掉也一样）；
unknown 不加计数，10 分钟后再验。全部用假 HTTP。"""
import json
import unittest
from unittest import mock

import _support  # noqa: F401  整进程防护
import test_poolsvc_relogin_guard as RG
import test_poolsvc_short_token as TS
from poolsvc import db, jobs_runner, jobs_token_refresh, relogin_guard

HOUR = 3600
EMPTY = {"recovered": [], "still_bad": [], "unknown": []}


class RecoverCase(RG.GuardCase):
    def run_job(self, advance=0):
        self.clock.advance(advance)
        return jobs_token_refresh.recover_relogin(jobs_runner.JobContext(self.app, self.conn, self.clock.now()))

    def mark(self, aid):
        db.set_account_status(self.conn, aid, "relogin", now=self.clock.now())

    def fail_cols(self, aid="a1"):
        return self.conn.execute("SELECT recover_fail_n, recover_fail_why, recover_fail_at FROM accounts WHERE id=?",
                                 (aid,)).fetchone()

    def seed_failures(self, aid="a1", n=3):
        self.mark(aid)
        self.conn.execute("UPDATE accounts SET recover_fail_n=?, recover_fail_why='invalid_grant', recover_fail_at=? "
                          "WHERE id=?", (n, self.clock.now(), aid))
        self.assertEqual(self.fail_cols(aid)[0], n)


class ClearOnAvailableTest(RecoverCase):
    """把号设回 available 的地方：db.upsert_account 更新（不带标签 / 带标签）、db.set_account_status、recover_relogin。"""

    def test_upsert_account_update_clears(self):
        self.seed_failures()
        db.upsert_account(self.conn, self.key, "a1", "别名-a1", json.dumps(TS.stored_bundle(self.clock.now() + 20000)),
                          now=self.clock.now())
        self.assertEqual((self.status("a1"), tuple(self.fail_cols())), ("available", (0, "", None)))

    def test_upsert_account_update_with_tags_clears(self):
        self.seed_failures()
        db.upsert_account(self.conn, self.key, "a1", "别名-a1", json.dumps(TS.stored_bundle(self.clock.now() + 20000)),
                          now=self.clock.now(), tags=["g1"])
        self.assertEqual((self.status("a1"), tuple(self.fail_cols())), ("available", (0, "", None)))

    def test_set_account_status_available_clears_and_other_statuses_keep(self):
        self.seed_failures()
        db.set_account_status(self.conn, "a1", "disabled", now=self.clock.now())
        self.assertEqual(self.fail_cols()[0], 3)
        db.set_account_status(self.conn, "a1", "available", now=self.clock.now())
        self.assertEqual((self.status("a1"), tuple(self.fail_cols())), ("available", (0, "", None)))

    def test_recover_relogin_success_clears(self):
        self.seed_failures()
        self.conn.execute("UPDATE accounts SET recover_fail_at=? WHERE id='a1'", (self.clock.now() - 30 * HOUR,))
        self.assertEqual(self.run_job()["recovered"], ["a1"])
        self.assertEqual((self.status("a1"), tuple(self.fail_cols())), ("available", (0, "", None)))


@mock.patch.object(relogin_guard, "USE_AS_IS_SECS", 10 ** 12)      # 恢复一定走刷新
class BackoffTest(RecoverCase):
    def setUp(self):
        super().setUp()
        self.mark("a1")
        self.oidc = (400, {"error": "invalid_grant"})

    def test_retry_secs_double_and_cap_at_24h(self):
        got = [jobs_token_refresh._recover_retry_secs(n) for n in range(1, 13)]
        self.assertEqual(got, [1 * HOUR, 2 * HOUR, 4 * HOUR, 8 * HOUR, 16 * HOUR] + [24 * HOUR] * 7)
        self.assertEqual(jobs_token_refresh._recover_retry_secs(200), 24 * HOUR)

    def test_waits_1h_2h_4h_between_dead_checks(self):
        self.assertEqual(self.run_job()["still_bad"], ["a1"])
        for n, wait in ((1, 1 * HOUR), (2, 2 * HOUR), (3, 4 * HOUR)):
            self.assertEqual(self.fail_cols()[0], n)
            self.assertEqual(self.run_job(wait - 1), EMPTY, n)
            self.assertEqual(self.run_job(1)["still_bad"], ["a1"], n)
        self.assertEqual(self.fail_cols()[0], 4)

    def test_many_failures_wait_at_most_24h(self):
        self.seed_failures(n=30)
        self.assertEqual(self.run_job(24 * HOUR - 1), EMPTY)
        self.assertEqual(self.run_job(1)["still_bad"], ["a1"])
        self.assertEqual(self.fail_cols()[0], 31)
        self.assertEqual(self.run_job(24 * HOUR - 1), EMPTY)
        self.assertEqual(self.run_job(1)["still_bad"], ["a1"])

    def test_wait_follows_db_after_memory_is_cleared(self):
        self.run_job()
        self.run_job(HOUR)                                          # 第二次失败：要等 2 小时
        self.assertEqual(self.fail_cols()[0], 2)
        self.app.services["relogin_recover_next_at"].clear()       # 像重启：内存里的下次时间没了
        self.assertEqual(self.run_job(2 * HOUR - 1), EMPTY)
        self.assertEqual(self.run_job(1)["still_bad"], ["a1"])

    def test_unknown_does_not_count_and_retries_after_10_minutes(self):
        self.run_job()
        self.assertEqual(self.fail_cols()[0], 1)
        self.oidc = (500, {"error": "server_error"})               # 连不上 / 5xx：没结论
        self.assertEqual(self.run_job(HOUR)["unknown"], ["a1"])
        self.assertEqual(self.fail_cols()[0], 1)
        self.assertEqual(self.run_job(relogin_guard.RECOVER_RETRY_UNKNOWN_SECS - 1), EMPTY)
        self.assertEqual(self.run_job(1)["unknown"], ["a1"])
        self.assertEqual(self.fail_cols()[0], 1)


@mock.patch.object(relogin_guard, "USE_AS_IS_SECS", 10 ** 12)
class FailWhyTest(RecoverCase):
    """审计里的 why 是完整原因句，库里 recover_fail_why 只存短错误码；都不带令牌和原始回包。"""

    def test_audit_has_full_sentence_and_column_has_short_code(self):
        self.mark("a1")
        self.oidc = (400, {"error": "invalid_grant", "error_description": "RAW-AWS-BODY-xyz"})
        self.assertEqual(self.run_job()["still_bad"], ["a1"])
        raw = self.conn.execute("SELECT after FROM audit WHERE action='account_recover_failed' AND target='a1'").fetchone()[0]
        after = json.loads(raw)
        self.assertEqual((after["verdict"], after["why"]), ("dead", "AWS 说长期令牌不能用了：invalid_grant"))
        self.assertEqual(self.fail_cols()[1], "invalid_grant")
        for secret in (TS.REFRESH, TS.ACCESS, "RAW-AWS-BODY-xyz", "error_description"):
            self.assertNotIn(secret, raw)
            self.assertNotIn(secret, self.fail_cols()[1])


if __name__ == "__main__":
    unittest.main()
