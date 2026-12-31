"""Key 池自动模型检测：kiro-cli 输出解析、临时 HOME 隔离、定时探测、管理接口 probe-models。"""
from __future__ import annotations

import glob
import io
import json
import logging
import os
import tempfile
import unittest
from unittest import mock

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S

from poolsvc import audit, config, db, http_app, jobs_keypool, jobs_runner, key_models_probe, key_store, routes_keys

K1 = "ksk_MODELPROBE11111111AAAA"
K2 = "ksk_MODELPROBE22222222BBBB"


def write_kiro(directory, body):
    p = os.path.join(directory, "kiro-cli")
    with open(p, "w", encoding="utf-8") as f:
        f.write("#!" + os.path.realpath("/usr/bin/env") + " python3\n" + body)
    os.chmod(p, 0o755)
    return p


OK_BODY = """import json, os, sys
args = sys.argv[1:]
assert args[:4] == ['chat', '--list-models', '--format', 'json'], args
print(json.dumps({"models": [{"model_id": "claude-haiku-5.5"}, {"model_id": "claude-sonnet-5.5"}]}))
"""

ECHO_BODY = """import json, os, sys
print(json.dumps({"models": [{"model_id": os.environ.get("KIRO_API_KEY", "")}]}))
"""

FAIL_BODY = """import sys
sys.stderr.write("boom\\n")
sys.exit(2)
"""

SLEEP_BODY = """import time
time.sleep(30)
"""


class ProbeParseTests(unittest.TestCase):
    def test_parse_accepts_known_shapes_and_dedups(self):
        p = key_models_probe.parse_models_json
        self.assertEqual(p('{"models": [{"model_id": "a"}, {"modelId": "b"}, {"id": "a"}]}'), ["a", "b"])
        self.assertEqual(p('{"models": ["a", " b ", ""]}'), ["a", "b"])
        self.assertEqual(p('["a", {"model_id": "b"}]'), ["a", "b"])
        self.assertEqual(p("not json"), [])
        self.assertEqual(p(""), [])
        self.assertEqual(p('{"models": 3}'), [])
        self.assertEqual(len(p(json.dumps({"models": [str(i) for i in range(500)]}))), key_models_probe.MAX_MODELS)

    def test_kiro_bin_prefers_existing_executable(self):
        d = S.make_tmp_dir()
        p = write_kiro(d, OK_BODY)
        self.assertEqual(key_models_probe._kiro_bin(p), p)
        self.assertIsNone(key_models_probe._kiro_bin(os.path.join(d, "missing")))
        plain = os.path.join(d, "plain")
        with open(plain, "w") as f:
            f.write("x")
        os.chmod(plain, 0o644)
        self.assertIsNone(key_models_probe._kiro_bin(plain))


