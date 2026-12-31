"""管理网页 A：静态文件（CSP nonce、打包产物、路径穿越）、会话、总览数据。数字和库里一致，查看者能读，普通成员 403，响应里没有令牌。"""
import http.client
import json
import os
import re
import shutil
import threading
import time
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
import _poolsvc_web_src as W_SRC
from poolsvc import auth, config, db, http_app, routes_web_a

DEV_TOKEN = "dev-token-SECRET-"
ACCT_TOKEN = "acct-token-SECRET-ONLY-IN-DB"
HOUR = 3600


def read_text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class WebBase(S.PoolCase):
    """真起本机 HTTP 服务，只装 routes_web_a 的路由。账号和人员由各测试自己加。"""

    def setUp(self):
        super().setUp()
        self.cfg = config.load(overrides={"data_dir": self.tmp})
        self.app = http_app.App(self.cfg, self.key, clock=self.clock.now)
        routes_web_a.register(self.app)
        now = self.clock.now()
        self.sessions = {}
        self.tokens = {}
        for pid, role in (("pa", "admin"), ("pv", "viewer"), ("pu", "user")):
            db.add_person(self.conn, pid, "名" + pid, now=now, role=role)
            self.sessions[pid] = auth.create_web_session(self.conn, pid, now=now, ttl=HOUR * 24 * 100)
            self.tokens[pid] = DEV_TOKEN + pid
            db.add_device(self.conn, "dev-" + pid, pid, self.tokens[pid], now=now, name="机" + pid)
        self.srv = http_app.make_server(self.app, "127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def call(self, method, path, who=None, via="web", body=None, csrf=True):
        h = {}
        if who and via == "web":
            h["Cookie"] = "pool_session=" + self.sessions[who]
            if csrf and method != "GET":
                h["X-CSRF-Token"] = auth.csrf_for(self.sessions[who])
        elif who:
            h["Authorization"] = "Bearer " + self.tokens[who]
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, body=None if body is None else json.dumps(body), headers=h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r.status, raw, r

    def get_json(self, path, who="pv", via="web"):
        st, raw, _ = self.call("GET", path, who, via)
        self.assertEqual(st, 200, raw)
        return json.loads(raw)

    def add_account(self, aid, status="available", used=0.0, limit=10000.0, **kw):
        db.upsert_account(self.conn, self.key, aid, "别名" + aid, ACCT_TOKEN, now=self.clock.now(),
                          tags=kw.get("tags"))
        db.set_account_status(self.conn, aid, status, now=self.clock.now())
        db.update_account_usage(self.conn, aid, used=used, quota_limit=limit, overage=kw.get("overage", 0.0),
                                reset_day=kw.get("reset_day"), read_at=kw.get("read_at", self.clock.now()))


class OverviewTest(WebBase):
    def test_numbers_match_database(self):
        now = self.clock.now()
        self.add_account("a1", used=100)                       # 可借
        self.add_account("a2", used=10000)                     # 到借出线停借
        self.add_account("a3", status="relogin")               # 需重新登录
        self.add_account("a4", status="disabled")              # 不计
        self.add_account("a5", used=50)                        # 名额满（3 人）不算可借
        self.add_account("a6", used=9999)                      # 超过借出线，停借
        for i in range(3):
            db.add_person(self.conn, "m%d" % i, "成员", now=now)
            self.assertIsNotNone(S.claim_lease(self.conn, "a5", "m%d" % i, now=now, ttl=HOUR))
        self.conn.execute("UPDATE devices SET last_renew_at=? WHERE id='dev-pa'", (now - 60,))
        self.conn.execute("UPDATE devices SET last_renew_at=? WHERE id='dev-pv'", (now - 3 * HOUR,))
        self.conn.execute("UPDATE devices SET last_renew_at=?, revoked=1 WHERE id='dev-pu'", (now - 60,))
        for rid, end, credit in (("r1", now - 100, 12.5), ("r2", now - 50, 7.5), ("old", now - 40 * 86400, 999)):
            self.conn.execute("INSERT INTO usage(report_id, period_start, period_end, person_id, device_id, account_id, credit) VALUES (?,?,?,?,?,?,?)", (rid, end - 10, end, "pa", "dev-pa", "a1", credit))
        self.conn.execute("INSERT INTO alerts(type,target,created_at,handled) VALUES('pool_low','',?,0)", (now - 5,))
        self.conn.execute("INSERT INTO alerts(type,target,created_at,handled) VALUES('account_stopped','a2',?,0)", (now - 1,))
        self.conn.execute("INSERT INTO alerts(type,target,created_at,handled) VALUES('token_invalid','a3',?,1)", (now - 9,))

        d = self.get_json("/api/v1/web/overview")
        self.assertEqual(d["available_accounts"], 1)
        self.assertEqual(d["stopped_accounts"], 2)
        self.assertEqual(d["needs_relogin_accounts"], 1)
        self.assertEqual(d["online_devices"], 1)
        self.assertEqual(d["month_usage_total"], 20.0)
        self.assertEqual([a["type"] for a in d["open_alerts"]], ["account_stopped", "pool_low"])
        self.assertEqual(d["open_alerts"][0]["target"], "a2")
        self.assertRegex(d["open_alerts"][0]["triggered_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_alert_targets_carry_names_not_secrets(self):
        now = self.clock.now()
        self.add_account("a2", used=10000)
        for typ, tg in (("account_stopped", "a2"), ("token_invalid", "gone-acct-1234"), ("device_offline", "dev-pa"),
                        ("device_install_failed", "gone-dev-9876"), ("pool_low", "")):
            self.conn.execute("INSERT INTO alerts(type,target,created_at,handled) VALUES(?,?,?,0)", (typ, tg, now))
        by = {a["type"]: a for a in self.get_json("/api/v1/web/overview")["open_alerts"]}
        self.assertEqual((by["account_stopped"]["target_kind"], by["account_stopped"]["target_name"]), ("account", "别名a2"))
        self.assertEqual((by["token_invalid"]["target_kind"], by["token_invalid"]["target_name"]), ("account", None))
        self.assertEqual((by["device_offline"]["target_kind"], by["device_offline"]["target_name"]), ("device", "机pa"))
        self.assertEqual((by["device_install_failed"]["target_kind"], by["device_install_failed"]["target_name"]), ("device", None))
        self.assertNotIn("target_kind", by["pool_low"])
        raw = json.dumps(by)
        self.assertNotIn(ACCT_TOKEN, raw)
        self.assertNotIn(DEV_TOKEN, raw)

    def test_alert_target_alias_with_email_keeps_only_the_prefix(self):
        self.add_account("a9")
        self.conn.execute("UPDATE accounts SET alias='bob@example.test' WHERE id='a9'")
        self.conn.execute("INSERT INTO alerts(type,target,created_at,handled) VALUES('account_stopped','a9',?,0)", (self.clock.now(),))
        a = self.get_json("/api/v1/web/overview")["open_alerts"][0]
        self.assertEqual(a["target_name"], "bob")
        self.assertNotIn("@", json.dumps(a))

    def test_overview_page_draws_daily_curve_from_the_trend_endpoint(self):
        src = W_SRC.page("Overview")
        self.assertIn("/api/v1/web/reports/trend", src)
        self.assertIn("go('reports')", src)
        self.assertIn("dailyEmptyText(", src)
        self.assertIn("本月还没有用量", W_SRC.src("lib/overview.js"))
        self.assertNotIn("后端现在只有月合计", src)
        self.assertNotIn("<Pending need={t('按天用量的接口'", src)

    def test_stop_line_follows_config_table(self):
        self.add_account("a1", used=600)
        self.assertEqual(self.get_json("/api/v1/web/overview")["available_accounts"], 1)
        config.set_value(self.conn, "pool_switch_at", 400)
        config.set_value(self.conn, "pool_stop_at", 500)
        d = self.get_json("/api/v1/web/overview")
        self.assertEqual((d["available_accounts"], d["stopped_accounts"]), (0, 1))

    def test_s6_reset_day_passed_and_grace_follow_the_scheduler(self):
        now = self.clock.now()
        past = time.strftime("%Y-%m-%d", time.gmtime(now - 2 * 86400))
        self.add_account("a1", used=10000, reset_day=past, read_at=now - 5 * 86400)   # 重置日已过：不算停借
        self.add_account("a2", used=10)
        for i in range(3):
            db.add_person(self.conn, "m%d" % i, "成员", now=now)
            self.assertIsNotNone(S.claim_lease(self.conn, "a2", "m%d" % i, now=now, ttl=60))
        self.clock.advance(100)          # 租约已到期但还在宽限期内，仍占名额
        d = self.get_json("/api/v1/web/overview")
        self.assertEqual((d["available_accounts"], d["stopped_accounts"]), (1, 0))

    def test_empty_pool(self):
        d = self.get_json("/api/v1/web/overview")
        self.assertEqual(d, {"available_accounts": 0, "stopped_accounts": 0, "needs_relogin_accounts": 0,
                             "online_devices": 0, "month_usage_total": 0, "month_usage_snapshot": None,
                             "open_alerts": [], "regions": []})

    def test_roles_and_credentials(self):
        self.assertEqual(self.call("GET", "/api/v1/web/overview")[0], 401)
        self.assertEqual(self.call("GET", "/api/v1/web/overview", "pu")[0], 403)
        self.assertEqual(self.call("GET", "/api/v1/web/overview", "pu", via="device")[0], 403)
        self.assertEqual(self.call("GET", "/api/v1/web/overview", "pa")[0], 200)
        self.assertEqual(self.call("GET", "/api/v1/web/overview", "pv", via="device")[0], 200)

    def test_no_token_in_response(self):
        self.add_account("a1")
        raw = self.call("GET", "/api/v1/web/overview", "pa")[1].decode()
        for secret in (ACCT_TOKEN, self.sessions["pa"], self.tokens["pa"]):
            self.assertNotIn(secret, raw)


class SessionTest(WebBase):
    def test_session_returns_person_and_csrf(self):
        d = self.get_json("/api/v1/web/session", "pu")
        self.assertEqual(d["person"], {"person_id": "pu", "name": "名pu", "role": "member"})
        self.assertEqual(d["csrf_token"], auth.csrf_for(self.sessions["pu"]))
        self.assertEqual(self.get_json("/api/v1/web/session", "pa")["person"]["role"], "admin")

    def test_session_only_for_web(self):
        self.assertEqual(self.call("GET", "/api/v1/web/session")[0], 401)
        self.assertEqual(self.call("GET", "/api/v1/web/session", "pa", via="device")[0], 401)

    def test_expired_session(self):
        self.clock.advance(101 * 24 * HOUR)
        st, raw, _ = self.call("GET", "/api/v1/web/session", "pa")
        self.assertEqual((st, json.loads(raw)["code"]), (401, "session_expired"))

    def test_session_body_has_no_cookie_value(self):
        raw = self.call("GET", "/api/v1/web/session", "pa")[1].decode()
        self.assertNotIn(self.sessions["pa"], raw)


class StaticTest(WebBase):
    def csp_of(self, r):
        return r.getheader("Content-Security-Policy")

    def test_index_sets_security_headers_and_a_fresh_nonce(self):
        st, raw, r = self.call("GET", "/")
        self.assertEqual(st, 200)
        self.assertTrue(r.getheader("Content-Type").startswith("text/html"))
        self.assertEqual(r.getheader("X-Frame-Options"), "DENY")
        self.assertEqual(r.getheader("Referrer-Policy"), "no-referrer")
        self.assertEqual(r.getheader("Cache-Control"), "no-store")
        html = raw.decode()
        self.assertNotIn(routes_web_a.NONCE_MARK, html)
        csp = self.csp_of(r)
        self.assertIn("default-src 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        nonce = re.search(r"style-src 'self' 'nonce-([A-Za-z0-9_-]{16,})'", csp).group(1)
        # 页面里 meta 的值就是 CSP 里的那个 nonce：antd 插样式时带它
        self.assertIn('<meta name="csp-nonce" content="%s"' % nonce, html)
        # 每次请求一个新的
        nonce2 = re.search(r"'nonce-([A-Za-z0-9_-]+)'", self.csp_of(self.call("GET", "/")[2])).group(1)
        self.assertNotEqual(nonce, nonce2)

    def test_csp_has_no_unsafe_inline_and_page_has_no_inline_style_or_script(self):
        st, raw, r = self.call("GET", "/")
        csp = self.csp_of(r)
        self.assertNotIn("unsafe-inline", csp)
        self.assertNotIn("unsafe-eval", csp)
        html = raw.decode()
        self.assertNotIn("<style", html)
        self.assertNotIn(" style=", html)
        self.assertEqual(re.findall(r"<script(?![^>]*\bsrc=)[^>]*>", html), [], "页面里不能有内联脚本")
        # script-src 没单独写，落在 default-src 'self'：只认同源脚本
        self.assertNotIn("script-src", csp)

    def fetch(self, path, accept_encoding=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("GET", path, headers={"Accept-Encoding": accept_encoding} if accept_encoding else {})
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r.status, raw, r

    def test_index_assets_are_served_with_types(self):
        html = self.call("GET", "/")[1].decode()
        assets = re.findall(r'(?:src|href)="/web/(assets/[^"]+)"', html)
        self.assertTrue(assets, "index.html 里没有引用 /web/assets/ 下的文件")
        kinds = {".js": "text/javascript", ".css": "text/css"}
        for rel in assets:
            st, body, r = self.call("GET", "/web/" + rel)
            self.assertEqual(st, 200, rel)
            self.assertTrue(r.getheader("Content-Type").startswith(kinds[os.path.splitext(rel)[1]]), rel)
            self.assertIn("default-src 'self'", self.csp_of(r))
            self.assertEqual(r.getheader("X-Content-Type-Options"), "nosniff")
            with open(os.path.join(W_SRC.DIST, *rel.split("/")), "rb") as f:
                self.assertEqual(body, f.read(), rel)           # 没带 Accept-Encoding：原样

    def test_big_files_are_gzipped_only_when_the_client_accepts_it(self):
        import gzip
        rel = max((r for r in W_SRC.dist_assets() if r.endswith(".js")),
                  key=lambda r: os.path.getsize(os.path.join(W_SRC.DIST, *r.split("/"))))
        with open(os.path.join(W_SRC.DIST, *rel.split("/")), "rb") as f:
            raw = f.read()
        st, body, r = self.fetch("/web/" + rel, "gzip, deflate, br")
        self.assertEqual(st, 200)
        self.assertEqual(r.getheader("Content-Encoding"), "gzip")
        self.assertEqual(r.getheader("Vary"), "Accept-Encoding")
        self.assertLess(len(body), len(raw) // 2)
        self.assertEqual(gzip.decompress(body), raw)
        st, body, r = self.fetch("/web/" + rel)
        self.assertIsNone(r.getheader("Content-Encoding"))
        self.assertEqual(body, raw)

    def test_every_file_index_needs_is_in_the_committed_dist(self):
        """index.html 引用的文件都在 dist/ 里，且 dist/ 里没有源码路径：忘了重新打包或忘了提交时这里先红。"""
        files = W_SRC.dist_assets()
        self.assertTrue(files)
        for rel in files:
            self.assertTrue(os.path.isfile(os.path.join(W_SRC.DIST, *rel.split("/"))), rel)
        self.assertFalse(os.path.exists(os.path.join(W_SRC.DIST, "src")))

    def test_committed_dist_was_built_from_this_source(self):
        """dist/source-hash.txt 是打包时写的源码哈希；源码改了没重新打包，这里和 CI 的 check-dist 一样会红。"""
        import shutil
        import subprocess
        if not shutil.which("node"):
            self.skipTest("没有 node")
        r = subprocess.run(["node", "check-dist.mjs"], cwd=W_SRC.WEB, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_no_traversal_and_no_other_types(self):
        for path in ("/web/../db.py", "/web/%2e%2e/db.py", "/web/..%2fdb.py", "/web/assets", "/web/nothing.js",
                     "/web/assets/%2e%2e/%2e%2e/config.py", "/web/assets/%2e%2e/%2e%2e/%2e%2e/poolsvc/config.py",
                     "/web/package.json", "/web/vite.config.js", "/web/src/main.jsx", "/web/node_modules"):
            self.assertEqual(self.call("GET", path)[0], 404, path)

    def test_no_traversal_to_allowed_type_outside_dist_dir(self):
        web = os.path.join(self.tmp, "dist")
        os.makedirs(web)
        for path, text in ((os.path.join(web, "index.html"), "<p>ok</p>"), (os.path.join(self.tmp, "outside.js"), "secret")):
            with open(path, "w") as f:
                f.write(text)
        old = routes_web_a.DIST_DIR
        routes_web_a.DIST_DIR = web
        try:
            self.assertEqual(self.call("GET", "/")[0], 200)
            for path in ("/web/%2e%2e/outside.js", "/web/../outside.js", "/web/..%2foutside.js"):
                st, raw, _ = self.call("GET", path)
                self.assertEqual(st, 404, path)
                self.assertNotIn(b"secret", raw)
        finally:
            routes_web_a.DIST_DIR = old

    def test_static_needs_no_login(self):
        self.assertEqual(self.call("GET", "/web/login.css")[0], 200)
        self.assertEqual(self.call("GET", "/")[0], 200)


class SourceScanTest(unittest.TestCase):
    """只扫自己写的前端源码（W_SRC.own_source_files），不扫 dist 和第三方包。"""

    def test_there_is_source_to_scan(self):
        files = W_SRC.own_source_files()
        self.assertGreaterEqual(len(files), 15)
        names = {os.path.basename(f) for f in files}
        for need in ("main.jsx", "App.jsx", "api.js", "index.html", "vite.config.js", "login.css"):
            self.assertIn(need, names)
        self.assertFalse([f for f in files if os.sep + "node_modules" + os.sep in f or os.sep + "dist" + os.sep in f])

    def test_no_raw_html_insertion_or_dynamic_code(self):
        for path in W_SRC.own_source_files():
            self.assertEqual(W_SRC.hits(read_text(path), W_SRC.RAW_HTML), [], path)

    def test_nothing_is_kept_in_browser_storage(self):
        for path in W_SRC.own_source_files():
            self.assertEqual(W_SRC.hits(read_text(path), W_SRC.BROWSER_STORAGE), [], path)

    def test_source_has_no_token_field_names(self):
        for path in W_SRC.own_source_files():
            self.assertEqual(W_SRC.hits(read_text(path), W_SRC.TOKEN_FIELDS, ignore_case=True), [], path)

    def test_source_writes_no_inline_style_markup(self):
        """页面源码不拼 style 属性或 <style> 标签的 HTML 字符串（React 的 style={{}} 走 CSSOM，CSP 放行）。"""
        for path in W_SRC.own_source_files():
            if path.endswith((".jsx", ".js")) and not path.endswith("vite.config.js"):
                text = read_text(path)
                self.assertNotIn("<style", text, path)
                self.assertIsNone(re.search(r"""setAttribute\(\s*['"]style['"]""", text), path)

    def test_every_route_has_a_page_file_and_testids(self):
        app = W_SRC.src("App.jsx")
        pages = re.findall(r"import\('\./pages/(\w+)\.jsx'\)", app)
        self.assertEqual(pages[0], "Overview")
        self.assertEqual(sorted(pages), ["Accounts", "AlertHelp", "Audit", "Connect", "DeviceSettings", "Keys", "Overview", "Password",
                                         "People", "Reports", "Sensitive", "Servers"])
        for name in pages:
            self.assertIn("data-testid", W_SRC.page(name), name)
        # 菜单项和退出按钮有测试用的 id
        self.assertIn("'data-testid': 'menu-' + r.key", app)
        self.assertIn('data-testid="shell-alerts"', app)

    def test_shell_redirects_to_login_and_handles_forced_password_change(self):
        self.assertIn("location.href = '/login'", W_SRC.src("api.js"))
        app = W_SRC.src("App.jsx")
        self.assertIn("must_change_password", app)
        self.assertIn("X-CSRF-Token", W_SRC.src("api.js"))

    def test_antd_gets_the_page_nonce(self):
        self.assertIn("csp={{ nonce }}", W_SRC.src("App.jsx"))
        self.assertIn('meta[name="csp-nonce"]', W_SRC.src("main.jsx"))


if __name__ == "__main__":
    unittest.main()
