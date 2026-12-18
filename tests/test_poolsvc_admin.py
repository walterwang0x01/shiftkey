"""管理路由（T12）：吊销、审计查询、配置项、角色检查、最少两个管理员。对应 v8 阶段 4 的 1 2 3 条。

用 App.handle 直接打请求（不开端口）。
"""
import io
import base64
import json
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from poolsvc import config, db, http_app, routes_admin, routes_lease

SECRET = "dev-token-ADMIN-SECRET-"
ACCT_SECRET = "kiro-account-token-VERY-SECRET-"


class AdminCase(S.PoolCase):
    def setUp(self):
        super().setUp()
        self.cfg = config.load(overrides={"data_dir": self.tmp})
        self.app = http_app.App(self.cfg, self.key, clock=self.clock.now)
        routes_admin.register(self.app)
        routes_lease.register(self.app)
        self.tokens = {}
        self.person("adm1", role="admin")
        self.person("adm2", role="admin")
        self.person("view1", role="viewer")
        self.person("u1", devices=("d1", "d2"))
        self.account("acc1")

    def person(self, pid, devices=("d1",), role="user"):
        now = self.clock.now()
        db.add_person(self.conn, pid, "名" + pid, now=now, role=role)
        for d in devices:
            dev = "%s-%s" % (pid, d)
            self.tokens[dev] = SECRET + dev
            db.add_device(self.conn, dev, pid, self.tokens[dev], now=now)

    def account(self, aid):
        now = self.clock.now()
        cred = {"kind": "full", "version": 1,      # T06 入池时存的令牌包格式
                "data_b64": base64.b64encode((ACCT_SECRET + aid).encode()).decode("ascii")}
        db.upsert_account(self.conn, self.key, aid, "别名-" + aid, json.dumps(cred), now=now)
        db.update_account_usage(self.conn, aid, used=100, quota_limit=5000, overage=0, reset_day=None, read_at=now)

    def call(self, dev, method, path, body=None):
        raw = b"" if body is None else json.dumps(body).encode()
        headers = {"Authorization": "Bearer " + self.tokens[dev]} if dev else {}
        resp = self.app.handle(method, path, headers, len(raw), io.BytesIO(raw))
        try:
            js = json.loads(resp.body)
        except ValueError:
            js = None
        return resp.status, js, resp.body

    def audits(self, action=None):
        sql, args = "SELECT actor, action, target, before, after FROM audit", ()
        if action:
            sql += " WHERE action=?"; args = (action,)
        return self.conn.execute(sql + " ORDER BY id", args).fetchall()

    def borrow(self, dev):
        st, js, _ = self.call(dev, "POST", "/api/v1/leases/acquire", {})
        self.assertEqual(st, 200, js)
        return js["lease"]["lease_id"]