class ProbeRunTests(S.PoolCase):
    def setUp(self):
        super().setUp()
        self.cfg = config.load(overrides={"data_dir": self.tmp})
        self.app = http_app.App(self.cfg, self.key, clock=self.clock.now)
        routes_keys.register(self.app)
        self._adm = self.legacy_device("adm1", "padm", "admin")

    def person(self, pid, role="user"):
        db.add_person(self.conn, pid, "人-" + pid, now=self.clock.now(), role=role)

    def legacy_device(self, name, pid, role):
        self.person(pid, role)
        tok = "legacy-token-" + name
        db.add_device(self.conn, "dev-" + name, pid, tok, now=self.clock.now())
        return tok

    def call(self, bearer, method, path, body=None):
        raw = b"" if body is None else json.dumps(body).encode()
        headers = {"Authorization": "Bearer " + bearer} if bearer else {}
        resp = self.app.handle(method, path, headers, len(raw), io.BytesIO(raw))
        try:
            js = json.loads(resp.body)
        except ValueError:
            js = None
        return resp.status, js

    def enable(self, **changes):
        ch = {"keypool_enabled": 1, "keypool_stop_pct": 99}
        ch.update(changes)
        st, js = self.call(self._adm, "PUT", "/api/v1/admin/keys/settings", {"changes": ch})
        self.assertEqual(st, 200, js)

    def add_key(self, alias, text, models=None, force=False):
        body = {"alias": alias, "api_key": text, "quota_limit": 1000, "confirm_overage_off": True}
        if models is not None:
            body["models"] = models
        if force:
            # 开关关闭时接口是 503：测试「关闭状态下任务不动」直接写库造数据
            self.set_enabled(0)
            return key_store.insert_key(self.conn, self.key, text, alias, now=self.clock.now(), quota_limit=1000,
                                        models=models)
        st, js = self.call(self._adm, "POST", "/api/v1/admin/keys", body)
        self.assertEqual(st, 200, js)
        return js["item"]["id"]

    def set_enabled(self, v):
        config.set_value(self.conn, "keypool_enabled", 1 if v else 0)

    def row(self, kid):
        return self.conn.execute("SELECT models_json, models_updated_at, updated_at FROM key_accounts WHERE id=?",
                                 (kid,)).fetchone()

    # ---------- probe()：子进程与隔离 ----------
    def test_probe_success_passes_key_only_via_env_and_cleans_temp_home(self):
        d = S.make_tmp_dir()
        env_seen = os.path.join(d, "env-seen")
        kiro = write_kiro(d, ECHO_BODY)
        before = set(glob.glob(os.path.join(tempfile.gettempdir(), "shiftkey-models-*")))
        models = key_models_probe.probe(kiro, K1, timeout=20)
        self.assertEqual(models, [K1])            # 子进程 env 里确实拿到了 KIRO_API_KEY
        after = set(glob.glob(os.path.join(tempfile.gettempdir(), "shiftkey-models-*")))
        self.assertEqual(after - before, set())   # 临时 HOME 已清理
        del env_seen

    def test_probe_failure_timeout_and_missing_binary_return_none(self):
        d = S.make_tmp_dir()
        self.assertIsNone(key_models_probe.probe(write_kiro(d, FAIL_BODY), K1, timeout=20))
        before = set(glob.glob(os.path.join(tempfile.gettempdir(), "shiftkey-models-*")))
        self.assertIsNone(key_models_probe.probe(write_kiro(d, SLEEP_BODY), K1, timeout=0.5))
        after = set(glob.glob(os.path.join(tempfile.gettempdir(), "shiftkey-models-*")))
        self.assertEqual(after - before, set())
        self.assertIsNone(key_models_probe.probe(os.path.join(d, "nope"), K1, timeout=5))

    def test_probe_output_is_cleaned(self):
        d = S.make_tmp_dir()
        kiro = write_kiro(d, OK_BODY)
        self.assertEqual(key_models_probe.probe(kiro, K1, timeout=20), ["claude-haiku-5.5", "claude-sonnet-5.5"])

    # ---------- probe_one / probe_due ----------
    def test_probe_one_writes_models_audit_and_never_logs_plaintext(self):
        self.enable()
        kid = self.add_key("k1", K1)
        d = S.make_tmp_dir()
        kiro = write_kiro(d, OK_BODY)
        logs = []
        handler = logging.Handler()
        handler.emit = lambda rec: logs.append(rec.getMessage())
        lg = logging.getLogger("poolsvc")
        lg.addHandler(handler)
        try:
            res = key_models_probe.probe_one(self.app, self.conn, kid, self.clock.now() + 10, kiro_bin=kiro)
        finally:
            lg.removeHandler(handler)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["models"], ["claude-haiku-5.5", "claude-sonnet-5.5"])
        mj, mat, upd = self.row(kid)
        self.assertEqual(key_store.load_models(mj), ["claude-haiku-5.5", "claude-sonnet-5.5"])
        self.assertEqual((mat, upd), (self.clock.now() + 10, self.clock.now() + 10))
        acts = self.conn.execute("SELECT actor, action, target FROM audit WHERE action='key_models_probe'").fetchall()
        self.assertEqual([tuple(a) for a in acts], [(key_models_probe.ACTOR, "key_models_probe", kid)])
        self.assertTrue(all(K1 not in m for m in logs))
        self.assertNotIn(K1.encode(), self.db_bytes())

    def test_probe_one_failure_reasons_do_not_touch_row(self):
        self.enable()
        kid = self.add_key("k1", K1)
        d = S.make_tmp_dir()
        before = self.row(kid)
        r = key_models_probe.probe_one(self.app, self.conn, kid, 1.0, kiro_bin=write_kiro(d, FAIL_BODY))
        self.assertEqual((r["ok"], r["reason"]), (False, "probe_failed"))
        with mock.patch.object(key_models_probe, "_kiro_bin", return_value=None):
            self.assertEqual(key_models_probe.probe_one(self.app, self.conn, kid, 1.0)["reason"], "kiro_cli_missing")
        self.assertEqual(key_models_probe.probe_one(self.app, self.conn, "nope", 1.0, kiro_bin=None)["reason"],
                         "not_found")
        self.assertEqual(self.row(kid), before)

    def _ctx(self, kiro_bin, now):
        cfg = config.load(overrides={"data_dir": self.tmp, "keypool_kiro_cli": kiro_bin or ""})
        app = http_app.App(cfg, self.key, clock=lambda: now)
        return jobs_runner.JobContext(app, self.conn, now)

    def test_probe_due_skips_when_host_has_no_kiro_cli(self):
        self.enable()
        kid = self.add_key("k1", K1)
        self.set_enabled(1)
        ctx = self._ctx(None, self.clock.now() + 86401)
        with mock.patch.object(key_models_probe, "_kiro_bin", return_value=None):
            self.assertEqual(key_models_probe.probe_due(ctx), {"skipped": True, "reason": "kiro_cli_missing"})
        self.assertIsNone(self.row(kid)[0])

    def test_probe_due_uses_config_bin_when_not_in_path(self):
        self.enable()
        kid = self.add_key("k1", K1)
        kiro = write_kiro(S.make_tmp_dir(), OK_BODY)
        self.set_enabled(1)
        t0 = self.clock.now()
        self.assertEqual(key_models_probe.probe_due(self._ctx(kiro, t0 + 5)), {"probed": [], "failed": []})  # 刚建先等一个间隔
        out = key_models_probe.probe_due(self._ctx(kiro, t0 + 86401))
        self.assertEqual(out, {"probed": [kid], "failed": []})

    def test_probe_due_respects_interval_cap_and_switch(self):
        self.enable()
        self.set_enabled(1)
        ids = [self.add_key(f"k{i}", K1[:-1] + str(i)) for i in range(7)]
        d = S.make_tmp_dir()
        kiro = write_kiro(d, OK_BODY)
        t0 = self.clock.now()
        out = key_models_probe.probe_due(self._ctx(kiro, t0 + 1))
        self.assertEqual(out, {"probed": [], "failed": []})                    # 刚创建的 Key 先等一个间隔
        out = key_models_probe.probe_due(self._ctx(kiro, t0 + 86401))
        self.assertEqual(len(out["probed"]), key_models_probe.MAX_PER_RUN)     # 每次最多 5 把，未探测过的排最前
        first = set(out["probed"])
        self.assertEqual(first, set(sorted(ids)[:5]))                          # created_at 相同按 id 兜底排序
        out = key_models_probe.probe_due(self._ctx(kiro, t0 + 86402))          # 下一轮挑剩下还没探测过的
        self.assertEqual(set(out["probed"]), set(ids) - first)
        self.assertEqual(len(out["probed"]), 2)
        out = key_models_probe.probe_due(self._ctx(kiro, t0 + 86403))          # 全部刚探测过，不到间隔，跳过
        self.assertEqual(out, {"probed": [], "failed": []})
        # 间隔设为 0 = 关闭
        st, _ = self.call(self._adm, "PUT", "/api/v1/admin/keys/settings", {"changes": {"keypool_models_probe_secs": 0}})
        self.assertEqual(st, 200)
        self.assertEqual(key_models_probe.probe_due(jobs_runner.JobContext(self.app, self.conn, t0 + 99999)),
                         {"skipped": True})

    def test_probe_due_noop_when_keypool_disabled(self):
        self.add_key("k1", K1, force=True)
        ctx = jobs_runner.JobContext(self.app, self.conn, self.clock.now())
        self.assertEqual(key_models_probe.probe_due(ctx), {"skipped": True})
        self.assertIsNone(self.row(self.add_key("k2", K2, force=True))[0])

    def test_probe_due_one_bad_key_does_not_stop_others(self):
        self.enable()
        a = self.add_key("a", K1)
        b = self.add_key("b", K2)
        real = key_models_probe.probe_one

        def flaky(app, conn, kid, now, kiro_bin=None):
            if kid == a:
                raise RuntimeError("kaboom " + K2)
            return real(app, conn, kid, now, kiro_bin)

        clock_now = self.clock.now()
        with mock.patch.object(key_models_probe, "probe_one", side_effect=flaky):
            out = key_models_probe.probe_due(self._ctx(write_kiro(S.make_tmp_dir(), OK_BODY), clock_now + 86401))
        self.assertEqual(out, {"probed": [b], "failed": [a]})

    # ---------- 定时任务挂载 ----------
    def test_key_models_probe_is_registered_by_keypool_jobs_and_real_loader(self):
        jr = jobs_runner.JobRunner(self.app)
        jobs_keypool.register(jr)
        self.assertIn("key_models_probe", jr.jobs)
        fresh = http_app.App(self.cfg, self.key, clock=self.clock.now)
        jr2 = jobs_runner.JobRunner(fresh)
        found = jobs_runner.discover(fresh, jr2)
        self.assertIn("jobs_keypool", found)
        self.assertIn("key_models_probe", jr2.jobs)

    # ---------- 管理接口 ----------
    def test_probe_endpoint_admin_only_and_maps_results(self):
        self.enable()
        kid = self.add_key("k1", K1)
        d = S.make_tmp_dir()
        # 非管理员 403
        user = self.legacy_device("user1", "puser", "user")
        self.assertEqual(self.call(user, "POST", f"/api/v1/admin/keys/{kid}/probe-models", {})[0], 403)
        # 主机无 kiro-cli -> ok=false + 中文说明
        with mock.patch.object(key_models_probe, "_kiro_bin", return_value=None):
            st, js = self.call(self._adm, "POST", f"/api/v1/admin/keys/{kid}/probe-models", {})
        self.assertEqual(st, 200, js)
        self.assertEqual((js["ok"], js["count"]), (False, 0))
        self.assertIn("kiro-cli", js["message"])
        # 成功
        with mock.patch.object(key_models_probe, "_kiro_bin", return_value=write_kiro(d, OK_BODY)):
            st, js = self.call(self._adm, "POST", f"/api/v1/admin/keys/{kid}/probe-models", {})
        self.assertEqual((st, js["ok"], js["count"]), (200, True, 2))
        self.assertEqual(js["models"], ["claude-haiku-5.5", "claude-sonnet-5.5"])
        st, js = self.call(self._adm, "GET", "/api/v1/admin/keys")
        row = next(r for r in js["items"] if r["id"] == kid)
        self.assertEqual(row["models"], ["claude-haiku-5.5", "claude-sonnet-5.5"])
        # 探测失败 -> ok=false + 说明，不改列表
        with mock.patch.object(key_models_probe, "_kiro_bin", return_value=write_kiro(d, FAIL_BODY)):
            st, js = self.call(self._adm, "POST", f"/api/v1/admin/keys/{kid}/probe-models", {})
        self.assertEqual((st, js["ok"]), (200, False))
        self.assertIn("失败", js["message"])

    def test_probe_endpoint_returns_503_when_keypool_off(self):
        kid = self.add_key("k1", K1, force=True)
        st, js = self.call(self._adm, "POST", f"/api/v1/admin/keys/{kid}/probe-models", {})
        self.assertEqual((st, js["code"]), (503, "keypool_disabled"))

    def test_settings_expose_probe_interval(self):
        self.enable()
        st, js = self.call(self._adm, "GET", "/api/v1/admin/keys/settings")
        self.assertEqual(st, 200)
        self.assertEqual(js["items"]["keypool_models_probe_secs"], 86400)
        st, js = self.call(self._adm, "PUT", "/api/v1/admin/keys/settings", {"changes": {"keypool_models_probe_secs": -1}})
        self.assertEqual(st, 400, js)


if __name__ == "__main__":
    unittest.main()
