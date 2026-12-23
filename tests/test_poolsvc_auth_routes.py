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
        self.codes = {}
        self.browser = {}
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
        self.assertRegex(js["confirm_code"], r"^\d{6}$")
        self.codes[_state_of(js["auth_url"])] = js["confirm_code"]
        return js["poll_code"], _state_of(js["auth_url"])

    def callback(self, state, code="code-a", extra="", confirm=True):
        """飞书回调。设备授权成功后默认顺手输入正确的确认码（confirm=False 时停在确认页）。"""
        q = "state=%s&code=%s%s" % (urllib.parse.quote(state), code, extra)
        st, _js, r, raw = self.call("GET", "/auth/feishu/callback?" + q)
        sc = r.getheader("Set-Cookie")
        if st == 200 and sc and sc.startswith("pool_confirm="):    # 本人浏览器收到的确认 Cookie
            self.browser[state] = sc.split(";")[0].split("=", 1)[1]
        if confirm and st == 200 and state in self.codes:
            self.assertEqual(self.confirm(state)[0], 200)
        return st, r, raw.decode("utf-8")

    NO_COOKIE = object()

    def confirm(self, state, code=None, cookie=None):
        """本人浏览器提交确认码。cookie 默认用这条申请回调时发的；NO_COOKIE 表示不带（发起人直接提交）。"""
        code = self.codes[state] if code is None else code
        cookie = self.browser.get(state) if cookie is None else cookie
        data = urllib.parse.urlencode({"state": state, "code": code}).encode()
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Content-Type": "application/x-www-form-urlencoded"}
        if cookie and cookie is not self.NO_COOKIE:
            h["Cookie"] = "pool_confirm=" + cookie
        c.request("POST", "/auth/device/confirm", body=data, headers=h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r.status, raw.decode("utf-8")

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
        self.assertIn("确认这是你自己的设备", page)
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


class DeviceConfirmTest(AuthCase):
    """M3：飞书同意后还要输入设备上显示的确认码，对上才批准。"""

    def test_callback_alone_does_not_approve_and_page_shows_device(self):
        pc, state = self.start("我的笔记本", "linux")
        st, _r, page = self.callback(state, confirm=False)
        self.assertEqual(st, 200)
        self.assertIn("我的笔记本", page)
        self.assertIn("linux", page)
        self.assertIn('name="code"', page)
        self.assertEqual(self.poll(pc), (200, {"status": "pending"}))       # 没确认前拿不到令牌
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0], 0)

    def test_right_code_approves(self):
        pc, state = self.start()
        self.callback(state, confirm=False)
        st, page = self.confirm(state)
        self.assertEqual(st, 200)
        self.assertIn("授权完成", page)
        self.assertEqual(self.poll(pc)[1]["status"], "done")

    def test_wrong_code_three_times_voids_the_request(self):
        pc, state = self.start()
        self.callback(state, confirm=False)
        st, page = self.confirm(state, "000000" if self.codes[state] != "000000" else "111111")
        self.assertEqual(st, 400)
        self.assertIn("还能再试 2 次", page)
        self.assertEqual(self.confirm(state, "abcdef")[0], 400)
        st, page = self.confirm(state, "")
        self.assertEqual(st, 403)
        self.assertIn("已作废", page)
        self.assertEqual(self.confirm(state)[0], 400)                        # 作废后正确码也不行
        st, js = self.poll(pc)
        self.assertEqual((st, js["code"]), (403, "access_denied"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0], 0)

    def test_wrong_then_right_still_approves(self):
        pc, state = self.start()
        self.callback(state, confirm=False)
        self.confirm(state, "x")
        self.assertEqual(self.confirm(state)[0], 200)
        self.assertEqual(self.poll(pc)[1]["status"], "done")

    def test_confirm_needs_the_feishu_step_first(self):
        pc, state = self.start()
        st, _page = self.confirm(state)                                      # 没经过飞书回调，不能直接确认
        self.assertEqual(st, 400)
        self.assertEqual(self.poll(pc), (200, {"status": "pending"}))

    def test_confirm_rejects_unknown_state_and_expired_request(self):
        self.assertEqual(self.confirm("nope", "123456")[0], 400)
        pc, state = self.start()
        self.callback(state, confirm=False)
        self.clock.advance(601)
        self.assertEqual(self.confirm(state)[0], 400)

    def test_t37_callback_sets_strict_httponly_cookie_bound_to_expiry(self):
        pc, state = self.start()
        _st, r, _page = self.callback(state, confirm=False)
        sc = r.getheader("Set-Cookie")
        self.assertRegex(sc, r"^pool_confirm=[^;]+; Path=/auth/device/confirm; Max-Age=600; Secure; HttpOnly; SameSite=Strict$")
        value = self.browser[state]
        self.assertEqual(self.conn.execute("SELECT confirm_cookie_hash FROM device_auth WHERE user_code=?",
                                           (state,)).fetchone()[0], crypto.hash_token(value))
        self.assertNotIn(value.encode(), self.db_bytes())               # 库里只存哈希

    def test_t37_initiator_without_cookie_is_rejected(self):
        """T36 M3 复现：发起人拿自己的 state 和确认码直接提交，不经受害者浏览器。"""
        pc, state = self.start()
        self.callback(state, confirm=False)                              # 受害者只在飞书里同意
        st, _page = self.confirm(state, cookie=self.NO_COOKIE)
        self.assertEqual(st, 400)                                        # 对的码也不行
        self.assertEqual(self.poll(pc), (200, {"status": "pending"}))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0], 0)

    def test_t37_victim_browser_with_cookie_and_right_code_passes(self):
        pc, state = self.start()
        self.callback(state, confirm=False)
        self.assertEqual(self.confirm(state)[0], 200)
        self.assertEqual(self.poll(pc)[1]["status"], "done")

    def test_t37_cookie_of_another_request_is_rejected(self):
        pc_a, state_a = self.start("mac-a")
        pc_b, state_b = self.start("mac-b")
        self.callback(state_a, confirm=False)
        self.callback(state_b, "code-b", confirm=False)
        st, _page = self.confirm(state_a, cookie=self.browser[state_b])
        self.assertEqual(st, 400)
        self.assertEqual(self.poll(pc_a), (200, {"status": "pending"}))
        self.assertEqual(self.confirm(state_a)[0], 200)                  # 自己的 Cookie 仍可

    def test_t37_missing_or_wrong_cookie_counts_as_a_try_and_three_void(self):
        pc, state = self.start()
        self.callback(state, confirm=False)
        self.assertEqual(self.confirm(state, cookie=self.NO_COOKIE)[0], 400)
        self.assertEqual(self.confirm(state, cookie="forged")[0], 400)
        st, page = self.confirm(state, cookie=self.NO_COOKIE)
        self.assertEqual(st, 403)
        self.assertIn("已作废", page)
        self.assertEqual(self.confirm(state)[0], 400)                    # 作废后真 Cookie 加对的码也不行
        st, js = self.poll(pc)
        self.assertEqual((st, js["code"]), (403, "access_denied"))

    def test_t37_web_login_sets_no_confirm_cookie(self):
        st, _js, r, _ = self.call("GET", "/auth/web/login")
        _st, r2, _page = self.callback(_state_of(r.getheader("Location")))
        self.assertNotIn("pool_confirm", r2.getheader("Set-Cookie") or "")

    def test_code_is_stored_only_as_hash(self):
        pc, state = self.start()
        self.assertNotIn(self.codes[state].encode(), self.db_bytes())

    def test_web_login_needs_no_code(self):
        st, _js, r, _ = self.call("GET", "/auth/web/login")
        self.assertEqual(self.callback(_state_of(r.getheader("Location")))[0], 302)


