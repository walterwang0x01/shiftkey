"""已吊销设备：吊销时间和人、删除记录（软删除）、审计、用量保留、90 天自动清理、重新接入的替换标记。"""
import io
import json
import unittest

import _support  # noqa: F401  整进程防护
import test_poolsvc_admin as A
import _poolsvc_web_src as W_SRC
from poolsvc import auth, config, db, jobs_device_cleanup, jobs_runner, routes_web_b, servers_db

DAY = 86400


class RevokedCase(A.AdminCase):
    def setUp(self):
        super().setUp()
        routes_web_b.register(self.app)
        self.web = auth.create_web_session(self.conn, "adm1", now=self.clock.now(), ttl=10 * 365 * 86400)

    def web_get(self, path):
        headers = {"Cookie": "%s=%s" % (auth.SESSION_COOKIE, self.web)}
        resp = self.app.handle("GET", path, headers, 0, io.BytesIO(b""))
        return resp.status, json.loads(resp.body)

    def revoke(self, dev="u1-d2"):
        st, js, _ = self.call("adm1-d1", "POST", "/api/v1/admin/devices/%s/revoke" % dev)
        self.assertEqual(st, 200, js)

    def delete(self, dev="u1-d2", who="adm1-d1"):
        return self.call(who, "POST", "/api/v1/admin/devices/%s/delete" % dev)

    def row(self, dev):
        return self.conn.execute("SELECT revoked, revoked_at, revoked_by, deleted_at, deleted_by, name FROM devices "
                                 "WHERE id=?", (dev,)).fetchone()

    def usage(self, dev, person, credit, rid):
        end = self.clock.now() - 60
        self.conn.execute("INSERT INTO usage(report_id, period_start, period_end, person_id, device_id, account_id, "
                          "credit) VALUES (?,?,?,?,?,?,?)", (rid, end - 600, end, person, dev, "acc1", credit))


class RevokeStampTest(RevokedCase):
    def test_revoke_records_time_and_actor(self):
        self.revoke()
        r = self.row("u1-d2")
        self.assertEqual((r[0], r[1], r[2]), (1, self.clock.now(), "adm1"))

    def test_second_revoke_keeps_first_time(self):
        self.revoke()
        self.clock.advance(100)
        self.revoke()
        self.assertEqual(self.row("u1-d2")[1], self.clock.now() - 100)

    def test_person_revoke_records_actor(self):
        st, js, _ = self.call("adm1-d1", "POST", "/api/v1/admin/people/u1/revoke")
        self.assertEqual(st, 200, js)
        self.assertEqual((self.row("u1-d1")[2], self.row("u1-d2")[2]), ("adm1", "adm1"))


