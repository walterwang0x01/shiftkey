"""第 13 条：发现新区域配置。每号每天一次、点「刷新」时两个区域都问；平时只读号上已有格子的区域。"""
import _support  # noqa: F401  整进程防护
from poolsvc import db, jobs_quota
from test_poolsvc_jobs_quota import QuotaCase

EU, US = "eu-central-1", "us-east-1"


class DiscoverCase(QuotaCase):
    def setUp(self):
        super().setUp()
        del self.fail                       # QuotaCase 用 self.fail 存「失败的区域」，会盖住 unittest 的 fail()
        self.broken = set()
        self.app.services["kiro_login_post"] = self.kiro_fake

    def kiro_fake(self, url, headers, raw):
        if url.split("management.")[1].split(".kiro")[0] in self.broken:
            self.calls.append((url.split("management.")[1].split(".kiro")[0], "ListAvailableProfiles", ""))
            raise RuntimeError("boom")
        self.fail = set()
        try:
            return self.kiro(url, headers, raw)
        finally:
            del self.fail

    def eu_only(self, aid="a1", age=4000):
        self.account(aid)
        db.update_account_usage(self.conn, aid, used=5, quota_limit=10000, overage=0, reset_day=None,
                                read_at=self.clock.now() - age, region=EU)

    def regions_called(self):
        return {c[0] for c in self.calls if c[0] != "oidc" and c[1] == "ListAvailableProfiles"}

    def discovered(self):
        return self.app.services.get("quota_discovered_at", {})


class DiscoverTests(DiscoverCase):
    def test_first_scheduled_read_discovers_the_new_region_and_marks_the_day(self):
        self.eu_only()
        self.assertEqual(self.run_job()["read"], ["a1"])
        self.assertEqual(self.regions_called(), {EU, US})
        self.assertEqual(self.slot("a1", US)["used"], 100.0)
        self.assertEqual(self.discovered().get("a1"), self.clock.now())

    def test_same_day_reads_do_not_discover_next_day_does(self):
        self.eu_only()
        self.run_job()
        self.calls.clear()
        self.run_job(advance=3700)
        self.assertEqual(self.regions_called(), {EU, US})                 # 美区格子已建，两个都是已有格子
        self.conn.execute("DELETE FROM account_slots WHERE account_id='a1' AND region=?", (US,))
        self.calls.clear()
        self.run_job(advance=3700)                                        # 未满一天：不发现，美区格子不会回来
        self.assertEqual(self.regions_called(), {EU})
        self.assertIsNone(self.slot("a1", US))
        self.calls.clear()
        self.run_job(advance=jobs_quota.DISCOVER_SECS)                    # 隔天再发现
        self.assertEqual(self.regions_called(), {EU, US})
        self.assertEqual(self.slot("a1", US)["used"], 100.0)

    def test_normal_read_only_asks_known_regions(self):
        self.eu_only()
        self.app.services["quota_discovered_at"] = {"a1": self.clock.now()}
        self.run_job()
        self.assertEqual(self.regions_called(), {EU})
        self.assertIsNone(self.slot("a1", US))

    def test_account_without_any_slot_reads_both_regions_as_before(self):
        self.account("a1")
        self.app.services["quota_discovered_at"] = {"a1": self.clock.now()}
        self.run_job()
        self.assertEqual(self.regions_called(), {EU, US})

    def test_refresh_discovers_even_when_discovered_today(self):
        self.eu_only(age=10)
        self.app.services["quota_discovered_at"] = {"a1": self.clock.now()}
        self.clock.advance(120)                                           # 过了 60 秒冷却
        out = jobs_quota.read_now(self.app, self.clock.now())
        self.assertEqual(out["read"], ["a1"])
        self.assertEqual(self.regions_called(), {EU, US})
        self.assertEqual(self.slot("a1", US)["used"], 100.0)

    def test_failed_discovery_writes_nothing_and_is_not_marked_and_retry_does_not_rediscover(self):
        self.eu_only()
        before = self.slot("a1", EU)
        self.broken = {US}
        self.assertEqual(self.run_job()["failed"], ["a1"])
        self.assertNotIn("a1", self.discovered())
        self.assertIsNone(self.slot("a1", US))
        self.assertEqual(self.slot("a1", EU), before)
        self.broken = set()
        self.calls.clear()
        self.assertEqual(self.run_job(advance=jobs_quota.RETRY_SECS)["read"], ["a1"])       # 300 秒重试：只问已有格子
        self.assertEqual(self.regions_called(), {EU})
        self.assertNotIn("a1", self.discovered())
