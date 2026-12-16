"""poolsvc.routes_auth：设备授权、飞书回调、网页登录和退出、/api/v1/me。飞书一律用替身。"""
import http.client
import json
import threading
import urllib.parse

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from poolsvc import auth, config, crypto, db, http_app, routes_auth
from poolsvc.feishu_client import FeishuError


class FakeFeishu:
    """code -> 身份；open_id -> 是否停用；两个群的成员。"""

    def __init__(self):
        self.people = {"code-a": ("ou_a", "甲"), "code-b": ("ou_b", "乙"), "code-c": ("ou_c", "丙")}
        self.disabled = set()
        self.admins, self.viewers = {"ou_a"}, {"ou_b"}
        self.down = False

    def login_with_code(self, code):
        if self.down:
            raise FeishuError("feishu_unreachable")
        if code not in self.people:
            raise FeishuError("feishu_code_20003")
        oid, name = self.people[code]
        return {"open_id": oid, "name": name, "union_id": ""}

    def get_user(self, open_id):
        if self.down:
            raise FeishuError("feishu_unreachable")
        return {"open_id": open_id, "name": "", "disabled": open_id in self.disabled}

    def list_chat_members(self, chat_id):
        if self.down:
            raise FeishuError("feishu_unreachable")
        return set(self.admins if chat_id == "g-admin" else self.viewers)


def _state_of(auth_url):
    return urllib.parse.parse_qs(urllib.parse.urlsplit(auth_url).query)["state"][0]