class DeleteRouteTest(RevokedCase):
    def test_delete_revoked_device(self):
        self.revoke()
        self.clock.advance(5)
        st, js, _ = self.delete()
        self.assertEqual((st, js["deleted"]), (200, True))
        r = self.row("u1-d2")                          # 行还在，只是标了删除
        self.assertEqual((r[0], r[3], r[4]), (1, self.clock.now(), "adm1"))
        st, js, _ = self.call("adm1-d1", "GET", "/api/v1/admin/devices?include_revoked=true")
        self.assertNotIn("u1-d2", [i["device_id"] for i in js["items"]])
        self.assertIn("u1-d1", [i["device_id"] for i in js["items"]])

    def test_audit_has_who_when_which_name_os(self):
        self.conn.execute("UPDATE devices SET name='笔记本', os='macOS' WHERE id='u1-d2'")
        self.revoke()
        self.delete()
        a = self.conn.execute("SELECT ts, actor, target, before, after FROM audit WHERE action='device_delete'").fetchall()
        self.assertEqual(len(a), 1)
        self.assertEqual((a[0][0], a[0][1], a[0][2]), (self.clock.now(), "adm1", "u1-d2"))
        before = json.loads(a[0][3])
        self.assertEqual((before["name"], before["os"], before["person_id"]), ("笔记本", "macOS", "u1"))
        self.assertEqual(json.loads(a[0][4]), {"by": "manual", "deleted": True})

    def test_cannot_delete_active_device(self):
        st, js, _ = self.delete("u1-d1")
        self.assertEqual((st, js["code"]), (409, "device_not_revoked"))
        self.assertIsNone(self.row("u1-d1")[3])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM audit WHERE action='device_delete'").fetchone()[0], 0)

    def test_only_admin_can_delete(self):
        self.revoke()
        for who in ("view1-d1", "u1-d1"):
            st, js, _ = self.delete(who=who)
            self.assertEqual((st, js["code"]), (403, "forbidden"), who)
        self.assertIsNone(self.row("u1-d2")[3])

    def test_unknown_and_already_deleted_are_404(self):
        st, js, _ = self.delete("nope")
        self.assertEqual((st, js["code"]), (404, "not_found"))
        self.revoke()
        self.assertEqual(self.delete()[0], 200)
        st, js, _ = self.delete()
        self.assertEqual((st, js["code"]), (404, "not_found"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM audit WHERE action='device_delete'").fetchone()[0], 1)

    def test_cannot_delete_server_device(self):
        servers_db.init(self.conn)
        servers_db.ensure_pool_person(self.conn, now=self.clock.now())
        self.conn.execute("INSERT INTO devices(id, person_id, name, os, token_hash, revoked, created_at) "
                          "VALUES ('srv1', 'server-pool', 's', 'linux', 'h', 1, 0)")
        st, js, _ = self.delete("srv1")
        self.assertEqual((st, js["code"]), (409, "invalid_request"))
        self.assertIsNone(self.row("srv1")[3])

    def test_revoked_token_still_rejected_after_delete(self):
        self.revoke()
        self.delete()
        st, js, _ = self.call("u1-d2", "POST", "/api/v1/leases/acquire", {})
        self.assertEqual((st, js["code"]), (401, "device_revoked"))

    def test_revoke_of_deleted_device_is_404(self):
        self.revoke()
        self.delete()
        st, js, _ = self.call("adm1-d1", "POST", "/api/v1/admin/devices/u1-d2/revoke")
        self.assertEqual((st, js["code"]), (404, "not_found"))


class UsageKeptTest(RevokedCase):
    def test_leases_usage_and_links_survive_delete(self):
        lid = self.borrow("u1-d2")
        self.conn.execute("INSERT INTO lease_devices(lease_id, device_id) VALUES (?,?)", (int(lid), "u1-d2"))
        self.usage("u1-d2", "u1", 12.5, "r1")
        self.revoke()
        self.assertEqual(self.delete()[0], 200)      # 外键开着也不报错
        q = self.conn.execute
        self.assertEqual(q("SELECT COUNT(*) FROM leases WHERE device_id='u1-d2'").fetchone()[0], 1)
        self.assertEqual(q("SELECT COUNT(*) FROM lease_devices WHERE device_id='u1-d2'").fetchone()[0], 1)
        self.assertEqual(q("SELECT SUM(credit) FROM usage WHERE device_id='u1-d2'").fetchone()[0], 12.5)

    def test_usage_stays_with_the_person_in_reports(self):
        self.usage("u1-d2", "u1", 12.5, "r1")
        self.usage("u1-d1", "u1", 7.5, "r2")
        self.revoke()
        self.delete()
        st, d = self.web_get("/api/v1/web/reports")
        self.assertEqual(st, 200)
        self.assertEqual({p["person_id"]: p["credit"] for p in d["per_person"]}, {"u1": 20.0})
        by = {x["device_id"]: x for x in d["per_device"]}
        self.assertEqual((by["u1-d2"]["deleted"], by["u1-d2"]["credit"], by["u1-d2"]["name"]), (True, 12.5, by["u1-d2"]["name"]))
        self.assertIsNotNone(by["u1-d2"]["name"])      # 原名还在
        self.assertEqual((by["u1-d1"]["deleted"], by["u1-d1"]["credit"]), (False, 7.5))
        self.assertEqual(d["pool_usage_total"], 20.0)


class WebPeopleTest(RevokedCase):
    def devs(self):
        st, d = self.web_get("/api/v1/web/people")
        self.assertEqual(st, 200)
        return {x["device_id"]: x for p in d["items"] for x in p["devices"]}

    def test_deleted_device_not_listed_revoked_one_has_time_and_name(self):
        self.revoke("u1-d2")
        self.revoke("u1-d1")
        self.delete("u1-d1")
        devs = self.devs()
        self.assertNotIn("u1-d1", devs)
        self.assertEqual((devs["u1-d2"]["revoked"], devs["u1-d2"]["revoked_by"]), (True, "名adm1"))
        self.assertTrue(devs["u1-d2"]["revoked_at"].startswith("2023-"))

    def test_replaced_tag_same_person_same_name(self):
        self.conn.execute("UPDATE devices SET name='ip-1' WHERE id='u1-d1'")
        self.revoke("u1-d1")
        self.clock.advance(60)
        db.add_device(self.conn, "u1-new", "u1", "tok-new", now=self.clock.now(), name="ip-1")
        devs = self.devs()
        self.assertTrue(devs["u1-new"]["replaced_revoked"])
        self.assertEqual(devs["u1-new"]["replaced_revoked_at"], devs["u1-d1"]["revoked_at"])
        self.assertFalse(devs["u1-d1"]["replaced_revoked"])           # 旧的那行自己没有标记

    def test_no_replaced_tag_for_other_name_other_person_or_deleted_old(self):
        self.conn.execute("UPDATE devices SET name='ip-1' WHERE id='u1-d1'")
        self.revoke("u1-d1")
        self.clock.advance(60)
        now = self.clock.now()
        db.add_device(self.conn, "u1-other-name", "u1", "t1", now=now, name="ip-2")
        db.add_device(self.conn, "adm2-same", "adm2", "t2", now=now, name="ip-1")
        self.assertFalse(self.devs()["u1-other-name"]["replaced_revoked"])
        self.assertFalse(self.devs()["adm2-same"]["replaced_revoked"])
        db.add_device(self.conn, "u1-new", "u1", "t3", now=now, name="ip-1")
        self.assertTrue(self.devs()["u1-new"]["replaced_revoked"])
        self.delete("u1-d1")
        self.assertFalse(self.devs()["u1-new"]["replaced_revoked"])


class InstallFailFieldsTest(RevokedCase):
    """装号失败三列由另一条线的迁移加；这里手动加列，看接口把它们带出去、暂停标志按「2 次且 1 小时内」算。"""

    def add_cols(self):
        for col, ddl in (("install_fail_count", "INTEGER NOT NULL DEFAULT 0"), ("install_fail_at", "REAL"),
                         ("install_fail_reason", "TEXT NOT NULL DEFAULT ''")):
            self.conn.execute("ALTER TABLE devices ADD COLUMN %s %s" % (col, ddl))

    def fail(self, count, ago):
        self.conn.execute("UPDATE devices SET install_fail_count=?, install_fail_at=?, install_fail_reason='写入失败' "
                          "WHERE id='u1-d1'", (count, self.clock.now() - ago))

    def web_dev(self):
        st, d = self.web_get("/api/v1/web/people")
        return {x["device_id"]: x for p in d["items"] for x in p["devices"]}["u1-d1"]

    def test_without_columns_no_fields_and_no_error(self):
        self.assertNotIn("install_paused", self.web_dev())
        st, js, _ = self.call("adm1-d1", "GET", "/api/v1/admin/devices")
        self.assertEqual(st, 200)
        self.assertNotIn("install_paused", js["items"][0])

    def test_paused_needs_two_fails_within_one_hour(self):
        self.add_cols()
        for count, ago, paused in ((1, 10, False), (2, 10, True), (3, 3599, True), (2, 3600, False), (0, 10, False)):
            self.fail(count, ago)
            d = self.web_dev()
            self.assertEqual(d["install_paused"], paused, (count, ago))
            self.assertEqual((d["install_fail_count"], d["install_fail_reason"]), (count, "写入失败"))

    def test_admin_device_list_carries_fields_too(self):
        self.add_cols()
        self.fail(2, 60)
        st, js, _ = self.call("adm1-d1", "GET", "/api/v1/admin/devices?person_id=u1")
        by = {i["device_id"]: i for i in js["items"]}
        self.assertTrue(by["u1-d1"]["install_paused"])
        self.assertFalse(by["u1-d2"]["install_paused"])
        self.assertTrue(by["u1-d1"]["install_fail_at"].startswith("2023-"))


class CleanupJobTest(RevokedCase):
    def run_job(self):
        r = jobs_runner.JobRunner(self.app)
        jobs_device_cleanup.register(r)
        self.assertIn("revoked_device_cleanup", r.jobs)
        class Ctx:
            pass
        c = Ctx(); c.app, c.conn, c.now = self.app, self.conn, self.clock.now()
        return jobs_device_cleanup.cleanup(c)

    def test_deletes_at_90_days_not_before(self):
        self.revoke("u1-d2")
        self.clock.advance(90 * DAY - 1)
        self.assertEqual(self.run_job(), {"deleted": []})
        self.clock.advance(1)
        self.assertEqual(self.run_job(), {"deleted": ["u1-d2"]})
        r = self.row("u1-d2")
        self.assertEqual((r[3], r[4]), (self.clock.now(), "system:device_cleanup"))
        a = self.conn.execute("SELECT actor, after FROM audit WHERE action='device_delete'").fetchall()
        self.assertEqual((a[0][0], json.loads(a[0][1])["by"]), ("system:device_cleanup", "auto_cleanup"))

    def test_never_touches_active_devices(self):
        self.clock.advance(400 * DAY)
        self.assertEqual(self.run_job(), {"deleted": []})
        self.assertIsNone(self.row("u1-d1")[3])

    def test_old_revoked_without_time_gets_stamped_not_deleted(self):
        self.conn.execute("UPDATE devices SET revoked=1 WHERE id='u1-d2'")      # 老数据：没记过吊销时间
        self.assertEqual(self.run_job(), {"deleted": []})
        self.assertEqual(self.row("u1-d2")[1], self.clock.now())
        self.clock.advance(90 * DAY)
        self.assertEqual(self.run_job(), {"deleted": ["u1-d2"]})

    def test_keep_days_is_configurable_by_admin(self):
        st, js, _ = self.call("adm1-d1", "PUT", "/api/v1/admin/config", {"changes": {"revoked_device_keep_days": 30}})
        self.assertEqual((st, js["changed"][0]["after"]), (200, 30))
        self.revoke("u1-d2")
        self.clock.advance(30 * DAY)
        self.assertEqual(self.run_job(), {"deleted": ["u1-d2"]})

    def test_config_validation_and_default(self):
        st, js, _ = self.call("adm1-d1", "GET", "/api/v1/admin/config")
        item = [i for i in js["items"] if i["key"] == "revoked_device_keep_days"][0]
        self.assertEqual((item["value"], item["writable"], item["default"]), (90, True, 90))
        for bad in (0, -5, 2.5, "x"):
            st, js, _ = self.call("adm1-d1", "PUT", "/api/v1/admin/config", {"changes": {"revoked_device_keep_days": bad}})
            self.assertEqual((st, js["code"]), (422, "invalid_config"), bad)
        st, js, _ = self.call("view1-d1", "PUT", "/api/v1/admin/config", {"changes": {"revoked_device_keep_days": 5}})
        self.assertEqual(st, 403)
        self.assertEqual(config.get(self.conn, self.cfg, "revoked_device_keep_days"), 90)

    def test_server_devices_are_skipped(self):
        servers_db.init(self.conn)
        servers_db.ensure_pool_person(self.conn, now=self.clock.now())
        self.conn.execute("INSERT INTO devices(id, person_id, name, os, token_hash, revoked, revoked_at, created_at) "
                          "VALUES ('srv1', 'server-pool', 's', 'linux', 'h', 1, 1, 0)")
        self.clock.advance(400 * DAY)
        self.assertEqual(self.run_job(), {"deleted": []})
        self.assertIsNone(self.row("srv1")[3])


class PageSourceTest(unittest.TestCase):
    """页面源码的约定（页面本身的行为在 ui 截图和 devices.test.js 里看）。"""

    def test_people_page_hides_revoked_by_default_and_deletes_via_api(self):
        src = W_SRC.page("People")
        self.assertIn("DEFAULT_VIEW", src)
        self.assertIn("{ value: 'use'", src)
        self.assertNotIn("value: 'all'", src)
        self.assertIn("/api/v1/admin/devices/' + encodeURIComponent(deleteDev.device_id) + '/delete'", src)
        self.assertIn("删除后列表里看不到这台设备，审计和用量记录保留", src)
        self.assertIn("canDelete(d, isAdmin)", src)
        self.assertEqual(W_SRC.hits(src, W_SRC.RAW_HTML), [])

    def test_reports_page_labels_deleted_devices(self):
        src = W_SRC.page("Reports")
        self.assertIn("d.per_device", src)
        self.assertIn("deviceLabel(r, lang)", src)
        self.assertIn("已删除设备（原名 ", W_SRC.src("lib/devices.js"))

    def test_pending_backend_entries_are_hidden_not_greyed(self):
        ui = W_SRC.src("ui.jsx")
        self.assertIn("export const SHOW_PENDING = false;", ui)
        self.assertIn("if (!SHOW_PENDING) return null;", ui)
        self.assertIn("SHOW_PENDING && { key: 'rec'", W_SRC.page("People"))

    def test_alert_help_page_edits_keep_days_through_config_api(self):
        src = W_SRC.page("AlertHelp")
        self.assertIn("revoked_device_keep_days", src)
        self.assertIn("'/api/v1/admin/config'", src)
        self.assertIn("device_install_failed", src)
        self.assertIn("login_locked", src)
        self.assertIn("login_locked", W_SRC.src("lib/format.js"))
        self.assertIn("device_install_failed", W_SRC.src("lib/format.js"))
        self.assertIn("installPausedText(d, lang)", W_SRC.page("People"))


if __name__ == "__main__":
    unittest.main()
