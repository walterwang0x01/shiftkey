"""D：一起换号（轻量版）。同一个号上的设备换号时先试「偏好目标号」，不合格就丢掉按原办法挑。"""
import unittest

import _support  # noqa: F401  整进程防护
import test_poolsvc_scheduler as T
from poolsvc import db
from poolsvc import scheduler as sch


class HandoffTest(T.Base):
    def setUp(self):
        super().setUp()
        self.add_acct("A", 9000)
        self.add_people("p1", "p2", "p3")
        self.leases = [self.acquire(p, device_id="d-" + p).lease["lease_id"] for p in ("p1", "p2", "p3")]
        self.add_acct("B", 100)
        self.add_acct("C", 50)

    def acquire(self, person, **kw):
        return sch.acquire(self.conn, person, {"pool_spread": 0}, now=self.clock.now(), **kw)

    def switch(self, i):
        p = ("p1", "p2", "p3")[i]
        return sch.switch(self.conn, self.leases[i], p, {"pool_spread": 0}, now=self.clock.now(), device_id="d-" + p)

    def test_later_devices_go_to_the_same_target(self):
        self.assertEqual(self.switch(0).account_id, "C")
        self.set_used("C", 200)            # 现在按原办法会挑 B
        self.clock.advance(60)
        self.assertEqual(self.switch(1).account_id, "C")
        self.assertEqual(self.switch(2).account_id, "C")

    def test_target_at_stop_line_is_dropped_and_normal_pick_used(self):
        self.assertEqual(self.switch(0).account_id, "C")
        self.set_used("C", 10000)
        self.assertEqual(self.switch(1).account_id, "B")
        row = self.conn.execute("SELECT target_account FROM handoffs WHERE account_id='A'").fetchone()
        self.assertEqual(row[0], "B")      # 丢掉后按新挑的记下

    def test_target_full_is_dropped(self):
        self.assertEqual(self.switch(0).account_id, "C")
        self.add_people("q1", "q2")
        for q in ("q1", "q2"):
            self.acquire(q, device_id="d-" + q)        # 把 C 占满（3 台）
        self.assertEqual(sch.holder_count(self.conn, "C", sch.resolve_cfg(), now=self.clock.now()), 3)
        self.assertEqual(self.switch(1).account_id, "B")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0], 0)    # 不告警

    def test_expires_after_30_minutes(self):
        self.assertEqual(self.switch(0).account_id, "C")
        self.set_used("C", 200)
        self.clock.advance(sch.HANDOFF_SECS + 1)
        self.assertEqual(self.switch(1).account_id, "B")

    def test_no_place_is_reserved(self):
        self.switch(0)
        self.assertEqual(sch.holder_count(self.conn, "C", sch.resolve_cfg(), now=self.clock.now()), 1)
        self.assertEqual(db.slots_of(self.conn, "C")[0]["used"], 50)


if __name__ == "__main__":
    unittest.main()