class RoleAuditTest(AuthCase):
    """M4：登录时角色变了要写 role_sync 审计，名字变了不记。"""

    def role_rows(self):
        return [(r[0], r[1], r[2]) for r in self.conn.execute(
            "SELECT actor, before, after FROM audit WHERE action='role_sync' AND before IS NOT NULL").fetchall()]

    def test_role_change_on_login_is_audited(self):
        first = self.join("code-c")
        pid = first["person"]["person_id"]
        self.assertEqual(self.role_rows(), [])
        self.feishu.admins.add("ou_c")
        self.join("code-c")
        rows = self.role_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], pid)
        self.assertEqual(json.loads(rows[0][1])["role"], "user")
        self.assertEqual(json.loads(rows[0][2])["role"], "admin")

    def test_name_change_alone_is_not_audited(self):
        self.join("code-c")
        self.feishu.people["code-c"] = ("ou_c", "丙改名")
        self.join("code-c")
        self.assertEqual(self.role_rows(), [])
        self.assertEqual(self.conn.execute("SELECT name FROM people WHERE feishu_id='ou_c'").fetchone()[0], "丙改名")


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
        lid = S.claim_lease(self.conn, "acc1", js["person"]["person_id"], now=now, ttl=7200)
        st, me, _r, raw = self.call("GET", "/api/v1/me", token=js["device_token"])
        self.assertEqual(st, 200)
        lease = me["active_lease"]
        self.assertEqual((lease["lease_id"], lease["account_id"], lease["alias"]), (str(lid), "acc1", "alias-1"))
        self.assertEqual((lease["switch_at"], lease["stop_at"]), (9500.0, 10000.0))
        self.assertEqual(lease["expires_at"], http_app.rfc3339(now + 7200))
        self.assertEqual(lease["grace_until"], http_app.rfc3339(now + 7200 + 1800))
        self.assertNotIn(b"SECRET-ACCOUNT-TOKEN", raw)
        self.assertNotIn("credential", me)


