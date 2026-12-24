"""第 16 条：pool_cross_region（默认 0）。开着时，设备所在区域没号可借，才借另一个区域有额度的格子；关着时和以前完全一样。"""
import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from poolsvc import config, db, scheduler as sch
from test_poolsvc_lease import LeaseCase
from test_poolsvc_region_guard import RegionBase

EU, US = "eu-central-1", "us-east-1"
ON = {"pool_cross_region": 1}
OFF = {"pool_cross_region": 0}


class CrossBase(RegionBase):
    def slot(self, aid, region, used, limit=10000.0):
        db.update_account_usage(self.conn, aid, used=used, quota_limit=limit, overage=max(0.0, used - limit),
                                reset_day=None, read_at=self.clock.now(), region=region)

    def acq(self, cfg, region=EU, person="p1", device="d1"):
        return sch.acquire(self.conn, person, cfg, now=self.clock.now(), region=region, device_id=device)

    def lease(self, lid):
        return sch._lease_row(self.conn, lid)


class OffAndOnTests(CrossBase):
    def test_default_is_off_and_off_changes_nothing(self):
        self.assertEqual(sch.DEFAULT_CFG["pool_cross_region"], 0)
        self.assertEqual(config.load(overrides={"data_dir": self.tmp}).pool_cross_region, 0)
        self.add_region_acct("K1", [US])
        self.add_people("p1")
        for cfg in (None, OFF):
            with self.assertRaises(sch.NoAvailableAccount):
                sch.acquire(self.conn, "p1", cfg, now=self.clock.now(), region=EU, device_id="d1")

    def test_on_borrows_the_us_slot_when_eu_has_nobody_and_remembers_home_region(self):
        self.add_region_acct("K1", [US], used=72, limit=2000)
        self.add_people("p1")
        g = self.acq(ON)
        self.assertEqual((g.account_id, g.lease["region"]), ("K1", US))
        row = self.lease(g.lease["lease_id"])
        self.assertEqual((row["region"], row["home_region"]), (US, EU))

    def test_next_acquire_reuses_it_and_does_not_flip_the_region_back(self):
        self.add_region_acct("K1", [US])
        self.add_people("p1")
        g = self.acq(ON)
        try:
            g2 = self.acq(ON)                                     # 设备仍报欧区
        except sch.NoAvailableAccount:
            self.fail("跨区域租约被改回设备区域，挑不到号")
        self.assertTrue(g2.reused)
        self.assertEqual(g2.lease["lease_id"], g.lease["lease_id"])
        row = self.lease(g.lease["lease_id"])
        self.assertEqual((row["region"], row["home_region"]), (US, EU))

    def test_device_moving_to_a_third_region_resets_the_lease(self):
        self.add_region_acct("K1", [US])
        self.add_people("p1")
        g = self.acq(ON)
        self.add_region_acct("L1", [EU])
        g2 = sch.acquire(self.conn, "p1", ON, now=self.clock.now(), region="ap-south-1", device_id="d1")
        row = self.lease(g.lease["lease_id"])
        self.assertEqual((row["region"], row["home_region"]), ("ap-south-1", ""))
        self.assertTrue(g2.reused or g2.account_id)


