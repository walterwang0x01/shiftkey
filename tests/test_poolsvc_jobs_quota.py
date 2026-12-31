"""号池定时读额度（jobs_quota）：假 HTTP，不连真 AWS。"""
import json

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from poolsvc import config, db, http_app, jobs_quota, jobs_runner, short_token

ARN = "arn:aws:codewhisperer:%s:123456789012:profile/ABCDEF"
RESET = 1_702_000_000       # 2023-12-08 UTC


class QuotaCase(S.PoolCase):
    def setUp(self):
        super().setUp()
        self.app = http_app.App(config.load(overrides={"data_dir": self.tmp}), self.key, clock=self.clock.now)
        self.calls = []          # (主机里的区域, 目标)
        self.used = {"us-east-1": 100.0, "eu-central-1": 7.0}
        self.models = {"us-east-1": ["claude-sonnet-5.5", "gpt-5.6"], "eu-central-1": ["claude-sonnet-5.5"]}
        self.models_fail = set()     # 这些区域的 ListAvailableModels 返回 500
        self.fail = set()        # 这些区域的 Kiro 请求失败
        self.oidc = (200, {"accessToken": "ACCESS-NEW", "expiresIn": 3600})
        self.app.services["kiro_login_post"] = self.kiro
        self.app.services["oidc_post"] = self.oidc_post
        self.ctx = jobs_runner.JobContext(self.app, self.conn, self.clock.now())

    def kiro(self, url, headers, raw):
        region = url.split("management.")[1].split(".kiro")[0]
        target = headers["X-Amz-Target"].rsplit(".", 1)[1]
        self.calls.append((region, target, headers["Authorization"]))
        if region in self.fail:
            raise RuntimeError("boom")
        if target == "ListAvailableProfiles":
            return 200, json.dumps({"profiles": [{"arn": ARN % region, "profileName": "P"}]})
        if target == "ListAvailableModels":
            if region in self.models_fail:
                return 500, json.dumps({"message": "boom"})
            return 200, json.dumps({"models": [{"modelId": m} for m in self.models[region]]})
        return 200, json.dumps({"userInfo": {"email": "a@example.com"}, "nextDateReset": RESET,
                                "usageBreakdownList": [{"resourceType": "CREDIT", "currentUsageWithPrecision": self.used[region],
                                                        "usageLimitWithPrecision": 10000}]})

    def oidc_post(self, url, headers, raw):
        self.calls.append(("oidc", "token", ""))
        return self.oidc[0], json.dumps(self.oidc[1])

    def account(self, aid, expires_in=10 ** 8, status="available"):
        now = self.clock.now()
        cred = S.full_cred(aid, expires_at=now + expires_in)
        # 令牌里的过期时间要写成 RFC 3339 文本，full_cred 已按 kiro_login._time 生成
        db.upsert_account(self.conn, self.key, aid, "别名-" + aid, json.dumps(cred), now=now)
        if status != "available":
            db.set_account_status(self.conn, aid, status, now=now)

    def run_job(self, advance=0):
        self.clock.advance(advance)
        self.ctx = jobs_runner.JobContext(self.app, self.conn, self.clock.now())
        return jobs_quota.read_due(self.ctx)

    def slot(self, aid, region):
        return next((s for s in db.slots_of(self.conn, aid) if s["region"] == region), None)

    def source(self, aid, region):
        return self.conn.execute("SELECT read_source FROM account_slots WHERE account_id=? AND region=?",
                                 (aid, region)).fetchone()[0]