class AuthCase(S.PoolCase):
    def setUp(self):
        super().setUp()
        self.cfg = config.load(overrides={
            "data_dir": self.tmp, "public_url": "https://pool.example.test", "feishu_app_id": "cli_test",
            "feishu_admin_group": "g-admin", "feishu_viewer_group": "g-viewer"})
        self.feishu = FakeFeishu()
        self.app = http_app.App(self.cfg, self.key, clock=self.clock.now, services={"feishu": self.feishu})
        routes_auth.register(self.app)
        self.app.route("POST", "/api/v1/t/web", lambda r: {"who": r.identity.person_id}, auth.WEB)
        self.srv = http_app.make_server(self.app, "127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def call(self, method, path, body=None, token=None, cookie=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = dict(headers or {})
        if token:
            h["Authorization"] = "Bearer " + token
        if cookie:
            h["Cookie"] = "pool_session=" + cookie
        data = None if body is None else json.dumps(body).encode()
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        try:
            js = json.loads(raw)
        except ValueError:
            js = None
        return r.status, js, r, raw

    def start(self, name="mac-1", os_name="darwin"):
        st, js, _r, _ = self.call("POST", "/auth/device/start", {"device_name": name, "os": os_name})
        self.assertEqual(st, 200, js)
        return js["poll_code"], _state_of(js["auth_url"])

    def callback(self, state, code="code-a", extra=""):
        q = "state=%s&code=%s%s" % (urllib.parse.quote(state), code, extra)
        st, _js, r, raw = self.call("GET", "/auth/feishu/callback?" + q)
        return st, r, raw.decode("utf-8")

    def poll(self, poll_code):
        st, js, _r, _ = self.call("POST", "/auth/device/poll", {"poll_code": poll_code})
        return st, js

    def join(self, code="code-a"):
        pc, state = self.start()
        self.assertEqual(self.callback(state, code)[0], 200)
        st, js = self.poll(pc)
        self.assertEqual(st, 200, js)
        return js


class DeviceStartTest(AuthCase):
    def test_start_returns_link_and_code(self):
        st, js, _r, _ = self.call("POST", "/auth/device/start", {"device_name": "mac-1", "os": "darwin"})
        self.assertEqual(st, 200)
        self.assertEqual((js["expires_in"], js["interval"]), (600, 5))
        self.assertIn("client_id=cli_test", js["auth_url"])
        self.assertIn("redirect_uri=https%3A%2F%2Fpool.example.test%2Fauth%2Ffeishu%2Fcallback", js["auth_url"])
        # 库里只存轮询码的哈希
        self.assertNotIn(js["poll_code"].encode(), self.db_bytes())

    def test_bad_requests_are_400(self):
        for body in ({}, {"device_name": "x", "os": "plan9"}, {"device_name": "", "os": "linux"},
                     {"device_name": "n" * 65, "os": "linux"}, {"device_name": 5, "os": "linux"}):
            st, js, _r, _ = self.call("POST", "/auth/device/start", body)
            self.assertEqual((st, js["code"]), (400, "invalid_request"), body)


class DeviceFlowTest(AuthCase):
    def test_full_flow_gives_bound_token_once(self):
        pc, state = self.start("mac-1", "darwin")
        self.assertEqual(self.poll(pc), (200, {"status": "pending"}))
        st, _r, page = self.callback(state)
        self.assertEqual(st, 200)
        self.assertIn("可以回到设备", page)
        st, js = self.poll(pc)
        self.assertEqual(st, 200)
        self.assertEqual(js["status"], "done")
        self.assertEqual(js["person"]["name"], "甲")
        self.assertEqual(js["person"]["role"], "admin")          # 来自管理员群
        token = js["device_token"]
        # 令牌能用，且绑定这个人
        st, me, _r, _ = self.call("GET", "/api/v1/me", token=token)
        self.assertEqual(st, 200)
        self.assertEqual(me["person"]["person_id"], js["person"]["person_id"])
        self.assertEqual((me["device"]["device_id"], me["device"]["name"], me["device"]["os"]),
                         (js["device_id"], "mac-1", "darwin"))
        self.assertIsNone(me["active_lease"])
        # 库里只有哈希，没有令牌明文
        row = self.conn.execute("SELECT token_hash FROM devices WHERE id=?", (js["device_id"],)).fetchone()
        self.assertEqual(row[0], crypto.hash_token(token))
        self.assertNotIn(token.encode(), self.db_bytes())
        # 审计里没有令牌
        self.assertNotIn(token, json.dumps(self.conn.execute("SELECT * FROM audit").fetchall()))

    def test_poll_code_works_once(self):
        pc, state = self.start()
        self.callback(state)
        self.assertEqual(self.poll(pc)[1]["status"], "done")
        st, js = self.poll(pc)
        self.assertEqual((st, js["code"]), (410, "poll_expired"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0], 1)

    def test_unknown_and_expired_poll_code_are_410(self):
        self.assertEqual(self.poll("nope")[0], 410)
        pc, state = self.start()
        self.callback(state)
        self.clock.advance(601)
        st, js = self.poll(pc)
        self.assertEqual((st, js["code"]), (410, "poll_expired"))

    def test_someone_elses_poll_code_never_yields_a_token(self):
        pc_a, state_a = self.start("mac-a")
        pc_b, state_b = self.start("mac-b")
        self.assertEqual(self.callback(state_a, "code-a")[0], 200)     # 甲批准了 A 的申请
        # B 的轮询码拿不到令牌（B 的人还没批准）
        self.assertEqual(self.poll(pc_b), (200, {"status": "pending"}))
        # 乙批准 B 之后，B 拿到的是乙的令牌，A 拿到的是甲的
        self.assertEqual(self.callback(state_b, "code-b")[0], 200)
        _st, jb = self.poll(pc_b)
        _st, ja = self.poll(pc_a)
        self.assertEqual((ja["person"]["name"], jb["person"]["name"]), ("甲", "乙"))
        self.assertNotEqual(ja["device_token"], jb["device_token"])
        who = {}
        for js in (ja, jb):
            _s, me, _r, _ = self.call("GET", "/api/v1/me", token=js["device_token"])
            who[js["person"]["name"]] = me["person"]["name"]
        self.assertEqual(who, {"甲": "甲", "乙": "乙"})

    def test_same_person_second_device_gets_separate_token(self):
        a, b = self.join(), self.join()
        self.assertEqual(a["person"]["person_id"], b["person"]["person_id"])
        self.assertNotEqual((a["device_id"], a["device_token"]), (b["device_id"], b["device_token"]))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM people").fetchone()[0], 1)

    def test_roles_follow_groups(self):
        self.assertEqual(self.join("code-b")["person"]["role"], "viewer")
        self.assertEqual(self.join("code-c")["person"]["role"], "member")
        self.feishu.admins.add("ou_b")                                  # 群变了，下次登录角色随之变
        self.assertEqual(self.join("code-b")["person"]["role"], "admin")


class CallbackStateTest(AuthCase):
    def test_forged_or_reused_or_expired_state(self):
        for state in ("", "forged-state"):
            st, _r, page = self.callback(state)
            self.assertEqual(st, 400)
            self.assertIn("invalid_state", page)
        pc, state = self.start()
        self.assertEqual(self.callback(state)[0], 200)
        self.assertEqual(self.callback(state)[0], 400)                  # 用过的 state 不能再用
        pc2, state2 = self.start()
        self.clock.advance(601)
        self.assertEqual(self.callback(state2)[0], 400)                 # 过期的不行
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM people").fetchone()[0], 1)

    def test_state_of_web_login_does_not_make_a_device(self):
        st, _js, r, _ = self.call("GET", "/auth/web/login")
        self.assertEqual(st, 302)
        state = _state_of(r.getheader("Location"))
        self.assertEqual(self.callback(state)[0], 302)                  # 走网页登录，不是设备授权
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0], 0)

    def test_user_denied_on_feishu(self):
        pc, state = self.start()
        st, _r, page = self.callback(state, extra="&error=access_denied")
        self.assertEqual(st, 403)
        self.assertIn("access_denied", page)
        st, js = self.poll(pc)
        self.assertEqual((st, js["code"]), (403, "access_denied"))
        self.assertEqual(self.poll(pc)[0], 410)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0], 0)

    def test_feishu_error_is_5xx_not_4xx_and_state_survives(self):
        pc, state = self.start()
        self.feishu.down = True
        st, _r, page = self.callback(state)
        self.assertEqual(st, 502)
        self.assertIn("feishu_unavailable", page)
        self.assertEqual(self.poll(pc), (200, {"status": "pending"}))
        self.feishu.down = False
        self.assertEqual(self.callback(state)[0], 200)
        self.assertEqual(self.poll(pc)[1]["status"], "done")