class PermissionTest(AdminCase):
    def test_viewer_and_member_cannot_call_write_routes(self):
        writes = [("POST", "/api/v1/admin/devices/u1-d1/revoke", None),
                  ("PUT", "/api/v1/admin/config", {"changes": {"pool_switch_at": 9000}})]
        for dev in ("view1-d1", "u1-d1"):
            for method, path, body in writes:
                st, js, _ = self.call(dev, method, path, body)
                self.assertEqual((st, js.get("code")), (403, "forbidden"), (dev, path))
        self.assertEqual(self.audits(), [])
        self.assertEqual(self.conn.execute("SELECT revoked FROM devices WHERE id='u1-d1'").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM config").fetchone()[0], 0)

    def test_viewer_can_read_member_cannot(self):
        for path in ("devices", "people", "audit", "config", "role-check"):
            st, _, _ = self.call("view1-d1", "GET", "/api/v1/admin/" + path)
            self.assertEqual(st, 200, path)
            st, js, _ = self.call("u1-d1", "GET", "/api/v1/admin/" + path)
            self.assertEqual((st, js.get("code")), (403, "forbidden"), path)

    def test_no_token_401(self):
        st, js, _ = self.call(None, "GET", "/api/v1/admin/devices")
        self.assertEqual((st, js.get("code")), (401, "token_missing"))


class RevokeTest(AdminCase):
    def test_revoke_kills_token_and_reclaims_lease(self):
        lid = self.borrow("u1-d1")
        st, js, _ = self.call("adm1-d1", "POST", "/api/v1/admin/devices/u1-d1/revoke")
        self.assertEqual(st, 200)
        self.assertEqual(js, {"device_id": "u1-d1", "revoked_leases": 1, "accounts_marked_relogin": [],
                              "notice": "号池不再给这台设备发令牌，设备手里的令牌最晚 60 分钟后失效。号不用重新登录。"})
        # 令牌立即失效
        st, js, _ = self.call("u1-d1", "POST", "/api/v1/leases/%s/renew" % lid, {"quota": None})
        self.assertEqual((st, js.get("code")), (401, "device_revoked"))
        st, js, _ = self.call("u1-d1", "POST", "/api/v1/leases/acquire", {})
        self.assertEqual((st, js.get("code")), (401, "device_revoked"))
        # 借的号收回，名额已放；设备只有短期令牌，号不用标需重新登录
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM leases WHERE revoked_at IS NULL").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT status FROM accounts WHERE id='acc1'").fetchone()[0], "available")
        # 同一个人的另一台设备再续同一租约：租约记着设备，别的设备一律 lease_mismatch（不管撤没撤销）
        st, js, _ = self.call("u1-d2", "POST", "/api/v1/leases/%s/renew" % lid, {"quota": None})
        self.assertEqual((st, js.get("code")), (409, "lease_mismatch"))

    def test_web_revoke_button_calls_this_interface(self):
        """T14 人员页的「吊销」按钮请求的方法和路径，必须就是本文件注册的吊销接口。"""
        import os
        import re
        with open(os.path.join(S.ROOT, "poolsvc", "web", "pages", "people.js"), encoding="utf-8") as f:
            src = f.read()
        m = re.search(r"act\('(/api/v1/admin/devices/)' \+ encodeURIComponent\(dev\.device_id\) \+ '(/revoke)'", src)
        self.assertRegex(src, r"function act\(path, done\) \{\s+try \{\s+const d = await ctx\.api\(path, "
                              r"\{ method: 'POST' \}\)")
        m = m and (m.group(1), m.group(2), "POST")
        self.assertIsNotNone(m, "people.js 里找不到吊销请求")
        self.borrow("u1-d1")
        st, js, _ = self.call("adm1-d1", m[2], m[0] + "u1-d1" + m[1])
        self.assertEqual((st, js["device_id"], js["revoked_leases"]), (200, "u1-d1", 1))

    def test_revoke_is_idempotent_and_audited_once(self):
        self.borrow("u1-d1")
        for _ in range(2):
            st, js, _ = self.call("adm1-d1", "POST", "/api/v1/admin/devices/u1-d1/revoke")
            self.assertEqual(st, 200)
        self.assertEqual(js["revoked_leases"], 0)
        self.assertEqual(len(self.audits("device_revoke")), 1)

    def test_revoke_unknown_device_404(self):
        st, js, _ = self.call("adm1-d1", "POST", "/api/v1/admin/devices/nope/revoke")
        self.assertEqual((st, js.get("code")), (404, "not_found"))

    def test_revoke_writes_audit(self):
        self.borrow("u1-d1")
        self.call("adm1-d1", "POST", "/api/v1/admin/devices/u1-d1/revoke")
        rows = self.audits("device_revoke")
        self.assertEqual(len(rows), 1)
        actor, _, target, before, after = rows[0]
        self.assertEqual((actor, target), ("adm1", "u1-d1"))
        self.assertEqual(json.loads(before), {"revoked": False})
        self.assertTrue(json.loads(after)["revoked"])
        self.assertEqual(len(self.audits("lease_revoke")), 1)


class MinAdminsTest(AdminCase):
    def test_two_admins_cannot_lose_one(self):
        with self.assertRaises(routes_admin.ApiError) as cm:
            routes_admin.ensure_min_admins(self.conn, "adm1")
        self.assertEqual(cm.exception.status, 409)

    def test_three_admins_can_lose_one(self):
        self.person("adm3", role="admin")
        routes_admin.ensure_min_admins(self.conn, "adm3")   # 不抛

    def test_batch_removal_counts_all(self):
        self.person("adm3", role="admin")
        routes_admin.ensure_min_admins(self.conn, ["adm3", "u1"])          # 剩 2，不抛
        with self.assertRaises(routes_admin.ApiError):
            routes_admin.ensure_min_admins(self.conn, ["adm3", "adm1"])    # 剩 1

    def test_non_admin_not_blocked(self):
        routes_admin.ensure_min_admins(self.conn, "u1")
        routes_admin.ensure_min_admins(self.conn, "view1")

    def test_disabled_admin_not_counted(self):
        self.conn.execute("UPDATE people SET status='disabled' WHERE id='adm2'")
        st, js, _ = self.call("adm1-d1", "GET", "/api/v1/admin/role-check")
        self.assertEqual(js, {"admin_count": 1, "min_required": 2, "ok": False, "viewer_count": 1})

    def test_role_check_ok(self):
        st, js, _ = self.call("view1-d1", "GET", "/api/v1/admin/role-check")
        self.assertEqual(js, {"admin_count": 2, "min_required": 2, "ok": True, "viewer_count": 1})


