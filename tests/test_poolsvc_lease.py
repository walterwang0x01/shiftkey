"""租约路由（T08）：借号、续租、换号、释放。对应 v8 阶段 2 验收第 1、2、3、7 条和接口约定第 4 节。

用 App.handle 直接打请求（不开端口）；改坏变红的用例直接调 handler，绕开进门时的校验，
这样才能证明 handler 自己查了人员状态。
"""
import base64
import io
import json
import threading
import unittest
from datetime import datetime, timezone
from unittest import mock

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from poolsvc import auth, config, db, http_app, relogin_guard, routes_lease

TOKEN = "dev-token-LEASE-SECRET-"
ACCT_SECRET = "kiro-account-token-VERY-SECRET-"
TTL, GRACE = 7200, 1800


class LeaseCase(S.PoolCase):
    def setUp(self):
        super().setUp()
        self.cfg = config.load(overrides={"data_dir": self.tmp})
        self.app = http_app.App(self.cfg, self.key, clock=self.clock.now)
        routes_lease.register(self.app)
        self._saved_handler = routes_lease.usage_handler
        self.addCleanup(setattr, routes_lease, "usage_handler", self._saved_handler)
        self.tokens = {}

    # ---------- 造数据 ----------
    def person(self, pid, devices=("d1",), role="user"):
        now = self.clock.now()
        db.add_person(self.conn, pid, "名" + pid, now=now, role=role)
        for d in devices:
            dev = "%s-%s" % (pid, d)
            self.tokens[dev] = TOKEN + dev
            db.add_device(self.conn, dev, pid, self.tokens[dev], now=now)

    def account(self, aid, used=0.0, tags=None):
        now = self.clock.now()
        # 和 T06 入池时存的格式一致：JSON 令牌包，data_b64 里才是真令牌
        cred = S.full_cred(aid, ACCT_SECRET)
        db.upsert_account(self.conn, self.key, aid, "别名-" + aid, json.dumps(cred), now=now, tags=tags)
        db.update_account_usage(self.conn, aid, used=used, quota_limit=10000, overage=0, reset_day=None, read_at=now)

    def call(self, dev, method, path, body=None, app=None):
        raw = b"" if body is None else json.dumps(body).encode()
        headers = {"Authorization": "Bearer " + self.tokens[dev]} if dev else {}
        resp = (app or self.app).handle(method, path, headers, len(raw), io.BytesIO(raw))
        try:
            js = json.loads(resp.body)
        except ValueError:
            js = None
        return resp.status, js

    def acquire(self, dev, **body):
        return self.call(dev, "POST", "/api/v1/leases/acquire", body or None)

    def renew(self, dev, lease_id, quota=None, **extra):
        body = {"quota": quota}
        body.update(extra)
        return self.call(dev, "POST", "/api/v1/leases/%s/renew" % lease_id, body)

    def switch(self, dev, lease_id, reason="quota_line", **extra):
        body = {"reason": reason}
        body.update(extra)
        return self.call(dev, "POST", "/api/v1/leases/%s/switch" % lease_id, body)

    def release(self, dev, lease_id, body=None):
        return self.call(dev, "POST", "/api/v1/leases/%s/release" % lease_id, body)

    def quota(self, used, **extra):
        q = {"used": used, "limit": 10000, "overage": 0, "reset_at": None,
             "read_at": http_app.rfc3339(self.clock.now())}
        q.update(extra)
        return q

    def holders(self, aid):
        return self.conn.execute("SELECT COUNT(*) FROM leases WHERE account_id=? AND revoked_at IS NULL",
                                 (aid,)).fetchone()[0]

    def direct(self, handler, pid, dev, lease_id=None, body=None):
        """绕开进门校验，直接调 handler（身份由测试自己给）。"""
        raw = b"" if body is None else json.dumps(body).encode()
        params = {} if lease_id is None else {"lease_id": str(lease_id)}
        req = http_app.Request(self.app, "POST", "/x", {}, {}, raw, params, self.clock.now(), "r_t")
        req.identity = auth.Identity("device", pid, "名" + pid, "user", device_id=dev)
        try:
            return handler(req)
        finally:
            req.close()


