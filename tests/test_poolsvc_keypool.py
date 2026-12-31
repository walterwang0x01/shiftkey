"""Key 池测试：表/加密、开关、专用令牌隔离、独占租约、会话粘性、模型过滤、账本与限流、告警联动。"""
from __future__ import annotations

import io
import json
import sqlite3
import unittest
from unittest import mock

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S

from poolsvc import alerts, audit, config, crypto, db, http_app, jobs_keypool, key_lease, key_store, routes_keys

K1 = "ksk_TESTKEY1111111111AAAA"
K2 = "ksk_TESTKEY2222222222BBBB"
K3 = "ksk_TESTKEY3333333333CCCC"


class KeyPoolCase(S.PoolCase):
    def setUp(self):
        super().setUp()
        self.cfg = config.load(overrides={"data_dir": self.tmp})
        self.app = http_app.App(self.cfg, self.key, clock=self.clock.now)
        routes_keys.register(self.app)
        from poolsvc import routes_lease
        routes_lease.register(self.app)
        self.kdev_tokens = {}

    # ---------- 造数据与请求 ----------
    def person(self, pid, role="user"):
        db.add_person(self.conn, pid, "人-" + pid, now=self.clock.now(), role=role)

    def legacy_device(self, name="legacy1", pid="pl", role="admin"):
        self.person(pid, role)
        tok = "legacy-token-" + name
        db.add_device(self.conn, "dev-" + name, pid, tok, now=self.clock.now())
        return tok

    def admin_token(self):
        if not hasattr(self, "_adm_tok"):
            self._adm_tok = self.legacy_device("adm1", "padm", "admin")
        return self._adm_tok

    def call(self, bearer, method, path, body=None, cookie=None):
        raw = b"" if body is None else json.dumps(body).encode()
        headers = {}
        if bearer:
            headers["Authorization"] = "Bearer " + bearer
        if cookie:
            headers["Cookie"] = cookie
        resp = self.app.handle(method, path, headers, len(raw), io.BytesIO(raw))
        try:
            js = json.loads(resp.body)
        except ValueError:
            js = None
        return resp.status, js, resp

    def enable_keypool(self, extra=None):
        tok = self.admin_token()
        changes = {"keypool_enabled": 1, "keypool_low_threshold": 1}
        changes.update(extra or {})
        st, js, _ = self.call(tok, "PUT", "/api/v1/admin/keys/settings", {"changes": changes})
        self.assertEqual(st, 200, js)
        return tok

    def add_key(self, alias, key_text, quota_limit=1000.0, extra=None):
        body = {"alias": alias, "api_key": key_text, "quota_limit": quota_limit,
                "confirm_overage_off": True}
        body.update(extra or {})
        return self.call(self.admin_token(), "POST", "/api/v1/admin/keys", body)

    def make_kdev(self, name="runner-1", max_leases=1, enabled=True):
        if enabled:
            self.enable_keypool()
        st, js, _ = self.call(self.admin_token(), "POST", "/api/v1/admin/key-devices",
                              {"name": name, "max_leases": max_leases})
        self.assertEqual(st, 200, js)
        self.kdev_tokens[name] = js["token"]
        return name, js["id"], js["token"]

    def acquire(self, dev_name, **body):
        return self.call(self.kdev_tokens[dev_name], "POST", "/api/v1/keys/lease", body)


class DisabledSwitchTests(KeyPoolCase):
    def test_default_disabled_and_endpoints_return_503_with_retry_after(self):
        st, js, resp = self.call(None, "GET", "/api/v1/admin/keys/enabled", cookie=self._admin_cookie())
        self.assertEqual((st, js), (200, {"enabled": False}))
        for method, path in (("POST", "/api/v1/keys/lease"), ("GET", "/api/v1/admin/keys"),
                             ("POST", "/api/v1/admin/key-devices"), ("GET", "/api/v1/admin/keys/settings")):
            bearer = self.legacy_device("legacy" + path[-3:], "u_" + str(abs(hash(path)) % 9999))
            st, js, resp = self.call(bearer, method, path, {} if method == "POST" else None)
            self.assertEqual(st, 503, (path, st, js))
            self.assertEqual(js["code"], "keypool_disabled")
            self.assertEqual(resp.headers.get("Retry-After"), "30")
        # 关闭时定时任务不动数据
        runner = type("R", (), {})()
        from poolsvc.jobs_runner import JobRunner, JobContext
        jr = JobRunner(self.app)
        jobs_keypool.register(jr)
        for name in ("key_lease_expire", "key_cycle_reset", "key_spike"):
            jr.run_now(name)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM key_accounts").fetchone()[0], 0)

    def _admin_cookie(self):
        from poolsvc import auth
        self.person("pcookie", "admin")
        tok = auth.create_web_session(self.conn, "pcookie", now=self.clock.now(), ttl=3600)
        return "%s=%s" % (auth.SESSION_COOKIE, tok)


