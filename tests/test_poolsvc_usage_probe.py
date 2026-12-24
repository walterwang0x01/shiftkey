"""号池服务：按设备存最近一次 usage_probe（续租带上来），人员和设备页的接口把它给出去。"""
import io
import json
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
import test_poolsvc_lease as L
import test_poolsvc_web_people as P
from poolsvc import auth, db, http_app, routes_web_b

PROBE = {"v": 1, "home": "/root", "user": "root", "v2_db": False, "v3_dir": True, "sessions": 3, "rows": 5,
         "v2_turns": 0, "dropped": 2, "last_turn_at": "2027-01-15T08:02:00Z", "error": ""}


class StoreTest(L.LeaseCase):
    def setUp(self):
        super().setUp()
        self.person("p1")
        self.account("a1")
        st, js = self.acquire("p1-d1")
        self.assertEqual(st, 200)
        self.lid = js["lease"]["lease_id"]

    def stored(self):
        return self.conn.execute("SELECT usage_probe, usage_probe_at FROM devices WHERE id='p1-d1'").fetchone()

    def test_renew_stores_the_probe_per_device(self):
        st, _ = self.renew("p1-d1", self.lid, self.quota(10), usage_probe=PROBE)
        self.assertEqual(st, 200)
        raw, at = self.stored()
        self.assertEqual(json.loads(raw), PROBE)
        self.assertEqual(at, self.clock.now())

    def test_old_client_without_the_field_still_renews_and_nothing_is_stored(self):
        st, _ = self.renew("p1-d1", self.lid, self.quota(10))
        self.assertEqual(st, 200)
        self.assertEqual(self.stored(), (None, None))

    def test_a_later_renew_without_the_field_keeps_the_last_probe(self):
        self.renew("p1-d1", self.lid, self.quota(10), usage_probe=PROBE)
        self.renew("p1-d1", self.lid, self.quota(10))
        self.assertEqual(json.loads(self.stored()[0]), PROBE)

    def test_junk_probe_never_fails_the_renew_and_unknown_or_long_values_are_dropped(self):
        st, _ = self.renew("p1-d1", self.lid, self.quota(10), usage_probe="not an object")
        self.assertEqual(st, 200)
        self.assertEqual(self.stored(), (None, None))
        bad = dict(PROBE, sessions="many", home="x" * 5000, error="Bad Type\nwith text", access_token="ACCESS-SECRET",
                   extra={"a": 1})
        st, _ = self.renew("p1-d1", self.lid, self.quota(10), usage_probe=bad)
        self.assertEqual(st, 200)
        raw = self.stored()[0]
        got = json.loads(raw)
        self.assertNotIn("ACCESS-SECRET", raw)
        self.assertNotIn("extra", got)
        self.assertNotIn("access_token", got)
        self.assertEqual(got["sessions"], 0)             # 类型不对的数字当 0
        self.assertLessEqual(len(got["home"]), 200)
        self.assertEqual(got["error"], "")               # 不是类型名的错误当没有


class PeopleViewTest(P.WebCase):
    def setUp(self):
        super().setUp()
        self.conn.execute("UPDATE devices SET usage_probe=?, usage_probe_at=? WHERE id='dev-pa'",
                          (json.dumps(PROBE), self.clock.now() - 30))
        db.add_device(self.conn, "dev-old", "pu", "tok-old", now=self.clock.now())

    def devices(self):
        _, d, _ = self.get("/api/v1/web/people")
        return {x["device_id"]: x for p in d["items"] for x in p["devices"]}

    def test_people_api_gives_probe_for_new_clients_and_none_for_old(self):
        dev = self.devices()
        self.assertEqual(dev["dev-pa"]["usage_probe"]["sessions"], 3)
        self.assertEqual(dev["dev-pa"]["usage_probe"]["home"], "/root")
        self.assertEqual(dev["dev-pa"]["usage_probe"]["at"], http_app.rfc3339(self.clock.now() - 30))
        self.assertIsNone(dev["dev-old"]["usage_probe"])

    def test_first_lease_at_is_the_devices_earliest_lease_or_none(self):
        self.assertIsNone(self.devices()["dev-pa"]["first_lease_at"])
        self.add_account("acc1", "号一")
        for lid, at in ((1, 2000.0), (2, 1000.0)):
            self.conn.execute("INSERT INTO leases(id, account_id, person_id, expires_at, created_at, device_id) VALUES (?,?,?,?,?,?)",
                              (lid, "acc1", "pa", 9e9, at, "dev-pa"))
        self.assertEqual(self.devices()["dev-pa"]["first_lease_at"], http_app.rfc3339(1000.0))


if __name__ == "__main__":
    unittest.main()