class ConfigTest(AdminCase):
    def put(self, changes):
        return self.call("adm1-d1", "PUT", "/api/v1/admin/config", {"changes": changes})

    def test_change_with_audit_before_after(self):
        st, js, _ = self.put({"pool_switch_at": 9400})
        self.assertEqual(st, 200)
        self.assertEqual(js, {"changed": [{"key": "pool_switch_at", "before": 9500.0, "after": 9400.0}]})
        self.assertEqual(config.get(self.conn, self.cfg, "pool_switch_at"), 9400.0)
        rows = self.audits("config_update")
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0][0], rows[0][2]), ("adm1", "pool_switch_at"))
        self.assertEqual(json.loads(rows[0][3]), {"value": 9500.0})
        self.assertEqual(json.loads(rows[0][4]), {"value": 9400.0})

    def test_alert_keys_readable_writable_and_used_by_alerts(self):
        from poolsvc import alerts
        st, js, _ = self.call("view1-d1", "GET", "/api/v1/admin/config")
        by = {i["key"]: i for i in js["items"]}
        for key, default in (("alert_pool_low_threshold", 3), ("alert_recon_ratio", 0.3), ("alert_offline_secs", 7200)):
            self.assertTrue(by[key]["writable"], key)
            self.assertEqual(by[key]["default"], default, key)
        st, js, _ = self.put({"alert_pool_low_threshold": 5, "alert_recon_ratio": 0.5, "alert_offline_secs": 600})
        self.assertEqual(st, 200)
        self.assertEqual(config.get(self.conn, self.cfg, "alert_pool_low_threshold"), 5)
        self.assertEqual(config.get(self.conn, self.cfg, "alert_recon_ratio"), 0.5)
        self.assertEqual(config.get(self.conn, self.cfg, "alert_offline_secs"), 600)
        # 告警读到的就是改后的值：没有任何账号，可借号 0 < 5
        cond = alerts._conditions(self.conn, self.cfg, self.clock.now())
        self.assertIn((alerts.POOL_LOW, "pool"), cond)
        self.assertIn("阈值 5", cond[(alerts.POOL_LOW, "pool")])
        for bad in ({"alert_pool_low_threshold": 2.5}, {"alert_recon_ratio": 0}, {"alert_offline_secs": -1}):
            self.assertEqual(self.put(bad)[0], 422, bad)

    def test_switch_must_be_below_stop(self):
        for changes in ({"pool_switch_at": 10000}, {"pool_switch_at": 10500},
                        {"pool_stop_at": 9500}, {"pool_switch_at": 9000, "pool_stop_at": 9000}):
            st, js, _ = self.put(changes)
            self.assertEqual((st, js.get("code")), (422, "invalid_config"), changes)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM config").fetchone()[0], 0)
        self.assertEqual(self.audits(), [])

    def test_both_lines_together_ok(self):
        st, js, _ = self.put({"pool_switch_at": 11000, "pool_stop_at": 12000})
        self.assertEqual(st, 200)
        self.assertEqual(len(self.audits("config_update")), 2)

    def test_bad_input_rejected(self):
        for changes in ({"lease_ttl_secs": 100}, {"nope": 1}, {"pool_max_users": 0},
                        {"pool_max_users": 2.5}, {"pool_switch_at": "9000"}, {"pool_switch_at": True}):
            st, js, _ = self.put(changes)
            self.assertEqual((st, js.get("code")), (422, "invalid_config"), changes)
        st, js, _ = self.put({})
        self.assertEqual((st, js.get("code")), (400, "invalid_request"))

    def test_partial_failure_changes_nothing(self):
        st, _, _ = self.put({"pool_max_users": 2, "pool_switch_at": 20000})
        self.assertEqual(st, 422)
        self.assertEqual(config.get(self.conn, self.cfg, "pool_max_users"), 3)

    def test_get_lists_writable_flags(self):
        st, js, _ = self.call("view1-d1", "GET", "/api/v1/admin/config")
        by = {i["key"]: i for i in js["items"]}
        self.assertTrue(by["pool_switch_at"]["writable"])
        self.assertEqual(by["pool_switch_at"]["default"], 9500.0)
        self.assertFalse(by["lease_ttl_secs"]["writable"])
        self.put({"pool_max_users": 2})
        st, js, _ = self.call("view1-d1", "GET", "/api/v1/admin/config")
        self.assertEqual({i["key"]: i["value"] for i in js["items"]}["pool_max_users"], 2)