class AdminAndAuthTests(KeyPoolCase):
    def test_settings_validation_and_admin_only(self):
        st, js, _ = self.call(self.admin_token(), "PUT", "/api/v1/admin/keys/settings",
                              {"changes": {"keypool_switch_pct": 96, "keypool_stop_pct": 95}})
        self.assertEqual(st, 400, js)
        st, _, _ = self.call(self.admin_token(), "PUT", "/api/v1/admin/keys/settings",
                             {"changes": {"keypool_lease_ttl": 200, "keypool_renew_secs": 300}})
        self.assertEqual(st, 400)
        st, _, _ = self.call(self.admin_token(), "PUT", "/api/v1/admin/keys/settings",
                             {"changes": {"pool_switch_at": 1}})
        self.assertEqual(st, 400, "旧配置项不能通过 Key 设置接口改")
        # 非管理员角色设备令牌改不了设置
        utok = self.legacy_device("usr1", "pusr", "user")
        st, _, _ = self.call(utok, "PUT", "/api/v1/admin/keys/settings", {"changes": {"keypool_enabled": 1}})
        self.assertEqual(st, 403)

    def test_turning_master_switch_off_returns_200_and_disables_endpoints(self):
        tok = self.enable_keypool()
        st, js, _ = self.call(tok, "PUT", "/api/v1/admin/keys/settings", {"changes": {"keypool_enabled": 0}})
        self.assertEqual(st, 200, js)
        self.assertEqual(js["items"]["keypool_enabled"], 0)
        st, js, _ = self.call(None, "GET", "/api/v1/admin/keys/enabled", cookie=None)
        # GET enabled requires VIEWER auth -> pass admin token
        st, js, _ = self.call(tok, "GET", "/api/v1/admin/keys/enabled")
        self.assertEqual((st, js), (200, {"enabled": False}))
        st, _, _ = self.call(tok, "GET", "/api/v1/admin/keys")
        self.assertEqual(st, 503)

    def test_add_requires_overage_off_and_valid_ksk_and_no_plaintext_anywhere(self):
        self.enable_keypool()
        st, _, _ = self.call(self.admin_token(), "POST", "/api/v1/admin/keys",
                             {"alias": "a", "api_key": K1, "quota_limit": 1000, "confirm_overage_off": False})
        self.assertEqual(st, 400)
        st, _, _ = self.call(self.admin_token(), "POST", "/api/v1/admin/keys",
                             {"alias": "a", "api_key": "not-a-key", "confirm_overage_off": True})
        self.assertEqual(st, 400)
        st, js, _ = self.add_key("账号A", K1)
        self.assertEqual(st, 200, js)
        st, _, _ = self.add_key("账号A", K2)
        self.assertEqual(st, 409)
        st, js, _ = self.call(self.admin_token(), "GET", "/api/v1/admin/keys")
        self.assertEqual(st, 200)
        dumped = json.dumps(js)
        self.assertNotIn(K1, dumped)
        self.assertNotIn("key_cipher", dumped)
        # 数据库原始字节里不含明文 Key（密文落库）
        self.assertNotIn(K1.encode(), self.db_bytes())

    def test_token_isolation_between_key_and_legacy_devices(self):
        self.enable_keypool()
        old_tok = self.legacy_device("old1", "pu1", "admin")
        dname, _did, ktok = self.make_kdev("kd-iso", 1)
        # 旧设备令牌调 Key 接口 -> 401
        st, _, _ = self.call(old_tok, "POST", "/api/v1/keys/lease", {})
        self.assertEqual(st, 401)
        # Key 专用令牌调旧租约接口 -> 401
        st, _, _ = self.call(ktok, "POST", "/api/v1/leases/acquire", {"person_id": "pu1"})
        self.assertEqual(st, 401)
        # Key 专用令牌调管理接口 -> 401
        st, _, _ = self.call(ktok, "GET", "/api/v1/admin/keys")
        self.assertEqual(st, 401)
        # 吊销专用令牌后立即失效
        devs = self.call(self.admin_token(), "GET", "/api/v1/admin/key-devices")[1]["items"]
        self.call(self.admin_token(), "POST", f"/api/v1/admin/key-devices/{devs[0]['id']}/revoke")
        st, _, _ = self.call(ktok, "POST", "/api/v1/keys/lease", {})
        self.assertEqual(st, 401)

    def test_audit_redacts_ksk_strings_everywhere(self):
        audit.write(self.conn, "actor-" + K1, "test", "target-" + K2, {"note": "prefix " + K1, "k": K2},
                    [K3], now=self.clock.now())
        rows = audit.query(self.conn, actor=None)
        blob = self.db_bytes().decode("latin1")
        for secret in (K1, K2, K3):
            self.assertNotIn(secret, blob)
        self.assertIn(audit.REDACTED, blob)


