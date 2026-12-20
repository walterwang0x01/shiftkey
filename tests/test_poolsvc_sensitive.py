"""敏感参数页：接口只给管理员、密钥类不回显、库里只有密文、审计不带值、改动当场生效、
启动时读入、清除回到启动配置、clear-sensitive 命令、页面文件。"""
import io
import json
import os
import shutil
import subprocess
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
import _poolsvc_web_src as W_SRC
from poolsvc import auth, config, db, http_app, main, routes_sensitive, sensitive
from poolsvc.feishu_client import FeishuClient

APP_SECRET = "feishu-app-secret-VERY-SECRET-123"
HOOK = "https://open.feishu.cn/open-apis/bot/v2/hook/HOOK-SECRET-456"
DEV_TOKEN = "dev-token-ADMIN-abc"


class SensitiveCase(S.PoolCase):
    def setUp(self):
        super().setUp()
        env = {"POOL_FEISHU_APP_SECRET": "fake-probe", "POOL_FEISHU_APP_ID": "cli_env"}
        self.cfg = config.load(env=env, overrides={"data_dir": self.tmp})
        self.app = http_app.App(self.cfg, self.key, clock=self.clock.now)
        routes_sensitive.register(self.app)
        now = self.clock.now()
        db.add_person(self.conn, "pa", "管理员甲", now=now, role="admin")
        db.add_person(self.conn, "pv", "查看者乙", now=now, role="viewer")
        db.add_person(self.conn, "pu", "成员丙", now=now, role="user")
        db.add_device(self.conn, "dev-pa", "pa", DEV_TOKEN, now=now)
        self.sessions = {p: auth.create_web_session(self.conn, p, now=now, ttl=86400) for p in ("pa", "pv", "pu")}

    def call(self, method, path="/api/v1/admin/sensitive", body=None, who="pa", csrf=True):
        raw = b"" if body is None else json.dumps(body).encode()
        headers = {"Cookie": "%s=%s" % (auth.SESSION_COOKIE, self.sessions[who])}
        if csrf:
            headers[auth.CSRF_HEADER] = auth.csrf_for(self.sessions[who])
        resp = self.app.handle(method, path, headers, len(raw), io.BytesIO(raw))
        return resp.status, json.loads(resp.body.decode("utf-8")), resp.body

    def items(self, js):
        return {it["key"]: it for it in js["items"]}

    def audits(self):
        return self.conn.execute("SELECT actor, action, target, before, after FROM audit ORDER BY id").fetchall()


class PermissionTest(SensitiveCase):
    def test_viewer_and_member_get_403(self):
        for who in ("pv", "pu"):
            for method, body in (("GET", None), ("PUT", {"changes": {"feishu_app_id": "x"}})):
                st, js, _ = self.call(method, body=body, who=who)
                self.assertEqual((st, js["code"]), (403, "forbidden"), (who, method))
        self.assertEqual(self.audits(), [])
        self.assertEqual(sensitive.stored(self.conn, self.key), {})

    def test_put_without_csrf_is_refused(self):
        st, _, _ = self.call("PUT", body={"changes": {"feishu_app_id": "x"}}, csrf=False)
        self.assertEqual(st, 403)
        self.assertEqual(sensitive.stored(self.conn, self.key), {})

    def test_admin_device_token_works(self):
        resp = self.app.handle("GET", "/api/v1/admin/sensitive", {"Authorization": "Bearer " + DEV_TOKEN},
                               0, io.BytesIO(b""))
        self.assertEqual(resp.status, 200)


