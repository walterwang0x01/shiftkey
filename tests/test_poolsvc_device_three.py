"""设备三项：卸载自我吊销（/device/leave）、接入时间字段、设备名随主机名更新和管理员手动改名。"""
import io
import json
import unittest
import urllib.parse

import _support  # noqa: F401  整进程防护
import test_poolsvc_admin as A
from poolsvc import auth, db, http_app, routes_device_self, routes_usage, routes_web_b

HOST = "X-Device-Hostname"


class ThreeCase(A.AdminCase):
    def setUp(self):
        super().setUp()
        routes_device_self.register(self.app)
        routes_usage.register(self.app)
        routes_web_b.register(self.app)
        self.web = auth.create_web_session(self.conn, "adm1", now=self.clock.now(), ttl=10 * 365 * 86400)
        self.conn.execute("UPDATE devices SET name='old-name' WHERE id='u1-d1'")

    def call_h(self, dev, method, path, body=None, host=None):
        raw = b"" if body is None else json.dumps(body).encode()
        headers = {"Authorization": "Bearer " + self.tokens[dev]}
        if host is not None:
            headers[HOST] = host
        resp = self.app.handle(method, path, headers, len(raw), io.BytesIO(raw))
        return resp.status, json.loads(resp.body)

    def name(self, dev="u1-d1"):
        return self.conn.execute("SELECT name FROM devices WHERE id=?", (dev,)).fetchone()[0]

    def renames(self):
        return [(json.loads(b), json.loads(a)) for b, a in self.conn.execute(
            "SELECT before, after FROM audit WHERE action='device_rename' ORDER BY id")]

    def renew(self, dev="u1-d1", host=None):
        lid = self.borrow(dev)
        return self.call_h(dev, "POST", "/api/v1/leases/%s/renew" % lid, {"quota": None}, host=host)


class LeaveTest(ThreeCase):
    def test_leave_revokes_device_and_ends_lease_with_audit(self):
        lid = self.borrow("u1-d1")
        st, js = self.call_h("u1-d1", "POST", "/api/v1/device/leave")
        self.assertEqual((st, js["revoked_leases"]), (200, 1))
        row = self.conn.execute("SELECT revoked, revoked_at, revoked_by FROM devices WHERE id='u1-d1'").fetchone()
        self.assertEqual(row, (1, self.clock.now(), "u1"))
        self.assertIsNotNone(self.conn.execute("SELECT revoked_at FROM leases WHERE id=?", (lid,)).fetchone()[0])
        a = self.conn.execute("SELECT actor, target, before, after FROM audit WHERE action='device_revoke'").fetchall()
        self.assertEqual(len(a), 1)
        self.assertEqual((a[0][0], a[0][1]), ("u1", "u1-d1"))
        self.assertEqual(json.loads(a[0][3])["by"], "device_self_uninstall")

    def test_other_device_of_same_person_is_untouched(self):
        self.call_h("u1-d1", "POST", "/api/v1/device/leave")
        self.assertEqual(self.conn.execute("SELECT revoked FROM devices WHERE id='u1-d2'").fetchone()[0], 0)

    def test_leave_twice_second_is_device_revoked_401(self):
        self.call_h("u1-d1", "POST", "/api/v1/device/leave")
        st, js = self.call_h("u1-d1", "POST", "/api/v1/device/leave")
        self.assertEqual((st, js["code"]), (401, "device_revoked"))

    def test_leave_needs_a_device_token(self):
        raw = b""
        resp = self.app.handle("POST", "/api/v1/device/leave", {}, 0, io.BytesIO(raw))
        self.assertEqual(resp.status, 401)
        self.assertEqual(self.audits("device_revoke"), [])


