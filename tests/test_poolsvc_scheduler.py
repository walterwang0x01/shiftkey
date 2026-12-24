"""poolsvc.scheduler：挑号、名额、换号线、停借、放回、宽限期、收回。全部用假时钟。"""
import threading
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from poolsvc import db, scheduler as sch

TTL = 7200
GRACE = 1800
DAY = 86400


class Base(S.PoolCase):
    def add_acct(self, aid, used=0.0, *, limit=10000.0, read=True, reset_day=None, tags=None,
                 status="available", last_lease=None):
        now = self.clock.now()
        db.upsert_account(self.conn, self.key, aid, "别名" + aid, "tok-" + aid, now=now, tags=tags)
        db.update_account_usage(self.conn, aid, used=used, quota_limit=limit, overage=max(0.0, used - limit),
                                reset_day=reset_day, read_at=now if read else None)
        if not read:
            self.conn.execute("UPDATE account_slots SET read_at=NULL WHERE account_id=?", (aid,))
        if status != "available":
            db.set_account_status(self.conn, aid, status, now=now)
        if last_lease is not None:
            self.conn.execute("UPDATE accounts SET last_lease_at=? WHERE id=?", (last_lease, aid))

    def add_people(self, *ids):
        for p in ids:
            db.add_person(self.conn, p, "人" + p, now=self.clock.now())

    def set_used(self, aid, used):
        db.update_account_usage(self.conn, aid, used=used, quota_limit=10000.0, overage=0.0,
                                reset_day=None, read_at=self.clock.now())

    def acquire(self, person, **kw):
        return sch.acquire(self.conn, person, now=self.clock.now(), **kw)

    def holders(self, aid):
        return sch.holder_count(self.conn, aid, sch.resolve_cfg(), now=self.clock.now())


class RuleTableTest(Base):
    """v8 6.1 的 A、B、C 三行。"""

    def test_a_over_plan_limit_not_lent_unless_allow_overage(self):
        """C：已用到套餐上限就停借（不借进付费超额）；该号单独打开允许超额后按 pool_stop_at 算。"""
        self.add_acct("A", 7411, limit=5000)
        self.add_people("p1")
        with self.assertRaises(sch.NoAvailableAccount):
            self.acquire("p1")
        self.conn.execute("UPDATE accounts SET allow_overage=1 WHERE id='A'")
        self.assertEqual(self.acquire("p1").account_id, "A")

    def test_b_in_use_must_switch(self):
        self.add_acct("B", 9000)
        self.add_acct("Z", 9400)
        self.add_people("p1")
        g = self.acquire("p1")
        self.assertEqual(g.account_id, "B")
        self.set_used("B", 9600)
        r = sch.renew(self.conn, g.lease["lease_id"], "p1", now=self.clock.now())
        self.assertEqual((r.action, r.reason), ("switch", sch.REASON_QUOTA))

    def test_c_not_lent(self):
        self.add_acct("C", 15110)
        self.add_people("p1")
        with self.assertRaises(sch.NoAvailableAccount):
            self.acquire("p1")
        self.assertIsNone(sch.pick_account(self.conn, "p1", now=self.clock.now()))


