"""设备自动切换设置：池默认值、单台覆盖、续租上报和下发；旧客户端不带设置字段照常续租。真起本机 HTTP 服务。"""
import base64
import http.client
import json
import threading

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from poolsvc import auth, config, db, device_settings, http_app, routes_admin, routes_device_settings, routes_lease, routes_web_a, routes_web_b

DEV = "dev-token-SET-"
OWN = {"mode": "own", "auto_switch": True, "threshold": 90, "amount": 8000, "manual_gate": True}
DEFAULT = {"auto_switch": True, "threshold": 80, "amount": None, "manual_gate": False}


class SettingsCase(S.PoolCase):
    def setUp(self):
        super().setUp()
        self.cfg = config.load(overrides={"data_dir": self.tmp})
        self.app = http_app.App(self.cfg, self.key, clock=self.clock.now)
        for mod in (routes_lease, routes_device_settings, routes_web_a, routes_web_b, routes_admin):
            mod.register(self.app)
        now = self.clock.now()
        self.web = {}
        for pid, role in (("pa", "admin"), ("pv", "viewer"), ("pu", "user")):
            db.add_person(self.conn, pid, "name-" + pid, now=now, role=role)
            self.web[pid] = auth.create_web_session(self.conn, pid, now=now, ttl=86400 * 3)
        db.add_device(self.conn, "dev-a", "pu", DEV + "a", now=now, name="机甲")
        db.add_device(self.conn, "dev-b", "pu", DEV + "b", now=now, name="机乙")
        cred = S.full_cred("acct-1")
        db.upsert_account(self.conn, self.key, "acct-1", "号一", json.dumps(cred), now=now)
        db.update_account_usage(self.conn, "acct-1", used=100.0, quota_limit=10000, overage=0, reset_day=None,
                                read_at=now, region="us-east-1")
        self.srv = http_app.make_server(self.app, "127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def call(self, method, path, body=None, who=None, dev=None):
        h = {}
        if who:
            h["Cookie"] = "pool_session=" + self.web[who]
            h["X-CSRF-Token"] = auth.csrf_for(self.web[who])
        if dev:
            h["Authorization"] = "Bearer " + DEV + dev
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, body=None if body is None else json.dumps(body).encode(), headers=h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r.status, (json.loads(raw) if raw else None)

    def borrow(self, dev):
        st, js = self.call("POST", "/api/v1/leases/acquire", {"region": "us-east-1"}, dev=dev)
        self.assertEqual(st, 200, js)
        return js["lease"]["lease_id"]

    def renew(self, dev, lease_id, **extra):
        body = {"quota": None}
        body.update(extra)
        return self.call("POST", "/api/v1/leases/%s/renew" % lease_id, body, dev=dev)


class DeviceSettingsTest(SettingsCase):
    def test_routes_are_picked_up_by_the_real_startup_loader(self):
        from poolsvc import jobs_runner
        app = http_app.App(self.cfg, self.key, clock=self.clock.now)
        found = jobs_runner.discover(app, jobs_runner.JobRunner(app))
        self.assertIn("routes_device_settings", found)

    def test_old_client_renew_has_no_settings_even_after_default_set(self):
        lid = self.borrow("a")
        st, js = self.renew("a", lid)                     # 池里什么都没设过
        self.assertEqual(st, 200)
        self.assertNotIn("settings", js)

    def test_default_is_sent_until_device_confirms_version(self):
        lid = self.borrow("a")
        self.assertEqual(self.call("PUT", "/api/v1/admin/device-settings/default", DEFAULT, who="pa")[0], 200)
        st, js = self.renew("a", lid)                     # 旧客户端不带任何设置字段，续租照常，仍收到下发
        self.assertEqual(st, 200)
        sent = js["settings"]
        self.assertEqual({k: sent[k] for k in device_settings.KEYS}, DEFAULT)
        self.assertEqual(sent["version"], device_settings.version_of(DEFAULT))
        st, js = self.renew("a", lid, settings_version=sent["version"], device_settings=DEFAULT)
        self.assertNotIn("settings", js)                  # 已拿到最新版，不再重复下发
        item = self.get_item("a")
        self.assertIsNotNone(item["applied_at"])
        self.assertFalse(item["pending"])
        self.assertEqual(item["reported"], DEFAULT)

    def get_item(self, dev):
        st, js = self.call("GET", "/api/v1/admin/device-settings", who="pv")
        self.assertEqual(st, 200)
        return next(i for i in js["items"] if i["device_id"] == "dev-" + dev)

    def test_own_overrides_default_and_back(self):
        lid = self.borrow("a")
        self.call("PUT", "/api/v1/admin/device-settings/default", DEFAULT, who="pa")
        st, _ = self.call("PUT", "/api/v1/admin/devices/dev-a/settings", OWN, who="pa")
        self.assertEqual(st, 200)
        _, js = self.renew("a", lid)
        self.assertEqual(js["settings"]["threshold"], 90)
        self.assertEqual(self.get_item("a")["mode"], "own")
        self.assertEqual(self.get_item("b")["mode"], "default")
        self.assertEqual(self.get_item("b")["settings"]["threshold"], 80)
        self.call("PUT", "/api/v1/admin/devices/dev-a/settings", {"mode": "default"}, who="pa")
        _, js = self.renew("a", lid)
        self.assertEqual(js["settings"]["threshold"], 80)

    def test_validation_and_roles(self):
        bad = [dict(OWN, threshold=9), dict(OWN, threshold=100), dict(OWN, threshold=True), dict(OWN, amount=0),
               dict(OWN, amount=1000001), dict(OWN, auto_switch="yes"), {"mode": "own"}, {"mode": "x"}]
        for body in bad:
            self.assertEqual(self.call("PUT", "/api/v1/admin/devices/dev-a/settings", body, who="pa")[0], 400, body)
        self.assertEqual(self.call("PUT", "/api/v1/admin/device-settings/default", dict(DEFAULT, threshold=5), who="pa")[0], 400)
        self.assertEqual(self.call("PUT", "/api/v1/admin/devices/nope/settings", OWN, who="pa")[0], 404)
        self.assertEqual(self.call("PUT", "/api/v1/admin/devices/dev-a/settings", OWN, who="pv")[0], 403)
        self.assertEqual(self.call("PUT", "/api/v1/admin/device-settings/default", DEFAULT, who="pu")[0], 403)
        self.assertEqual(self.call("GET", "/api/v1/admin/device-settings", who="pu")[0], 403)
        self.assertEqual(self.call("GET", "/api/v1/admin/device-settings", who="pv")[0], 200)

    def test_bad_reported_settings_do_not_break_renew(self):
        lid = self.borrow("a")
        st, js = self.renew("a", lid, device_settings={"threshold": "x"}, settings_version=12345)
        self.assertEqual(st, 200)
        self.assertIsNone(self.get_item("a")["reported"])

    def test_changes_are_audited(self):
        self.call("PUT", "/api/v1/admin/device-settings/default", DEFAULT, who="pa")
        self.call("PUT", "/api/v1/admin/devices/dev-a/settings", OWN, who="pa")
        actions = [a["action"] for a in self.conn_audit()]
        self.assertIn("pool_settings_set", actions)
        self.assertIn("device_settings_set", actions)

    def conn_audit(self):
        from poolsvc import audit
        return audit.query(self.conn)

    def test_people_and_overview_new_fields(self):
        lid = self.borrow("a")
        self.call("PUT", "/api/v1/admin/devices/dev-a/settings", OWN, who="pa")
        st, js = self.call("GET", "/api/v1/web/people", who="pv")
        dev = next(d for p in js["items"] if p["person_id"] == "pu" for d in p["devices"] if d["device_id"] == "dev-a")
        self.assertEqual(dev["lease"]["region"], "us-east-1")
        self.assertEqual(dev["lease"]["alias"], "号一")
        self.assertEqual(dev["settings"]["mode"], "own")
        self.assertEqual(dev["settings"]["threshold"], 90)
        other = next(d for p in js["items"] if p["person_id"] == "pu" for d in p["devices"] if d["device_id"] == "dev-b")
        self.assertIsNone(other["lease"])
        self.assertEqual(other["settings"]["mode"], "default")
        self.assertFalse(other["settings"]["configured"])
        st, ov = self.call("GET", "/api/v1/web/overview", who="pv")
        self.assertEqual(ov["regions"], [{"region": "us-east-1", "available_slots": 1, "total_slots": 1,
                                          "used_sum": 100.0, "limit_sum": 10000.0, "overage_sum": 0.0,
                                          "overage_slots": []}])
        st, ac = self.call("GET", "/api/v1/web/accounts", who="pv")
        slot = ac["items"][0]["slots"][0]
        self.assertIsNone(slot["block_reason"])
        self.assertEqual(slot["max_devices"], 3)

    def test_block_reason_when_over_stop_line(self):
        db.update_account_usage(self.conn, "acct-1", used=10000.0, quota_limit=10000, overage=0, reset_day=None,
                                read_at=self.clock.now(), region="us-east-1")
        _, ac = self.call("GET", "/api/v1/web/accounts", who="pv")
        self.assertEqual(ac["items"][0]["slots"][0]["block_reason"], "stop_line")
        _, ov = self.call("GET", "/api/v1/web/overview", who="pv")
        self.assertEqual(ov["regions"][0]["available_slots"], 0)