class JoinedAtTest(ThreeCase):
    def test_admin_devices_and_web_people_carry_joined_at(self):
        self.conn.execute("UPDATE devices SET created_at=1766303580 WHERE id='u1-d1'")
        st, js, _ = self.call("adm1-d1", "GET", "/api/v1/admin/devices?person_id=u1")
        item = [i for i in js["items"] if i["device_id"] == "u1-d1"][0]
        self.assertEqual(item["joined_at"], "2025-12-21T07:53:00Z")
        resp = self.app.handle("GET", "/api/v1/web/people", {"Cookie": "%s=%s" % (auth.SESSION_COOKIE, self.web)}, 0, io.BytesIO(b""))
        people = {p["person_id"]: p for p in json.loads(resp.body)["items"]}
        dev = [d for d in people["u1"]["devices"] if d["device_id"] == "u1-d1"][0]
        self.assertEqual(dev["joined_at"], "2025-12-21T07:53:00Z")


class HostnameTest(ThreeCase):
    def test_renew_with_new_hostname_renames_and_audits_old_to_new(self):
        st, _ = self.renew(host="new-host")
        self.assertEqual(st, 200)
        self.assertEqual(self.name(), "new-host")
        self.assertEqual(self.renames(), [({"name": "old-name"}, {"name": "new-host", "by": "hostname"})])
        self.assertEqual(self.conn.execute("SELECT id FROM devices WHERE name='new-host'").fetchone()[0], "u1-d1")

    def test_same_hostname_writes_no_audit(self):
        self.renew(host="old-name")
        self.assertEqual(self.renames(), [])

    def test_old_client_without_hostname_changes_nothing(self):
        self.renew(host=None)
        self.assertEqual((self.name(), self.renames()), ("old-name", []))

    def test_acquire_and_usage_report_also_sync(self):
        st, _ = self.call_h("u1-d1", "POST", "/api/v1/leases/acquire", {}, host="from-acquire")
        self.assertEqual((st, self.name()), (200, "from-acquire"))
        now = self.clock.now()
        iso = http_app.rfc3339
        report = {"report_id": "r1", "period_start": iso(now - 600), "period_end": iso(now - 300),
                  "items": [{"account_id": "acc1", "start_at": iso(now - 600), "end_at": iso(now - 300),
                             "credit": 1.0, "turns": 1}]}
        st, js = self.call_h("u1-d1", "POST", "/api/v1/usage/report", report, host="from-report")
        self.assertEqual((st, self.name()), (200, "from-report"), js)

    def test_rejected_usage_report_does_not_rename(self):
        st, _ = self.call_h("u1-d1", "POST", "/api/v1/usage/report", {"report_id": "bad"}, host="from-bad")
        self.assertEqual(st, 400)
        self.assertEqual(self.name(), "old-name")

    def test_percent_encoded_chinese_hostname(self):
        self.renew(host=urllib.parse.quote("张三的电脑", safe=""))
        self.assertEqual(self.name(), "张三的电脑")

    def test_bad_hostnames_are_ignored(self):
        for bad in ("x" * 65, "%00abc", "%ff%fe", "   ", "a%0Ab"):
            self.renew(host=bad)
            self.assertEqual(self.name(), "old-name", bad)

    def test_manual_rename_is_not_overwritten_by_hostname(self):
        st, js, _ = self.call("adm1-d1", "POST", "/api/v1/admin/devices/u1-d1/rename", {"name": "财务小王"})
        self.assertEqual((st, js["name"]), (200, "财务小王"))
        self.renew(host="another-host")
        self.assertEqual(self.name(), "财务小王")
        a = self.renames()
        self.assertEqual(a, [({"name": "old-name"}, {"name": "财务小王", "by": "admin"})])

    def test_rename_admin_only_and_validates(self):
        for dev in ("view1-d1", "u1-d1"):
            st, js, _ = self.call(dev, "POST", "/api/v1/admin/devices/u1-d2/rename", {"name": "x"})
            self.assertEqual((st, js["code"]), (403, "forbidden"))
        for bad in ({"name": ""}, {"name": "a" * 65}, {"name": "a\nb"}, {"name": 5}, {}):
            st, _, _ = self.call("adm1-d1", "POST", "/api/v1/admin/devices/u1-d2/rename", bad)
            self.assertEqual(st, 400, bad)
        st, _, _ = self.call("adm1-d1", "POST", "/api/v1/admin/devices/nope/rename", {"name": "x"})
        self.assertEqual(st, 404)
        self.assertEqual(self.renames(), [])


if __name__ == "__main__":
    unittest.main()
