"""用户名密码登录：init 建 admin 并生成随机密码、登录页和表单防跨站、输错锁定、改密码、
reset-admin-password、会话接口里的 must_change_password、页面文件。"""
import contextlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import unittest
import urllib.parse

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
import _poolsvc_web_src as W_SRC
from poolsvc import auth, config, db, http_app, local_login as L, main, routes_login, routes_web_a



class LoginCase(S.PoolCase):
    def setUp(self):
        super().setUp()
        self.cfg = config.load(overrides={"data_dir": self.tmp})
        self.app = http_app.App(self.cfg, self.key, clock=self.clock.now)
        routes_login.register(self.app)
        routes_web_a.register(self.app)
        self.password, self.file = L.ensure_admin(self.conn, self.tmp, now=self.clock.now())

    def req(self, method, path, body=b"", headers=None):
        resp = self.app.handle(method, path, headers or {}, len(body), io.BytesIO(body))
        return resp

    def form_token(self):
        resp = self.req("GET", "/login")
        self.assertEqual(resp.status, 200)
        token = re.search(r'name="form_token" value="([^"]+)"', resp.body.decode()).group(1)
        self.assertIn("pool_login_form=%s;" % token, resp.headers["Set-Cookie"])
        return token

    def login(self, username="admin", password=None, token=None, cookie=None):
        token = token if token is not None else self.form_token()
        body = urllib.parse.urlencode({"username": username, "password": self.password if password is None else password,
                                       "form_token": token}).encode()
        headers = {"Content-Type": "application/x-www-form-urlencoded",
                   "Cookie": "%s=%s" % (routes_login.FORM_COOKIE, token if cookie is None else cookie)}
        return self.req("POST", "/login", body, headers)

    def session_of(self, resp):
        self.assertEqual(resp.status, 302, resp.body)
        self.assertEqual(resp.headers["Location"], "/")
        return re.search(r"pool_session=([^;]+);", resp.headers["Set-Cookie"]).group(1)

    def web(self, method, path, token, body=None):
        raw = b"" if body is None else json.dumps(body).encode()
        headers = {"Cookie": "%s=%s" % (auth.SESSION_COOKIE, token), auth.CSRF_HEADER: auth.csrf_for(token)}
        resp = self.req(method, path, raw, headers)
        return resp.status, json.loads(resp.body.decode())

    def audits(self, action):
        return self.conn.execute("SELECT actor, target, before, after FROM audit WHERE action=?", (action,)).fetchall()


class AdminAccountTest(LoginCase):
    def test_admin_created_with_random_password_file_and_hash_only(self):
        row = self.conn.execute("SELECT name, role, status, feishu_id FROM people WHERE id=?",
                                (L.ADMIN_PERSON_ID,)).fetchone()
        self.assertEqual(row[1:], ("admin", "active", None))
        self.assertEqual(len(self.password), 20)
        self.assertEqual(stat.S_IMODE(os.stat(self.file).st_mode), 0o600)
        with open(self.file) as f:
            self.assertEqual(f.read().strip(), self.password)
        self.assertNotIn(self.password.encode(), self.db_bytes())
        self.assertTrue(self.conn.execute("SELECT pw_hash FROM local_logins").fetchone()[0].startswith("scrypt$"))
        self.assertIsNone(L.ensure_admin(self.conn, self.tmp, now=self.clock.now()))
        other = L.generate_password()
        self.assertNotEqual(other, self.password)

    def test_hash_and_verify(self):
        h = L.hash_password("correct horse")
        self.assertTrue(L.verify_password("correct horse", h))
        self.assertFalse(L.verify_password("correct hors", h))
        self.assertFalse(L.verify_password("x", "garbage"))
        self.assertNotEqual(h, L.hash_password("correct horse"))     # 每次盐不同