class AuditAndListTest(AdminCase):
    def test_audit_filters_and_order(self):
        self.call("adm1-d1", "PUT", "/api/v1/admin/config", {"changes": {"pool_max_users": 2}})
        self.clock.advance(60)
        self.call("adm2-d1", "POST", "/api/v1/admin/devices/u1-d2/revoke")
        base = "/api/v1/admin/audit"
        st, js, _ = self.call("view1-d1", "GET", base)
        self.assertEqual([i["action"] for i in js["items"]], ["device_revoke", "config_update"])
        self.assertEqual(js["items"][0]["actor_name"], "名adm2")
        st, js, _ = self.call("view1-d1", "GET", base + "?actor=adm1")
        self.assertEqual([i["action"] for i in js["items"]], ["config_update"])
        st, js, _ = self.call("view1-d1", "GET", base + "?action=device_revoke&target=u1-d2")
        self.assertEqual(len(js["items"]), 1)
        st, js, _ = self.call("view1-d1", "GET", base + "?target=other")
        self.assertEqual(js["items"], [])
        later = http_app.rfc3339(self.clock.now() - 30)
        st, js, _ = self.call("view1-d1", "GET", base + "?from=" + later)
        self.assertEqual([i["action"] for i in js["items"]], ["device_revoke"])

    def test_audit_paging(self):
        for n in (2, 3, 4):
            self.call("adm1-d1", "PUT", "/api/v1/admin/config", {"changes": {"pool_max_users": n}})
            self.clock.advance(1)
        seen, cursor = [], ""
        while True:
            st, js, _ = self.call("view1-d1", "GET", "/api/v1/admin/audit?limit=2&cursor=" + cursor)
            seen += [i["after"]["value"] for i in js["items"]]
            cursor = js["next_cursor"]
            if not cursor:
                break
        self.assertEqual(seen, [4, 3, 2])

    def test_devices_and_people(self):
        lid = self.borrow("u1-d1")
        st, js, _ = self.call("view1-d1", "GET", "/api/v1/admin/devices?person_id=u1")
        by = {i["device_id"]: i for i in js["items"]}
        self.assertEqual(by["u1-d1"]["lease_id"], lid)
        self.assertEqual(by["u1-d1"]["account_id"], "acc1")
        self.assertIsNone(by["u1-d2"]["lease_id"])
        self.call("adm1-d1", "POST", "/api/v1/admin/devices/u1-d2/revoke")
        st, js, _ = self.call("view1-d1", "GET", "/api/v1/admin/devices?person_id=u1")
        self.assertEqual([i["device_id"] for i in js["items"]], ["u1-d1"])
        st, js, _ = self.call("view1-d1", "GET", "/api/v1/admin/devices?person_id=u1&include_revoked=true")
        self.assertEqual(len(js["items"]), 2)
        st, js, _ = self.call("view1-d1", "GET", "/api/v1/admin/people")
        by = {i["person_id"]: i for i in js["items"]}
        self.assertEqual((by["u1"]["role"], by["u1"]["device_count"]), ("member", 1))
        self.assertEqual(by["adm1"]["role"], "admin")

    def test_no_token_in_any_response_or_audit(self):
        self.borrow("u1-d1")
        bodies = []
        for method, path, body, dev in [
                ("GET", "/api/v1/admin/devices?include_revoked=true", None, "view1-d1"),
                ("GET", "/api/v1/admin/people", None, "view1-d1"),
                ("POST", "/api/v1/admin/devices/u1-d1/revoke", None, "adm1-d1"),
                ("PUT", "/api/v1/admin/config", {"changes": {"pool_max_users": 2}}, "adm1-d1"),
                ("GET", "/api/v1/admin/audit", None, "view1-d1"),
                ("GET", "/api/v1/admin/config", None, "view1-d1"),
                ("GET", "/api/v1/admin/role-check", None, "view1-d1")]:
            bodies.append(self.call(dev, method, path, body)[2])
        blob = b"".join(bodies) + b"".join(json.dumps(a).encode() for a in self.audits())
        self.assertNotIn(SECRET.encode(), blob)
        self.assertNotIn(ACCT_SECRET.encode(), blob)
        self.assertNotIn(b"token_hash", blob)


if __name__ == "__main__":
    unittest.main()
