"""Key 池二期：最小租约间隔、启动抖动、模型偏好、出口 IP / 时段异常告警。"""
from __future__ import annotations

import io
import json
import unittest
from datetime import datetime, timezone
from unittest import mock

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S

from poolsvc import alerts, config, db, http_app, key_lease, routes_keys

K1 = "ksk_PHASE2KEY11111111AAAA"
K2 = "ksk_PHASE2KEY22222222BBBB"


class Phase2Case(S.PoolCase):
    def setUp(self):
        super().setUp()
        self.cfg = config.load(overrides={"data_dir": self.tmp})
        self.app = http_app.App(self.cfg, self.key, clock=self.clock.now)
        routes_keys.register(self.app)
        self.tokens = {}

    def person(self, pid, role="user"):
        db.add_person(self.conn, pid, "人-" + pid, now=self.clock.now(), role=role)

    def admin_token(self):
        if not hasattr(self, "_adm_tok"):
            self.person("padm", "admin")
            tok = "legacy-token-adm"
            db.add_device(self.conn, "dev-adm", "padm", tok, now=self.clock.now())
            self._adm_tok = tok
        return self._adm_tok

    def call(self, bearer, method, path, body=None, cookie=None, headers=None, peer=""):
        raw = b"" if body is None else json.dumps(body).encode()
        h = dict(headers or {})
        if bearer:
            h["Authorization"] = "Bearer " + bearer
        if cookie:
            h["Cookie"] = cookie
        resp = self.app.handle(method, path, h, len(raw), io.BytesIO(raw), peer=peer)
        try:
            js = json.loads(resp.body)
        except ValueError:
            js = None
        return resp.status, js, resp

    def enable(self, **changes):
        ch = {"keypool_enabled": 1, "keypool_low_threshold": 1}
        ch.update(changes)
        st, js, _ = self.call(self.admin_token(), "PUT", "/api/v1/admin/keys/settings", {"changes": ch})
        self.assertEqual(st, 200, js)
        return js

    def add_key(self, alias, key_text, models=None, quota_limit=1000.0):
        body = {"alias": alias, "api_key": key_text, "quota_limit": quota_limit, "confirm_overage_off": True}
        if models is not None:
            body["models"] = models
        st, js, _ = self.call(self.admin_token(), "POST", "/api/v1/admin/keys", body)
        self.assertEqual(st, 200, js)
        return js["item"]["id"]

    def make_dev(self, name, max_leases=5):
        st, js, _ = self.call(self.admin_token(), "POST", "/api/v1/admin/key-devices",
                              {"name": name, "max_leases": max_leases})
        self.assertEqual(st, 200, js)
        self.tokens[name] = js["token"]
        return js["token"]

    def acquire(self, dev, headers=None, peer="", **body):
        return self.call(self.tokens[dev], "POST", "/api/v1/keys/lease", body, headers=headers, peer=peer)

    def release(self, dev, lease_id, **body):
        return self.call(self.tokens[dev], "POST", f"/api/v1/keys/leases/{lease_id}/release", body)

    def kid(self, alias):
        return self.conn.execute("SELECT id FROM key_accounts WHERE alias=?", (alias,)).fetchone()[0]