class LoginTest(LoginCase):
    def test_login_page(self):
        resp = self.req("GET", "/login")
        text = resp.body.decode()
        self.assertIn('data-testid="login-form"', text)
        self.assertNotIn("login-feishu-link", text)        # 没配飞书不显示
        self.assertIn("SameSite=Strict", resp.headers["Set-Cookie"])
        self.cfg.feishu_app_id, self.cfg.public_url = "cli_x", "https://pool.example.cn"
        both = self.req("GET", "/login").body.decode()
        self.assertIn('href="/auth/web/login"', both)
        # 飞书主按钮在最上面，然后「或」分隔线，然后表单；「登录」是白底次按钮
        self.assertLess(both.index("login-feishu-link"), both.index('data-testid="login-username"'))
        self.assertLess(both.index("login-feishu-link"), both.index('class="or"'))
        self.assertLess(both.index('class="or"'), both.index('data-testid="login-form"'))
        self.assertIn('<a class="btn sec" href="/auth/web/login"', both)
        self.assertIn('class="btn ghost" data-testid="login-submit"', both)
        self.assertIn('class="or"><span>或</span>', both)
        self.assertNotIn('class="or"', text)               # 没配飞书只有表单
        self.assertIn('class="btn sec" data-testid="login-submit"', text)   # 没配飞书：登录仍是主按钮

    def test_login_page_english_with_feishu_keeps_order(self):
        self.cfg.feishu_app_id, self.cfg.public_url = "cli_x", "https://pool.example.cn"
        en = self.req("GET", "/login?lang=en").body.decode()
        self.assertLess(en.index("Sign in with Feishu"), en.index('data-testid="login-username"'))
        self.assertIn('<span>or</span>', en)
        self.assertIn('action="/login?lang=en"', en)

    def test_login_css_ghost_button_has_card_background(self):
        css = self.req("GET", "/web/login.css").body.decode()
        self.assertIn(".btn.ghost { background: var(--card); }", css)

    def test_login_page_english_by_query_only(self):
        resp = self.req("GET", "/login?lang=en")
        text = resp.body.decode()
        self.assertIn("Sign in", text)
        self.assertIn('lang="en"', text)
        self.assertIn('action="/login?lang=en"', text)
        self.assertIn('data-testid="login-lang"', text)
        # 语言不靠存东西：除了防跨站的一次性表单 Cookie，没有别的 Set-Cookie
        self.assertEqual(resp.headers["Set-Cookie"].count("pool_login_form="), 1)
        self.assertTrue(resp.headers["Set-Cookie"].startswith("pool_login_form="))
        zh = self.req("GET", "/login").body.decode()
        self.assertIn('lang="zh-CN"', zh)
        self.assertIn("ShiftKey 号池管理", zh)

    def test_login_form_still_works_from_the_english_page(self):
        token = self.form_token()
        body = urllib.parse.urlencode({"username": "admin", "password": self.password, "form_token": token}).encode()
        headers = {"Content-Type": "application/x-www-form-urlencoded", "Cookie": "%s=%s" % (routes_login.FORM_COOKIE, token)}
        resp = self.req("POST", "/login?lang=en", body, headers)
        self.assertEqual(resp.status, 302)
        bad = urllib.parse.urlencode({"username": "admin", "password": "wrong-password-x", "form_token": token}).encode()
        resp = self.req("POST", "/login?lang=en", bad, headers)
        self.assertEqual(resp.status, 401)
        self.assertIn('action="/login?lang=en"', resp.body.decode())

    def test_login_page_has_icons_and_no_script(self):
        text = self.req("GET", "/login").body.decode()
        self.assertEqual(text.count('<svg class="ic"'), 2)           # 用户名、密码两个输入框的图标
        self.assertNotIn("<script", text)
        self.assertNotIn(" style=", text)
        self.assertNotIn("localStorage", text)
        css = self.req("GET", "/web/login.css").body.decode()
        self.assertIn("linear-gradient", css)
        self.assertNotIn("localStorage", css)

    def test_login_page_uses_external_css_under_a_strict_csp(self):
        resp = self.req("GET", "/login")
        csp = resp.headers["Content-Security-Policy"]
        self.assertIn("default-src 'self'", csp)
        self.assertNotIn("unsafe-inline", csp)
        text = resp.body.decode()
        self.assertIn('href="/web/login.css"', text)
        self.assertNotIn("<style", text)
        self.assertNotIn(" style=", text)
        css = self.req("GET", "/web/login.css")
        self.assertEqual(css.status, 200)
        self.assertTrue(css.content_type.startswith("text/css"))
        self.assertIn(b".login-box", css.body)
        self.assertEqual(resp.headers["X-Frame-Options"], "DENY")

    def test_success_creates_session_and_asks_to_change(self):
        token = self.session_of(self.login())
        st, js = self.web("GET", "/api/v1/web/session", token)
        self.assertEqual(st, 200)
        self.assertEqual(js["person"]["role"], "admin")
        self.assertEqual((js["local_login"], js["must_change_password"]), (True, True))
        self.assertEqual(len(self.audits("password_login")), 1)

    def test_wrong_password_and_unknown_user_look_the_same(self):
        a = self.login(password="nope-nope-nope")
        b = self.login(username="ghost", password="nope-nope-nope")
        self.assertEqual((a.status, b.status), (401, 401))
        for r in (a, b):
            self.assertIn("用户名或密码不对", r.body.decode())
            self.assertNotIn("pool_session", r.headers.get("Set-Cookie", ""))
        self.assertEqual(self.conn.execute("SELECT failed FROM local_logins").fetchone()[0], 1)

    def test_form_token_must_match_cookie(self):
        r = self.login(cookie="something-else")
        self.assertEqual(r.status, 403)
        r = self.login(token="", cookie="")
        self.assertEqual(r.status, 403)
        r = self.req("POST", "/login", b'{"username":"admin"}', {"Content-Type": "application/json"})
        self.assertEqual(r.status, 415)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM web_sessions").fetchone()[0], 0)

    def test_lock_after_five_wrong_then_unlock_after_timeout(self):
        for _ in range(L.MAX_FAILS):
            r = self.login(password="wrong-password")
        self.assertEqual(r.status, 429)
        self.assertIn("尝试太多", r.body.decode())
        self.assertEqual(len(self.audits("login_locked")), 1)
        self.assertEqual(self.login().status, 429)            # 锁着时密码对也不行
        self.clock.advance(L.LOCK_SECS + 1)
        self.session_of(self.login())

    def test_disabled_person_cannot_login(self):
        self.conn.execute("UPDATE people SET status='disabled' WHERE id=?", (L.ADMIN_PERSON_ID,))
        r = self.login()
        self.assertEqual(r.status, 403)
        self.assertIn("已停用", r.body.decode())