class LinesTest(Base):
    def test_switch_line_is_inclusive(self):
        self.add_acct("A", 9499)
        self.add_people("p1")
        lid = self.acquire("p1").lease["lease_id"]
        self.assertEqual(sch.renew(self.conn, lid, "p1", now=self.clock.now()).action, "keep")
        self.set_used("A", 9500)
        r = sch.renew(self.conn, lid, "p1", now=self.clock.now())
        self.assertEqual((r.action, r.reason), ("switch", sch.REASON_QUOTA))

    def test_stop_line_is_min_of_stop_at_and_plan_limit(self):
        self.add_acct("A", 9499, limit=10000)
        self.add_acct("B", 10000, limit=99999)    # 上限再大也按 pool_stop_at 停借
        self.add_acct("C", 100, limit=100)        # 用到套餐上限就停借
        self.add_people("p1")
        self.assertEqual(sch.pick_account(self.conn, "p1", now=self.clock.now()), "A")
        self.set_used("A", 10000)
        self.assertIsNone(sch.pick_account(self.conn, "p1", now=self.clock.now()))

    def test_unknown_limit_zero_does_not_stop_every_account(self):
        """上限 <= 0 当未知：退回 pool_stop_at、pool_switch_at，不会让所有号停借。"""
        self.add_acct("A", 9000, limit=0)
        self.add_people("p1")
        g = self.acquire("p1")
        self.assertEqual((g.account_id, g.lease["switch_at"], g.lease["stop_at"]), ("A", 9500, 10000))
        self.assertEqual(sch.renew(self.conn, g.lease["lease_id"], "p1", now=self.clock.now()).action, "keep")

    def test_small_plan_switch_line_is_95_percent(self):
        self.add_acct("A", 1800, limit=2000)
        self.add_people("p1")
        g = self.acquire("p1")
        self.assertEqual((g.lease["switch_at"], g.lease["stop_at"]), (1900, 2000))
        db.update_account_usage(self.conn, "A", used=1900, quota_limit=2000, overage=0, reset_day=None,
                                read_at=self.clock.now())
        self.assertEqual(sch.renew(self.conn, g.lease["lease_id"], "p1", now=self.clock.now()).action, "switch")

    def test_over_limit_example_slot_not_lent(self):
        """预览上那种：一个区域 100.12%、超额 5，不再借出。"""
        self.add_acct("W", 0)
        db.update_account_usage(self.conn, "W", used=10012, quota_limit=10000, overage=5, reset_day=None,
                                read_at=self.clock.now(), region="us-east-1")
        self.add_people("p1")
        self.assertIsNone(sch.pick_account(self.conn, "p1", now=self.clock.now(), region="us-east-1"))
        a = sch._account(self.conn, "W")
        self.assertEqual(sch.lend_state(self.conn, a, "us-east-1", sch.resolve_cfg(), now=self.clock.now()),
                         (False, sch.WHY_STOP))

    def test_lines_come_from_cfg(self):
        self.add_acct("A", 300)
        self.add_people("p1")
        cfg = {"pool_switch_at": 400, "pool_stop_at": 600}
        lid = sch.acquire(self.conn, "p1", cfg, now=self.clock.now()).lease["lease_id"]
        self.set_used("A", 400)
        r = sch.renew(self.conn, lid, "p1", cfg, now=self.clock.now())
        self.assertEqual(r.action, "switch")
        self.assertEqual(r.lease["switch_at"], 400)
        self.assertEqual(r.lease["stop_at"], 600)

    def test_relogin_account_asks_switch(self):
        self.add_acct("A", 100)
        self.add_people("p1")
        lid = self.acquire("p1").lease["lease_id"]
        db.set_account_status(self.conn, "A", "relogin", now=self.clock.now())
        r = sch.renew(self.conn, lid, "p1", now=self.clock.now())
        self.assertEqual((r.action, r.reason), ("switch", sch.REASON_RELOGIN))

    def test_relogin_account_not_picked(self):
        self.add_acct("A", 100, status="relogin")
        self.add_people("p1")
        with self.assertRaises(sch.NoAvailableAccount):
            self.acquire("p1")


