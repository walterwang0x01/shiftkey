"""第 14 条（服务端）：设备报「该区域没有配置」时，号池第一次就换号并收回旧租约，封（号, 区域）；老客户端行为不变。"""
import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from poolsvc import db, scheduler as sch
from test_poolsvc_lease import LeaseCase

EU, US = "eu-central-1", "us-east-1"
NRP = {"kind": "no_region_profile", "region": EU}


class BlockCase(LeaseCase):
    def acct(self, aid, regions, used=0.0):
        now = self.clock.now()
        db.upsert_account(self.conn, self.key, aid, "别名-" + aid, __import__("json").dumps(S.full_cred(aid)), now=now)
        self.conn.execute("DELETE FROM account_slots WHERE account_id=?", (aid,))
        for r in regions:
            db.update_account_usage(self.conn, aid, used=used, quota_limit=10000, overage=0, reset_day=None,
                                    read_at=now, region=r)

    def lease_on(self, dev, region=US):
        st, js = self.acquire(dev, region=region)
        self.assertEqual(st, 200, js)
        return js["lease"]["lease_id"], js["lease"]["account_id"]

    def make_eu_lease_on_k1(self):
        """复现线上：只有美区格子的 K1 被欧区设备借走（旧租约）。"""
        self.person("p1")
        self.acct("K1", [US])
        lid, aid = self.lease_on("p1-d1", US)
        self.assertEqual(aid, "K1")
        self.conn.execute("UPDATE leases SET region=? WHERE id=?", (EU, lid))
        return lid

    def blocks(self):
        return self.conn.execute("SELECT account_id, region FROM region_blocks").fetchall()

    def device(self, dev="p1-d1"):
        return self.conn.execute("SELECT install_fail_count, install_fail_at FROM devices WHERE id=?", (dev,)).fetchone()

    def end_reason(self, lid):
        return self.conn.execute("SELECT end_reason FROM leases WHERE id=?", (lid,)).fetchone()[0]

    def audits(self, action):
        return self.conn.execute("SELECT COUNT(*) FROM audit WHERE action=?", (action,)).fetchone()[0]


class NoRegionProfileTests(BlockCase):
    def test_first_report_switches_revokes_old_lease_and_blocks_region_without_touching_device(self):
        lid = self.make_eu_lease_on_k1()
        self.acct("L1", [EU])
        st, js = self.switch("p1-d1", lid, reason="manual", install_error=dict(NRP, region=US))   # 客户端报的区域不作数
        self.assertEqual(st, 200, js)
        self.assertEqual(js["lease"]["account_id"], "L1")
        self.assertEqual(self.blocks(), [("K1", EU)])                        # 区域取自租约，不是客户端报的 US
        self.assertEqual(self.end_reason(lid), "install_failed")
        self.assertEqual(self.holders("K1"), 0)
        self.assertEqual(self.device(), (0, None))                          # 设备失败次数不加、不暂停
        self.assertEqual(self.audits("account_region_blocked"), 1)
        self.assertEqual(self.audits("device_install_failed"), 0)

    def test_no_other_account_still_revokes_old_lease_and_frees_the_seat(self):
        lid = self.make_eu_lease_on_k1()
        st, js = self.switch("p1-d1", lid, reason="manual", install_error=NRP)
        self.assertEqual((st, js["code"]), (409, "no_available_account"))
        self.assertEqual(self.blocks(), [("K1", EU)])
        self.assertEqual(self.end_reason(lid), "install_failed")
        self.assertEqual(self.holders("K1"), 0)
        self.assertEqual(self.device(), (0, None))

    def test_account_with_a_slot_in_that_region_is_not_blocked_and_counts_as_install_failed(self):
        self.person("p1")
        self.acct("K2", [EU, US])
        lid, _ = self.lease_on("p1-d1", EU)
        st, js = self.switch("p1-d1", lid, reason="manual", install_error=NRP)
        self.assertEqual((st, js["code"]), (409, "no_available_account"))      # 没有别的号
        self.assertEqual(self.blocks(), [])
        self.assertEqual(self.device()[0], 1)                                  # 按普通 install_failed 记一次
        self.assertEqual(self.holders("K2"), 0)

    def test_block_is_cleared_when_the_region_gets_a_reading_and_account_is_lendable_again(self):
        lid = self.make_eu_lease_on_k1()
        self.switch("p1-d1", lid, reason="manual", install_error=NRP)
        a = sch._account(self.conn, "K1")
        cfg = sch.resolve_cfg()
        self.assertEqual(sch.lend_state(self.conn, a, EU, cfg, now=self.clock.now()), (False, sch.WHY_NO_REGION))
        db.update_account_usage(self.conn, "K1", used=1, quota_limit=10000, overage=0, reset_day=None,
                                read_at=self.clock.now(), region=EU)
        self.assertEqual(self.blocks(), [])
        self.assertEqual(sch.lend_state(self.conn, a, EU, cfg, now=self.clock.now()), (True, None))

    def test_block_alone_keeps_an_account_without_region_slots_from_that_region(self):
        self.person("p1")
        self.acct("U1", [""])                      # 只有「区域未读到」那一格：第 12 条不管它，靠封锁挡
        a = sch._account(self.conn, "U1")
        cfg = sch.resolve_cfg()
        self.assertEqual(sch.lend_state(self.conn, a, EU, cfg, now=self.clock.now()), (True, None))
        self.assertTrue(db.block_region(self.conn, "U1", EU, self.clock.now()))
        self.assertEqual(sch.lend_state(self.conn, a, EU, cfg, now=self.clock.now()), (False, sch.WHY_NO_REGION))
        self.assertEqual(sch.lend_state(self.conn, a, US, cfg, now=self.clock.now()), (True, None))
        self.assertEqual(sch.lend_state(self.conn, a, "", cfg, now=self.clock.now()), (True, None))


class InstallFailedTests(BlockCase):
    def test_install_failed_without_other_account_revokes_old_lease(self):
        self.person("p1")
        self.acct("A1", [EU])
        lid, _ = self.lease_on("p1-d1", EU)
        st, js = self.switch("p1-d1", lid, reason="manual", install_error={"kind": "install_failed"})
        self.assertEqual((st, js["code"]), (409, "no_available_account"))
        self.assertEqual(self.end_reason(lid), "install_failed")
        self.assertEqual(self.holders("A1"), 0)
        self.assertEqual(self.device()[0], 1)                  # 第 1 次：计数不变，第 2 次的暂停逻辑见 test_poolsvc_relogin_guard

    def test_illegal_kind_is_treated_as_install_failed(self):
        self.person("p1")
        self.acct("A1", [EU])
        lid, _ = self.lease_on("p1-d1", EU)
        st, js = self.switch("p1-d1", lid, reason="manual", install_error={"kind": "whatever"})
        self.assertEqual(st, 409)
        self.assertEqual((self.end_reason(lid), self.device()[0]), ("install_failed", 1))

    def test_old_client_without_kind_or_without_install_error_keeps_old_behaviour(self):
        self.person("p1", devices=("d1", "d2"))
        self.acct("A1", [EU])
        for dev, extra in (("p1-d1", {"install_error": {}}), ("p1-d2", {})):
            lid, _ = self.lease_on(dev, EU)
            st, js = self.switch(dev, lid, reason="manual", **extra)
            self.assertEqual((st, js["code"]), (409, "no_available_account"))
            self.assertIsNone(self.end_reason(lid))            # 旧租约不动
            self.assertEqual(self.device(dev)[0], 0)
        self.assertEqual(self.holders("A1"), 2)