class ChangePasswordTest(LoginCase):
    NEW = "my-own-Password-42"

    def test_must_change_blocks_other_apis_on_server(self):
        token = self.session_of(self.login())
        st, js = self.web("GET", "/api/v1/web/overview", token)
        self.assertEqual((st, js["code"]), (403, "password_change_required"))
        self.assertEqual(self.web("GET", "/api/v1/web/password", token)[0], 200)
        self.web("PUT", "/api/v1/web/password", token,
                 {"current_password": self.password, "new_password": self.NEW})
        self.assertNotEqual(self.web("GET", "/api/v1/web/overview", token)[0], 403)

    def test_login_page_has_security_headers(self):
        h = self.req("GET", "/login").headers
        for k, v in routes_web_a._STATIC_HEADERS.items():
            self.assertEqual(h.get(k), v)

    def test_change_flow(self):
        token = self.session_of(self.login())
        other = self.session_of(self.login())
        st, js = self.web("GET", "/api/v1/web/password", token)
        self.assertEqual(js, {"local_login": True, "username": "admin", "must_change": True})
        st, js = self.web("PUT", "/api/v1/web/password", token,
                          {"current_password": self.password, "new_password": self.NEW})
        self.assertEqual((st, js), (200, {"changed": True, "other_sessions_ended": 1}))
        self.assertFalse(os.path.exists(self.file))
        st, js = self.web("GET", "/api/v1/web/session", token)        # 自己这个会话还在
        self.assertEqual((st, js["must_change_password"]), (200, False))
        st, _ = self.web("GET", "/api/v1/web/session", other)          # 别处的退出了
        self.assertEqual(st, 401)
        self.assertEqual(self.login().status, 401)                     # 旧密码不能用了
        self.session_of(self.login(password=self.NEW))
        rows = self.audits("password_change")
        self.assertEqual(len(rows), 1)
        self.assertNotIn(self.NEW, json.dumps(rows))
        self.assertNotIn(self.password, json.dumps(rows))

    def test_wrong_current_and_bad_new(self):
        token = self.session_of(self.login())
        st, js = self.web("PUT", "/api/v1/web/password", token, {"current_password": "x" * 12, "new_password": self.NEW})
        self.assertEqual((st, js["code"]), (403, "wrong_password"))
        self.assertEqual(self.conn.execute("SELECT failed FROM local_logins").fetchone()[0], 1)
        for new in ("short", "x" * 200, " padded-password ", "aaaaaaaaaaaa", self.password):
            st, js = self.web("PUT", "/api/v1/web/password", token, {"current_password": self.password, "new_password": new})
            self.assertEqual((st, js["code"]), (422, "invalid_password"), new)
        st, js = self.web("PUT", "/api/v1/web/password", token, {"current_password": self.password})
        self.assertEqual(st, 400)
        self.session_of(self.login())                                   # 密码没变

    def test_csrf_required(self):
        token = self.session_of(self.login())
        raw = json.dumps({"current_password": self.password, "new_password": self.NEW}).encode()
        resp = self.req("PUT", "/api/v1/web/password", raw, {"Cookie": "%s=%s" % (auth.SESSION_COOKIE, token)})
        self.assertEqual(resp.status, 403)

    def test_feishu_user_has_no_local_password(self):
        db.add_person(self.conn, "pf", "飞书用户", now=self.clock.now(), feishu_id="ou_1", role="viewer")
        token = auth.create_web_session(self.conn, "pf", now=self.clock.now(), ttl=3600)
        st, js = self.web("GET", "/api/v1/web/password", token)
        self.assertEqual(js["local_login"], False)
        st, js = self.web("GET", "/api/v1/web/session", token)
        self.assertEqual((js["local_login"], js["must_change_password"]), (False, False))
        st, js = self.web("PUT", "/api/v1/web/password", token, {"current_password": "a" * 12, "new_password": self.NEW})
        self.assertEqual((st, js["code"]), (400, "no_local_login"))


