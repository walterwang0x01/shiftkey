"""暂停借出：号的状态改成停用、令牌留着；正在用它的设备下一次续租就换号（和无缝移出同一套）；
暂停期间号池照常刷新令牌、读额度，但不借出、不算进可借和额度合计；
恢复借出时号池先强制刷新一次令牌验证：没问题回到可借，令牌作废标需重新登录，验证不了就先保持暂停。"""
import json
import unittest
from unittest import mock

import _support  # noqa: F401  整进程防护
import _poolsvc_web_src as W
import test_poolsvc_relogin_guard as RG
from poolsvc import (alerts, config, db, jobs_quota, jobs_runner, jobs_token_refresh, relogin_guard,
                     report_trend, routes_accounts, routes_web_a, scheduler)

PAUSE, RESUME = "/api/v1/admin/accounts/%s/pause", "/api/v1/admin/accounts/%s/resume"


class PauseCase(RG.GuardCase):
    def setUp(self):
        super().setUp()
        routes_accounts.register(self.app)
        self.person("adm", role="admin")
        self.person("view", role="viewer")

    def pause(self, aid="a1", who="adm-d1"):
        return self.call(who, "POST", PAUSE % aid, {})

    def resume(self, aid="a1", who="adm-d1"):
        return self.call(who, "POST", RESUME % aid, {})

    def audits(self, action):
        return self.conn.execute("SELECT actor, target, before, after FROM audit WHERE action=? ORDER BY id", (action,)).fetchall()


class PauseTest(PauseCase):
    def test_pause_keeps_token_and_stops_lending(self):
        before = db.read_account_token(self.conn, self.key, "a1")
        st, js = self.pause()
        self.assertEqual((st, js), (200, {"account_id": "a1", "paused": True, "revoked_leases": 0}))
        self.assertEqual(self.status("a1"), "disabled")
        self.assertTrue(db.account_paused(self.conn, "a1"))
        self.assertFalse(db.account_removed(self.conn, "a1"))
        self.assertEqual(db.read_account_token(self.conn, self.key, "a1"), before)     # 令牌一个字节都没动
        rows = self.audits("account_pause")
        self.assertEqual([(r[0], r[1]) for r in rows], [("adm", "a1")])
        self.assertEqual(json.loads(rows[0][2]), {"status": "available"})
        cands = scheduler.candidates(self.conn, "p1", scheduler.resolve_cfg(None), now=self.clock.now())
        self.assertNotIn("a1", cands)

    def test_device_on_paused_account_switches_seamlessly(self):
        lid, aid = self.lease_of()
        st, js = self.pause(aid)
        self.assertEqual((st, js["revoked_leases"]), (200, 1))
        st, js = self.renew("p1-d1", lid, None)
        self.assertEqual((st, js["code"]), (409, "lease_revoked"))
        self.assertEqual(js["details"], {"reason": "account_removed", "cause": "account_paused"})   # 老客户端也走无缝换号
        st, js = self.call("p1-d1", "GET", "/api/v1/device/status?lease_id=%s" % lid)
        self.assertEqual((js["status"], js.get("reason"), js.get("cause")), ("lease_revoked", "account_removed", "account_paused"))
        self.assertEqual(self.conn.execute("SELECT end_reason FROM leases WHERE id=?", (int(lid),)).fetchone()[0], "account_paused")
        new_lid, new_aid = self.lease_of()
        self.assertNotEqual(new_aid, aid)

    def test_pause_is_idempotent_and_refuses_removed(self):
        self.pause()
        st, js = self.pause()
        self.assertEqual((st, js["paused"]), (200, True))
        self.assertEqual(len(self.audits("account_pause")), 1)
        db.wipe_account_token(self.conn, "a2", now=self.clock.now())
        st, js = self.pause("a2")
        self.assertEqual((st, js["code"]), (409, "account_removed"))
        st, js = self.pause("nope")
        self.assertEqual(st, 404)

    def test_viewer_and_member_are_refused(self):
        for who in ("view-d1", "p1-d1"):
            for fn in (self.pause, self.resume):
                st, js = fn(who=who)
                self.assertEqual((st, js["code"]), (403, "forbidden"), who)
        self.assertEqual(self.status("a1"), "available")