class ReadWriteTest(SensitiveCase):
    def test_get_shows_sources_and_hides_secrets(self):
        st, js, raw = self.call("GET")
        self.assertEqual(st, 200)
        it = self.items(js)
        self.assertEqual(list(it), list(sensitive.KEYS))
        self.assertEqual((it["feishu_app_id"]["source"], it["feishu_app_id"]["value"]), ("startup", "cli_env"))
        self.assertEqual((it["feishu_app_secret"]["source"], it["feishu_app_secret"]["value"]), ("startup", None))
        self.assertEqual((it["alert_webhook"]["set"], it["alert_webhook"]["source"]), (False, "none"))
        self.assertNotIn(b"fake-probe", raw)

    def test_put_encrypts_applies_and_never_echoes(self):
        st, js, raw = self.call("PUT", body={"changes": {"feishu_app_secret": "  " + APP_SECRET + " ",
                                                         "alert_webhook": HOOK, "feishu_app_id": "cli_page"}})
        self.assertEqual(st, 200, js)
        self.assertNotIn(APP_SECRET.encode(), raw)
        self.assertNotIn(b"HOOK-SECRET", raw)
        it = self.items(js)
        self.assertEqual((it["feishu_app_secret"]["source"], it["feishu_app_secret"]["value"]), ("page", None))
        self.assertEqual(it["feishu_app_id"]["value"], "cli_page")
        self.assertTrue(it["alert_webhook"]["updated_at"].endswith("Z"))
        # 当场生效，首尾空白去掉
        self.assertEqual(self.cfg.feishu_app_secret, APP_SECRET)
        self.assertEqual(self.cfg.alert_webhook, HOOK)
        self.assertEqual(self.cfg.feishu_app_id, "cli_page")
        # 库里只有密文
        blob = self.db_bytes()
        self.assertNotIn(APP_SECRET.encode(), blob)
        self.assertNotIn(b"HOOK-SECRET", blob)
        # 审计不带值
        rows = self.audits()
        self.assertEqual(sorted(r[2] for r in rows), ["alert_webhook", "feishu_app_id", "feishu_app_secret"])
        self.assertTrue(all(r[0] == "pa" and r[1] == "sensitive_update" for r in rows))
        text = json.dumps(rows)
        self.assertNotIn(APP_SECRET, text)
        self.assertNotIn("HOOK-SECRET", text)
        self.assertNotIn("cli_page", text)

    def test_same_value_twice_writes_one_audit(self):
        for _ in range(2):
            self.call("PUT", body={"changes": {"feishu_app_secret": APP_SECRET}})
        self.assertEqual(len(self.audits()), 1)

    def test_clear_goes_back_to_startup_value(self):
        self.call("PUT", body={"changes": {"feishu_app_secret": APP_SECRET}})
        st, js, _ = self.call("PUT", body={"clear": ["feishu_app_secret"]})
        self.assertEqual(st, 200, js)
        self.assertEqual(self.items(js)["feishu_app_secret"]["source"], "startup")
        self.assertEqual(self.cfg.feishu_app_secret, "fake-probe")
        self.assertEqual(self.audits()[-1][1], "sensitive_clear")
        # 再清一次没有可清的，不写审计
        self.call("PUT", body={"clear": ["feishu_app_secret"]})
        self.assertEqual(len(self.audits()), 2)

    def test_invalid_input_changes_nothing(self):
        bad = [{"changes": {"pool_max_users": "9"}},
               {"changes": {"feishu_app_id": ""}},
               {"changes": {"feishu_app_id": 12}},
               {"changes": {"feishu_app_id": "a\nb"}},
               {"changes": {"feishu_app_id": "x" * 3000}},
               {"changes": {"public_url": "http://pool.example"}},
               {"changes": {"alert_webhook": "ftp://x"}},
               {"clear": ["db_path"]},
               {"changes": {"feishu_app_id": "a"}, "clear": ["feishu_app_id"]}]
        for body in bad:
            st, js, raw = self.call("PUT", body=body)
            self.assertEqual((st, js["code"]), (422, "invalid_config"), body)
        for body in ({}, {"changes": []}, {"clear": "feishu_app_id"}):
            st, js, _ = self.call("PUT", body=body)
            self.assertEqual((st, js["code"]), (400, "invalid_request"), body)
        self.assertEqual(sensitive.stored(self.conn, self.key), {})
        self.assertEqual(self.audits(), [])
        self.assertEqual(self.cfg.feishu_app_id, "cli_env")

    def test_feishu_client_cache_is_dropped_only_when_feishu_keys_change(self):
        self.app.services["feishu"] = FeishuClient("cli_env", "fake-probe")
        self.call("PUT", body={"changes": {"feishu_admin_group": "oc_admin"}})
        self.assertIn("feishu", self.app.services)
        self.call("PUT", body={"changes": {"feishu_app_secret": APP_SECRET}})
        self.assertNotIn("feishu", self.app.services)
        stub = object()                     # 测试替身不动
        self.app.services["feishu"] = stub
        self.call("PUT", body={"changes": {"feishu_app_id": "cli_new"}})
        self.assertIs(self.app.services["feishu"], stub)