class CommandTest(LoginCase):
    def test_reset_admin_password(self):
        token = self.session_of(self.login())
        for _ in range(L.MAX_FAILS):
            self.login(password="wrong-password")
        self.conn.execute("UPDATE people SET role='user' WHERE id=?", (L.ADMIN_PERSON_ID,))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main.run(["reset-admin-password", "--data-dir", self.tmp]), 0)
        new = re.search(r"密码 (\S+)", out.getvalue()).group(1)
        self.assertNotEqual(new, self.password)
        with open(self.file) as f:
            self.assertEqual(f.read().strip(), new)
        st, _ = self.web("GET", "/api/v1/web/session", token)
        self.assertEqual(st, 401)                                       # 旧会话被踢
        self.password = new
        token = self.session_of(self.login())                          # 解锁了，新密码能进
        st, js = self.web("GET", "/api/v1/web/session", token)
        self.assertEqual((js["person"]["role"], js["must_change_password"]), ("admin", True))

    def test_init_creates_admin_once(self):
        d = S.make_tmp_dir()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main.run(["init", "--data-dir", d]), 0)
            self.assertEqual(main.run(["init", "--data-dir", d]), 0)
        text = out.getvalue()
        self.assertEqual(text.count("已建本地管理员账号：用户名 admin"), 1)
        self.assertTrue(os.path.exists(os.path.join(d, L.INITIAL_FILE)))

    def test_reset_without_db(self):
        d = S.make_tmp_dir()
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main.run(["reset-admin-password", "--data-dir", d]), 2)


class PageTest(unittest.TestCase):
    def test_menu_and_page_contract(self):
        app = W_SRC.src("App.jsx")
        self.assertIn("import('./pages/Password.jsx')", app)
        self.assertIn("zh: '修改密码'", app)
        src = W_SRC.page("Password")
        self.assertIn("/api/v1/web/password", src)
        self.assertEqual(W_SRC.hits(src, W_SRC.RAW_HTML), [])
        self.assertIn("api('/api/v1/web/password', { method: 'PUT', body: { current_password: v.current, new_password: v.next } })", src)
        self.assertIn("Progress percent={s * 20} steps={5}", src)         # 强度条一进页面就在，5 格
        self.assertNotIn("{pw && <Progress", src)
        self.assertIn("location.href = '/login'", W_SRC.src("api.js"))
        self.assertIn("must_change_password", app)       # 还在用生成的初始密码：被带到这一页


if __name__ == "__main__":
    unittest.main()