class DisabledPersonTest(AuthCase):
    def test_disabled_in_feishu_is_refused_and_gets_no_token(self):
        self.feishu.disabled.add("ou_a")
        pc, state = self.start()
        st, _r, page = self.callback(state)
        self.assertEqual(st, 403)
        self.assertIn("person_disabled", page)
        self.assertEqual(self.poll(pc), (200, {"status": "pending"}))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM people").fetchone()[0], 0)

    def test_disabled_locally_is_refused(self):
        js = self.join()
        self.conn.execute("UPDATE people SET status='disabled' WHERE id=?", (js["person"]["person_id"],))
        pc, state = self.start()
        self.assertEqual(self.callback(state)[0], 403)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0], 1)

    def test_disabled_between_approve_and_poll(self):
        pc, state = self.start()
        self.callback(state)
        self.conn.execute("UPDATE people SET status='disabled'")
        st, js = self.poll(pc)
        self.assertEqual((st, js["code"]), (403, "person_disabled"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0], 0)


class WebSessionTest(AuthCase):
    def login(self, code="code-a"):
        _st, _js, r, _ = self.call("GET", "/auth/web/login")
        self.assertEqual(r.status, 302)
        loc = r.getheader("Location")
        self.assertTrue(loc.startswith(routes_auth.AUTHORIZE_URL + "?"))
        st, r, _page = self.callback(_state_of(loc), code)
        self.assertEqual(st, 302)
        self.assertEqual(r.getheader("Location"), "/")
        cookie = r.getheader("Set-Cookie")
        return cookie, cookie.split(";")[0].split("=", 1)[1]

    def test_cookie_attributes_and_hash_only_in_db(self):
        cookie, token = self.login()
        attrs = [a.strip() for a in cookie.split(";")]
        for want in ("Secure", "HttpOnly", "SameSite=Strict", "Path=/", "Max-Age=%d" % self.cfg.web_session_secs):
            self.assertIn(want, attrs)
        row = self.conn.execute("SELECT token_hash, expires_at FROM web_sessions").fetchone()
        self.assertEqual(row[0], crypto.hash_token(token))
        self.assertEqual(row[1], self.clock.now() + self.cfg.web_session_secs)
        self.assertNotIn(token.encode(), self.db_bytes())

    def test_session_expires(self):
        _c, token = self.login()
        csrf = auth.csrf_for(token)
        st, _js, _r, _ = self.call("POST", "/api/v1/t/web", {}, cookie=token, headers={"X-CSRF-Token": csrf})
        self.assertEqual(st, 200)
        self.clock.advance(self.cfg.web_session_secs + 1)
        st, js, _r, _ = self.call("POST", "/api/v1/t/web", {}, cookie=token, headers={"X-CSRF-Token": csrf})
        self.assertEqual((st, js["code"]), (401, "session_expired"))

    def test_logout_invalidates_session_and_clears_cookie(self):
        _c, token = self.login()
        csrf = {"X-CSRF-Token": auth.csrf_for(token)}
        st, _js, r, raw = self.call("POST", "/auth/web/logout", cookie=token, headers=csrf)
        self.assertEqual((st, raw), (204, b""))
        self.assertIn("Max-Age=0", r.getheader("Set-Cookie"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM web_sessions").fetchone()[0], 0)
        st, js, _r, _ = self.call("POST", "/api/v1/t/web", {}, cookie=token, headers=csrf)   # 旧 Cookie 作废
        self.assertEqual((st, js["code"]), (401, "session_expired"))

    def test_logout_without_session_is_401(self):
        st, js, _r, _ = self.call("POST", "/auth/web/logout")
        self.assertEqual((st, js["code"]), (401, "token_missing"))

    def test_web_login_disabled_person_gets_no_session(self):
        self.feishu.disabled.add("ou_a")
        _st, _js, r, _ = self.call("GET", "/auth/web/login")
        st, r, _page = self.callback(_state_of(r.getheader("Location")))
        self.assertEqual(st, 403)
        self.assertIsNone(r.getheader("Set-Cookie"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM web_sessions").fetchone()[0], 0)


class MeTest(AuthCase):
    def test_me_needs_device_token(self):
        st, js, _r, _ = self.call("GET", "/api/v1/me")
        self.assertEqual((st, js["code"]), (401, "token_missing"))
        st, js, _r, _ = self.call("GET", "/api/v1/me", token="bogus")
        self.assertEqual((st, js["code"]), (401, "token_invalid"))

    def test_me_shows_active_lease_without_token(self):
        js = self.join("code-c")
        now = self.clock.now()
        db.upsert_account(self.conn, self.key, "acc1", "alias-1", "SECRET-ACCOUNT-TOKEN", now=now)
        lid = db.claim_lease(self.conn, "acc1", js["person"]["person_id"], now=now, ttl=7200)
        st, me, _r, raw = self.call("GET", "/api/v1/me", token=js["device_token"])
        self.assertEqual(st, 200)
        lease = me["active_lease"]
        self.assertEqual((lease["lease_id"], lease["account_id"], lease["alias"]), (str(lid), "acc1", "alias-1"))
        self.assertEqual((lease["switch_at"], lease["stop_at"]), (9500.0, 10000.0))
        self.assertEqual(lease["expires_at"], http_app.rfc3339(now + 7200))
        self.assertEqual(lease["grace_until"], http_app.rfc3339(now + 7200 + 1800))
        self.assertNotIn(b"SECRET-ACCOUNT-TOKEN", raw)
        self.assertNotIn("credential", me)