class AcquireTest(LeaseCase):
    def test_lease_json_carries_started_at_on_acquire_and_renew(self):
        self.person("p1")
        self.account("a1")
        st, js = self.acquire("p1-d1")
        created = self.conn.execute("SELECT created_at FROM leases WHERE id=?", (int(js["lease"]["lease_id"]),)).fetchone()[0]
        want = datetime.fromtimestamp(created, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertEqual(js["lease"].get("started_at"), want)
        st, again = self.renew("p1-d1", js["lease"]["lease_id"])
        self.assertEqual(again["lease"].get("started_at"), want)

    def test_acquire_returns_lease_and_credential(self):
        self.person("p1")
        self.account("a1")
        st, js = self.acquire("p1-d1")
        self.assertEqual(st, 200)
        lease = js["lease"]
        self.assertEqual(lease["account_id"], "a1")
        self.assertEqual(lease["alias"], "别名-a1")
        self.assertIsInstance(lease["lease_id"], str)
        self.assertEqual(lease["renew_interval_secs"], 600)
        self.assertEqual(lease["switch_at"], 9500)
        self.assertEqual(lease["stop_at"], 10000)
        self.assertTrue(lease["expires_at"].endswith("Z"))
        self.assertEqual(js["credential"]["kind"], "short")           # 设备只拿短期令牌
        self.assertEqual(js["credential"]["version"], 4_000_000_000)    # 版本号 = 访问令牌过期时刻
        self.assertEqual(S.token_of(js["credential"])["access_token"], "ACCESS-a1")
        self.assertNotIn("refresh_token", S.token_of(js["credential"]))
        self.assertIs(js["reading_stale"], False)

    def test_acquire_without_token_is_401(self):
        st, js = self.call(None, "POST", "/api/v1/leases/acquire")
        self.assertEqual((st, js["code"]), (401, "token_missing"))

    def test_acquire_reuses_own_lease(self):
        self.person("p1")
        self.account("a1")
        _, first = self.acquire("p1-d1")
        _, second = self.acquire("p1-d1")
        self.assertEqual(first["lease"]["lease_id"], second["lease"]["lease_id"])
        self.assertEqual(self.holders("a1"), 1)

    def test_each_device_takes_its_own_slot(self):
        """B：一台设备一个名额。同一个人的两台设备占 2 个；同一台重复借拿回同一条。"""
        self.person("p1", devices=("d1", "d2"))
        self.account("a1")
        _, one = self.acquire("p1-d1")
        _, two = self.acquire("p1-d2")
        self.assertNotEqual(one["lease"]["lease_id"], two["lease"]["lease_id"])
        self.assertEqual(self.holders("a1"), 2)
        _, again = self.acquire("p1-d1")
        self.assertEqual(again["lease"]["lease_id"], one["lease"]["lease_id"])
        self.assertEqual(self.holders("a1"), 2)

    def test_fourth_device_of_one_person_is_refused_with_device_text(self):
        self.person("p1", devices=("d1", "d2", "d3", "d4"))
        self.account("a1")
        for d in ("d1", "d2", "d3"):
            self.assertEqual(self.acquire("p1-" + d)[0], 200)
        st, js = self.acquire("p1-d4")
        self.assertEqual((st, js["code"]), (409, "no_available_account"))
        self.assertEqual(js["message"], "这个号已有 3 台设备在用")
        self.assertEqual(self.holders("a1"), 3)

    def test_cap_counts_devices_across_regions(self):
        """上限按账号算：两个区域的设备合计最多 3 台。"""
        self.person("p1", devices=("d1", "d2", "d3", "d4"))
        self.account("a1")
        self.acquire("p1-d1", region="us-east-1")
        self.acquire("p1-d2", region="us-east-1")
        self.acquire("p1-d3", region="eu-central-1")
        self.assertEqual(self.acquire("p1-d4", region="eu-central-1")[0], 409)

    def test_fourth_person_gets_no_available_account(self):
        for p in ("p1", "p2", "p3", "p4"):
            self.person(p)
        self.account("a1")
        for p in ("p1", "p2", "p3"):
            self.assertEqual(self.acquire(p + "-d1")[0], 200)
        st, js = self.acquire("p4-d1")
        self.assertEqual((st, js["code"]), (409, "no_available_account"))
        self.assertEqual(self.holders("a1"), 3)

    def test_max_users_comes_from_config(self):
        self.person("p1")
        self.person("p2")
        self.account("a1")
        config.set_value(self.conn, "pool_max_users", 1)
        self.assertEqual(self.acquire("p1-d1")[0], 200)
        self.assertEqual(self.acquire("p2-d1")[1]["code"], "no_available_account")

    def test_two_devices_race_for_last_slot(self):
        for p in ("p1", "p2", "p3", "p4"):
            self.person(p)
        self.account("a1")
        for p in ("p1", "p2"):
            self.assertEqual(self.acquire(p + "-d1")[0], 200)
        results, barrier = {}, threading.Barrier(2)

        def go(dev):
            barrier.wait()
            results[dev] = self.acquire(dev)[0]

        ts = [threading.Thread(target=go, args=(d,)) for d in ("p3-d1", "p4-d1")]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(sorted(results.values()), [200, 409])
        self.assertEqual(self.holders("a1"), 3)

    def test_no_available_writes_pool_low_alert_once(self):
        self.person("p1")
        st, js = self.acquire("p1-d1")
        self.assertEqual((st, js["code"]), (409, "no_available_account"))
        self.acquire("p1-d1")
        n = self.conn.execute("SELECT COUNT(*) FROM alerts WHERE type='pool_low'").fetchone()[0]
        self.assertEqual(n, 1)

    def test_stopped_account_is_not_lent(self):
        self.person("p1")
        self.account("a1", used=10000)
        self.assertEqual(self.acquire("p1-d1")[1]["code"], "no_available_account")

    def test_over_plan_limit_is_not_lent(self):
        self.person("p1")
        self.account("a1")
        db.update_account_usage(self.conn, "a1", used=5001, quota_limit=5000, overage=1, reset_day=None,
                                read_at=self.clock.now())
        self.assertEqual(self.acquire("p1-d1")[0], 409)

    def test_tagged_account_is_still_lent(self):
        self.person("p1")
        self.account("a1", tags=["team-x"])
        self.assertEqual(self.acquire("p1-d1")[0], 200)

    def test_acquire_rejects_bad_usage_report_type(self):
        self.person("p1")
        self.account("a1")
        st, js = self.acquire("p1-d1", usage_report=[1])
        self.assertEqual((st, js["code"]), (400, "invalid_request"))

    def test_acquire_rejects_non_object_body(self):
        self.person("p1")
        self.account("a1")
        raw = b"[1]"
        headers = {"Authorization": "Bearer " + self.tokens["p1-d1"]}
        resp = self.app.handle("POST", "/api/v1/leases/acquire", headers, len(raw), io.BytesIO(raw))
        self.assertEqual(resp.status, 400)


class GraceTest(LeaseCase):
    def _fill(self):
        for p in ("p1", "p2", "p3", "p4"):
            self.person(p)
        self.account("a1")
        ids = {}
        for p in ("p1", "p2", "p3"):
            ids[p] = self.acquire(p + "-d1")[1]["lease"]["lease_id"]
        return ids

    def test_slot_not_released_before_30_min_after_expiry(self):
        self._fill()
        self.clock.advance(TTL + 29 * 60)
        self.assertEqual(self.acquire("p4-d1")[1]["code"], "no_available_account")

    def test_slot_released_after_30_min_after_expiry(self):
        self._fill()
        self.clock.advance(TTL + GRACE + 60)
        self.assertEqual(self.acquire("p4-d1")[0], 200)

    def test_pool_down_30_min_then_original_lease_id_still_renews(self):
        ids = self._fill()
        self.clock.advance(30 * 60)
        st, js = self.renew("p1-d1", ids["p1"], self.quota(100))
        self.assertEqual((st, js["action"]), (200, "keep"))

    def test_renew_inside_grace_succeeds_and_recomputes_expiry(self):
        ids = self._fill()
        self.clock.advance(TTL + 10 * 60)
        st, js = self.renew("p1-d1", ids["p1"], self.quota(100))
        self.assertEqual(st, 200)
        self.assertEqual(js["lease"]["expires_at"], http_app.rfc3339(self.clock.now() + TTL))

    def test_renew_after_grace_is_lease_mismatch(self):
        ids = self._fill()
        self.clock.advance(TTL + GRACE + 60)
        st, js = self.renew("p1-d1", ids["p1"], self.quota(100))
        self.assertEqual((st, js["code"]), (409, "lease_mismatch"))


class RenewTest(LeaseCase):
    def setUp(self):
        super().setUp()
        for p in ("p1", "p2", "p3"):
            self.person(p)
        self.account("a1")

    def lease_of(self, p):
        return self.acquire(p + "-d1")[1]["lease"]["lease_id"]

    def test_keep_below_switch_line_and_records_used(self):
        lid = self.lease_of("p1")
        st, js = self.renew("p1-d1", lid, self.quota(7411, limit=10000, overage=0))
        self.assertEqual((st, js["action"], js["reason"]), (200, "keep", None))
        row = self.conn.execute("SELECT used, quota_limit, overage FROM account_slots WHERE account_id='a1'").fetchone()
        self.assertEqual(row, (7411.0, 10000.0, 0.0))
        self.assertEqual(js["server_time"], http_app.rfc3339(self.clock.now()))

    def test_three_people_all_told_to_switch_at_9500(self):
        ids = {p: self.lease_of(p) for p in ("p1", "p2", "p3")}
        st, js = self.renew("p1-d1", ids["p1"], self.quota(9500))
        self.assertEqual((st, js["action"], js["reason"]), (200, "switch", "quota_at_switch_line"))
        for p in ("p2", "p3"):
            st, js = self.renew(p + "-d1", ids[p], None)
            self.assertEqual((st, js["action"], js["reason"]), (200, "switch", "quota_at_switch_line"))

    def test_quota_null_still_renews(self):
        lid = self.lease_of("p1")
        st, js = self.renew("p1-d1", lid, None)
        self.assertEqual((st, js["action"]), (200, "keep"))

    def test_missing_quota_key_is_400(self):
        lid = self.lease_of("p1")
        st, js = self.call("p1-d1", "POST", "/api/v1/leases/%s/renew" % lid, {})
        self.assertEqual((st, js["code"]), (400, "invalid_request"))

    def test_bad_quota_number_is_400(self):
        lid = self.lease_of("p1")
        st, js = self.renew("p1-d1", lid, self.quota("lots"))
        self.assertEqual((st, js["code"]), (400, "invalid_request"))

    def test_stale_reading_does_not_overwrite_newer(self):
        lid = self.lease_of("p1")
        self.renew("p1-d1", lid, self.quota(3000))
        old = http_app.rfc3339(self.clock.now() - 600)
        self.renew("p1-d1", lid, self.quota(100, read_at=old))
        self.assertEqual(self.conn.execute("SELECT used FROM account_slots WHERE account_id='a1'").fetchone()[0], 3000.0)

    def test_other_device_of_same_person_cannot_renew_switch_or_release_a_device_lease(self):
        """租约记了设备：同一个人的另一台设备（比如同属 server-pool 的服务器）不能续租、换号、释放它。"""
        self.person("p5", devices=("d1", "d2"))
        self.account("a1")
        self.account("a2")
        lid = self.acquire("p5-d1")[1]["lease"]["lease_id"]
        for st, js in (self.renew("p5-d2", lid, None), self.switch("p5-d2", lid), self.release("p5-d2", lid)):
            self.assertEqual((st, js["code"]), (409, "lease_mismatch"))
        self.assertIsNone(self.conn.execute("SELECT revoked_at FROM leases WHERE id=?", (int(lid),)).fetchone()[0])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM leases").fetchone()[0], 1)    # 没有给 d2 新建租约
        self.assertEqual(self.renew("p5-d1", lid, None)[0], 200)                                # 自己的设备照常

    def test_old_lease_without_device_id_is_still_accepted_by_person(self):
        """v1 老租约没有设备：按人放行，任何一台自己的设备都能续。"""
        self.person("p5", devices=("d1", "d2"))
        self.account("a1")
        lid = self.acquire("p5-d1")[1]["lease"]["lease_id"]
        self.conn.execute("UPDATE leases SET device_id=NULL WHERE id=?", (int(lid),))
        self.assertEqual(self.renew("p5-d2", lid, None)[0], 200)

    def test_someone_elses_lease_is_lease_mismatch(self):
        lid = self.lease_of("p1")
        st, js = self.renew("p2-d1", lid, None)
        self.assertEqual((st, js["code"]), (409, "lease_mismatch"))

    def test_unknown_and_non_numeric_lease_id_are_lease_mismatch(self):
        self.lease_of("p1")
        for bad in ("99999", "abc"):
            st, js = self.renew("p1-d1", bad, None)
            self.assertEqual((st, js["code"]), (409, "lease_mismatch"), bad)

    def test_revoked_lease_is_lease_revoked(self):
        lid = self.lease_of("p1")
        db.revoke_lease(self.conn, int(lid), now=self.clock.now())
        st, js = self.renew("p1-d1", lid, None)
        self.assertEqual((st, js["code"]), (409, "lease_revoked"))

    def test_disabled_person_is_403_person_disabled(self):
        lid = self.lease_of("p1")
        self.conn.execute("UPDATE people SET status='disabled' WHERE id='p1'")
        st, js = self.renew("p1-d1", lid, None)
        self.assertEqual((st, js["code"]), (403, "person_disabled"))

    def test_revoked_device_is_401_device_revoked(self):
        lid = self.lease_of("p1")
        self.conn.execute("UPDATE devices SET revoked=1 WHERE id='p1-d1'")
        st, js = self.renew("p1-d1", lid, None)
        self.assertEqual((st, js["code"]), (401, "device_revoked"))

    def test_handler_itself_rejects_disabled_person(self):
        lid = self.lease_of("p1")
        self.conn.execute("UPDATE people SET status='disabled' WHERE id='p1'")
        with self.assertRaises(auth.ApiError) as cm:
            self.direct(routes_lease.renew, "p1", "p1-d1", lid, {"quota": None})
        self.assertEqual((cm.exception.status, cm.exception.code), (403, "person_disabled"))

    def test_handler_itself_rejects_revoked_device(self):
        lid = self.lease_of("p1")
        self.conn.execute("UPDATE devices SET revoked=1 WHERE id='p1-d1'")
        with self.assertRaises(auth.ApiError) as cm:
            self.direct(routes_lease.renew, "p1", "p1-d1", lid, {"quota": None})
        self.assertEqual((cm.exception.status, cm.exception.code), (401, "device_revoked"))

    @mock.patch.object(relogin_guard, "USE_AS_IS_SECS", 10 ** 12)   # 令牌没快过期也要走刷新这条路
    def test_login_error_marks_relogin_alerts_and_asks_switch(self):
        # 号池自己验号时 AWS 明确说长期令牌作废（替身，不连真 AWS），号才标需重新登录
        self.app.services["oidc_post"] = lambda url, headers, body, timeout=15: (400, '{"error": "invalid_grant"}')
        lid = self.lease_of("p1")
        st, js = self.renew("p1-d1", lid, None, login_error={"kind": "login_failed"})
        self.assertEqual((st, js["action"], js["reason"]), (200, "switch", "account_needs_relogin"))
        self.assertEqual(self.conn.execute("SELECT status FROM accounts WHERE id='a1'").fetchone()[0], "relogin")
        n = self.conn.execute("SELECT COUNT(*) FROM alerts WHERE type='token_invalid' AND target='a1'").fetchone()[0]
        self.assertEqual(n, 1)
        rows = self.conn.execute("SELECT actor, target, before, after FROM audit WHERE action='account_relogin'"
                                 ).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0][0], rows[0][1]), ("p1", "a1"))
        self.assertEqual(json.loads(rows[0][2])["status"], "available")
        self.assertEqual(json.loads(rows[0][3])["status"], "relogin")
        self.renew("p1-d1", lid, None, login_error={"kind": "login_failed"})          # 已是 relogin，不重复写
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM audit WHERE action='account_relogin'"
                                           ).fetchone()[0], 1)

    def test_stop_line_writes_audit_and_alert_once(self):
        lid = self.lease_of("p1")
        self.renew("p1-d1", lid, self.quota(10000))
        self.renew("p1-d1", lid, self.quota(10100))
        rows = self.conn.execute("SELECT actor, target FROM audit WHERE action='account_stop'").fetchall()
        self.assertEqual(rows, [("p1", "a1")])
        n = self.conn.execute("SELECT COUNT(*) FROM alerts WHERE type='account_stopped'").fetchone()[0]
        self.assertEqual(n, 1)

    def test_s1_stop_line_gives_one_alert_row_with_contract_name_after_alert_check(self):
        from poolsvc import alerts
        lid = self.lease_of("p1")
        self.renew("p1-d1", lid, self.quota(10050))          # 路由写 account_stopped
        sent = []
        app = http_app.App(self.cfg, self.key, clock=self.clock.now, services={"alert_sender": sent.append})
        alerts.check_alerts(self.conn, app, self.clock.now())
        rows = self.conn.execute("SELECT type, target, sent, handled FROM alerts WHERE type LIKE 'account_stop%'"
                                 ).fetchall()
        self.assertEqual(rows, [("account_stopped", "a1", 1, 0)])      # 同一次停借只有一行，且已发
        self.assertEqual(len([t for t in sent if "停借" in t]), 1)

    def test_credential_only_when_device_version_is_older(self):
        lid = self.lease_of("p1")
        self.assertNotIn("credential", self.renew("p1-d1", lid, None, credential_version=4_000_000_000)[1])
        st, js = self.renew("p1-d1", lid, None, credential_version=0)
        self.assertEqual(S.token_of(js["credential"])["access_token"], "ACCESS-a1")

    def test_switch_line_comes_from_config(self):
        lid = self.lease_of("p1")
        config.set_value(self.conn, "pool_switch_at", 100)
        st, js = self.renew("p1-d1", lid, self.quota(150))
        self.assertEqual(js["action"], "switch")
        self.assertEqual(js["lease"]["switch_at"], 100)

    def test_ttl_comes_from_config(self):
        lid = self.lease_of("p1")
        config.set_value(self.conn, "lease_ttl_secs", 600)
        st, js = self.renew("p1-d1", lid, None)
        self.assertEqual(js["lease"]["expires_at"], http_app.rfc3339(self.clock.now() + 600))

    def used_of(self):
        return self.conn.execute("SELECT used FROM account_slots WHERE account_id='a1'").fetchone()[0]

    def test_m2_future_read_at_is_replaced_by_server_now(self):
        lid = self.lease_of("p1")
        future = http_app.rfc3339(self.clock.now() + 10 * 365 * 86400)
        self.renew("p1-d1", lid, self.quota(100, read_at=future))
        read_at = self.conn.execute("SELECT read_at FROM account_slots WHERE account_id='a1'").fetchone()[0]
        self.assertEqual(read_at, self.clock.now())
        self.clock.advance(60)
        self.renew("p1-d1", lid, self.quota(900))          # 之后的真实读数没有被钉住
        self.assertEqual(self.used_of(), 900.0)

    def test_m2_small_clock_skew_within_60s_is_kept(self):
        lid = self.lease_of("p1")
        near = http_app.rfc3339(self.clock.now() + 30)
        self.renew("p1-d1", lid, self.quota(100, read_at=near))
        read_at = self.conn.execute("SELECT read_at FROM account_slots WHERE account_id='a1'").fetchone()[0]
        self.assertEqual(read_at, self.clock.now() + 30)

    def test_m2_lower_used_without_reset_is_ignored(self):
        lid = self.lease_of("p1")
        self.renew("p1-d1", lid, self.quota(9990))
        self.clock.advance(10)
        st, _ = self.renew("p1-d1", lid, self.quota(0))
        self.assertEqual(st, 200)                            # 不报错
        self.assertEqual(self.used_of(), 9990.0)

    def reset_passed_after_read(self, lid):
        """库里：已用 3000，上次读数 3 天前，重置日 2 天前（读数早于重置日，重置日已过）。返回重置日。"""
        self.renew("p1-d1", lid, self.quota(3000))
        day = http_app.rfc3339(self.clock.now() - 2 * 86400)[:10]
        self.conn.execute("UPDATE account_slots SET reset_day=?, read_at=? WHERE account_id='a1'",
                          (day, self.clock.now() - 3 * 86400))
        self.conn.commit()
        return day

    def test_m2_lower_used_accepted_when_reset_day_passed(self):
        lid = self.lease_of("p1")
        nxt = self.reset_passed_after_read(lid)                    # 重置日已过，上次读数在重置日之前
        self.renew("p1-d1", lid, self.quota(50, reset_at=nxt))
        self.assertEqual(self.used_of(), 50.0)

    def test_t39_lower_used_ignored_when_past_reset_day_reported_after_it(self):
        lid = self.lease_of("p1")
        self.renew("p1-d1", lid, self.quota(9990, reset_at="2000-01-01"))
        self.clock.advance(10)
        st, _ = self.renew("p1-d1", lid, self.quota(0, reset_at="2999-01-01"))
        self.assertEqual(st, 200)
        self.assertEqual(self.used_of(), 9990.0)

    def test_t39_lower_used_without_reset_at_keeps_stored_reset_day(self):
        lid = self.lease_of("p1")
        nxt = self.reset_passed_after_read(lid)
        self.renew("p1-d1", lid, self.quota(50))
        self.assertEqual((self.used_of(), self.reset_day_of()), (50.0, nxt))

    def reset_day_of(self):
        return self.conn.execute("SELECT reset_day FROM account_slots WHERE account_id='a1'").fetchone()[0]

    def test_t37_lower_used_ignored_when_reset_day_is_any_different_future_day(self):
        lid = self.lease_of("p1")
        self.renew("p1-d1", lid, self.quota(9990, reset_at="2999-01-01"))
        for later in ("2999-01-02", "2999-02-01", "2998-12-31"):
            self.clock.advance(10)
            st, _ = self.renew("p1-d1", lid, self.quota(0, reset_at=later))
            self.assertEqual(st, 200)
            self.assertEqual(self.used_of(), 9990.0, later)
            self.assertEqual(self.reset_day_of(), "2999-01-01")

    def test_t37_lower_used_accepted_after_stored_reset_day_passed_with_new_reset_day(self):
        lid = self.lease_of("p1")
        self.reset_passed_after_read(lid)
        self.renew("p1-d1", lid, self.quota(40, reset_at="2999-01-01"))
        self.assertEqual((self.used_of(), self.reset_day_of()), (40.0, "2999-01-01"))

    def test_t37_first_reading_and_reset_day_from_none_are_accepted(self):
        lid = self.lease_of("p1")
        self.renew("p1-d1", lid, self.quota(100))
        self.assertEqual((self.used_of(), self.reset_day_of()), (100.0, None))
        self.clock.advance(10)
        self.renew("p1-d1", lid, self.quota(200, reset_at="2999-01-01"))
        self.assertEqual((self.used_of(), self.reset_day_of()), (200.0, "2999-01-01"))

    def test_t37_report_without_reset_at_keeps_stored_reset_day(self):
        lid = self.lease_of("p1")
        self.renew("p1-d1", lid, self.quota(100, reset_at="2999-01-01"))
        self.clock.advance(10)
        self.renew("p1-d1", lid, self.quota(300))
        self.assertEqual((self.used_of(), self.reset_day_of()), (300.0, "2999-01-01"))


