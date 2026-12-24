"""第 12 条：号在设备所在区域没有格子，就不借给这个区域的设备（新选号、沿用旧租约、续租、换号都一样）。"""
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from poolsvc import db, scheduler as sch
from test_poolsvc_scheduler import Base

EU, US = "eu-central-1", "us-east-1"


class RegionBase(Base):
    def add_slot(self, aid, region, used=0.0, limit=10000.0):
        db.update_account_usage(self.conn, aid, used=used, quota_limit=limit, overage=max(0.0, used - limit),
                                reset_day=None, read_at=self.clock.now(), region=region)

    def add_region_acct(self, aid, regions, used=0.0, limit=10000.0):
        """建一个号，只有 regions 里的格子（regions 为空：没有任何格子）。"""
        now = self.clock.now()
        db.upsert_account(self.conn, self.key, aid, "别名" + aid, "tok-" + aid, now=now)
        self.conn.execute("DELETE FROM account_slots WHERE account_id=?", (aid,))
        for r in regions:
            self.add_slot(aid, r, used, limit)

    def lend(self, aid, region):
        a = sch._account(self.conn, aid)
        return sch.lend_state(self.conn, a, region, sch.resolve_cfg(), now=self.clock.now())


class RegionMissingTest(RegionBase):
    def test_us_only_account_is_not_lent_to_eu_device(self):
        self.add_region_acct("K1", [US])
        self.assertEqual(self.lend("K1", EU), (False, sch.WHY_NO_REGION))
        self.assertEqual(self.lend("K1", US), (True, None))
        self.assertIn(sch.WHY_NO_REGION, sch.WHY_TEXT)

    def test_unchanged_cases_stay_lendable(self):
        self.add_region_acct("NOSLOT", [])                        # 没有任何格子
        self.add_region_acct("UNREAD", [""])                      # 只有「区域未读到」那一格
        self.add_region_acct("HAS", [EU, US])                     # 格子在该区域
        for aid in ("NOSLOT", "UNREAD", "HAS"):
            self.assertEqual(self.lend(aid, EU), (True, None), aid)
        self.assertEqual(self.lend("NOSLOT", ""), (True, None))
        self.assertEqual(self.lend("UNREAD", ""), (True, None))
        K = "K2"
        self.add_region_acct(K, [US])
        self.assertEqual(self.lend(K, ""), (True, None))          # 设备没报区域

    def test_new_acquire_never_picks_it(self):
        self.add_region_acct("K1", [US])
        self.add_people("p1")
        with self.assertRaises(sch.NoAvailableAccount):
            self.acquire("p1", region=EU)
        self.add_region_acct("L1", [EU])
        self.assertEqual(self.acquire("p1", region=EU).account_id, "L1")

    def test_reused_lease_in_other_region_must_switch(self):
        """沿用旧租约（acquire）：租约区域改成欧区后，只有美区格子的号要被换掉。"""
        self.add_region_acct("K1", [US])
        self.add_region_acct("L1", [EU])
        self.add_people("p1")
        g = self.acquire("p1", region=US, device_id="d1")
        self.assertEqual(g.account_id, "K1")
        g2 = self.acquire("p1", region=EU, device_id="d1")
        self.assertEqual(g2.account_id, "L1")
        self.assertFalse(g2.reused)

    def test_renew_asks_to_switch(self):
        self.add_region_acct("K1", [US])
        self.add_people("p1")
        g = self.acquire("p1", region=US, device_id="d1")
        self.conn.execute("UPDATE leases SET region=? WHERE id=?", (EU, g.lease["lease_id"]))
        r = sch.renew(self.conn, g.lease["lease_id"], "p1", now=self.clock.now(), device_id="d1")
        self.assertEqual((r.action, r.reason), ("switch", sch.REASON_NO_REGION))

    def test_switch_never_lands_on_it(self):
        self.add_region_acct("L1", [EU])
        self.add_region_acct("K1", [US])
        self.add_people("p1")
        for spread in (1, 0):
            cfg = {"pool_spread": spread}
            g = sch.acquire(self.conn, "p1", cfg, now=self.clock.now(), region=EU, device_id="d%d" % spread)
            self.assertEqual(g.account_id, "L1")
            with self.assertRaises(sch.NoAvailableAccount):       # 旧号被排除，只剩没有欧区格子的 K1
                sch.switch(self.conn, g.lease["lease_id"], "p1", cfg, now=self.clock.now(), device_id="d%d" % spread)

    def test_handoff_target_without_region_is_dropped(self):
        self.add_region_acct("L1", [EU])
        self.add_region_acct("K1", [US])
        self.add_people("p1")
        g = sch.acquire(self.conn, "p1", {"pool_spread": 0}, now=self.clock.now(), region=EU, device_id="d1")
        self.conn.execute("INSERT OR REPLACE INTO handoffs(account_id, target_account, expires_at) VALUES (?,?,?)",
                          ("L1", "K1", self.clock.now() + 600))
        with self.assertRaises(sch.NoAvailableAccount):
            sch.switch(self.conn, g.lease["lease_id"], "p1", {"pool_spread": 0}, now=self.clock.now(), device_id="d1")


if __name__ == "__main__":
    unittest.main()