class PacingTests(Phase2Case):
    def test_min_interval_blocks_non_sticky_but_not_sticky(self):
        self.enable(keypool_min_interval_secs=60, keypool_lease_ttl=600, keypool_grace_secs=10)
        self.add_key("k1", K1)
        self.make_dev("d1", 5)
        st, j1, _ = self.acquire("d1", session_id="s1")
        self.assertEqual(st, 200, j1)
        self.release("d1", j1["lease_id"])
        # 非粘性（新会话）立即再借：被最小间隔挡住
        st, js, _ = self.acquire("d1", session_id="s2")
        self.assertEqual(st, 503, js)
        self.clock.advance(30)
        st, _, _ = self.acquire("d1", session_id="s2")
        self.assertEqual(st, 503)
        self.clock.advance(31)
        st, j2, _ = self.acquire("d1", session_id="s2")
        self.assertEqual(st, 200, j2)
        # 同会话粘性回来，不受最小间隔限制
        self.release("d1", j2["lease_id"])
        st, j3, _ = self.acquire("d1", session_id="s2")
        self.assertEqual(st, 200, j3)
        self.assertEqual(j3["key_id"], j2["key_id"])

    def test_start_jitter_delay_bounds_and_disable(self):
        self.enable(keypool_start_jitter_secs=10)
        self.add_key("k1", K1)
        self.make_dev("d1", 5)
        with mock.patch("poolsvc.key_lease.random.uniform", return_value=4.25) as m:
            st, j, _ = self.acquire("d1")
        self.assertEqual(st, 200, j)
        self.assertEqual(j["start_delay_secs"], 4.25)
        m.assert_called_once_with(0.0, 10.0)
        self.release("d1", j["lease_id"])
        self.enable(keypool_start_jitter_secs=0)
        st, j2, _ = self.acquire("d1", session_id="other")
        self.assertEqual(st, 200, j2)
        self.assertEqual(j2["start_delay_secs"], 0.0)


class ModelPreferenceTests(Phase2Case):
    def test_preference_primary_then_fallback_and_returned_model(self):
        prefs = json.dumps({"claude-sonnet-5.5": ["claude-sonnet-5.5", "claude-haiku-5.5"]})
        self.enable(keypool_model_preferences=prefs)
        k1 = self.add_key("k1", K1, models=["claude-haiku-5.5"])
        k2 = self.add_key("k2", K2, models=["claude-sonnet-5.5"])
        self.make_dev("d1", 5)
        # 请求 sonnet：优先给支持主模型的 k2
        st, j, _ = self.acquire("d1", model="claude-sonnet-5.5", session_id="s1")
        self.assertEqual(st, 200, j)
        self.assertEqual(j["key_id"], k2)
        self.assertEqual(j["model"], "claude-sonnet-5.5")
        self.release("d1", j["lease_id"])
        # 暂停 k2 后：稳定回落到 k1 的 haiku，并在响应里返回实际模型
        self.call(self.admin_token(), "POST", f"/api/v1/admin/keys/{k2}/pause", {})
        st, j2, _ = self.acquire("d1", model="claude-sonnet-5.5", session_id="s2")
        self.assertEqual(st, 200, j2)
        self.assertEqual(j2["key_id"], k1)
        self.assertEqual(j2["model"], "claude-haiku-5.5")
        self.release("d1", j2["lease_id"])
        # 请求模型偏好列表（models）同样按顺序解析
        st, j3, _ = self.acquire("d1", models=["claude-sonnet-5.5"], session_id="s3")
        self.assertEqual(st, 200, j3)
        self.assertEqual(j3["model"], "claude-haiku-5.5")

    def test_preference_settings_validation_and_snapshot(self):
        tok = self.admin_token()
        self.enable()
        for bad in ("not json", '["a"]', '{"x": []}', '{"x": [1]}'):
            st, js, _ = self.call(tok, "PUT", "/api/v1/admin/keys/settings",
                                  {"changes": {"keypool_model_preferences": bad}})
            self.assertEqual(st, 400, (bad, js))
        st, js, _ = self.call(tok, "PUT", "/api/v1/admin/keys/settings",
                              {"changes": {"keypool_model_preferences": '{"a": ["a", "b"]}'}})
        self.assertEqual(st, 200, js)
        self.assertEqual(js["items"]["keypool_model_preferences"], '{"a": ["a", "b"]}')
        st, js, _ = self.call(tok, "GET", "/api/v1/admin/keys/settings")
        self.assertEqual(st, 200)
        self.assertIn("keypool_start_jitter_secs", js["items"])
        self.assertIn("keypool_egress_max_ips", js["items"])