class ReadTests(QuotaCase):
    def test_account_without_reading_is_read_in_the_first_run_for_both_regions(self):
        self.account("a1")
        self.assertEqual(self.run_job()["read"], ["a1"])
        self.assertEqual((self.slot("a1", "us-east-1")["used"], self.slot("a1", "eu-central-1")["used"]), (100.0, 7.0))
        s = self.slot("a1", "us-east-1")
        self.assertEqual((s["limit"], s["read_at"], s["reset_day"]), (10000.0, self.clock.now(), "2023-12-08"))
        self.assertEqual(self.source("a1", "us-east-1"), "job")

    def test_reads_again_only_when_due(self):
        self.account("a1")
        self.run_job()
        n = len(self.calls)
        self.assertEqual(self.run_job(advance=3000)["read"], [])          # 还没到 3600 秒
        self.assertEqual(len(self.calls), n)
        self.used["us-east-1"] = 150.0
        self.assertEqual(self.run_job(advance=700)["read"], ["a1"])
        self.assertEqual(self.slot("a1", "us-east-1")["used"], 150.0)
        self.assertEqual(self.conn.execute("SELECT SUM(delta) FROM used_delta WHERE region='us-east-1'").fetchone()[0], 50.0)

    def test_only_known_slot_regions_are_read(self):
        self.account("a1")
        db.update_account_usage(self.conn, "a1", used=5, quota_limit=10000, overage=0, reset_day=None,
                                read_at=self.clock.now() - 4000, region="eu-central-1")
        self.app.services["quota_discovered_at"] = {"a1": self.clock.now()}      # 今天已发现过：平时读只问已有格子
        self.run_job()
        self.assertEqual({c[0] for c in self.calls if c[0] != "oidc"}, {"eu-central-1"})

    def test_lower_reading_does_not_overwrite_but_equal_or_higher_does(self):
        self.account("a1")
        self.run_job()
        self.used["us-east-1"] = 40.0
        self.run_job(advance=4000)
        self.assertEqual(self.slot("a1", "us-east-1")["used"], 100.0)

    def test_lower_reading_accepted_after_reset_day_passed(self):
        self.account("a1")
        self.run_job()
        self.clock.set(RESET + 10)                                # 重置日已过，旧读数早于重置日
        self.used["us-east-1"] = 3.0
        self.run_job()
        self.assertEqual(self.slot("a1", "us-east-1")["used"], 3.0)

    def test_removed_and_relogin_accounts_are_not_read_but_paused_ones_are(self):
        """暂停借出（停用、令牌还在）的号照常读额度，恢复时页面就有新数；移出、需重新登录的不读。"""
        self.account("off", status="disabled")
        self.account("gone")
        db.wipe_account_token(self.conn, "gone", now=self.clock.now())
        self.account("re", status="relogin")
        self.assertEqual(self.run_job(), {"read": ["off"], "failed": [], "skipped": []})

    def test_one_failing_account_does_not_stop_the_others_and_log_has_no_secrets(self):
        self.account("bad")
        self.account("good")
        orig = self.kiro

        def pick(url, headers, raw):
            if "ACCESS-bad" in headers["Authorization"]:
                raise RuntimeError("boom ACCESS-bad a@example.com")
            return orig(url, headers, raw)
        self.app.services["kiro_login_post"] = pick
        with self.assertLogs("poolsvc", "WARNING") as cm:
            out = self.run_job()
        self.assertEqual((out["read"], out["failed"]), (["good"], ["bad"]))
        text = "\n".join(cm.output)
        self.assertIn("account=bad", text)
        for secret in ("ACCESS", "REFRESH", "@example.com"):
            self.assertNotIn(secret, text)
        self.assertEqual(self.run_job(advance=60)["failed"], [])        # 失败的号 5 分钟内不重试
        self.assertEqual(self.run_job(advance=300)["failed"], ["bad"])


class ModelProbeTests(QuotaCase):
    """号池读额度时顺手（同一个 kiro_login_post）探测这个区域能用的模型，写进槽里；页面账号页读它。"""

    def models_of(self, aid, region):
        s = self.slot(aid, region)
        return db._clean_models_json(s.get("models_json")) if s else None

    def test_models_are_detected_for_each_region_slot_on_the_quota_read(self):
        self.account("a1")
        self.assertEqual(self.run_job()["read"], ["a1"])
        self.assertEqual(self.models_of("a1", "us-east-1"), ["claude-sonnet-5.5", "gpt-5.6"])
        self.assertEqual(self.models_of("a1", "eu-central-1"), ["claude-sonnet-5.5"])
        self.assertEqual(self.slot("a1", "us-east-1")["models_at"], self.clock.now())
        calls = [(c[0], c[1]) for c in self.calls if c[1] == "ListAvailableModels"]
        self.assertEqual(sorted(calls), [("eu-central-1", "ListAvailableModels"), ("us-east-1", "ListAvailableModels")])

    def test_model_probe_failure_does_not_stop_quota_reading_or_keep_a_stale_list(self):
        self.account("a1")
        self.run_job()
        self.clock.set(self.clock.now() + 4000)
        self.models_fail = {"us-east-1"}
        self.used["us-east-1"] = 150.0
        self.models["us-east-1"] = ["claude-opus-5.5"]
        out = self.run_job(advance=0)
        self.assertEqual(out["read"], ["a1"])
        self.assertEqual(self.models_of("a1", "us-east-1"), ["claude-sonnet-5.5", "gpt-5.6"])   # 这次没探测到：保留上次列表
        self.assertEqual(self.models_of("a1", "eu-central-1"), ["claude-sonnet-5.5"])
        self.models_fail = set()
        self.run_job(advance=4000)
        self.assertEqual(self.models_of("a1", "us-east-1"), ["claude-opus-5.5"])
        self.assertEqual(self.slot("a1", "us-east-1")["used"], 150.0)

    def test_model_probe_network_error_is_logged_without_secrets_and_quota_still_read(self):
        self.account("a1")
        orig = self.kiro

        def pick(url, headers, raw):
            if headers["X-Amz-Target"].endswith("ListAvailableModels"):
                raise RuntimeError("boom ACCESS-a1 a@example.com")
            return orig(url, headers, raw)
        self.app.services["kiro_login_post"] = pick
        with self.assertLogs("poolsvc", "WARNING") as cm:
            out = self.run_job()
        self.assertEqual(out["read"], ["a1"])
        self.assertEqual(self.slot("a1", "us-east-1")["used"], 100.0)
        self.assertIsNone(self.models_of("a1", "us-east-1"))
        text = "\n".join(cm.output)
        self.assertIn("account=a1", text)
        for secret in ("ACCESS", "@example.com"):
            self.assertNotIn(secret, text)