class SlotsTest(Base):
    def test_fourth_person_cannot_borrow(self):
        self.add_acct("A", 100)
        self.add_people("p1", "p2", "p3", "p4")
        for p in ("p1", "p2", "p3"):
            self.assertEqual(self.acquire(p).account_id, "A")
        with self.assertRaises(sch.NoAvailableAccount):
            self.acquire("p4")
        self.assertEqual(self.holders("A"), 3)

    def test_same_person_two_devices_one_slot(self):
        self.add_acct("A", 100)
        self.add_people("p1")
        g1 = self.acquire("p1")
        g2 = self.acquire("p1")
        self.assertTrue(g2.reused)
        self.assertEqual(g1.lease["lease_id"], g2.lease["lease_id"])
        self.assertEqual(self.holders("A"), 1)

    def test_claim_condition_itself_refuses_fourth(self):
        # 不经过挑号过滤，直接占：第 4 个必须被那条带条件的 INSERT 拒绝
        self.add_acct("A", 100)
        self.add_people("p1", "p2", "p3", "p4")
        cfg = sch.resolve_cfg()
        ids = [sch._claim(self.conn, "A", p, cfg, now=self.clock.now()) for p in ("p1", "p2", "p3")]
        self.assertTrue(all(ids))
        self.assertIsNone(sch._claim(self.conn, "A", "p4", cfg, now=self.clock.now()))
        self.assertIsNone(sch._claim(self.conn, "A", "p1", cfg, now=self.clock.now()))   # 同人不重复占

    def test_claim_condition_counts_grace(self):
        self.add_acct("A", 100)
        self.add_people("p1", "p2", "p3", "p4")
        cfg = sch.resolve_cfg()
        t0 = self.clock.now()
        for p in ("p1", "p2", "p3"):
            sch._claim(self.conn, "A", p, cfg, now=t0)
        self.assertIsNone(sch._claim(self.conn, "A", "p4", cfg, now=t0 + TTL + 29 * 60))
        self.assertIsNotNone(sch._claim(self.conn, "A", "p4", cfg, now=t0 + TTL + 31 * 60))

    def test_max_users_from_cfg(self):
        self.add_acct("A", 100)
        self.add_people("p1", "p2")
        cfg = {"pool_max_users": 1}
        sch.acquire(self.conn, "p1", cfg, now=self.clock.now())
        with self.assertRaises(sch.NoAvailableAccount):
            sch.acquire(self.conn, "p2", cfg, now=self.clock.now())

    def test_grace_29_min_keeps_slot_31_min_frees_it(self):
        self.add_acct("A", 100)
        self.add_people("p1", "p2", "p3", "p4")
        for p in ("p1", "p2", "p3"):
            self.acquire(p)
        t0 = self.clock.now()
        self.clock.set(t0 + TTL + 29 * 60)           # 到期后 29 分钟
        with self.assertRaises(sch.NoAvailableAccount):
            self.acquire("p4")
        self.clock.set(t0 + TTL + 31 * 60)           # 到期后 31 分钟
        self.assertEqual(self.acquire("p4").account_id, "A")

    def test_renew_inside_grace_recomputes_expiry(self):
        self.add_acct("A", 100)
        self.add_people("p1")
        g = self.acquire("p1")
        lid = g.lease["lease_id"]
        t0 = self.clock.now()
        self.clock.set(t0 + TTL + 600)                # 已到期但在宽限期里
        r = sch.renew(self.conn, lid, "p1", now=self.clock.now())
        self.assertEqual(r.action, "keep")
        self.assertEqual(r.lease["expires_at"], self.clock.now() + TTL)
        self.assertEqual(r.lease["grace_until"], self.clock.now() + TTL + GRACE)

    def test_renew_past_grace_is_mismatch(self):
        self.add_acct("A", 100)
        self.add_people("p1")
        lid = self.acquire("p1").lease["lease_id"]
        self.clock.advance(TTL + GRACE + 1)
        with self.assertRaises(sch.LeaseMismatch):
            sch.renew(self.conn, lid, "p1", now=self.clock.now())

    def test_server_pause_does_not_drop_lease(self):
        # 服务停 30 分钟再恢复：原 lease_id 续租仍成功
        self.add_acct("A", 100)
        self.add_people("p1")
        lid = self.acquire("p1").lease["lease_id"]
        self.clock.advance(600)
        sch.renew(self.conn, lid, "p1", now=self.clock.now())
        self.clock.advance(1800)
        self.assertEqual(sch.renew(self.conn, lid, "p1", now=self.clock.now()).action, "keep")

    def test_concurrent_20_threads_one_slot(self):
        self.add_acct("A", 100)
        names = ["q%d" % i for i in range(20)]
        self.add_people("e1", "e2", *names)
        self.acquire("e1")
        self.acquire("e2")                              # 只剩 1 个名额
        now = self.clock.now()
        # 让所有线程都「看到」还有名额，逼它们真的靠 INSERT 的条件去抢
        real = sch.candidates
        sch.candidates = lambda *a, **k: ["A"]
        self.addCleanup(setattr, sch, "candidates", real)
        barrier = threading.Barrier(20)
        results = []
        lock = threading.Lock()

        def run(person):
            conn = self.new_conn()
            barrier.wait()
            try:
                g = sch.acquire(conn, person, now=now)
                out = g.account_id
            except sch.NoAvailableAccount:
                out = None
            with lock:
                results.append(out)

        ts = [threading.Thread(target=run, args=(n,)) for n in names]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(len([r for r in results if r]), 1)
        self.assertEqual(self.holders("A"), 3)