class SwitchTest(LeaseCase):
    def setUp(self):
        super().setUp()
        self.person("p1")
        self.person("p2")
        self.account("a1", used=9600)
        self.account("a2", used=100)

    def old_lease(self):
        self.account("a0", used=0)
        self.conn.execute("UPDATE accounts SET status='disabled' WHERE id='a2'")
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        self.conn.execute("UPDATE accounts SET status='available' WHERE id='a2'")
        self.conn.execute("UPDATE account_slots SET used=9600 WHERE account_id='a0'")
        return lid

    def test_switch_gives_new_account_and_revokes_old(self):
        lid = self.old_lease()
        st, js = self.switch("p1-d1", lid)
        self.assertEqual(st, 200)
        self.assertEqual(js["lease"]["account_id"], "a2")
        self.assertEqual(js["previous_lease_id"], lid)
        self.assertEqual(S.token_of(js["credential"])["access_token"], "ACCESS-a2")
        self.assertIsNotNone(self.conn.execute("SELECT revoked_at FROM leases WHERE id=?",
                                               (int(lid),)).fetchone()[0])

    def test_old_account_not_given_back_to_same_person(self):
        self.conn.execute("UPDATE account_slots SET used=0 WHERE account_id='a1'")
        self.conn.execute("UPDATE account_slots SET used=500 WHERE account_id='a2'")
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        st, js = self.switch("p1-d1", lid, "manual")
        self.assertEqual(js["lease"]["account_id"], "a2")

    def test_no_available_keeps_old_lease_and_still_records_usage(self):
        seen = []
        routes_lease.usage_handler = lambda conn, ident, rep, *, now: seen.append((ident.person_id, rep))
        self.conn.execute("UPDATE account_slots SET used=0 WHERE account_id='a1'")
        self.conn.execute("UPDATE accounts SET status='disabled' WHERE id='a2'")
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        st, js = self.switch("p1-d1", lid, usage_report={"report_id": "r1", "items": []})
        self.assertEqual((st, js["code"]), (409, "no_available_account"))
        self.assertIsNone(self.conn.execute("SELECT revoked_at FROM leases WHERE id=?", (int(lid),)).fetchone()[0])
        self.assertEqual(seen, [("p1", {"report_id": "r1", "items": []})])
        self.assertEqual(self.renew("p1-d1", lid, None)[0], 200)
        n = self.conn.execute("SELECT COUNT(*) FROM alerts WHERE type='pool_low'").fetchone()[0]
        self.assertEqual(n, 1)

    def test_bad_reason_is_400(self):
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        st, js = self.switch("p1-d1", lid, "because")
        self.assertEqual((st, js["code"]), (400, "invalid_request"))

    def test_switch_someone_elses_lease_is_mismatch(self):
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        st, js = self.switch("p2-d1", lid)
        self.assertEqual((st, js["code"]), (409, "lease_mismatch"))

    def test_switch_revoked_lease(self):
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        db.revoke_lease(self.conn, int(lid), now=self.clock.now())
        st, js = self.switch("p1-d1", lid)
        self.assertEqual((st, js["code"]), (409, "lease_revoked"))

    def test_switch_applies_quota_to_old_account(self):
        self.conn.execute("UPDATE account_slots SET used=0 WHERE account_id='a1'")
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        self.switch("p1-d1", lid, "quota_line", quota=self.quota(9700))
        self.assertEqual(self.conn.execute("SELECT used FROM account_slots WHERE account_id='a1'").fetchone()[0], 9700.0)

    def test_handler_itself_rejects_disabled_person_on_switch(self):
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        self.conn.execute("UPDATE people SET status='disabled' WHERE id='p1'")
        with self.assertRaises(auth.ApiError) as cm:
            self.direct(routes_lease.switch, "p1", "p1-d1", lid, {"reason": "manual"})
        self.assertEqual(cm.exception.code, "person_disabled")


