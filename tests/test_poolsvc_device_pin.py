"""指定设备借号：管理员给设备指定一个号（优先 / 只借这个），号可以标成「专用」（只借给指定了它的设备）。
停借线、名额、需重新登录这些规则照旧，指定也绕不过去。"""
import json
import unittest

import _support  # noqa: F401  整进程防护
import test_poolsvc_lease as TL
from poolsvc import config, db, routes_accounts, routes_admin, scheduler

PIN = "/api/v1/admin/devices/%s/pin"
DEDICATED = "/api/v1/admin/accounts/%s/dedicated"


class PinCase(TL.LeaseCase):
    def setUp(self):
        super().setUp()
        routes_admin.register(self.app)
        routes_accounts.register(self.app)
        self.person("adm", role="admin")
        self.person("view", role="viewer")
        self.person("p1", devices=("d1", "d2"))
        self.account("a1", used=0)          # 默认排序先挑 a1（已用最少）
        self.account("a2", used=3000)

    def pin(self, dev, account_id, mode="prefer", who="adm-d1"):
        return self.call(who, "PUT", PIN % dev, {"account_id": account_id, "mode": mode})

    def dedicate(self, aid, on=True, who="adm-d1"):
        return self.call(who, "POST", DEDICATED % aid, {"dedicated": on})

    def got(self, dev):
        st, js = self.acquire(dev)
        return (st, js["lease"]["account_id"] if st == 200 else js["code"])

    def set_used(self, aid, used):
        db.update_account_usage(self.conn, aid, used=used, quota_limit=10000, overage=0, reset_day=None,
                                read_at=self.clock.now())

    def audits(self, action):
        return self.conn.execute("SELECT actor, target, after FROM audit WHERE action=? ORDER BY id", (action,)).fetchall()


class PinApiDataTest(PinCase):
    def test_people_and_accounts_data_carry_pin_and_dedicated(self):
        from poolsvc import routes_web_a, routes_web_b
        routes_web_a.register(self.app)
        routes_web_b.register(self.app)
        self.pin("p1-d1", "a2", "only")
        self.dedicate("a2")
        st, js = self.call("adm-d1", "GET", "/api/v1/web/people")
        devs = {d["device_id"]: d for p in js["items"] for d in p["devices"]}
        self.assertEqual(devs["p1-d1"]["pin"], {"account_id": "a2", "alias": "别名-a2", "mode": "only"})
        self.assertIsNone(devs["p1-d2"]["pin"])
        st, js = self.call("adm-d1", "GET", "/api/v1/web/accounts")
        self.assertEqual({a["account_id"]: a["dedicated"] for a in js["items"]}, {"a1": False, "a2": True})


class PinRouteTest(PinCase):
    def test_admin_sets_and_clears_pin_with_audit(self):
        st, js = self.pin("p1-d1", "a2", "only")
        self.assertEqual((st, js), (200, {"device_id": "p1-d1", "pin": {"account_id": "a2", "alias": "别名-a2", "mode": "only"}}))
        self.assertEqual(db.device_pin(self.conn, "p1-d1"), ("a2", "only"))
        st, js = self.call("adm-d1", "PUT", PIN % "p1-d1", {"account_id": None})
        self.assertEqual((st, js), (200, {"device_id": "p1-d1", "pin": None}))
        self.assertIsNone(db.device_pin(self.conn, "p1-d1"))
        rows = self.audits("device_pin_set")
        self.assertEqual([(r[0], r[1]) for r in rows], [("adm", "p1-d1"), ("adm", "p1-d1")])
        self.assertEqual(json.loads(rows[0][2]), {"account_id": "a2", "mode": "only"})
        self.assertEqual(json.loads(rows[1][2]), {"account_id": None, "mode": None})

    def test_bad_input_is_refused(self):
        for body, code in (({"account_id": "a2", "mode": "always"}, 400), ({"account_id": 7}, 400),
                           ({"account_id": "nope"}, 404)):
            st, js = self.call("adm-d1", "PUT", PIN % "p1-d1", body)
            self.assertEqual(st, code, body)
        st, js = self.pin("nope-dev", "a2")
        self.assertEqual((st, js["code"]), (404, "not_found"))
        db.wipe_account_token(self.conn, "a2", now=self.clock.now())         # 已移出的号不能指定
        st, js = self.pin("p1-d1", "a2")
        self.assertEqual((st, js["code"]), (409, "account_removed"))
        self.assertIsNone(db.device_pin(self.conn, "p1-d1"))

    def test_default_mode_is_prefer(self):
        st, js = self.call("adm-d1", "PUT", PIN % "p1-d1", {"account_id": "a2"})
        self.assertEqual((st, js["pin"]["mode"]), (200, "prefer"))

    def test_viewer_and_member_are_refused(self):
        for who in ("view-d1", "p1-d2"):
            st, js = self.pin("p1-d1", "a2", who=who)
            self.assertEqual((st, js["code"]), (403, "forbidden"))
            st, js = self.dedicate("a2", who=who)
            self.assertEqual((st, js["code"]), (403, "forbidden"))
        self.assertIsNone(db.device_pin(self.conn, "p1-d1"))
        self.assertFalse(db.account_dedicated(self.conn, "a2"))

    def test_dedicated_toggle_with_audit(self):
        st, js = self.dedicate("a2")
        self.assertEqual((st, js), (200, {"account_id": "a2", "dedicated": True}))
        self.assertTrue(db.account_dedicated(self.conn, "a2"))
        self.dedicate("a2", False)
        self.assertFalse(db.account_dedicated(self.conn, "a2"))
        self.assertEqual([json.loads(r[2]) for r in self.audits("account_dedicated")],
                         [{"dedicated": True}, {"dedicated": False}])
        st, js = self.call("adm-d1", "POST", DEDICATED % "a2", {"dedicated": "yes"})
        self.assertEqual(st, 400)


