"""设备令牌模式的开关（FR-0、A0、R3）和「全 central 时接口不变」（AC-4）。"""
import unittest

import _support  # noqa: F401  整进程防护
import _device_mode_support as D
from poolsvc import alerts, config, db, token_mode


class ConfigTest(D.DeviceCase):
    def setUp(self):
        super().setUp()
        self.person("adm", devices=("d1",), role="admin")

    def put(self, changes):
        return self.call("adm-d1", "PUT", "/api/v1/admin/config", {"changes": changes})

    def test_read_write_three_keys(self):
        st, js = self.call("adm-d1", "GET", "/api/v1/admin/config")
        by = {i["key"]: i for i in js["items"]}
        self.assertEqual({k: (by[k]["value"], by[k]["writable"]) for k in
                          ("token_mode", "device_fail_devices", "device_fail_window_secs")},
                         {"token_mode": ("central", True), "device_fail_devices": (2, True),
                          "device_fail_window_secs": (3600, True)})
        st, js = self.put({"token_mode": "device", "device_fail_devices": 3, "device_fail_window_secs": 600})
        self.assertEqual(st, 200)
        self.assertEqual(config.get(self.conn, self.cfg, "token_mode"), "device")
        self.assertEqual(config.get(self.conn, self.cfg, "device_fail_devices"), 3)
        self.assertEqual(config.get(self.conn, self.cfg, "device_fail_window_secs"), 600)

    def test_bad_mode_is_400_even_with_other_bad_items(self):
        for changes in ({"token_mode": "x"}, {"token_mode": 1}, {"token_mode": "x", "pool_max_users": 0},
                        {"pool_max_users": 0, "token_mode": None}):
            st, js = self.put(changes)
            self.assertEqual((st, js["code"]), (400, "invalid_request"), changes)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM config").fetchone()[0], 0)

    def test_bad_n_w_is_422(self):
        for changes in ({"device_fail_devices": 0}, {"device_fail_devices": 1.5}, {"device_fail_window_secs": 59},
                        {"device_fail_window_secs": "600"}):
            st, js = self.put(changes)
            self.assertEqual((st, js["code"]), (422, "invalid_config"), changes)

    def test_global_change_audits_each_following_account(self):
        a = self.account("a", mode=None)
        b = self.account("b", mode=None)
        self.account("c", mode="central")
        self.put({"token_mode": "device"})
        rows = self.audits("account_token_mode")
        self.assertEqual(sorted(r[0] for r in rows), sorted([a, b]))
        self.assertTrue(all(r[1] == {"override": None, "effective": "central"} and
                            r[2] == {"override": None, "effective": "device", "via": "global"} for r in rows))
        self.assertTrue(token_mode.is_device(self.conn, self.cfg, a))
        self.put({"token_mode": "central"})
        self.assertEqual(len(self.audits("account_token_mode")), 4)

    def test_account_override_endpoint(self):
        aid = self.account("a", mode=None)
        path = "/api/v1/admin/accounts/%s/token-mode" % aid
        st, js = self.call("adm-d1", "POST", path, {"mode": "device"})
        self.assertEqual((st, js), (200, {"account_id": aid, "token_mode": "device", "effective": "device"}))
        st, js = self.call("adm-d1", "POST", path, {"mode": "follow"})
        self.assertEqual(js["effective"], "central")
        self.assertEqual([r[2]["via"] for r in self.audits("account_token_mode")], ["account", "account"])
        self.assertEqual(self.call("adm-d1", "POST", path, {"mode": "bad"})[0], 400)
        self.assertEqual(self.call("adm-d1", "POST", "/api/v1/admin/accounts/nope/token-mode",
                                   {"mode": "device"})[0], 404)