class RulesTests(CrossBase):
    def test_not_borrowed_when_over_line_over_quota_overage_allowed_or_limit_zero(self):
        self.add_people("p1")
        self.add_region_acct("OVER", [US], used=15110)            # 美区已超额
        self.add_region_acct("OV", [US], used=100)
        self.conn.execute("UPDATE accounts SET allow_overage=1 WHERE id='OV'")      # 开了允许超额的号：不借它的超额部分
        self.add_region_acct("ZERO", [US], used=0, limit=0)       # 上限为 0 的格子
        with self.assertRaises(sch.NoAvailableAccount):
            self.acq(ON)
        self.add_region_acct("OK", [US], used=100)
        self.assertEqual(self.acq(ON).account_id, "OK")

    def test_device_without_region_never_goes_cross_region(self):
        self.add_people("p1")
        self.add_region_acct("A", [EU, US])
        self.slot("A", EU, 10000)                                 # 欧区满，美区有额度
        with self.assertRaises(sch.NoAvailableAccount):
            self.acq(ON, region="")

    def test_home_region_candidates_win_over_cross_region(self):
        self.add_people("p1")
        self.add_region_acct("K1", [US])
        self.add_region_acct("L1", [EU])
        g = self.acq(ON)
        self.assertEqual((g.account_id, g.lease["region"]), ("L1", EU))
        self.assertEqual(self.lease(g.lease["lease_id"])["home_region"], "")

    def test_switch_tries_home_region_first_then_cross_region(self):
        self.add_people("p1")
        self.add_region_acct("K1", [US])
        g = self.acq(ON)                                          # 跨区域借到 K1，home=eu
        self.add_region_acct("L1", [EU])
        g2 = sch.switch(self.conn, g.lease["lease_id"], "p1", ON, now=self.clock.now(), device_id="d1")
        self.assertEqual((g2.account_id, g2.lease["region"]), ("L1", EU))      # 先试原区域
        self.assertEqual(self.lease(g2.lease["lease_id"])["home_region"], "")       # 原区域挑到的，不是跨区域
        self.conn.execute("UPDATE accounts SET status='disabled' WHERE id='L1'")
        self.add_region_acct("K2", [US])
        g3 = sch.switch(self.conn, g2.lease["lease_id"], "p1", ON, now=self.clock.now(), device_id="d1")
        self.assertEqual((g3.account_id, g3.lease["region"]), ("K2", US))      # 原区域没了才跨区域
        self.assertEqual(self.lease(g3.lease["lease_id"])["home_region"], EU)

    def test_switch_with_flag_off_does_not_cross(self):
        self.add_people("p1")
        self.add_region_acct("L1", [EU])
        g = self.acq(OFF)
        self.add_region_acct("K1", [US])
        with self.assertRaises(sch.NoAvailableAccount):
            sch.switch(self.conn, g.lease["lease_id"], "p1", OFF, now=self.clock.now(), device_id="d1")


class ConfigAndRenewTests(LeaseCase):
    def test_config_rejects_values_other_than_0_or_1(self):
        for bad in (2, -1):
            with self.assertRaises(ValueError):
                config.load(overrides={"data_dir": self.tmp, "pool_cross_region": bad}).validate()
        self.assertIn("pool_cross_region", config.TUNABLE)

    def test_route_cfg_defaults_to_zero(self):
        from poolsvc import routes_lease
        req = type("R", (), {"conn": self.conn, "app": self.app})()
        self.assertEqual(routes_lease._cfg(req)["pool_cross_region"], 0)

    def test_renew_never_writes_a_fake_home_region_slot_for_a_cross_region_lease(self):
        self.person("p1")
        now = self.clock.now()
        db.upsert_account(self.conn, self.key, "K1", "别名-K1", __import__("json").dumps(S.full_cred("K1")), now=now)
        self.conn.execute("DELETE FROM account_slots WHERE account_id='K1'")
        db.update_account_usage(self.conn, "K1", used=10, quota_limit=10000, overage=0, reset_day=None,
                                read_at=now, region=US)
        g = sch.acquire(self.conn, "p1", ON, now=now, region=EU, device_id="p1-d1")
        lid = g.lease["lease_id"]
        for q in (self.quota(20, region=US), self.quota(30)):    # 客户端切到了美区、报美区；或没带区域
            st, js = self.renew("p1-d1", lid, q)
            self.assertEqual(st, 200, js)
            self.assertEqual([s["region"] for s in db.slots_of(self.conn, "K1")], [US])
            row = sch._lease_row(self.conn, lid)
            self.assertEqual((row["region"], row["home_region"]), (US, EU))