class PinBorrowTest(PinCase):
    def test_prefer_gets_pinned_account_first(self):
        self.assertEqual(self.got("p1-d2"), (200, "a1"))       # 没指定：照常先挑 a1
        self.pin("p1-d1", "a2")
        self.assertEqual(self.got("p1-d1"), (200, "a2"))

    def test_prefer_falls_back_when_pinned_cannot_lend(self):
        self.pin("p1-d1", "a2")
        self.set_used("a2", 9990)                               # 过了借出线
        self.assertEqual(self.got("p1-d1"), (200, "a1"))

    def test_prefer_respects_device_limit(self):
        config.set_value(self.conn, "pool_max_users", 1)
        self.assertEqual(self.got("p1-d2"), (200, "a1"))
        self.pin("p1-d1", "a1")                                 # a1 名额满了
        self.assertEqual(self.got("p1-d1"), (200, "a2"))

    def test_only_mode_never_borrows_another_account(self):
        self.pin("p1-d1", "a2", "only")
        self.assertEqual(self.got("p1-d1"), (200, "a2"))
        self.release_all()
        self.set_used("a2", 9990)
        st, js = self.acquire("p1-d1")
        self.assertEqual((st, js["code"]), (409, "no_available_account"))
        self.assertIn("指定", js["message"])

    def test_only_mode_switch_keeps_old_lease_when_pinned_is_the_old_one(self):
        self.pin("p1-d1", "a2", "only")
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        st, js = self.switch("p1-d1", lid, quota=self.quota(9990))
        self.assertEqual((st, js["code"]), (409, "no_available_account"))
        self.assertIsNone(self.conn.execute("SELECT revoked_at FROM leases WHERE id=?", (int(lid),)).fetchone()[0])

    def test_relogin_account_is_not_lent_even_when_pinned(self):
        self.pin("p1-d1", "a2", "only")
        db.set_account_status(self.conn, "a2", "relogin", now=self.clock.now())
        st, js = self.acquire("p1-d1")
        self.assertEqual((st, js["code"]), (409, "no_available_account"))

    def test_renew_moves_device_onto_newly_pinned_account(self):
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        self.pin("p1-d1", "a2")
        st, js = self.renew("p1-d1", lid, self.quota(100))
        self.assertEqual((st, js["action"], js["reason"]), (200, "switch", scheduler.REASON_PIN))
        st, js = self.switch("p1-d1", lid, quota=self.quota(100))
        self.assertEqual((st, js["lease"]["account_id"]), (200, "a2"))
        st, js = self.renew("p1-d1", js["lease"]["lease_id"], self.quota(3000))
        self.assertEqual((st, js["action"]), (200, "keep"))

    def test_renew_keeps_current_when_pinned_cannot_lend(self):
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        self.pin("p1-d1", "a2")
        self.set_used("a2", 9990)
        st, js = self.renew("p1-d1", lid, self.quota(100))
        self.assertEqual((st, js["action"]), (200, "keep"))

    def test_pinned_switch_line_still_switches_in_prefer_mode(self):
        self.pin("p1-d1", "a2")
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        st, js = self.renew("p1-d1", lid, self.quota(9990))
        self.assertEqual((js["action"], js["reason"]), ("switch", scheduler.REASON_QUOTA))
        st, js = self.switch("p1-d1", lid, quota=self.quota(9990))
        self.assertEqual((st, js["lease"]["account_id"]), (200, "a1"))

    def release_all(self):
        self.conn.execute("UPDATE leases SET revoked_at=? WHERE revoked_at IS NULL", (self.clock.now(),))