class LendableTest(D.DeviceCase):
    """R3：device 号库里访问令牌已过期也算可借；central 仍是 token_refreshing。"""

    def setUp(self):
        super().setUp()
        self.person("adm", devices=("d1",), role="admin")
        self.aid = self.account("a", mode=None, expires_at=self.clock.now() - 10)

    def counts(self):
        st, ov = self.call("adm-d1", "GET", "/api/v1/web/overview")
        st, acc = self.call("adm-d1", "GET", "/api/v1/web/accounts")
        item = acc["items"][0]
        return (ov["available_accounts"], ov["regions"][0]["available_slots"],
                alerts.pool_counts(self.conn, self.cfg, self.clock.now())["available"],
                alerts.alert_pool_counts(self.conn, self.cfg, self.clock.now())[0], item["lendable"], item["why"])

    def test_central_is_token_refreshing(self):
        self.assertEqual(self.counts(), (0, 0, 0, 0, False, "token_refreshing"))

    def test_global_device_via_config_put(self):
        self.call("adm-d1", "PUT", "/api/v1/admin/config", {"changes": {"token_mode": "device"}})
        self.assertEqual(self.counts(), (1, 1, 1, 1, True, None))
        st, acc = self.call("adm-d1", "GET", "/api/v1/web/accounts")
        self.assertEqual((acc["items"][0]["token_mode"], acc["items"][0]["token_mode_effective"]), (None, "device"))


class StartupConfigTest(D.DeviceCase):
    OVERRIDES = {"token_mode": "device"}

    def test_global_device_via_startup_config(self):
        self.person("adm", devices=("d1",), role="admin")
        self.account("a", mode=None, expires_at=self.clock.now() - 10)
        st, ov = self.call("adm-d1", "GET", "/api/v1/web/overview")
        self.assertEqual(ov["available_accounts"], 1)
        st, acc = self.call("adm-d1", "GET", "/api/v1/web/accounts")
        self.assertTrue(acc["items"][0]["lendable"])


class AllCentralUnchangedTest(D.DeviceCase):
    """AC-4：全 central 时设备接口的响应键集合和基线一样，admin/config 只多三项。"""

    def setUp(self):
        super().setUp()
        self.person("p1", devices=("d1",))
        self.person("adm", devices=("d1",), role="admin")

    def test_device_responses_keys(self):
        st, js = self.acquire("p1-d1")
        self.assertEqual((st, js["code"], js["details"]), (409, "no_available_account", {}))
        self.account("a", mode=None)
        self.account("b", mode=None)
        st, js = self.acquire("p1-d1")
        self.assertEqual(set(js), {"lease", "credential", "reading_stale"})
        self.assertEqual(js["credential"]["kind"], "short")
        lid = js["lease"]["lease_id"]
        st, js = self.renew("p1-d1", lid, credential_version=0)
        self.assertEqual(set(js), {"action", "reason", "lease", "server_time", "credential"})
        st, js = self.call("p1-d1", "GET", "/api/v1/device/status?lease_id=" + lid, headers=D.CAPS)
        self.assertEqual(js, {"status": "ok"})
        st, js = self.call("p1-d1", "GET", "/api/v1/device/status", headers=D.CAPS)
        self.assertEqual(js, {"status": "ok"})
        st, js = self.switch("p1-d1", lid)
        self.assertEqual(set(js), {"lease", "credential", "reading_stale", "previous_lease_id"})
        st, js = self.call("p1-d1", "POST", "/api/v1/leases/%s/release" % js["lease"]["lease_id"])
        self.assertEqual(js, {"released": True})
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM full_grants").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM device_logins").fetchone()[0], 0)

    def test_config_only_three_more_keys(self):
        from poolsvc import routes_admin
        st, js = self.call("adm-d1", "GET", "/api/v1/admin/config")
        new = {i["key"] for i in js["items"]} - set(routes_admin.WRITABLE[:-3]) - set(routes_admin.READONLY)
        self.assertEqual(new, {"token_mode", "device_fail_devices", "device_fail_window_secs"})


if __name__ == "__main__":
    unittest.main()
