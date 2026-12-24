"""借出线和换号线同口径（scheduler.lend_line = lines()[0]）：
能借的号续租时不会被要求换号（固定种子的随机性质测试）；停借线 2000、换号线 1900 时已用 1950 的号不借；
续租读数过 1900 就写 account_stop 审计和 account_stopped 告警；告警检查也按 1900 算停借。"""
import json
import random
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
import test_poolsvc_lease as TL
from poolsvc import alerts, config, db, http_app, scheduler

SEED = 20261224
CASES = 5000


class LendVsSwitchPropertyTest(S.PoolCase):
    def setUp(self):
        super().setUp()
        db.upsert_account(self.conn, self.key, "acc", "别名", "T", now=self.clock.now())

    def set_case(self, used, limit, allow_overage):
        now = self.clock.now()
        self.conn.execute("UPDATE accounts SET allow_overage=? WHERE id='acc'", (1 if allow_overage else 0,))
        db.update_account_usage(self.conn, "acc", used=used, quota_limit=limit, overage=max(0.0, used - limit),
                                reset_day=None, read_at=now)
        self.conn.execute("UPDATE account_slots SET used=? WHERE account_id='acc'", (used,))   # 读数变小也照写

    def test_lendable_never_asks_to_switch(self):
        rng = random.Random(SEED)
        now = self.clock.now()
        lendable_seen = blocked_between = 0
        for i in range(CASES):
            stop = rng.choice([rng.uniform(100, 20000), 2000.0, 10000.0])
            switch = rng.uniform(1, stop)
            limit = rng.choice([0.0, rng.uniform(100, 20000), 1000.0, 10000.0])
            used = rng.uniform(0, 1.2 * max(stop, limit))
            over = rng.random() < 0.5
            cfg = {"pool_stop_at": stop, "pool_switch_at": switch, "pool_max_users": 5, "lease_grace_secs": 0}
            self.set_case(used, limit, over)
            acct = scheduler._account(self.conn, "acc")
            ok, why = scheduler.lend_state(self.conn, acct, "", cfg, now=now)
            need_switch = scheduler._account_state(self.conn, "acc", cfg, now=now)[0]
            case = (i, used, limit, switch, stop, over)
            if ok:
                lendable_seen += 1
                self.assertFalse(need_switch, case)
            sw, hard = scheduler.lines(acct, db.slot_for(self.conn, "acc", ""), cfg)
            if sw <= used < hard:
                blocked_between += 1
                self.assertFalse(ok, case)              # 过了换号线、没到硬上限：不借
        self.assertGreater(lendable_seen, CASES // 10)  # 随机样本两边都覆盖到
        self.assertGreater(blocked_between, CASES // 50)

    def test_1950_with_stop_2000_switch_1900_is_not_lendable(self):
        cfg = {"pool_stop_at": 2000.0, "pool_switch_at": 1900.0, "pool_max_users": 5, "lease_grace_secs": 0}
        self.set_case(1950.0, 10000.0, False)
        acct = scheduler._account(self.conn, "acc")
        self.assertEqual(scheduler.lend_state(self.conn, acct, "", cfg, now=self.clock.now()), (False, scheduler.WHY_STOP))
        self.assertTrue(scheduler._account_state(self.conn, "acc", cfg, now=self.clock.now())[0])
        self.set_case(1850.0, 10000.0, False)
        self.assertEqual(scheduler.lend_state(self.conn, acct, "", cfg, now=self.clock.now()), (True, None))


class RenewStopAt1900Test(TL.LeaseCase):
    def setUp(self):
        super().setUp()
        config.set_value(self.conn, "pool_switch_at", 1900.0)
        config.set_value(self.conn, "pool_stop_at", 2000.0)
        self.person("p1")
        self.account("a1")
        self.lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]

    def stops(self):
        audit = self.conn.execute("SELECT actor, target, before, after FROM audit WHERE action='account_stop'").fetchall()
        alert = self.conn.execute("SELECT target FROM alerts WHERE type='account_stopped'").fetchall()
        return audit, alert

    def test_audit_and_alert_at_1900_not_2000(self):
        self.renew("p1-d1", self.lid, self.quota(1850))
        self.assertEqual(self.stops(), ([], []))
        self.renew("p1-d1", self.lid, self.quota(1950))     # 过了 1900，还没到 2000
        audit, alert = self.stops()
        self.assertEqual([(a, t) for a, t, _b, _f in audit], [("p1", "a1")])
        self.assertEqual((json.loads(audit[0][2])["used"], json.loads(audit[0][3])["used"]), (1850, 1950))
        self.assertEqual(alert, [("a1",)])
        self.renew("p1-d1", self.lid, self.quota(2050))     # 再过 2000 不重复记
        audit, alert = self.stops()
        self.assertEqual((len(audit), len(alert)), (1, 1))


class AlertStopAt1900Test(S.PoolCase):
    def setUp(self):
        super().setUp()
        self.cfg = config.load(overrides={"data_dir": self.tmp})
        self.app = http_app.App(self.cfg, self.key, clock=self.clock.now, services={"alert_sender": lambda t: None})
        config.set_value(self.conn, "pool_switch_at", 1900.0)
        config.set_value(self.conn, "pool_stop_at", 2000.0)
        now = self.clock.now()
        for i in range(4):
            db.upsert_account(self.conn, self.key, "ok%d" % i, "好号%d" % i, "T", now=now)
            db.update_account_usage(self.conn, "ok%d" % i, used=100, quota_limit=10000, overage=0,
                                    reset_day=None, read_at=now)

    def stop_rows(self):
        return self.conn.execute("SELECT target FROM alerts WHERE type=?", (alerts.ACCOUNT_STOP,)).fetchall()

    def test_alert_check_stops_at_1900(self):
        db.update_account_usage(self.conn, "ok0", used=1850, quota_limit=10000, overage=0, reset_day=None,
                                read_at=self.clock.now())
        alerts.check_alerts(self.conn, self.app, self.clock.now())
        self.assertEqual(self.stop_rows(), [])
        db.update_account_usage(self.conn, "ok0", used=1950, quota_limit=10000, overage=0, reset_day=None,
                                read_at=self.clock.now())
        alerts.check_alerts(self.conn, self.app, self.clock.now())
        self.assertEqual(self.stop_rows(), [("ok0",)])
        cond = alerts._conditions(self.conn, self.cfg, self.clock.now())[(alerts.ACCOUNT_STOP, "ok0")]
        self.assertEqual(cond.item["stop_at"], 1900.0)
        self.assertIn("到停借线 1900", cond)


class StopAtStaysHardCapTest(RenewStopAt1900Test):
    """stop_at 是硬上限，能不能借看 switch_at：账号页和租约里的 stop_at 仍是 2000。"""

    def test_lend_json_and_lease_keep_hard_cap(self):
        from poolsvc import alerts as alerts_mod, routes_web_a
        self.renew("p1-d1", self.lid, self.quota(1950))
        sc = alerts_mod.sched_cfg(self.conn, self.cfg)
        out = routes_web_a._lend_json(self.conn, scheduler._account(self.conn, "a1"), "", sc, self.clock.now())
        self.assertEqual((out["lendable"], out["block_reason"], out["switch_at"], out["stop_at"]),
                         (False, scheduler.WHY_STOP, 1900.0, 2000.0))
        st, js = self.renew("p1-d1", self.lid, self.quota(1950))
        self.assertEqual((st, js["lease"]["switch_at"], js["lease"]["stop_at"]), (200, 1900.0, 2000.0))


if __name__ == "__main__":
    unittest.main()