class TokenTests(QuotaCase):
    def test_unexpired_token_is_used_without_refreshing(self):
        self.account("a1", expires_in=3000)
        self.run_job()
        self.assertNotIn("oidc", {c[0] for c in self.calls})
        self.assertTrue(all(c[2] == "Bearer ACCESS-a1" for c in self.calls))

    def test_short_token_is_skipped_not_refreshed_here(self):
        self.account("a1", expires_in=60)
        cipher_before = self.conn.execute("SELECT token_cipher FROM accounts WHERE id='a1'").fetchone()[0]
        out = self.run_job()
        self.assertEqual((out["read"], out["failed"]), ([], ["a1"]))
        self.assertEqual(self.calls, [])                                       # 没联网：不刷新，也没读额度
        self.assertEqual(self.conn.execute("SELECT token_cipher FROM accounts WHERE id='a1'").fetchone()[0], cipher_before)
        self.assertEqual(self.conn.execute("SELECT status FROM accounts WHERE id='a1'").fetchone()[0], "available")

    def test_account_is_read_after_token_refresh_job_has_renewed_the_token(self):
        from poolsvc import jobs_token_refresh
        self.account("a1", expires_in=60)
        self.assertEqual(self.run_job()["failed"], ["a1"])
        jobs_token_refresh.refresh_due(self.ctx)                                # 唯一写令牌的地方
        self.assertIn("oidc", {c[0] for c in self.calls})
        self.assertEqual(self.run_job(advance=300)["read"], ["a1"])             # 失败的号 5 分钟后再读
        self.assertTrue(all(c[2] == "Bearer ACCESS-NEW" for c in self.calls if c[0] not in ("oidc",)))

    def test_bad_refresh_token_is_not_this_jobs_business(self):
        self.account("p", expires_in=60)
        self.oidc = (400, {"error": "invalid_grant"})
        self.run_job()
        self.assertEqual(self.conn.execute("SELECT status FROM accounts WHERE id='p'").fetchone()[0], "available")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0], 0)


class RegisterTests(QuotaCase):
    def test_job_is_registered_with_the_startup_loader(self):
        runner = jobs_runner.JobRunner(self.app)
        self.assertIn("jobs_quota", jobs_runner.discover(self.app, runner))
        self.assertEqual(runner.jobs["quota_read"].every_secs, 60)

    def test_quota_read_secs_default_and_floor(self):
        self.assertEqual(self.app.cfg.quota_read_secs, 3600)
        with self.assertRaises(ValueError):
            config.load(overrides={"quota_read_secs": 10})


class _CallableSet(set):
    def __call__(self, msg=None):
        raise AssertionError(msg)


class AutoAliasRenameTests(QuotaCase):
    OLD = "acc_0123456789abcdef"      # 旧自动名 acct-012345

    def setUp(self):
        super().setUp()
        # QuotaCase 把 self.fail 当成区域集合用，盖住了 unittest 的 fail()；让这个集合也能被调用，断言失败才是 FAIL 不是 ERROR
        self.fail = _CallableSet(self.fail)

    def alias(self, aid):
        return self.conn.execute("SELECT alias FROM accounts WHERE id=?", (aid,)).fetchone()[0]

    def add(self, aid, alias):
        cred = S.full_cred(aid, expires_at=self.clock.now() + 10 ** 8)
        db.upsert_account(self.conn, self.key, aid, alias, json.dumps(cred), now=self.clock.now())

    def test_old_auto_name_becomes_email_prefix_with_audit(self):
        self.add(self.OLD, "acct-012345")
        self.assertEqual(self.run_job()["read"], [self.OLD])
        self.assertEqual(self.alias(self.OLD), "a")          # 假 Kiro 返回 a@example.com
        row = self.conn.execute("SELECT before, after FROM audit WHERE action='account_rename'").fetchone()
        self.assertIn("acct-012345", row[0])
        self.assertIn('"a"', row[1])
        self.assertNotIn("example.com", row[0] + row[1])

    def test_hand_named_account_is_not_renamed(self):
        self.add(self.OLD, "我起的名字")
        self.run_job()
        self.assertEqual(self.alias(self.OLD), "我起的名字")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM audit WHERE action='account_rename'").fetchone()[0], 0)

    def test_taken_name_gets_suffix_and_second_run_does_not_rename_again(self):
        self.add("acc_other", "a")
        self.add(self.OLD, "acct-012345")
        self.run_job()
        self.assertEqual(self.alias(self.OLD), "a-2")
        self.run_job(advance=4000)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM audit WHERE action='account_rename'").fetchone()[0], 1)