class PickOrderTest(Base):
    def pick(self, person="p1", **kw):
        return sch.pick_account(self.conn, person, now=self.clock.now(), **kw)

    def test_farthest_from_stop_line_first(self):
        self.add_acct("a", 6000)
        self.add_acct("b", 3000)
        self.add_acct("c", 8000)
        self.add_people("p1")
        self.assertEqual(self.pick(), "b")

    def test_fewer_people_breaks_tie(self):
        self.add_acct("a", 1000)
        self.add_acct("b", 1000)
        self.add_people("p1", "p2")
        self.acquire("p2")                       # 第一个号被借走一个人（挑到 a，id 最小）
        self.assertEqual(self.pick("p1"), "b")

    def test_longest_unused_breaks_tie(self):
        self.add_acct("a", 1000, last_lease=2000.0)
        self.add_acct("b", 1000, last_lease=1000.0)
        self.add_acct("c", 1000, last_lease=3000.0)
        self.add_people("p1")
        self.assertEqual(self.pick(), "b")

    def test_never_used_counts_as_longest_unused(self):
        self.add_acct("a", 1000, last_lease=1000.0)
        self.add_acct("b", 1000)
        self.add_people("p1")
        self.assertEqual(self.pick(), "b")

    def test_account_id_last_tie_break(self):
        self.add_acct("m", 1000)
        self.add_acct("c", 1000)
        self.add_acct("x", 1000)
        self.add_people("p1")
        self.assertEqual(self.pick(), "c")

    def test_missing_reading_after_those_with_reading(self):
        self.add_acct("a", 0, read=False)        # 没读数，id 最小
        self.add_acct("b", 9000)                 # 有读数，但已用很高
        self.add_people("p1")
        self.assertEqual(self.pick(), "b")
        self.set_used("b", 9900)
        self.assertEqual(self.pick(), "a")       # 到借出线的号不再排在缺读数号前
        self.assertEqual(self.pick(exclude={"b"}), "a")   # 只剩缺读数的才挑它

    def test_all_filtered_returns_none(self):
        self.add_acct("a", 10001)
        self.add_acct("b", 100, status="relogin")
        self.add_acct("c", 100, status="disabled")
        self.add_people("p1")
        self.assertIsNone(self.pick())

    def test_full_account_filtered(self):
        self.add_acct("a", 100)
        self.add_acct("b", 5000)
        self.add_people("p1", "p2", "p3", "p4")
        for p in ("p1", "p2", "p3"):
            self.assertEqual(self.acquire(p, cfg={"pool_spread": 0}).account_id, "a")
        self.assertEqual(sch.pick_account(self.conn, "p4", {"pool_spread": 0}, now=self.clock.now()), "b")

    def test_tags_limit_groups(self):
        self.add_acct("a", 100, tags=["fin"])
        self.add_acct("b", 5000)
        self.add_people("p1")
        self.assertEqual(self.pick(), "b")                           # 没组：借不到带标签的号
        self.assertEqual(self.pick(person_groups=["fin"]), "a")
        self.assertEqual(self.pick(person_groups=["dev"]), "b")


class ResetTest(Base):
    def test_reset_day_returns_stopped_account_and_marks_stale(self):
        t0 = self.clock.now()
        day = _iso_day(t0 + DAY)
        self.add_acct("C", 15110, reset_day=day)
        self.add_people("p1")
        with self.assertRaises(sch.NoAvailableAccount):
            self.acquire("p1")                        # 重置日前：停借
        self.clock.set(_epoch_day(day) + 3600)        # 重置日后一小时，读数还是旧的
        g = self.acquire("p1")
        self.assertEqual(g.account_id, "C")
        self.assertTrue(g.reading_stale)

    def test_fresh_reading_after_reset_is_trusted(self):
        t0 = self.clock.now()
        day = _iso_day(t0 + DAY)
        self.add_acct("C", 15110, reset_day=day)
        self.add_people("p1")
        self.clock.set(_epoch_day(day) + 3600)
        db.update_account_usage(self.conn, "C", used=200, quota_limit=5000, overage=0,
                                reset_day=_iso_day(t0 + 30 * DAY), read_at=self.clock.now())
        g = self.acquire("p1")
        self.assertFalse(g.reading_stale)
        # 新读数又涨到线上：照常停借
        self.set_used("C", 10200)
        self.add_people("p2")
        with self.assertRaises(sch.NoAvailableAccount):
            self.acquire("p2")

    def test_stale_account_renew_keeps_until_real_reading(self):
        t0 = self.clock.now()
        day = _iso_day(t0 + DAY)
        self.add_acct("C", 9800, reset_day=day)
        self.add_people("p1")
        self.clock.set(_epoch_day(day) + 10)
        self.assertEqual(sch.effective_reading(db.slot_for(self.conn, "C", ""), self.clock.now())[:2], (0.0, True))

    def test_unparseable_reset_day_is_ignored(self):
        self.add_acct("C", 15110, reset_day="not-a-date")
        self.add_people("p1")
        with self.assertRaises(sch.NoAvailableAccount):
            self.acquire("p1")