class StartupTest(SensitiveCase):
    def test_apply_at_startup_and_wrong_key(self):
        sensitive.put(self.conn, self.key, "feishu_app_secret", APP_SECRET, now=self.clock.now())
        cfg = config.load(env={"POOL_FEISHU_APP_SECRET": "fake-probe"}, overrides={"data_dir": self.tmp})
        app = http_app.App(cfg, self.key)
        sensitive.apply(app)
        self.assertEqual(cfg.feishu_app_secret, APP_SECRET)
        other = http_app.App(config.load(overrides={"data_dir": self.tmp}), b"\x01" * 32)
        from poolsvc import crypto
        with self.assertRaises(crypto.DecryptError):
            sensitive.apply(other)

    def test_old_db_without_table(self):
        self.conn.execute("DROP TABLE IF EXISTS sensitive_config")
        st, js, _ = self.call("GET")
        self.assertEqual(st, 200)
        st, js, _ = self.call("PUT", body={"changes": {"feishu_app_id": "cli_x"}})
        self.assertEqual(st, 200, js)

    def test_clear_sensitive_command(self):
        sensitive.put(self.conn, self.key, "feishu_app_secret", APP_SECRET, now=self.clock.now())
        sensitive.put(self.conn, self.key, "feishu_app_id", "cli_x", now=self.clock.now())
        self.assertEqual(main.run(["clear-sensitive", "--data-dir", self.tmp, "--name", "nope"]), 2)
        self.assertEqual(main.run(["clear-sensitive", "--data-dir", self.tmp, "--name", "feishu_app_id"]), 0)
        self.assertEqual(list(sensitive.stored(self.conn, self.key)), ["feishu_app_secret"])
        self.assertEqual(main.run(["clear-sensitive", "--data-dir", self.tmp]), 0)
        self.assertEqual(sensitive.stored(self.conn, self.key), {})


class PageTest(unittest.TestCase):
    def setUp(self):
        self.src = W_SRC.page("Sensitive")

    def test_page_contract(self):
        self.assertIn("import('./pages/Sensitive.jsx')", W_SRC.src("App.jsx"))
        self.assertIn("zh: '敏感参数'", W_SRC.src("App.jsx"))
        self.assertIn("isAdmin", self.src)
        self.assertIn("/api/v1/admin/sensitive", self.src)
        self.assertIn("const Inp = it.secret ? Input.Password : Input", self.src)      # 密钥类输入框是密码框
        self.assertEqual(W_SRC.hits(self.src, W_SRC.RAW_HTML), [])

    def test_notice_is_one_bold_sentence_plus_small_print(self):
        self.assertIn('data-testid="settings-notice"', self.src)
        self.assertIn('message={<b>', self.src)
        self.assertIn('description={<span style={{ fontSize: 12 }}>', self.src)

    def test_secret_values_are_never_prefilled(self):
        # 输入框的值只来自本页输入的 vals，不从接口返回的 value 回填；密钥类接口本来就不返回原值
        self.assertIn("value={vals[it.key] || ''}", self.src)
        self.assertIn("it.secret ? (it.set ?", self.src)


if __name__ == "__main__":
    unittest.main()