class ReleaseTest(LeaseCase):
    def setUp(self):
        super().setUp()
        self.person("p1")
        self.person("p2")
        self.account("a1")

    def test_release_then_again_is_idempotent(self):
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        self.assertEqual(self.release("p1-d1", lid), (200, {"released": True}))
        self.assertEqual(self.release("p1-d1", lid), (200, {"released": False}))
        self.assertEqual(self.holders("a1"), 0)

    def test_release_unknown_lease_is_false(self):
        self.assertEqual(self.release("p1-d1", "424242"), (200, {"released": False}))

    def test_release_someone_elses_lease_is_mismatch(self):
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        st, js = self.release("p2-d1", lid)
        self.assertEqual((st, js["code"]), (409, "lease_mismatch"))
        self.assertEqual(self.holders("a1"), 1)

    def test_release_hands_usage_report(self):
        seen = []
        routes_lease.usage_handler = lambda conn, ident, rep, *, now: seen.append(rep)
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        self.release("p1-d1", lid, {"usage_report": {"report_id": "r9"}})
        self.assertEqual(seen, [{"report_id": "r9"}])


class UsageHookTest(LeaseCase):
    def setUp(self):
        super().setUp()
        self.person("p1")
        self.account("a1")
        self.seen = []
        routes_lease.usage_handler = lambda conn, ident, rep, *, now: self.seen.append(
            (ident.person_id, ident.device_id, rep))

    def test_default_handler_records_usage_through_t09(self):
        routes_lease.usage_handler = self._saved_handler
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        rep = {"report_id": "r1", "period_start": "2026-01-01T00:00:00Z", "period_end": "2026-01-01T01:00:00Z",
               "items": [{"account_id": "a1", "start_at": "2026-01-01T00:00:00Z",
                          "end_at": "2026-01-01T01:00:00Z", "credit": 7, "turns": 2}]}
        self.assertEqual(self.renew("p1-d1", lid, None, usage_report=rep)[0], 200)
        self.assertEqual(self.conn.execute("SELECT person_id, device_id, account_id, credit FROM usage").fetchall(),
                         [("p1", "p1-d1", "a1", 7.0)])

    def test_default_handler_rejects_bad_report_and_rolls_back(self):
        routes_lease.usage_handler = self._saved_handler
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        st, js = self.renew("p1-d1", lid, self.quota(4000), usage_report={"report_id": "y"})
        self.assertEqual((st, js["code"]), (400, "invalid_request"))
        self.assertEqual(self.conn.execute("SELECT used FROM account_slots WHERE account_id='a1'").fetchone()[0], 0.0)

    def test_credential_is_the_stored_package_minus_the_long_token(self):
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        stored = json.loads(db.read_account_token(self.conn, self.key, "a1"))
        st, js = self.renew("p1-d1", lid, None, credential_version=0)
        cred = js["credential"]
        self.assertEqual((cred["kind"], cred["version"]), ("short", 4_000_000_000))
        self.assertEqual(set(json.loads(base64.b64decode(cred["data_b64"]))["accounts"]),
                         set(json.loads(base64.b64decode(stored["data_b64"]))["accounts"]))   # 外层没再包一层
        self.assertNotIn(ACCT_SECRET, base64.b64decode(cred["data_b64"]).decode())

    def test_report_passed_through_unchanged_on_acquire_and_renew(self):
        rep = {"report_id": "r1", "items": [{"account_id": "a1", "credit": 3}]}
        lid = self.acquire("p1-d1", usage_report=rep)[1]["lease"]["lease_id"]
        self.renew("p1-d1", lid, None, usage_report=rep)
        self.assertEqual(self.seen, [("p1", "p1-d1", rep), ("p1", "p1-d1", rep)])

    def test_no_report_means_no_call(self):
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        self.renew("p1-d1", lid, None)
        self.assertEqual(self.seen, [])

    def test_rejected_report_fails_request_and_rolls_back_quota(self):
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]

        def reject(conn, ident, rep, *, now):
            raise auth.ApiError(403, "account_not_leased", "没借过")

        routes_lease.usage_handler = reject
        st, js = self.renew("p1-d1", lid, self.quota(4000), usage_report={"report_id": "r"})
        self.assertEqual((st, js["code"]), (403, "account_not_leased"))
        self.assertEqual(self.conn.execute("SELECT used FROM account_slots WHERE account_id='a1'").fetchone()[0], 0.0)


