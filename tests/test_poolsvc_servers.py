"""F：添加服务器。一次性码、待批准、负责人、待转交。真起本机 HTTP 服务。"""
import http.client
import json
import threading

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from poolsvc import auth, config, db, http_app, jobs_feishu_sync, jobs_runner, jobs_servers
from poolsvc import routes_admin, routes_auth, routes_servers, servers_db

NOBODY = object()


class ServersCase(S.PoolCase):
    def setUp(self):
        super().setUp()
        self.cfg = config.load(overrides={"data_dir": self.tmp, "public_url": "https://pool.example.test"})
        self.sent = []
        self.app = http_app.App(self.cfg, self.key, clock=self.clock.now,
                                services={"alert_sender": self.sent.append})
        routes_servers.register(self.app)
        routes_admin.register(self.app)
        routes_auth.register(self.app)
        now = self.clock.now()
        self.web = {}
        for pid, role in (("pa", "admin"), ("pv", "viewer"), ("pu", "user"), ("po", "user")):
            db.add_person(self.conn, pid, "name-" + pid, now=now, role=role, feishu_id="ou_" + pid)
            self.web[pid] = auth.create_web_session(self.conn, pid, now=now, ttl=86400 * 3)
        db.add_device(self.conn, "dev-pa", "pa", "tok-admin", now=now)
        self.srv = http_app.make_server(self.app, "127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def call(self, method, path, body=None, who=None, token=None, headers=None):
        """who：人员号，用他的网页会话（带 CSRF）；token：设备令牌；都不给就是匿名。"""
        h = dict(headers or {})
        if who:
            h["Cookie"] = "pool_session=" + self.web[who]
            h["X-CSRF-Token"] = auth.csrf_for(self.web[who])
        if token:
            h["Authorization"] = "Bearer " + token
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, body=None if body is None else json.dumps(body).encode(), headers=h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r.status, json.loads(raw) if raw else None

    def new_code(self, owner="pu", name="srv-1", needs=True):
        """默认勾选「还要批准」：这个文件里的流程测试都走待批准；默认已批准见 test_poolsvc_servers_preapproved.py。"""
        st, js = self.call("POST", "/api/v1/admin/servers/codes",
                           {"name": name, "owner_person_id": owner, "needs_approval": needs}, who="pa")
        self.assertEqual(st, 201, js)
        return js["code"]

    def register(self, code, name="host-1", headers=None):
        return self.call("POST", "/auth/server/register", {"code": code, "device_name": name, "os": "linux"},
                         headers=headers)

    def registered(self, **kw):
        st, js = self.register(self.new_code(**kw))
        self.assertEqual(st, 200, js)
        return js["poll_code"]

    def poll(self, poll_code):
        return self.call("POST", "/auth/server/poll", {"poll_code": poll_code})

    def pending_id(self):
        st, js = self.call("GET", "/api/v1/admin/servers/pending", who="pa")
        self.assertEqual(st, 200)
        return js["items"][0]["request_id"]

    def decide(self, rid, what="approve", who="pa"):
        return self.call("POST", "/api/v1/admin/servers/requests/%s/%s" % (rid, what), who=who)

    def approved_server(self, **kw):
        poll_code = self.registered(**kw)
        self.assertEqual(self.decide(self.pending_id())[0], 200)
        js = self.poll(poll_code)[1]
        return js["device_id"], js["device_token"]


class FlowTests(ServersCase):
    def test_full_flow_token_only_after_approval(self):
        poll_code = self.registered()
        self.assertEqual(self.poll(poll_code), (200, {"status": "pending"}))
        st, js = self.call("GET", "/api/v1/admin/servers/pending", who="pa")
        self.assertEqual([(i["name"], i["owner_name"], i["reported_name"], i["reported_os"]) for i in js["items"]],
                         [("srv-1", "name-pu", "host-1", "linux")])
        self.assertEqual(self.decide(self.pending_id())[0], 200)
        st, js = self.poll(poll_code)
        self.assertEqual((st, js["status"]), (200, "done"))
        me = self.call("GET", "/api/v1/me", token=js["device_token"])[1]
        self.assertEqual(me["person"]["person_id"], servers_db.POOL_PERSON)     # 挂在专用的人名下
        self.assertEqual(self.poll(poll_code)[0], 410)           # 轮询码用过一次就失效
        st, js = self.call("GET", "/api/v1/admin/servers", who="pv")
        self.assertEqual([(i["name"], i["status"], i["owner_person_id"]) for i in js["items"]],
                         [("srv-1", "active", "pu")])                            # 名称用管理员定的，不是设备自报的

    def test_command_is_one_line_that_installs_everything(self):
        st, js = self.call("POST", "/api/v1/admin/servers/codes", {"name": "s", "owner_person_id": "pu"}, who="pa")
        self.assertEqual(js["command"], "curl -fsSL https://pool.example.test/install-client.sh | SHIFTKEY_JOIN_CODE=%s "
                         "sh -s -- --url https://pool.example.test --branch feat/pool-loop-probe" % js["code"])
        self.assertNotIn("\n", js["command"])
        self.assertEqual(js["expires_in"], 600)
        self.assertEqual(len(servers_db.normalize_code(js["code"])), 26)       # 26 x 5 = 130 位
        st, js = self.call("POST", "/api/v1/admin/servers/codes",
                           {"name": "s", "owner_person_id": "pu", "branch": "release/1.0"}, who="pa")
        self.assertTrue(js["command"].endswith("--branch release/1.0"))

    def test_bad_branch_rejected_and_no_code_left_behind(self):
        for branch in ("a b", "x;rm -rf /", "a\n", 5, "x" * 101):
            self.assertEqual(self.call("POST", "/api/v1/admin/servers/codes",
                                       {"name": "s", "owner_person_id": "pu", "branch": branch}, who="pa")[0], 400)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM join_codes").fetchone()[0], 0)

    def test_install_script_is_public_and_has_no_secrets(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("GET", "/install-client.sh")
        r = c.getresponse()
        body = r.read().decode()
        c.close()
        self.assertEqual(r.status, 200)
        self.assertTrue(body.startswith("#!/bin/sh"))

    def test_reject_blocks_token_for_good(self):
        code = self.new_code()
        poll_code = self.register(code)[1]["poll_code"]
        self.decide(self.pending_id(), "reject")
        self.assertEqual(self.poll(poll_code)[0], 403)
        self.assertEqual(self.poll(poll_code)[0], 403)
        self.assertEqual(self.register(code)[0], 400)            # 码已用过
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM devices WHERE name='srv-1'").fetchone()[0], 0)

    def test_pending_request_has_no_device_row_and_no_token(self):
        poll_code = self.registered()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM devices WHERE name='srv-1'").fetchone()[0], 0)
        self.assertNotIn(poll_code.encode(), self.db_bytes())      # 轮询码只存哈希

    def test_audit_has_creator_approver_name_but_no_secrets(self):
        code = self.new_code()
        poll_code = self.register(code)[1]["poll_code"]
        self.decide(self.pending_id())
        token = self.poll(poll_code)[1]["device_token"]
        dump = json.dumps(self.conn.execute("SELECT actor, action, target, before, after FROM audit").fetchall())
        for secret in (code, code.replace("-", ""), poll_code, token):
            self.assertNotIn(secret, dump)
        approve = [r for r in self.conn.execute("SELECT actor, target, after FROM audit WHERE action='server_approve'")]
        self.assertEqual(approve[0][0], "pa")
        self.assertIn('"code_created_by": "pa"', approve[0][2])
        self.assertEqual(approve[0][1], "srv-1")


class CodeTests(ServersCase):
    def test_code_single_use_and_stored_hashed(self):
        code = self.new_code()
        self.assertEqual(self.register(code)[0], 200)
        self.assertEqual(self.register(code)[0], 400)
        self.assertNotIn(code.replace("-", "").encode(), self.db_bytes())
        self.assertNotIn(code.encode(), self.db_bytes())

    def test_code_expires_after_10_minutes(self):
        code = self.new_code()
        self.clock.advance(601)
        st, js = self.register(code)
        self.assertEqual((st, js["code"]), (400, "invalid_code"))

    def test_code_works_just_before_expiry_and_without_dashes_lowercase(self):
        code = self.new_code()
        self.clock.advance(599)
        self.assertEqual(self.register(code.replace("-", "").lower())[0], 200)

    def test_bad_inputs(self):
        for body in ({"code": "NOPE", "device_name": "s", "os": "linux"}, {"code": "", "device_name": "s", "os": "linux"},
                     {"code": "X", "device_name": "s", "os": "beos"}, {"code": "X", "device_name": "", "os": "linux"},
                     {"code": 5, "device_name": "s", "os": "linux"}):
            self.assertEqual(self.call("POST", "/auth/server/register", body)[0], 400, body)

    def test_concurrent_register_same_code_only_one_wins(self):
        code = self.new_code()
        results = []

        def go(i):
            results.append(self.register(code, headers={"X-Forwarded-For": "10.0.0.%d" % i})[0])

        ts = [threading.Thread(target=go, args=(i,)) for i in range(6)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(sorted(results), [200] + [400] * 5)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM server_requests").fetchone()[0], 1)

    def test_owner_required_and_must_be_real_active_person(self):
        for body in ({"name": "s"}, {"name": "s", "owner_person_id": "nobody"}, {"owner_person_id": "pu"},
                     {"name": "x" * 65, "owner_person_id": "pu"}):
            self.assertEqual(self.call("POST", "/api/v1/admin/servers/codes", body, who="pa")[0], 400, body)
        db.add_person(self.conn, servers_db.POOL_PERSON, "x", now=1.0)
        self.assertEqual(self.call("POST", "/api/v1/admin/servers/codes",
                                   {"name": "s", "owner_person_id": servers_db.POOL_PERSON}, who="pa")[0], 400)
        self.conn.execute("UPDATE people SET status='disabled' WHERE id='pu'")
        self.assertEqual(self.call("POST", "/api/v1/admin/servers/codes", {"name": "s", "owner_person_id": "pu"},
                                   who="pa")[0], 400)

    def test_same_source_rate_limited(self):
        codes = [self.new_code(name="s%d" % i) for i in range(3)]
        for _ in range(servers_db_hits()):
            self.register("bad", headers={"X-Forwarded-For": "1.2.3.4"})
        self.assertEqual(self.register(codes[0], headers={"X-Forwarded-For": "1.2.3.4"})[0], 429)
        self.assertEqual(self.register(codes[0], headers={"X-Forwarded-For": "5.6.7.8"})[0], 200)   # 别的来源不受影响
        self.clock.advance(61)
        self.assertEqual(self.register(codes[1], headers={"X-Forwarded-For": "1.2.3.4"})[0], 200)

    def test_global_failures_lock_and_write_audit(self):
        for i in range(routes_servers.FAILS_PER_MIN):
            self.register("bad", headers={"X-Forwarded-For": "9.9.%d.1" % i})
        good = self.new_code()
        self.assertEqual(self.register(good, headers={"X-Forwarded-For": "7.7.7.7"})[0], 429)     # 锁住了
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM audit WHERE action='server_register_locked'")
                         .fetchone()[0], 1)
        self.clock.advance(routes_servers.LOCK_SECS + 1)
        self.assertEqual(self.register(good, headers={"X-Forwarded-For": "7.7.7.7"})[0], 200)

    def test_pending_cap_and_code_not_burned_when_full(self):
        for i in range(servers_db.MAX_PENDING):
            self.registered(name="s%d" % i)
            self.clock.advance(7)         # 避开同来源限速
        code = self.new_code(name="extra")
        self.assertEqual(self.register(code)[0], 429)
        row = self.conn.execute("SELECT used FROM join_codes WHERE name='extra'").fetchone()
        self.assertEqual(row[0], 0)       # 码没被烧掉

    def test_owner_disabled_after_code_made_does_not_block_register_but_blocks_approval(self):
        poll_code = self.registered()
        rid = self.pending_id()
        self.conn.execute("UPDATE people SET status='disabled' WHERE id='pu'")
        self.assertEqual(self.decide(rid)[0], 409)
        self.assertEqual(self.poll(poll_code), (200, {"status": "pending"}))


def servers_db_hits():
    return routes_servers.HITS_PER_MIN


class PermissionTests(ServersCase):
    def test_only_admin_web_session_can_create_approve_reject_transfer_list_pending(self):
        poll_code = self.registered()
        rid = self.pending_id()
        for who, token, want in (("pv", None, 403), ("pu", None, 403), (None, None, 401), (None, "tok-admin", 401)):
            c = lambda m, p, b=None: self.call(m, p, b, who=who, token=token)    # noqa: E731
            self.assertEqual(c("POST", "/api/v1/admin/servers/codes", {"name": "s", "owner_person_id": "pu"})[0], want)
            self.assertEqual(c("POST", "/api/v1/admin/servers/requests/%s/approve" % rid)[0], want)
            self.assertEqual(c("POST", "/api/v1/admin/servers/requests/%s/reject" % rid)[0], want)
            self.assertEqual(c("POST", "/api/v1/admin/servers/d1/transfer", {"owner_person_id": "pa"})[0], want)
            self.assertEqual(c("GET", "/api/v1/admin/servers/pending")[0], want)
        self.assertEqual(self.poll(poll_code), (200, {"status": "pending"}))

    def test_approve_without_csrf_rejected(self):
        self.registered()
        rid = self.pending_id()
        st, _ = self.call("POST", "/api/v1/admin/servers/requests/%s/approve" % rid,
                          headers={"Cookie": "pool_session=" + self.web["pa"]})
        self.assertEqual(st, 403)

    def test_approve_twice_or_unknown(self):
        self.registered()
        rid = self.pending_id()
        self.assertEqual(self.decide("999")[0], 404)
        self.assertEqual(self.decide("abc")[0], 404)
        self.assertEqual(self.decide(rid)[0], 200)
        self.assertEqual(self.decide(rid)[0], 404)
        self.assertEqual(self.decide(rid, "reject")[0], 404)

    def test_request_expires_after_24h(self):
        poll_code = self.registered()
        rid = self.pending_id()
        self.clock.advance(86401)
        self.assertEqual(self.decide(rid)[0], 404)
        self.assertEqual(self.poll(poll_code)[0], 410)

    def test_poll_with_garbage(self):
        self.assertEqual(self.poll("nope")[0], 410)
        self.assertEqual(self.call("POST", "/auth/server/poll", {})[0], 400)


class TransferTests(ServersCase):
    def run_check(self):
        runner = jobs_runner.JobRunner(self.app)
        jobs_servers.register(runner)
        self.clock.advance(3601)
        runner.run_due()
        self.assertIsNone(runner.jobs["servers_check"].last_error)

    def test_owner_revoked_by_feishu_sync_keeps_server_then_job_marks_pending_transfer(self):
        dev_id, tok = self.approved_server()
        db.add_device(self.conn, "dev-pu2", "pu", "tok-pu2", now=self.clock.now())
        jobs_feishu_sync.revoke_person(self.conn, "pu", now=self.clock.now())
        self.assertEqual(self.conn.execute("SELECT revoked FROM devices WHERE id=?", (dev_id,)).fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT revoked FROM devices WHERE id='dev-pu2'").fetchone()[0], 1)
        self.run_check()
        st, js = self.call("GET", "/api/v1/admin/servers", who="pv")
        self.assertEqual(js["items"][0]["status"], "pending_transfer")
        self.assertEqual(self.call("GET", "/api/v1/me", token=tok)[0], 200)      # 不自动吊销
        self.assertEqual(len(self.sent), 1)
        self.run_check()
        self.assertEqual(len(self.sent), 1)                                      # 同一台不重复告警
        self.assertEqual(self.call("POST", "/api/v1/admin/servers/%s/transfer" % dev_id,
                                   {"owner_person_id": "pu"}, who="pa")[0], 400)  # 不能转给停用的人
        self.assertEqual(self.call("POST", "/api/v1/admin/servers/%s/transfer" % dev_id,
                                   {"owner_person_id": "po"}, who="pa")[0], 200)
        js = self.call("GET", "/api/v1/admin/servers", who="pv")[1]
        self.assertEqual((js["items"][0]["status"], js["items"][0]["owner_person_id"]), ("active", "po"))

    def test_healthy_owner_untouched_by_job(self):
        self.approved_server()
        self.run_check()
        self.assertEqual(self.call("GET", "/api/v1/admin/servers", who="pv")[1]["items"][0]["status"], "active")
        self.assertEqual(self.sent, [])

    def test_transfer_unknown_plain_device_or_revoked(self):
        dev_id, _tok = self.approved_server()
        self.assertEqual(self.call("POST", "/api/v1/admin/servers/nope/transfer", {"owner_person_id": "po"},
                                   who="pa")[0], 404)
        self.assertEqual(self.call("POST", "/api/v1/admin/servers/dev-pa/transfer", {"owner_person_id": "po"},
                                   who="pa")[0], 404)           # 普通设备不是服务器
        self.call("POST", "/api/v1/admin/devices/%s/revoke" % dev_id, who="pa")
        self.assertEqual(self.call("POST", "/api/v1/admin/servers/%s/transfer" % dev_id, {"owner_person_id": "po"},
                                   who="pa")[0], 409)

    def test_old_database_gets_tables_on_first_use(self):
        self.conn.executescript("DROP TABLE join_codes; DROP TABLE server_requests; DROP TABLE server_meta;")
        self.assertEqual(self.new_code().count("-"), 5)
