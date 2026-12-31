"""管理员「刷新」马上读额度（POST /api/v1/admin/accounts/read-quota）：假 Kiro，不连真网络。"""
import io
import json
import threading

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from poolsvc import config, db, http_app, jobs_quota, jobs_runner, routes_accounts

ARN = "arn:aws:codewhisperer:%s:123456789012:profile/ABCDEF"
PATH = "/api/v1/admin/accounts/read-quota"


class ReadNowCase(S.PoolCase):
    def setUp(self):
        super().setUp()
        self.app = http_app.App(config.load(overrides={"data_dir": self.tmp}), self.key, clock=self.clock.now)
        routes_accounts.register(self.app)
        now = self.clock.now()
        for pid, role in (("pa", "admin"), ("pu", "user")):
            db.add_person(self.conn, pid, "名" + pid, now=now, role=role)
            db.add_device(self.conn, "dev-" + pid, pid, "tok-" + pid, now=now)
        self.calls, self.used = [], {"us-east-1": 100.0, "eu-central-1": 7.0}
        self.lock, self.live, self.peak = threading.Lock(), 0, 0
        self.gate = None                       # 设成 Event：Kiro 请求会等它
        self.app.services["kiro_login_post"] = self.kiro
        self.app.services["oidc_post"] = lambda *a: self.fail("不该刷新令牌")

    def kiro(self, url, headers, raw):
        region = url.split("management.")[1].split(".kiro")[0]
        target = headers["X-Amz-Target"].rsplit(".", 1)[1]
        with self.lock:
            self.calls.append((region, target, headers["Authorization"]))
            self.live += 1
            self.peak = max(self.peak, self.live)
        try:
            if self.gate is not None:
                self.gate.wait(10)
            if target == "ListAvailableProfiles":
                return 200, json.dumps({"profiles": [{"arn": ARN % region, "profileName": "P"}]})
            if target == "ListAvailableModels":
                return 200, json.dumps({"models": [{"modelId": "claude-sonnet-5.5"}]})
            return 200, json.dumps({"userInfo": {"email": "a@example.com"}, "nextDateReset": 1_702_000_000,
                                    "usageBreakdownList": [{"resourceType": "CREDIT", "currentUsageWithPrecision": self.used[region],
                                                            "usageLimitWithPrecision": 10000}]})
        finally:
            with self.lock:
                self.live -= 1

    def account(self, aid, expires_in=10 ** 8):
        now = self.clock.now()
        db.upsert_account(self.conn, self.key, aid, "别名-" + aid, json.dumps(S.full_cred(aid, expires_at=now + expires_in)), now=now)

    def call(self, who="pa", body=None):
        raw = b"" if body is None else json.dumps(body).encode()
        h = {"Authorization": "Bearer tok-" + who}
        r = self.app.handle("POST", PATH, h, len(raw), io.BytesIO(raw))
        return r.status, json.loads(r.body)

    def used_of(self, aid, region="us-east-1"):
        return next((s["used"] for s in db.slots_of(self.conn, aid) if s["region"] == region), None)

    def audits(self):
        return self.conn.execute("SELECT actor, target, after FROM audit WHERE action='account_read_quota'").fetchall()


class ReadNowTests(ReadNowCase):
    def test_admin_reads_and_audit_has_who_and_counts(self):
        self.account("a1")
        st, js = self.call()
        self.assertEqual((st, js["read"], js["counts"]), (200, ["a1"], {"read": 1, "failed": 0, "cooling": 0, "pending": 0}))
        self.assertEqual(self.used_of("a1"), 100.0)
        (actor, target, after), = self.audits()
        self.assertEqual((actor, target, json.loads(after)["read"]), ("pa", "", 1))

    def test_non_admin_is_403_and_reads_nothing(self):
        self.account("a1")
        self.assertEqual(self.call("pu")[0], 403)
        self.assertEqual(self.calls, [])

    def test_unknown_single_account_is_404(self):
        self.assertEqual(self.call(body={"account_id": "nope"})[0], 404)

    def test_single_account_reads_only_that_one(self):
        self.account("a1"); self.account("a2")
        self.assertEqual(self.call(body={"account_id": "a2"})[1]["read"], ["a2"])
        self.assertTrue(all("ACCESS-a1" not in c[2] for c in self.calls))

    def test_cooldown_skips_account_read_within_60s(self):
        self.account("a1")
        self.call()
        n = len(self.calls)
        self.clock.advance(30)
        js = self.call()[1]
        self.assertEqual((js["cooling"], js["read"], len(self.calls)), (["a1"], [], n))
        self.clock.advance(31)
        self.assertEqual(self.call()[1]["read"], ["a1"])

    def test_concurrency_never_above_3(self):
        for i in range(6):
            self.account("a%d" % i)
        orig = self.kiro

        def slow(url, headers, raw):
            import time
            time.sleep(0.05)
            return orig(url, headers, raw)
        self.app.services["kiro_login_post"] = slow
        js = self.call()[1]
        self.assertEqual(len(js["read"]), 6)
        self.assertLessEqual(self.peak, 3)

    def test_short_lived_token_is_skipped_and_never_refreshed(self):
        self.account("a1", expires_in=10)
        js = self.call()[1]
        self.assertEqual((js["failed"], js["read"], self.calls), (["a1"], [], []))     # oidc_post 被调用会 self.fail

    def test_lower_reading_does_not_shrink(self):
        self.account("a1")
        self.call()
        self.used["us-east-1"] = 40.0
        self.clock.advance(100)
        self.call()
        self.assertEqual(self.used_of("a1"), 100.0)

    def test_manual_read_sets_next_time_so_job_does_not_read_again(self):
        self.account("a1")
        self.call()
        n = len(self.calls)
        ctx = jobs_runner.JobContext(self.app, self.conn, self.clock.now() + 70)
        self.assertEqual(jobs_quota.read_due(ctx)["read"], [])
        self.assertEqual(len(self.calls), n)

    def test_job_skips_account_that_admin_is_reading(self):
        self.account("a1")
        self.assertTrue(jobs_quota._claim(self.app, "a1"))             # 管理员正在读
        self.assertEqual(jobs_quota.read_due(jobs_runner.JobContext(self.app, self.conn, self.clock.now()))["skipped"], ["a1"])
        self.assertEqual(self.calls, [])
        jobs_quota._release(self.app, "a1")

    def test_admin_read_skips_account_that_job_is_reading(self):
        self.account("a1")
        jobs_quota._claim(self.app, "a1")                              # 定时任务正在读
        js = self.call()[1]
        self.assertEqual((js["pending"], js["read"], self.calls), (["a1"], [], []))
        jobs_quota._release(self.app, "a1")

    def test_slow_kiro_returns_pending_after_wait_and_still_finishes(self):
        self.account("a1")
        self.gate = threading.Event()
        old, jobs_quota.WAIT_SECS = jobs_quota.WAIT_SECS, 0.3
        try:
            js = self.call()[1]
        finally:
            jobs_quota.WAIT_SECS = old
        self.assertEqual((js["pending"], js["read"]), (["a1"], []))
        self.gate.set()
        for _ in range(100):
            if self.used_of("a1") is not None:
                break
            threading.Event().wait(0.05)
        self.assertEqual(self.used_of("a1"), 100.0)