class SecretTest(LeaseCase):
    def test_account_token_only_in_acquire_and_switch_bodies(self):
        self.person("p1")
        self.account("a1", used=9600)
        self.account("a2")
        self.conn.execute("UPDATE account_slots SET used=0 WHERE account_id='a1'")
        with self.assertLogs("poolsvc", level="DEBUG") as logs:
            _, acq = self.acquire("p1-d1")
            lid = acq["lease"]["lease_id"]
            _, ren = self.renew("p1-d1", lid, self.quota(9600))
            self.switch("p1-d1", lid)
            self.release("p1-d1", lid)
            self.renew("p1-d1", "abc", None)
            self.acquire("p1-d1", usage_report=[1])
            self.app.handle("GET", "/health", {}, 0, io.BytesIO(b""))   # 保证至少一条日志
        text = "\n".join(logs.output)
        self.assertNotIn(ACCT_SECRET, text)
        self.assertNotIn(TOKEN, text)
        self.assertNotIn("data_b64", text)
        self.assertNotIn(ACCT_SECRET, json.dumps(ren))
        audit_dump = json.dumps(self.conn.execute("SELECT * FROM audit").fetchall())
        self.assertNotIn(ACCT_SECRET, audit_dump)
        self.assertNotIn(TOKEN, audit_dump)
        alerts_dump = json.dumps(self.conn.execute("SELECT * FROM alerts").fetchall())
        self.assertNotIn(ACCT_SECRET, alerts_dump)
        self.assertNotIn(ACCT_SECRET.encode(), self.db_bytes())

    def test_error_bodies_carry_no_token(self):
        self.person("p1")
        st, js = self.acquire("p1-d1")
        self.assertEqual(st, 409)
        self.assertNotIn(ACCT_SECRET, json.dumps(js))
        self.assertNotIn(TOKEN, json.dumps(js))


if __name__ == "__main__":
    unittest.main()