class SwitchTest(Base):
    def test_switch_never_gives_back_the_old_account(self):
        self.add_acct("A", 100)       # 老号，其实读数最好
        self.add_acct("B", 9000)
        self.add_people("p1")
        g = self.acquire("p1")
        self.assertEqual(g.account_id, "A")
        s = sch.switch(self.conn, g.lease["lease_id"], "p1", now=self.clock.now())
        self.assertEqual(s.account_id, "B")
        self.assertEqual(s.previous_lease_id, g.lease["lease_id"])
        self.assertEqual(self.holders("A"), 0)
        self.assertEqual(self.holders("B"), 1)

    def test_switch_without_candidate_keeps_old_lease(self):
        self.add_acct("A", 100)
        self.add_people("p1")
        g = self.acquire("p1")
        with self.assertRaises(sch.NoAvailableAccount):
            sch.switch(self.conn, g.lease["lease_id"], "p1", now=self.clock.now())
        self.assertEqual(self.holders("A"), 1)
        self.assertEqual(sch.renew(self.conn, g.lease["lease_id"], "p1", now=self.clock.now()).action, "keep")

    def test_acquire_after_switch_line_picks_other_account(self):
        self.add_acct("A", 9400)
        self.add_acct("B", 9450)
        self.add_people("p1")
        # A 先可借；续租前到线后不沿用，改挑还没到线的 B。
        g = self.acquire("p1")
        self.assertEqual(g.account_id, "A")
        self.set_used("A", 9600)
        again = self.acquire("p1")                    # A 已到换号线 9500 以上：不沿用，挑别的
        self.assertEqual(again.account_id, "B")
        self.assertFalse(again.reused)

    def test_exclude_param_skips_just_switched_account(self):
        self.add_acct("A", 100)
        self.add_acct("B", 900)
        self.add_people("p1")
        self.assertEqual(self.acquire("p1", exclude={"A"}).account_id, "B")

    def test_switch_checks_ownership(self):
        self.add_acct("A", 100)
        self.add_acct("B", 200)
        self.add_people("p1", "p2")
        lid = self.acquire("p1").lease["lease_id"]
        with self.assertRaises(sch.LeaseMismatch):
            sch.switch(self.conn, lid, "p2", now=self.clock.now())


class LeaseCheckTest(Base):
    def test_errors(self):
        self.add_acct("A", 100)
        self.add_people("p1", "p2")
        lid = self.acquire("p1").lease["lease_id"]
        now = self.clock.now()
        with self.assertRaises(sch.LeaseMismatch):
            sch.renew(self.conn, lid, "p2", now=now)          # 别人的
        with self.assertRaises(sch.LeaseMismatch):
            sch.renew(self.conn, 9999, "p1", now=now)         # 不存在
        db.revoke_lease(self.conn, lid, now=now)
        with self.assertRaises(sch.LeaseRevoked):
            sch.renew(self.conn, lid, "p1", now=now)
        with self.assertRaises(sch.LeaseRevoked):
            sch.switch(self.conn, lid, "p1", now=now)

    def test_codes_match_contract(self):
        self.assertEqual(sch.NoAvailableAccount.code, "no_available_account")
        self.assertEqual(sch.LeaseMismatch.code, "lease_mismatch")
        self.assertEqual(sch.LeaseRevoked.code, "lease_revoked")

    def test_lease_view_fields(self):
        self.add_acct("A", 100)
        self.add_people("p1")
        v = self.acquire("p1").lease
        self.assertEqual(set(v), {"lease_id", "account_id", "region", "expires_at", "grace_until",
                                  "renew_interval_secs", "switch_at", "stop_at", "created_at"})
        self.assertEqual(v["created_at"], self.clock.now())
        self.assertEqual(v["expires_at"], self.clock.now() + TTL)
        self.assertEqual(v["grace_until"] - v["expires_at"], GRACE)
        self.assertEqual((v["renew_interval_secs"], v["switch_at"], v["stop_at"]), (600, 9500, 10000))

    def test_resolve_cfg_defaults_and_override(self):
        c = sch.resolve_cfg({"pool_switch_at": 1, "lease_ttl_secs": None, "unknown": 5})
        self.assertEqual(c["pool_switch_at"], 1)
        self.assertEqual(c["lease_ttl_secs"], 7200)
        self.assertNotIn("unknown", c)
        self.assertEqual(sch.DEFAULT_CFG["pool_switch_at"], 9500)