class AnomalyAlertTests(Phase2Case):
    def test_egress_ip_tracking_peer_fallback_and_alert_recovery(self):
        self.enable(keypool_egress_max_ips=1, keypool_egress_window_secs=3600)
        kid = self.add_key("k1", K1)
        self.make_dev("d1", 5)
        st, j1, _ = self.acquire("d1", session_id="s1", headers={"X-Forwarded-For": "198.51.100.1"})
        self.assertEqual(st, 200, j1)
        self.release("d1", j1["lease_id"])
        # 没有 X-Forwarded-For 时用 TCP 对端地址
        st, j2, _ = self.acquire("d1", session_id="s2", peer="203.0.113.9")
        self.assertEqual(st, 200, j2)
        self.release("d1", j2["lease_id"])
        ips = {r[0]: r[1] for r in self.conn.execute(
            "SELECT ip, leases FROM key_egress_ips WHERE key_id=?", (kid,)).fetchall()}
        self.assertEqual(ips, {"198.51.100.1": 1, "203.0.113.9": 1})
        cond = key_lease.alert_conditions(self.conn, self.cfg, self.clock.now())
        self.assertIn(("key_ip_anomaly", kid), cond)
        sent = []
        with mock.patch.object(alerts.notify, "send_card", side_effect=lambda app, text, card: sent.append(text) or True):
            alerts.check_alerts(self.conn, self.app, self.clock.now())
        self.assertTrue(any("出口 IP" in s for s in sent), sent)
        row = self.conn.execute("SELECT COUNT(*) FROM alerts WHERE type='key_ip_anomaly' AND target=? AND handled=0",
                                (kid,)).fetchone()[0]
        self.assertEqual(row, 1)
        # 窗口过后条件消失（告警恢复）
        self.clock.advance(4000)
        self.assertNotIn(("key_ip_anomaly", kid), key_lease.alert_conditions(self.conn, self.cfg, self.clock.now()))

    def test_quiet_hour_share_alert(self):
        self.enable(keypool_quiet_share_pct=50, keypool_quiet_min_leases=4,
                    keypool_quiet_start_hour=1, keypool_quiet_end_hour=6, keypool_utc_offset_hours=8)
        kid = self.add_key("k1", K1)
        self.make_dev("d1", 5)
        # UTC 18:00 == 东八区 02:00（安静时段）
        base = datetime(2026, 12, 30, 18, 0, tzinfo=timezone.utc).timestamp()
        self.clock.set(base)
        for i in range(4):
            st, j, _ = self.acquire("d1", session_id="q%d" % i)
            self.assertEqual(st, 200, j)
            self.release("d1", j["lease_id"])
        cond = key_lease.alert_conditions(self.conn, self.cfg, self.clock.now())
        self.assertIn(("key_time_anomaly", kid), cond)
        self.assertIn("4/4", cond[("key_time_anomaly", kid)])
        # 推进到 UTC 次日 06:00 之后（旧 4 次租约滑出 24h 窗口），再在东八区 14:00 跑 4 次
        self.clock.set(datetime(2027, 1, 1, 6, 0, tzinfo=timezone.utc).timestamp())
        for i in range(4):
            st, j, _ = self.acquire("d1", session_id="w%d" % i)
            self.assertEqual(st, 200, j)
            self.release("d1", j["lease_id"])
        cond2 = key_lease.alert_conditions(self.conn, self.cfg, self.clock.now())
        self.assertNotIn(("key_time_anomaly", kid), cond2)

    def test_phase2_settings_validation(self):
        tok = self.admin_token()
        self.enable()
        bad_cases = [
            {"keypool_min_interval_secs": -1},
            {"keypool_start_jitter_secs": -0.5},
            {"keypool_quiet_start_hour": 24},
            {"keypool_quiet_end_hour": -1},
            {"keypool_quiet_share_pct": 101},
            {"keypool_utc_offset_hours": 15},
            {"keypool_egress_max_ips": -1},
            {"keypool_model_preferences": 123},
        ]
        for ch in bad_cases:
            st, js, _ = self.call(tok, "PUT", "/api/v1/admin/keys/settings", {"changes": ch})
            self.assertEqual(st, 400, (ch, js))


if __name__ == "__main__":
    unittest.main()