class ConfirmPageViewTest(AuthCase):
    """确认页和结果页只改了外观：表单、校验、转义不变。"""

    def page(self, state, headers=None):
        """飞书回调后的确认页：返回 (状态码, 响应, 正文)。"""
        q = "state=%s&code=code-a" % urllib.parse.quote(state)
        st, _js, r, raw = self.call("GET", "/auth/feishu/callback?" + q, headers=headers)
        sc = r.getheader("Set-Cookie")
        if st == 200 and sc:
            self.browser[state] = sc.split(";")[0].split("=", 1)[1]
        return st, r, raw.decode("utf-8")

    def post(self, state, code, headers=None, cookie=None):
        h = {"Content-Type": "application/x-www-form-urlencoded"}
        h.update(headers or {})
        ck = self.browser.get(state) if cookie is None else cookie
        if ck and ck is not self.NO_COOKIE:
            h["Cookie"] = "pool_confirm=" + ck
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", "/auth/device/confirm", body=urllib.parse.urlencode({"state": state, "code": code}).encode(),
                  headers=h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r.status, r, raw.decode("utf-8")

    def test_form_contract_is_unchanged(self):
        _pc, state = self.start("lab-1", "linux")
        st, r, page = self.page(state)
        self.assertEqual(st, 200)
        self.assertIn('<form method="post" action="/auth/device/confirm">', page)
        self.assertIn('<input type="hidden" name="state" value="%s">' % state, page)
        self.assertIn('name="code"', page)
        self.assertEqual(page.count("<input"), 2)                    # 只有 state 和 code 两个字段
        self.assertIn('maxlength="6"', page)
        self.assertIn('pattern="[0-9]{6}"', page)
        self.assertIn("viewport", page)
        for want in ("lab-1", "linux", "北京时间", "还剩 10 分钟过期", "不是你发起的？直接关掉本页，设备不会加入"):
            self.assertIn(want, page)

    def test_page_has_nonce_csp_and_no_external_resource(self):
        _pc, state = self.start()
        _st, r, page = self.page(state)
        csp = r.getheader("Content-Security-Policy")
        self.assertNotIn("unsafe-inline", csp)
        nonce = csp.split("style-src 'nonce-")[1].split("'")[0]
        self.assertIn('<style nonce="%s">' % nonce, page)
        self.assertNotIn("http://", page.replace("http://www.w3.org", ""))
        self.assertNotIn("https://", page)
        self.assertNotEqual(nonce, self.page(self.start()[1])[1].getheader("Content-Security-Policy").split("'nonce-")[1][:24])

    def test_device_name_is_escaped_so_script_cannot_run(self):
        _pc, state = self.start("<script>alert(1)</script><img src=x>", "linux")
        _st, _r, page = self.page(state)
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertNotIn("<img src=x>", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;&lt;img src=x&gt;", page)
        self.assertEqual(page.count("<script"), 1)                   # 只剩页面自己那一个（带 nonce）

    def test_wrong_code_still_rejected_with_form_and_hint(self):
        pc, state = self.start()
        self.page(state)
        bad = "000000" if self.codes[state] != "000000" else "111111"
        st, _r, page = self.post(state, bad)
        self.assertEqual(st, 400)
        self.assertIn("还能再试 2 次", page)
        self.assertIn('action="/auth/device/confirm"', page)
        self.assertEqual(self.poll(pc), (200, {"status": "pending"}))
        self.assertEqual(self.post(state, "514 447")[0], 400)        # 带空格的服务端仍不收，去空格只在浏览器里做

    def test_success_page_tells_what_happens_next(self):
        _pc, state = self.start()
        self.page(state)
        st, _r, page = self.post(state, self.codes[state])
        self.assertEqual(st, 200)
        self.assertIn("已确认，回到终端，它会自动继续", page)
        self.assertIn("加入号池", page)
        self.assertIn("借一个可用的号", page)

    def test_failure_pages_say_what_and_how_to_fix(self):
        _pc, state = self.start()
        self.page(state)
        self.clock.advance(601)
        st, _r, page = self.post(state, self.codes[state])
        self.assertEqual(st, 400)
        self.assertIn("已过期", page)
        self.assertIn("pool join", page)
        _pc, state = self.start()                                     # 已用过
        self.page(state)
        self.assertEqual(self.post(state, self.codes[state])[0], 200)
        st, _r, page = self.post(state, self.codes[state])
        self.assertEqual(st, 400)
        self.assertIn("已经确认过", page)
        _pc, state = self.start()                                     # 次数用完
        self.page(state)
        for _ in range(2):
            self.post(state, "x")
        st, _r, page = self.post(state, "x")
        self.assertEqual(st, 403)
        self.assertIn("已作废", page)
        self.assertIn("pool join", page)
        st, _r, page = self.post("nope", "123456")                   # 不认识的申请
        self.assertEqual(st, 400)
        self.assertIn("确认链接无效", page)
        _pc, state = self.start()                                     # 没有本人的 Cookie
        self.page(state)
        st, _r, page = self.post(state, self.codes[state], cookie=self.NO_COOKIE)
        self.assertEqual(st, 400)
        self.assertIn("同一个浏览器", page)

    def test_english_follows_accept_language(self):
        _pc, state = self.start()
        _st, _r, page = self.page(state, {"Accept-Language": "en-US,en;q=0.9"})
        self.assertIn('lang="en"', page)
        self.assertIn("Confirm this is your own device", page)
        st, _r, page = self.post(state, self.codes[state], {"Accept-Language": "en"})
        self.assertEqual(st, 200)
        self.assertIn("Go back to the terminal", page)
        st, _r, page = self.post("nope", "1", {"Accept-Language": "en"})
        self.assertIn("run pool join again", page)