@mock.patch.object(relogin_guard, "USE_AS_IS_SECS", 10 ** 12)
class ResumeTest(PauseCase):
    def setUp(self):
        super().setUp()
        self.pause()

    def test_resume_with_good_token_goes_back_to_lendable(self):
        st, js = self.resume()
        self.assertEqual((st, js), (200, {"account_id": "a1", "status": "available"}))
        self.assertEqual(self.status("a1"), "available")
        self.assertEqual([(r[0], r[1]) for r in self.audits("account_resume")], [("adm", "a1")])
        self.assertEqual(set(self.in_tx_during_net), {False})          # 联网验证不在事务里

    def test_resume_with_dead_token_marks_relogin(self):
        self.oidc = (400, {"error": "invalid_grant"})
        st, js = self.resume()
        self.assertEqual((st, js["status"]), (200, "needs_relogin"))
        self.assertEqual(self.status("a1"), "relogin")
        self.assertEqual(json.loads(self.audits("account_resume")[0][3])["status"], "relogin")

    def test_resume_that_cannot_verify_stays_paused(self):
        self.oidc = (500, {})
        st, js = self.resume()
        self.assertEqual((st, js["code"]), (503, "verify_unavailable"))
        self.assertEqual(self.status("a1"), "disabled")
        self.assertEqual(self.audits("account_resume"), [])

    def test_resume_of_an_account_that_is_not_paused(self):
        st, js = self.resume("a2")
        self.assertEqual((st, js["code"]), (409, "not_paused"))


class PausedBackgroundTest(PauseCase):
    def setUp(self):
        super().setUp()
        self.account("a3", expires_in=1800)             # 快过期，刷新任务本来要刷
        self.pause("a3")

    def ctx(self):
        return jobs_runner.JobContext(self.app, self.conn, self.clock.now())

    def test_token_keeps_refreshing_while_paused(self):
        out = jobs_token_refresh.refresh_due(self.ctx())
        self.assertIn("a3", out["refreshed"])
        self.assertEqual(self.status("a3"), "disabled")

    def test_permanent_refresh_failure_does_not_unpause(self):
        self.oidc = (400, {"error": "invalid_grant"})
        jobs_token_refresh.refresh_due(self.ctx())
        self.assertEqual(self.status("a3"), "disabled")

    def test_quota_job_still_reads_paused_accounts(self):
        seen = []
        self.clock.advance(self.app.cfg.quota_read_secs + 1)       # 上次读数已经够旧
        with mock.patch.object(jobs_quota, "_try_read", side_effect=lambda ctx, aid, every: seen.append(aid) or True):
            jobs_quota.read_due(self.ctx())
        self.assertIn("a3", seen)


class PausedTotalsTest(PauseCase):
    def test_paused_account_is_not_lendable_but_its_quota_still_exists(self):
        """总额度和区域合计照旧算暂停的号（老规则：停用但没移出仍算）；「还能借」和可借数不算。"""
        cfg = config.load(overrides={"data_dir": self.tmp})
        now = self.clock.now()
        for aid in ("a1", "a2"):
            db.update_account_usage(self.conn, aid, used=1000, quota_limit=10000, overage=0, reset_day=None,
                                    read_at=now, region="us-east-1")
        total_before = report_trend.pool_quota_total(self.conn)[0]
        left_before = report_trend.remaining_quota(self.conn, now, cfg)
        avail_before = alerts.pool_counts(self.conn, cfg, now)["available"]
        self.pause("a2")
        self.assertEqual(report_trend.pool_quota_total(self.conn)[0], total_before)
        self.assertLess(report_trend.remaining_quota(self.conn, now, cfg), left_before)
        self.assertEqual(alerts.pool_counts(self.conn, cfg, now)["available"], avail_before - 1)
        row = [r for r in routes_web_a._regions(self.conn, alerts.sched_cfg(self.conn, cfg), now) if r["region"] == "us-east-1"][0]
        self.assertEqual(row["limit_sum"], 20000)


class PausePageTest(unittest.TestCase):
    def test_accounts_page_has_pause_and_resume(self):
        src = W.page("Accounts")
        self.assertIn("disabled: [t('已暂停', 'Paused'), 'default']", src)
        self.assertIn("a.status !== 'disabled' && { key: 'pause', icon: <PauseCircleOutlined />, label: t('暂停借出', 'Pause lending') }", src)
        self.assertIn("a.status === 'disabled' && { key: 'resume', icon: <PlayCircleOutlined />, label: t('恢复借出', 'Resume lending') }", src)
        self.assertIn("BASE + encodeURIComponent(a.account_id) + '/pause'", src)
        self.assertIn("BASE + encodeURIComponent(a.account_id) + '/resume'", src)

    def test_lease_end_text_knows_paused(self):
        self.assertIn("account_paused: ['号被暂停，已换号', 'Account paused; device switched']", W.src("lib/lease.js"))


if __name__ == "__main__":
    unittest.main()