class LeaseLifecycleTests(KeyPoolCase):
    def test_single_active_lease_per_key_and_per_device_cap(self):
        self.enable_keypool()
        self.add_key("k1", K1)
        self.add_key("k2", K2)
        # k1 用量更少，优先分到 k1
        self.call(self.admin_token(), "POST", "/api/v1/admin/keys/calibrate" if False else
                  f"/api/v1/admin/keys/{self._kid('k2')}/calibrate", {"used": 100, "quota_limit": 1000})
        _, _, k1tok = self.make_kdev("r1", 1, enabled=False)
        _, _, k2tok = self.make_kdev("r2", 1, enabled=False)
        self.kdev_tokens["r1"] = k1tok
        self.kdev_tokens["r2"] = k2tok
        st, j1, _ = self.acquire("r1", holder="w1", session_id="s1")
        self.assertEqual(st, 200, j1)
        self.assertEqual(j1["key"], K1)
        # 同一设备超额再领 -> 409 device_busy
        st, js, _ = self.acquire("r1", holder="w1b", session_id="s2")
        self.assertEqual(st, 409)
        self.assertEqual(js["code"], "device_busy")
        # 另一台设备只能领到 k2
        st, j2, _ = self.acquire("r2", holder="w2", session_id="s3")
        self.assertEqual(st, 200, j2)
        self.assertEqual(j2["key"], K2)
        # 第三台设备无 Key 可借 -> 503 + Retry-After
        _, _, k3tok = self.make_kdev("r3", 1, enabled=False)
        self.kdev_tokens["r3"] = k3tok
        st, js, resp = self.acquire("r3")
        self.assertEqual(st, 503)
        self.assertEqual(resp.headers.get("Retry-After"), "30")
        # 别人不能释放/续租 k1 的租约
        st, _, _ = self.call(k2tok, "POST", f"/api/v1/keys/leases/{j1['lease_id']}/release", {})
        self.assertEqual(st, 409)
        self.assertEqual(self._kid_used("k1"), 0)
        # 正常释放并记用量，重复释放幂等
        st, _, _ = self.call(k1tok, "POST", f"/api/v1/keys/leases/{j1['lease_id']}/release",
                             {"turn_credits": 12.5, "trusted": True, "reason": "done"})
        self.assertEqual(st, 200)
        st, _, _ = self.call(k1tok, "POST", f"/api/v1/keys/leases/{j1['lease_id']}/release",
                             {"turn_credits": 12.5, "trusted": True, "reason": "done"})
        self.assertEqual(st, 200)
        self.assertAlmostEqual(self._kid_used("k1"), 12.5)

    def _kid(self, alias):
        return self.conn.execute("SELECT id FROM key_accounts WHERE alias=?", (alias,)).fetchone()[0]

    def _kid_used(self, alias):
        return self.conn.execute("SELECT used FROM key_accounts WHERE alias=?", (alias,)).fetchone()[0]

    def test_expired_unswept_lease_does_not_block_reacquire_and_strict_renew_expiry(self):
        self.enable_keypool(extra={"keypool_lease_ttl": 100, "keypool_renew_secs": 20, "keypool_grace_secs": 10})
        self.add_key("k1", K1)
        _, _, ktok = self.make_kdev("rexp", 1, enabled=False)
        self.kdev_tokens["rexp"] = ktok
        st, j1, _ = self.acquire("rexp")
        self.assertEqual(st, 200)
        # 推进 120 秒：超过 expires_at(100) 但还没到 grace 后的宽限终点? 100+10=110 < 120 -> 已过宽限但定时任务未跑
        self.clock.advance(120)
        # 宽限期内不能再续租（方案硬约束：now >= expires_at 即 lease_expired）
        self.clock.set(self.clock.now() - 15)  # 回到 expires_at+5 时刻（宽限内）
        st, js, _ = self.call(ktok, "POST", f"/api/v1/keys/leases/{j1['lease_id']}/renew", {})
        self.assertEqual(st, 409)
        self.assertEqual(js["code"], "lease_expired")
        # 回到现在（已过宽限），即使定时任务没扫，也能立即领到同一把 Key
        self.clock.advance(15)
        st, j2, _ = self.acquire("rexp", session_id="fresh")
        self.assertEqual(st, 200, j2)
        self.assertNotEqual(j1["lease_id"], j2["lease_id"])

    def test_sticky_session_resume_ok_and_cross_key_flag(self):
        self.enable_keypool()
        self.add_key("k1", K1)
        self.add_key("k2", K2)
        _, _, ta = self.make_kdev("sa", 5, enabled=False)
        self.kdev_tokens["sa"] = ta
        st, j1, _ = self.acquire("sa", session_id="sess-1")
        self.assertFalse(j1["resume_ok"])   # 全新会话首次领租约，没有旧会话可续
        k1 = j1["key"]
        self.call(ta, "POST", f"/api/v1/keys/leases/{j1['lease_id']}/release", {"reason": "done"})
        # 同会话回来优先拿回 k1
        st, j2, _ = self.acquire("sa", session_id="sess-1")
        self.assertEqual(j2["key"], k1)
        self.assertTrue(j2["resume_ok"])
        # 占住 k1，让同会话sess-2 拿 k2 -> 非粘性首借且 resume_across_keys=0 -> resume_ok=False
        st, j3, _ = self.acquire("sa", session_id="sess-2")
        self.assertEqual(j3["key"], K2)
        self.assertFalse(j3["resume_ok"])

    def test_model_filter_known_and_unknown_policy(self):
        self.enable_keypool()
        self.add_key("k1", K1, extra={"models": ["auto", "claude-haiku-5.5"]})
        self.add_key("k2", K2, extra={"models": ["claude-sonnet-5.5"]})
        _, _, tk = self.make_kdev("mk", 5, enabled=False)
        self.kdev_tokens["mk"] = tk
        st, j, _ = self.acquire("mk", model="claude-haiku-5.5")
        self.assertEqual(j["key"], K1)
        self.call(tk, "POST", f"/api/v1/keys/leases/{j['lease_id']}/release", {"reason": "done"})
        st, j, _ = self.acquire("mk", model="claude-sonnet-5.5")
        self.assertEqual(j["key"], K2)
        # 两个已知模型都不含不存在的模型 -> 503
        self.call(tk, "POST", f"/api/v1/keys/leases/{j['lease_id']}/release", {"reason": "done"})
        st, _, _ = self.acquire("mk", model="claude-opus-nonexistent")
        self.assertEqual(st, 503)
        # 手动维护模型列表接口
        kid = self.conn.execute("SELECT id FROM key_accounts WHERE alias='k1'").fetchone()[0]
        st, _, _ = self.call(self.admin_token(), "POST", f"/api/v1/admin/keys/{kid}/models",
                             {"models": ["claude-opus-5.5"]})
        self.assertEqual(st, 200)
        st, j, _ = self.acquire("mk", model="claude-opus-5.5")
        self.assertEqual(j["key"], K1)


