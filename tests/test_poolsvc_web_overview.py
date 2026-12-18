"""管理网页 A：静态文件、会话、总览数据。数字和库里一致，查看者能读，普通成员 403，响应里没有令牌。"""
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
        self.add_account("a2", used=10000)                     # 到线停借
        self.add_account("a3", status="relogin")               # 需重新登录
        self.add_account("a4", status="disabled")              # 不计
        self.add_account("a5", used=50)                        # 名额满（3 人）不算可借
        self.add_account("a6", used=9999)                      # 没到线，可借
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
        self.assertEqual(d["available_accounts"], 2)
        self.assertEqual(d["stopped_accounts"], 1)
        self.assertEqual(d["needs_relogin_accounts"], 1)
        self.assertEqual(d["online_devices"], 1)
        self.assertEqual(d["month_usage_total"], 20.0)
        self.assertEqual([a["type"] for a in d["open_alerts"]], ["account_stopped", "pool_low"])
        self.assertEqual(d["open_alerts"][0]["target"], "a2")
        self.assertRegex(d["open_alerts"][0]["triggered_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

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
                             "online_devices": 0, "month_usage_total": 0, "open_alerts": [], "regions": []})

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
    def test_index_lists_pages_and_sets_security_headers(self):
        st, raw, r = self.call("GET", "/")
        self.assertEqual(st, 200)
        self.assertTrue(r.getheader("Content-Type").startswith("text/html"))
        self.assertIn("default-src 'self'", r.getheader("Content-Security-Policy"))
        self.assertEqual(r.getheader("X-Frame-Options"), "DENY")
        html = raw.decode()
        self.assertNotIn("__PAGES__", html)
        data = html.split('id="pages-data">')[1].split("</script>")[0]
        self.assertEqual(json.loads(data)[:2], ["overview", "accounts"])

    def test_csp_blocks_inline_style_so_page_uses_external_css(self):
        st, raw, r = self.call("GET", "/")
        csp = r.getheader("Content-Security-Policy")
        self.assertNotIn("unsafe-inline", csp)
        html = raw.decode()
        self.assertNotIn("<style", html)
        self.assertNotIn(" style=", html)
        self.assertIn('href="/web/app.css"', html)
        st, css, r = self.call("GET", "/web/app.css")
        self.assertEqual(st, 200)
        self.assertTrue(r.getheader("Content-Type").startswith("text/css"))
        self.assertIn(b"header nav", css)
        for name in os.listdir(os.path.join(routes_web_a.WEB_DIR, "pages")):
            with open(os.path.join(routes_web_a.WEB_DIR, "pages", name), encoding="utf-8") as f:
                self.assertNotIn("style=", f.read(), name)       # 页面脚本里也不写内联样式属性

    def test_menu_follows_pages_directory(self):
        web = os.path.join(self.tmp, "web")
        shutil.copytree(routes_web_a.WEB_DIR, web)
        with open(os.path.join(web, "pages", "zzz.js"), "w") as f:
            f.write("export const title='z';")
        old = routes_web_a.WEB_DIR
        routes_web_a.WEB_DIR = web
        try:
            names = routes_web_a.page_names()
            html = self.call("GET", "/")[1].decode()
        finally:
            routes_web_a.WEB_DIR = old
        self.assertEqual(names[:2], ["overview", "accounts"])
        self.assertEqual(names[-1], "zzz")
        self.assertIn('"zzz"', html)

    def test_static_files_served_with_types(self):
        for path, kind in (("/web/app.js", "text/javascript"), ("/web/pages/overview.js", "text/javascript"),
                           ("/web/pages/accounts.js", "text/javascript")):
            st, _, r = self.call("GET", path)
            self.assertEqual(st, 200, path)
            self.assertTrue(r.getheader("Content-Type").startswith(kind))

    def test_no_traversal_and_no_other_types(self):
        for path in ("/web/../db.py", "/web/%2e%2e/db.py", "/web/..%2fdb.py", "/web/pages", "/web/nothing.js",
                     "/web/pages/%2e%2e/%2e%2e/config.py"):
            self.assertEqual(self.call("GET", path)[0], 404, path)

    def test_no_traversal_to_allowed_type_outside_web_dir(self):
        web = os.path.join(self.tmp, "web")
        os.makedirs(web)
        for path, text in ((os.path.join(web, "index.html"), "<p>ok</p>"), (os.path.join(self.tmp, "outside.js"), "secret")):
            with open(path, "w") as f:
                f.write(text)
        old = routes_web_a.WEB_DIR
        routes_web_a.WEB_DIR = web
        try:
            self.assertEqual(self.call("GET", "/")[0], 200)
            for path in ("/web/%2e%2e/outside.js", "/web/../outside.js", "/web/..%2foutside.js"):
                st, raw, _ = self.call("GET", path)
                self.assertEqual(st, 404, path)
                self.assertNotIn(b"secret", raw)
        finally:
            routes_web_a.WEB_DIR = old

    def test_static_needs_no_login(self):
        self.assertEqual(self.call("GET", "/web/app.js")[0], 200)

    def test_page_source_has_no_token_field_names(self):
        banned = ("device_token", "access_token", "refresh_token", "token_cipher", "credential", "data_b64",
                  "pool_session", "Authorization", "localStorage", "sessionStorage", "document.cookie")
        root = routes_web_a.WEB_DIR
        files = [os.path.join(d, f) for d, _, fs in os.walk(root) for f in fs]
        self.assertGreaterEqual(len(files), 4)
        for path in files:
            text = read_text(path)
            for word in banned:
                self.assertNotIn(word, text, "%s 含 %s" % (path, word))

    def test_pages_use_text_nodes_not_innerhtml(self):
        for path in [os.path.join(d, f) for d, _, fs in os.walk(routes_web_a.WEB_DIR) for f in fs]:
            text = read_text(path)
            for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
                self.assertNotIn(bad, text, "%s 含 %s" % (path, bad))

    def test_interactive_elements_have_testid(self):
        for name in ("app.js", "pages/accounts.js", "pages/overview.js"):
            text = read_text(os.path.join(routes_web_a.WEB_DIR, name))
            found = 0
            for m in re.finditer(r"h\('(button|a)'", text):
                found += 1
                self.assertIn("data-testid", text[m.start():m.start() + 120], "%s 位置 %d" % (name, m.start()))
            self.assertGreater(found, 0, name) if name != "pages/overview.js" else None
        self.assertIn('data-testid="shell-logout-button"',
                      read_text(os.path.join(routes_web_a.WEB_DIR, "index.html")))


if __name__ == "__main__":
    unittest.main()
