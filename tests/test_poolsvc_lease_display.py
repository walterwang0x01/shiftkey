"""号池页三处显示：账号页「上次借出」和最近一次租约怎么结束，人员和设备页「最后续借」，设备「从没接上」。
接口：GET /api/v1/web/accounts（新字段 last_lease）、GET /api/v1/web/people（新字段 last_renew_at、ever_connected）。
"""
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
import _poolsvc_web_src as W_SRC
import test_poolsvc_web_overview as W
import test_poolsvc_web_people as P
from poolsvc import db, http_app, scheduler

TTL = 7200


class AccountLastLeaseTest(W.WebBase):
    def last(self, aid="a1", who="pv"):
        d = self.get_json("/api/v1/web/accounts", who)
        return {a["account_id"]: a for a in d["items"]}[aid]

    def lease(self, ttl=TTL, device="dev-pa"):
        lid = S.claim_lease(self.conn, "a1", "pa", now=self.clock.now(), ttl=ttl)
        self.conn.execute("UPDATE leases SET device_id=? WHERE id=?", (device, lid))
        return lid

    def test_never_lent_is_none(self):
        self.add_account("a1")
        self.assertEqual(self.last()["last_lease"], {"state": "none", "ended_at": None, "device": None})

    def test_still_lent(self):
        self.add_account("a1")
        self.lease()
        self.assertEqual(self.last()["last_lease"], {"state": "active", "ended_at": None, "device": "机pa"})

    def test_each_end_reason_is_reported(self):
        self.add_account("a1")
        for reason, want in (("released", "released"), ("switched", "switched"), ("revoked", "revoked"),
                             ("account_removed", "account_removed"), ("install_failed", "install_failed")):
            lid = self.lease()
            self.assertTrue(db.revoke_lease(self.conn, lid, now=self.clock.now(), reason=reason))
            a = self.last()["last_lease"]
            self.assertEqual((a["state"], a["device"]), (want, "机pa"))
            self.assertEqual(a["ended_at"], http_app.rfc3339(self.clock.now()))
            self.clock.advance(1)

    def test_old_revoked_lease_without_reason_is_unknown(self):
        self.add_account("a1")
        lid = self.lease()
        self.conn.execute("UPDATE leases SET revoked_at=? WHERE id=?", (self.clock.now(), lid))   # 老数据：没记原因
        self.assertEqual(self.last()["last_lease"]["state"], "unknown")

    def test_expired_lease_says_expired_and_still_shows_old_last_borrowed(self):
        self.add_account("a1", last_lease_at=self.clock.now())
        self.lease()
        t_exp = self.clock.now() + TTL
        self.clock.advance(TTL + 10)
        a = self.last()
        self.assertEqual((a["last_lease"]["state"], a["last_lease"]["ended_at"]),
                         ("expired", http_app.rfc3339(t_exp)))
        self.assertIsNotNone(a["last_borrowed_at"])           # 老字段照旧

    def test_boundary_expires_exactly_now_is_expired(self):
        self.add_account("a1")
        self.lease()
        self.clock.advance(TTL)
        self.assertEqual(self.last()["last_lease"]["state"], "expired")

    def test_only_the_latest_lease_counts(self):
        self.add_account("a1")
        first = self.lease()
        db.revoke_lease(self.conn, first, now=self.clock.now(), reason="released")
        self.lease()
        self.assertEqual(self.last()["last_lease"]["state"], "active")

    def test_needs_login(self):
        self.add_account("a1")
        st, _ = self.call("GET", "/api/v1/web/accounts")[:2]
        self.assertEqual(st, 401)


class PeopleRenewTest(P.WebCase):
    def dev(self, did="dev-pa"):
        d = self.get("/api/v1/web/people")[1]
        return {x["device_id"]: x for p in d["items"] for x in p["devices"]}[did]

    def test_never_connected_device(self):
        d = self.dev()
        self.assertEqual((d["ever_connected"], d["last_renew_at"]), (False, None))

    def test_connected_device_shows_last_renew_even_without_usage(self):
        t = self.clock.now() - 600
        self.conn.execute("UPDATE devices SET last_renew_at=? WHERE id='dev-pa'", (t,))
        d = self.dev()
        self.assertEqual((d["ever_connected"], d["last_renew_at"], d["last_report_at"]),
                         (True, http_app.rfc3339(t), None))        # 没聊天所以没上报，但续借时间有

    def test_last_renew_is_per_device(self):
        db.add_device(self.conn, "dev-pa2", "pa", "tok-pa2", now=self.clock.now())
        self.conn.execute("UPDATE devices SET last_renew_at=? WHERE id='dev-pa2'", (self.clock.now(),))
        self.assertFalse(self.dev("dev-pa")["ever_connected"])
        self.assertTrue(self.dev("dev-pa2")["ever_connected"])

    def test_time_zero_counts_as_connected(self):
        self.conn.execute("UPDATE devices SET last_renew_at=0 WHERE id='dev-pa'")
        self.assertTrue(self.dev()["ever_connected"])

    def test_needs_login(self):
        self.assertEqual(self.get("/api/v1/web/people", who=None)[0], 401)

    def test_viewer_can_read(self):
        self.assertEqual(self.get("/api/v1/web/people", who="pv")[0], 200)


class PageSourceTest(unittest.TestCase):
    def test_accounts_page_renames_and_shows_end_state(self):
        s = W_SRC.page("Accounts")
        self.assertIn("上次借出", s)
        self.assertNotIn("最后被借", s)
        self.assertIn("last_lease", s)
        for state in ("active", "released", "switched", "revoked", "install_failed", "expired", "unknown"):
            self.assertIn(state, W_SRC.src("lib/lease.js"))
        self.assertIn("不知道", W_SRC.src("lib/lease.js"))

    def test_people_page_has_renew_column_and_never_connected_tag(self):
        s = W_SRC.page("People")
        self.assertIn("最后续借", s)
        self.assertIn("last_renew_at", s)
        self.assertIn("从没接上", s)
        self.assertIn("neverConnected(d)", s)
        self.assertIn("ever_connected", W_SRC.src("lib/lease.js"))


if __name__ == "__main__":
    unittest.main()