class ReleaseRevokeTest(Base):
    def test_release_idempotent(self):
        self.add_acct("A", 100)
        self.add_people("p1", "p2")
        lid = self.acquire("p1").lease["lease_id"]
        with self.assertRaises(sch.LeaseMismatch):
            sch.release(self.conn, lid, "p2", now=self.clock.now())
        self.assertTrue(sch.release(self.conn, lid, "p1", now=self.clock.now()))
        self.assertFalse(sch.release(self.conn, lid, "p1", now=self.clock.now()))
        self.assertFalse(sch.release(self.conn, 9999, "p1", now=self.clock.now()))
        self.assertEqual(self.holders("A"), 0)

    def test_revoke_by_person_and_account(self):
        self.add_acct("A", 100)
        self.add_acct("B", 5000)
        self.add_people("p1", "p2")
        self.acquire("p1")
        self.acquire("p2")
        self.assertEqual(sch.revoke_by_person(self.conn, "p1", now=self.clock.now()), 1)
        self.assertEqual(self.holders("A"), 1)
        self.assertEqual(sch.revoke_by_account(self.conn, "A", now=self.clock.now()), 1)
        self.assertEqual(self.holders("A"), 0)

    def test_revoke_by_device_only_touches_that_device(self):
        self.add_acct("A", 100)
        self.add_people("p1")
        db.add_device(self.conn, "d1", "p1", "t1", now=self.clock.now())
        db.add_device(self.conn, "d2", "p1", "t2", now=self.clock.now())
        self.acquire("p1", device_id="d1")
        self.acquire("p1", device_id="d2")
        self.assertEqual(self.holders("A"), 2)
        self.assertEqual(sch.revoke_by_device(self.conn, "d1", now=self.clock.now()), 1)
        self.assertEqual(self.holders("A"), 1)
        self.assertEqual(sch.revoke_by_device(self.conn, "d1", now=self.clock.now()), 0)


def _iso_day(ts):
    import datetime
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).date().isoformat()


def _epoch_day(day):
    import datetime
    return datetime.datetime.combine(datetime.date.fromisoformat(day), datetime.time(0),
                                     datetime.timezone.utc).timestamp()


if __name__ == "__main__":
    unittest.main()


class SpreadSchedulingTest(Base):
    def test_spread_prefers_best_remaining_per_device_score(self):
        self.add_acct("a04", 1000, limit=2000)
        self.add_acct("a05", 1000.7, limit=2000)
        self.add_acct("a03", 1422.2, limit=2000)
        self.add_people("p1", "p2", "p3")
        cfg = {"pool_spread": 1}
        got = [sch.acquire(self.conn, p, cfg, now=self.clock.now(), device_id="d-" + p).account_id
               for p in ("p1", "p2", "p3")]
        self.assertEqual(got, ["a04", "a05", "a03"])

    def test_spread_off_keeps_legacy_used_first_order(self):
        self.add_acct("a04", 1000, limit=2000)
        self.add_acct("a05", 1000.7, limit=2000)
        self.add_people("p1", "p2", "p3")
        got = [sch.acquire(self.conn, p, {"pool_spread": 0}, now=self.clock.now(), device_id="d-" + p).account_id
               for p in ("p1", "p2", "p3")]
        self.assertEqual(got, ["a04", "a04", "a04"])


class RebalanceTest(Base):
    def test_rebalance_requests_switch_only_for_oldest_dense_lease(self):
        now = self.clock.now()
        self.add_acct("A", 1000, limit=2000)
        self.add_acct("B", 100, limit=2000)
        self.add_people("p1", "p2", "p3")
        leases = [sch.acquire(self.conn, p, {"pool_spread": 0}, now=now, device_id="d-" + p).lease["lease_id"]
                  for p in ("p1", "p2", "p3")]
        self.clock.advance(sch.REBALANCE_MIN_AGE + 1)
        result = sch.renew(self.conn, leases[0], "p1", {"pool_spread": 1, "pool_rebalance": 1},
                           now=self.clock.now(), device_id="d-p1")
        self.assertEqual((result.action, result.reason), ("switch", sch.REASON_REBALANCE))
        later = sch.renew(self.conn, leases[1], "p2", {"pool_spread": 1, "pool_rebalance": 1},
                          now=self.clock.now(), device_id="d-p2")
        self.assertEqual(later.action, "keep")
