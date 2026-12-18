"""额度按「账号 + 区域」（槽）记：读数写到设备所在区域的槽，换号、挑号按槽读。服务端不替设备挑区域。"""
import unittest

import _support  # noqa: F401  整进程防护
import test_poolsvc_lease as L
from poolsvc import db

US, EU = "us-east-1", "eu-central-1"


class SlotCase(L.LeaseCase):
    def setUp(self):
        super().setUp()
        self.person("p1")
        self.person("p2")

    def slot(self, aid, region, used):
        db.update_account_usage(self.conn, aid, used=used, quota_limit=10000, overage=0, reset_day=None,
                                read_at=self.clock.now(), region=region)

    def slots(self, aid):
        return [(s["region"], s["used"]) for s in db.slots_of(self.conn, aid)]

    def lease_region(self, lid):
        return self.conn.execute("SELECT region FROM leases WHERE id=?", (int(lid),)).fetchone()[0]


class ReadingTest(SlotCase):
    def test_region_b_device_keeps_when_region_a_is_full(self):
        """同一号 A 区 9600、B 区 100：B 区设备不换号，A 区设备换号。"""
        self.account("a1")
        self.slot("a1", US, 9600)
        self.slot("a1", EU, 100)
        lid_eu = self.acquire("p1-d1", region=EU)[1]["lease"]["lease_id"]
        st, js = self.renew("p1-d1", lid_eu, self.quota(100, region=EU))
        self.assertEqual((st, js["action"]), (200, "keep"))
        self.account("a2", used=0)                      # 给 A 区设备一个能借的号
        self.slot("a2", US, 0)
        lid_us = self.acquire("p2-d1", region=US)[1]["lease"]["lease_id"]
        self.assertEqual(self.acquire("p2-d1", region=US)[1]["lease"]["account_id"], "a2")
        db.update_account_usage(self.conn, "a2", used=9600, quota_limit=10000, overage=0, reset_day=None,
                                read_at=self.clock.now(), region=US)
        st, js = self.renew("p2-d1", lid_us, self.quota(9600, region=US, limit=10000))
        self.assertEqual(js["action"], "switch")

    def test_first_region_reading_replaces_unknown_slot_not_renames(self):
        self.account("a1", used=50)                     # 老读数：区域未读到
        self.assertEqual(self.slots("a1"), [("", 50.0)])
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        self.renew("p1-d1", lid, self.quota(3000, region=US))
        self.assertEqual(self.slots("a1"), [(US, 3000.0)])
        self.assertEqual(self.lease_region(lid), US)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM used_delta").fetchone()[0], 0)

    def test_old_client_without_region_keeps_working(self):
        self.account("a1", used=10)
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        st, js = self.renew("p1-d1", lid, self.quota(20))
        self.assertEqual((st, js["action"]), (200, "keep"))
        self.assertEqual(self.slots("a1"), [("", 20.0)])

    def test_quota_without_region_uses_lease_region(self):
        self.account("a1")
        self.slot("a1", US, 10)
        lid = self.acquire("p1-d1", region=US)[1]["lease"]["lease_id"]
        self.renew("p1-d1", lid, self.quota(30))
        self.assertEqual(self.slots("a1"), [(US, 30.0)])

    def test_device_moves_region_lease_follows(self):
        self.account("a1")
        self.slot("a1", US, 10)
        lid = self.acquire("p1-d1", region=US)[1]["lease"]["lease_id"]
        self.renew("p1-d1", lid, self.quota(40, region=EU))
        self.assertEqual(self.lease_region(lid), EU)
        self.assertEqual(sorted(self.slots("a1")), [(EU, 40.0), (US, 10.0)])

    def test_bad_region_is_400(self):
        self.account("a1")
        self.assertEqual(self.acquire("p1-d1", region="us east;1")[0], 400)


class PickTest(SlotCase):
    def test_acquire_reads_the_device_region_slot(self):
        self.account("a1")
        self.slot("a1", US, 9990)
        self.slot("a1", EU, 100)
        self.account("a2")
        self.slot("a2", US, 5000)
        self.slot("a2", EU, 5000)
        self.assertEqual(self.acquire("p1-d1", region=US)[1]["lease"]["account_id"], "a2")
        self.assertEqual(self.acquire("p2-d1", region=EU)[1]["lease"]["account_id"], "a1")

    def test_missing_region_slot_ranks_last(self):
        """号上没有设备区域的读数：当读数缺失，排在有读数的号后面。"""
        self.account("a1")
        self.slot("a1", EU, 100)
        self.account("a2")
        self.slot("a2", US, 8000)
        self.assertEqual(self.acquire("p1-d1", region=US)[1]["lease"]["account_id"], "a2")


class UnknownLimitKeepsKnownLimitTest(L.S.PoolCase):
    def test_reading_with_limit_zero_keeps_the_slots_known_limit(self):
        """某次读数没带上限（0 = 未知）：槽里原来的上限保留，停借线不会退回 pool_stop_at。"""
        now = self.clock.now()
        db.upsert_account(self.conn, self.key, "a1", "别名", "{}", now=now)
        db.update_account_usage(self.conn, "a1", used=100, quota_limit=1000, overage=0, reset_day=None,
                                read_at=now, region="us-east-1")
        db.update_account_usage(self.conn, "a1", used=150, quota_limit=0, overage=0, reset_day=None,
                                read_at=now + 1, region="us-east-1")
        self.assertEqual(db.slot_for(self.conn, "a1", "us-east-1")["limit"], 1000)
        self.assertEqual(db.slot_for(self.conn, "a1", "us-east-1")["used"], 150)
        db.update_account_usage(self.conn, "a1", used=160, quota_limit=2000, overage=0, reset_day=None,
                                read_at=now + 2, region="us-east-1")            # 新的正数上限照常更新
        self.assertEqual(db.slot_for(self.conn, "a1", "us-east-1")["limit"], 2000)
        db.update_account_usage(self.conn, "a1", used=1, quota_limit=-5, overage=0, reset_day=None,
                                read_at=now + 3, region="eu-central-1")        # 新槽第一次就没有上限：记 -5 也按未知处理
        self.assertLessEqual(db.slot_for(self.conn, "a1", "eu-central-1")["limit"], 0)


if __name__ == "__main__":
    unittest.main()