class DedicatedTest(PinCase):
    def test_dedicated_account_only_goes_to_devices_pinned_to_it(self):
        self.dedicate("a1")
        self.assertEqual(self.got("p1-d2"), (200, "a2"))       # 没指定的设备借不到专用号
        self.release_all()
        self.set_used("a2", 9990)
        st, js = self.acquire("p1-d2")
        self.assertEqual((st, js["code"]), (409, "no_available_account"))
        self.pin("p1-d1", "a1")
        self.assertEqual(self.got("p1-d1"), (200, "a1"))

    def test_dedicated_account_is_skipped_by_handoff_and_cross_region(self):
        for aid in ("a1", "a2"):
            db.update_account_usage(self.conn, aid, used=10, quota_limit=10000, overage=0, reset_day=None,
                                    read_at=self.clock.now(), region="us-east-1")
        self.dedicate("a2")
        cfg = scheduler.resolve_cfg(None)
        cands = scheduler.candidates(self.conn, "p1", cfg, now=self.clock.now(), device_id="p1-d2")
        self.assertEqual(cands, ["a1"])
        cross = scheduler.cross_candidates(self.conn, "p1", cfg, now=self.clock.now(), device_id="p1-d2",
                                           home_region="eu-central-1")
        self.assertEqual([a for a, _r in cross], ["a1"])
        self.assertEqual(scheduler.candidates(self.conn, "p1", cfg, now=self.clock.now(), device_id=None), ["a1"])

    def test_handoff_does_not_override_pin(self):
        config.set_value(self.conn, "pool_spread", 0)
        self.account("a3", used=4000)
        self.pin("p1-d1", "a3")
        lid = self.acquire("p1-d2")[1]["lease"]["lease_id"]                     # d2 在 a1 上
        self.conn.execute("INSERT OR REPLACE INTO handoffs(account_id, target_account, expires_at) VALUES ('a1','a2',?)",
                          (self.clock.now() + 600,))
        self.conn.execute("UPDATE leases SET device_id='p1-d1' WHERE id=?", (int(lid),))
        st, js = self.switch("p1-d1", lid, quota=self.quota(9990))
        self.assertEqual((st, js["lease"]["account_id"]), (200, "a3"))

    def release_all(self):
        self.conn.execute("UPDATE leases SET revoked_at=? WHERE revoked_at IS NULL", (self.clock.now(),))


class PinWebDataTest(unittest.TestCase):
    """人员页数据带 pin、账号页数据带 dedicated；页面有设置入口和中英文文字。"""

    def test_people_and_accounts_pages(self):
        import _poolsvc_web_src as W
        people, accounts = W.page("People"), W.page("Accounts")
        self.assertIn("{ key: 'pin', icon: <PushpinOutlined />, label: t('指定账号', 'Pin account') }", people)
        self.assertIn("'/api/v1/admin/devices/' + encodeURIComponent(pinDev.device_id) + '/pin'", people)
        self.assertIn("pinText(d.pin, lang)", people)
        self.assertIn("{ key: 'dedicated', icon: <LockOutlined />, label: a.dedicated ? t('取消专用', 'Turn off dedicated') : t('设为专用', 'Make dedicated') }", accounts)
        self.assertIn("BASE + encodeURIComponent(a.account_id) + '/dedicated'", accounts)
        self.assertIn("a.dedicated && <Tag", accounts)


if __name__ == "__main__":
    unittest.main()