class QuotaAndJobsTests(KeyPoolCase):
    def test_switch_next_quota_error_threshold_and_exhausted(self):
        self.enable_keypool(extra={"keypool_switch_pct": 80, "keypool_stop_pct": 95, "keypool_node_reserve": 0})
        self.add_key("k1", K1)
        kid = self.conn.execute("SELECT id FROM key_accounts WHERE alias='k1'").fetchone()[0]
        _, _, tk = self.make_kdev("q1", 5, enabled=False)
        self.kdev_tokens["q1"] = tk
        # 校准到 800（switch=80%） -> renew 返回 switch_next，但 stop(95%) 未到
        self.call(self.admin_token(), "POST", f"/api/v1/admin/keys/{kid}/calibrate",
                  {"used": 800, "quota_limit": 1000})
        st, j, _ = self.acquire("q1")
        st, r, _ = self.call(tk, "POST", f"/api/v1/keys/leases/{j['lease_id']}/renew", {})
        self.assertEqual(r["state"], "switch_next")
        # quota_error 且用量已超 0.9*stop_line(=855)，连续 3 次才转 exhausted
        self.call(self.admin_token(), "POST", f"/api/v1/admin/keys/{kid}/calibrate",
                  {"used": 900, "quota_limit": 1000})
        for i in range(3):
            lid = j["lease_id"]
            self.call(tk, "POST", f"/api/v1/keys/leases/{lid}/release",
                      {"turn_credits": 0, "trusted": True, "reason": "quota_error"})
            self.clock.advance(700)   # 越过 600s 冷却
            if i < 2:
                st, j, _ = self.acquire("q1")
                self.assertEqual(st, 200)
        status = self.conn.execute("SELECT status FROM key_accounts WHERE id=?", (kid,)).fetchone()[0]
        self.assertEqual(status, "exhausted")

    def test_hourly_spike_cools_key_and_alerts_flow_with_recovery(self):
        self.enable_keypool(extra={"keypool_spike_per_hour": 200, "keypool_low_threshold": 2})
        self.add_key("k1", K1)
        _, _, tk = self.make_kdev("sp1", 10, enabled=False)
        self.kdev_tokens["sp1"] = tk
        st, j, _ = self.acquire("sp1")
        self.call(tk, "POST", f"/api/v1/keys/leases/{j['lease_id']}/release",
                  {"turn_credits": 250, "trusted": True, "reason": "done"})
        jobs_keypool.check_spike(type("C", (), {"conn": self.conn, "app": self.app, "now": self.clock.now()})())
        row = self.conn.execute("SELECT cooldown_until FROM key_accounts WHERE alias='k1'").fetchone()
        self.assertGreater(row[0], self.clock.now())

        # 打通 alerts.check_alerts 发卡与恢复链路（假 notify.send_card 记录发送）
        sent = []
        with mock.patch.object(alerts.notify, "send_card", side_effect=lambda app, text, card: sent.append(text) or True):
            alerts.check_alerts(self.conn, self.app, self.clock.now())
        self.assertTrue(any("Key" in s for s in sent), sent)
        # 消除全部异常条件：pause 掉 spike 的小时窗口影响? 将阈值调高并校准 + 加第二把 Key 满足 low 阈值
        self.call(self.admin_token(), "PUT", "/api/v1/admin/keys/settings",
                  {"changes": {"keypool_spike_per_hour": 0, "keypool_low_threshold": 1}})
        kid = self.conn.execute("SELECT id FROM key_accounts WHERE alias='k1'").fetchone()[0]
        self.call(self.admin_token(), "POST", f"/api/v1/admin/keys/{kid}/calibrate",
                  {"used": 10, "quota_limit": 1000})
        self.conn.execute("UPDATE key_accounts SET cooldown_until=0 WHERE id=?", (kid,))
        sent.clear()
        with mock.patch.object(alerts.notify, "send_card", side_effect=lambda app, text, card: sent.append(text) or True):
            alerts.check_alerts(self.conn, self.app, self.clock.now())
        self.assertTrue(sent, "条件消失后应发送恢复卡片且不抛 KeyError")
        remaining = self.conn.execute("SELECT COUNT(*) FROM alerts WHERE handled=0 AND type LIKE 'key_%'").fetchone()[0]
        self.assertEqual(remaining, 0)

    def test_monthly_cycle_reset_restores_exhausted_once_per_cycle(self):
        self.enable_keypool()
        self.add_key("k1", K1, quota_limit=1000, extra={"reset_day": "2026-12-15"})
        kid = self.conn.execute("SELECT id FROM key_accounts WHERE alias='k1'").fetchone()[0]
        self.conn.execute("UPDATE key_accounts SET used=900, status='exhausted' WHERE id=?", (kid,))
        self.clock.advance(40 * 86400)   # 跨到下一年/下月新周期
        jobs_keypool.reset_cycle(type("C", (), {"conn": self.conn, "app": self.app, "now": self.clock.now()})())
        used, status, per1 = self.conn.execute("SELECT used, status, period FROM key_accounts WHERE id=?", (kid,)).fetchone()
        self.assertEqual((used, status), (0, "available"))
        # 同一周期再跑不会二次清零新用量
        self.conn.execute("UPDATE key_accounts SET used=33 WHERE id=?", (kid,))
        jobs_keypool.reset_cycle(type("C", (), {"conn": self.conn, "app": self.app, "now": self.clock.now()})())
        self.assertEqual(self.conn.execute("SELECT used FROM key_accounts WHERE id=?", (kid,)).fetchone()[0], 33)


if __name__ == "__main__":
    unittest.main()
