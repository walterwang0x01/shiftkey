"""poolsvc 骨架：令牌校验、角色、/health、日志无令牌、路由和任务自动加载、配置、init/serve、TLS。"""
import http.client
import io
import json
import os
import socket
import ssl
import threading
import unittest
from contextlib import redirect_stderr

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from poolsvc import auth, config, db, http_app, jobs_runner, main

TOKEN = "dev-token-SECRET-1234567890"


class AppCase(S.PoolCase):
    """真起一个本机 HTTP 服务（明文本机端口，测试用），用 http.client 打请求。"""

    def setUp(self):
        super().setUp()
        self.cfg = config.load(overrides={"data_dir": self.tmp})
        self.app = http_app.App(self.cfg, self.key, clock=self.clock.now)
        self.runner = jobs_runner.JobRunner(self.app)
        now = self.clock.now()
        for pid, role in (("pa", "admin"), ("pv", "viewer"), ("pu", "user")):
            db.add_person(self.conn, pid, "名" + pid, now=now, role=role)
        db.add_person(self.conn, "pd", "停用人", now=now, role="user", status="disabled")
        self.tokens = {}
        for pid in ("pa", "pv", "pu", "pd"):
            tok = TOKEN + pid
            db.add_device(self.conn, "dev-" + pid, pid, tok, now=now)
            self.tokens[pid] = tok
        db.add_device(self.conn, "dev-rev", "pu", TOKEN + "rev", now=now)
        self.conn.execute("UPDATE devices SET revoked=1 WHERE id='dev-rev'")
        self.app.route("GET", "/api/v1/t/member", lambda r: {"who": r.identity.person_id}, auth.DEVICE)
        self.app.route("GET", "/api/v1/t/viewer", lambda r: {"who": r.identity.person_id}, auth.VIEWER)
        self.app.route("POST", "/api/v1/t/admin", lambda r: {"echo": r.json()}, auth.ADMIN)
        self.app.route("GET", "/api/v1/t/p/{a}/x", lambda r: dict(r.params), auth.PUBLIC)
        self.app.route("GET", "/api/v1/t/boom", self._boom, auth.PUBLIC)
        self.srv = http_app.make_server(self.app, "127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        self.th = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.th.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    @staticmethod
    def _boom(req):
        raise RuntimeError("内部细节 " + (req.header("Authorization") or "") + " /secret/path")

    def call(self, method, path, token=None, body=None, headers=None, cookie=None, port=None):
        c = http.client.HTTPConnection("127.0.0.1", port or self.port, timeout=10)
        h = dict(headers or {})
        if token:
            h["Authorization"] = "Bearer " + token
        if cookie:
            h["Cookie"] = "pool_session=" + cookie
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        try:
            js = json.loads(raw)
        except ValueError:
            js = None
        return r.status, js, r


class HealthTest(AppCase):
    def test_health_200_without_token(self):
        st, js, r = self.call("GET", "/health")
        self.assertEqual(st, 200)
        self.assertEqual(js["status"], "ok")
        self.assertIn("version", js)
        self.assertRegex(js["time"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertTrue(r.getheader("X-Request-Id").startswith("r_"))

    def test_health_503_when_db_unavailable(self):
        bad = http_app.App(config.load(overrides={"data_dir": self.tmp, "db_path": os.path.join(self.tmp, "no", "x.db")}),
                           self.key)
        srv = http_app.make_server(bad, "127.0.0.1", 0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            st, js, _ = self.call("GET", "/health", port=srv.server_address[1])
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertEqual((st, js["code"]), (503, "service_unavailable"))


class AuthTest(AppCase):
    def test_no_token_401(self):
        st, js, _ = self.call("GET", "/api/v1/t/member")
        self.assertEqual((st, js["code"]), (401, "token_missing"))
        self.assertEqual(set(js), {"code", "message", "request_id", "details"})

    def test_unknown_token_401(self):
        st, js, _ = self.call("GET", "/api/v1/t/member", token="nope")
        self.assertEqual((st, js["code"]), (401, "token_invalid"))

    def test_revoked_device_401_device_revoked(self):
        st, js, _ = self.call("GET", "/api/v1/t/member", token=TOKEN + "rev")
        self.assertEqual((st, js["code"]), (401, "device_revoked"))

    def test_disabled_person_403(self):
        st, js, _ = self.call("GET", "/api/v1/t/member", token=self.tokens["pd"])
        self.assertEqual((st, js["code"]), (403, "person_disabled"))

    def test_viewer_cannot_call_admin_route(self):
        st, js, _ = self.call("POST", "/api/v1/t/admin", token=self.tokens["pv"], body={})
        self.assertEqual((st, js["code"]), (403, "forbidden"))

    def test_roles_matrix(self):
        ok = lambda pid, path: self.call("GET", path, token=self.tokens[pid])[0]
        self.assertEqual(ok("pu", "/api/v1/t/member"), 200)
        self.assertEqual(ok("pu", "/api/v1/t/viewer"), 403)
        self.assertEqual(ok("pv", "/api/v1/t/viewer"), 200)
        self.assertEqual(ok("pa", "/api/v1/t/viewer"), 200)
        st, js, _ = self.call("POST", "/api/v1/t/admin", token=self.tokens["pa"], body={"a": 1})
        self.assertEqual((st, js), (200, {"echo": {"a": 1}}))

    def test_db_has_only_token_hash(self):
        self.assertNotIn(TOKEN.encode(), self.db_bytes())


class WebSessionTest(AppCase):
    def _session(self, pid="pv", ttl=3600):
        return auth.create_web_session(self.conn, pid, now=self.clock.now(), ttl=ttl)

    def test_cookie_works_for_viewer_route_and_not_for_device_route(self):
        tok = self._session()
        self.assertEqual(self.call("GET", "/api/v1/t/viewer", cookie=tok)[0], 200)
        st, js, _ = self.call("GET", "/api/v1/t/member", cookie=tok)
        self.assertEqual((st, js["code"]), (401, "token_missing"))

    def test_post_needs_csrf(self):
        tok = self._session("pa")
        st, js, _ = self.call("POST", "/api/v1/t/admin", cookie=tok, body={})
        self.assertEqual((st, js["code"]), (403, "forbidden"))
        st, js, _ = self.call("POST", "/api/v1/t/admin", cookie=tok, body={},
                              headers={"X-CSRF-Token": "wrong"})
        self.assertEqual(st, 403)
        st, _, _ = self.call("POST", "/api/v1/t/admin", cookie=tok, body={},
                             headers={"X-CSRF-Token": auth.csrf_for(tok)})
        self.assertEqual(st, 200)

    def test_expired_and_unknown_session(self):
        tok = self._session(ttl=10)
        self.clock.advance(11)
        st, js, _ = self.call("GET", "/api/v1/t/viewer", cookie=tok)
        self.assertEqual((st, js["code"]), (401, "session_expired"))
        self.assertEqual(self.call("GET", "/api/v1/t/viewer", cookie="zzz")[0], 401)

    def test_session_hash_only_in_db(self):
        tok = self._session()
        self.assertNotIn(tok.encode(), self.db_bytes())


class ErrorShapeTest(AppCase):
    def test_404_and_path_params(self):
        st, js, _ = self.call("GET", "/nope")
        self.assertEqual((st, js["code"]), (404, "not_found"))
        st, js, _ = self.call("GET", "/api/v1/t/p/abc%20d/x")
        self.assertEqual((st, js), (200, {"a": "abc d"}))

    def test_body_limits_and_bad_json(self):
        st, js, _ = self.call("POST", "/api/v1/t/admin", token=self.tokens["pa"], body=b"x" * 70000)
        self.assertEqual((st, js["code"]), (413, "payload_too_large"))
        st, js, _ = self.call("POST", "/api/v1/t/admin", token=self.tokens["pa"], body=b"[1]")
        self.assertEqual((st, js["code"]), (400, "invalid_request"))

    def test_s3_early_errors_with_unread_body_close_the_connection(self):
        st, _js, r = self.call("POST", "/nope", body=b"{}")                      # 404，体没读
        self.assertEqual((st, r.getheader("Connection")), (404, "close"))
        st, _js, r = self.call("POST", "/api/v1/t/admin", token=self.tokens["pa"], body=b"x" * 70000)   # 413
        self.assertEqual((st, r.getheader("Connection")), (413, "close"))
        st, _js, r = self.call("GET", "/health")                                  # 正常请求不关
        self.assertEqual((st, r.getheader("Connection")), (200, None))
        st, _js, r = self.call("POST", "/api/v1/t/admin", token=self.tokens["pa"], body={"a": 1})
        self.assertEqual((st, r.getheader("Connection")), (200, None))

    def test_s3_idle_connection_is_dropped_after_handler_timeout(self):
        self.assertEqual(self.srv.RequestHandlerClass.timeout, 30)
        self.srv.RequestHandlerClass.timeout = 0.3                                # 只改这个测试用的类
        s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        self.addCleanup(s.close)
        self.assertEqual(s.recv(10), b"")                                         # 服务端到时关掉，不一直占线程

    def test_unhandled_error_is_generic_500(self):
        st, js, r = self.call("GET", "/api/v1/t/boom", token=TOKEN + "zz")
        self.assertEqual((st, js["code"]), (500, "internal_error"))
        self.assertNotIn("secret", json.dumps(js))
        self.assertEqual(js["request_id"], r.getheader("X-Request-Id"))

    def test_duplicate_route_rejected(self):
        with self.assertRaises(ValueError):
            self.app.route("GET", "/api/v1/t/p/{zzz}/x", lambda r: {}, auth.PUBLIC)


class NoTokenInLogsTest(AppCase):
    def test_logs_and_stderr_have_no_token(self):
        err = io.StringIO()
        with self.assertLogs("poolsvc", level="DEBUG") as cap, redirect_stderr(err):
            tok = self.tokens["pa"]
            self.call("GET", "/api/v1/t/viewer", token=tok)
            self.call("GET", "/api/v1/t/member", token="bad-" + TOKEN)
            self.call("GET", "/api/v1/t/boom", token=tok)
            self.call("GET", "/api/v1/t/p/q/x?code=%s&state=s" % tok)
            sess = auth.create_web_session(self.conn, "pa", now=self.clock.now(), ttl=60)
            self.call("GET", "/api/v1/t/viewer", cookie=sess)
        text = "\n".join(cap.output) + err.getvalue()
        for secret in (self.tokens["pa"], TOKEN, sess, "code="):
            self.assertNotIn(secret, text)
        self.assertIn("rid=", text)


class AutoLoadTest(AppCase):
    def test_extra_route_and_job_files_load_without_touching_t03_files(self):
        d = S.make_tmp_dir()
        with open(os.path.join(d, "routes_x.py"), "w", encoding="utf-8") as f:
            f.write("from poolsvc import auth\n"
                    "def register(app):\n"
                    "    app.route('GET', '/api/v1/x/hello', lambda r: {'hi': r.identity.person_id}, auth.VIEWER)\n")
        with open(os.path.join(d, "jobs_x.py"), "w", encoding="utf-8") as f:
            f.write("HITS = []\n"
                    "def register(runner):\n"
                    "    runner.add('x', lambda ctx: HITS.append(ctx.now), every_secs=60)\n")
        names = jobs_runner.discover(self.app, self.runner, extra_dirs=[d])
        self.assertEqual(sorted(n for n in names if n.endswith("_x")), ["jobs_x", "routes_x"])
        st, js, _ = self.call("GET", "/api/v1/x/hello", token=self.tokens["pv"])
        self.assertEqual((st, js), (200, {"hi": "pv"}))
        self.assertEqual(self.runner.run_due(), [])
        self.clock.advance(61)
        self.assertEqual([n for n in self.runner.run_due() if n != "quota_read"], ["x"])   # quota_read 也是每 60 秒

    def test_module_without_register_fails_loudly(self):
        d = S.make_tmp_dir()
        with open(os.path.join(d, "routes_bad.py"), "w", encoding="utf-8") as f:
            f.write("X = 1\n")
        with self.assertRaises(RuntimeError):
            jobs_runner.discover(self.app, self.runner, extra_dirs=[d])


class JobRunnerTest(AppCase):
    def test_schedules_and_failure_isolation(self):
        hits = []
        self.runner.add("a", lambda ctx: hits.append("a"), every_secs=100)
        self.runner.add("bad", lambda ctx: 1 / 0, every_secs=100)
        self.runner.add("c", lambda ctx: hits.append("c"), every_secs=100)
        self.clock.advance(100)
        self.assertEqual(self.runner.run_due(), ["a", "bad", "c"])
        self.assertEqual(hits, ["a", "c"])
        self.assertEqual(self.runner.jobs["bad"].last_error, "ZeroDivisionError")
        self.assertEqual(self.runner.run_due(), [])
        self.clock.advance(100)
        self.assertEqual(self.runner.run_due(), ["a", "bad", "c"])

    def test_daily_and_monthly(self):
        self.clock.set(1_700_000_000.0)          # 2023-11-14 22:13:20 UTC
        r = jobs_runner.JobRunner(self.app)
        r.add("d", lambda c: None, daily_at="23:00")
        r.add("m", lambda c: None, monthly=(1, "01:00"))
        self.assertEqual(r.jobs["d"].next_at, 1_700_000_000.0 - 22 * 3600 - 13 * 60 - 20 + 23 * 3600)
        self.assertEqual(http_app.rfc3339(r.jobs["m"].next_at), "2023-12-01T01:00:00Z")
        with self.assertRaises(ValueError):
            r.add("e", lambda c: None, daily_at="25:00")
        with self.assertRaises(ValueError):
            r.add("f", lambda c: None)


class ConfigTest(AppCase):
    def test_defaults_env_and_validation(self):
        c = config.load(env={})
        self.assertEqual((c.pool_switch_at, c.pool_stop_at, c.pool_max_users), (9500, 10000, 3))
        self.assertEqual((c.lease_ttl_secs, c.grace_secs), (7200, 1800))
        c = config.load(env={"POOL_POOL_SWITCH_AT": "9000", "POOL_PORT": "9443"})
        self.assertEqual((c.pool_switch_at, c.port), (9000, 9443))
        with self.assertRaises(ValueError):
            config.load(env={"POOL_POOL_SWITCH_AT": "10000"})
        self.assertNotIn("secret", repr(config.load(env={"POOL_FEISHU_APP_SECRET": "secret-x"})))

    def test_db_override_for_tunables_only(self):
        self.assertEqual(config.get(self.conn, self.cfg, "pool_switch_at"), 9500)
        config.set_value(self.conn, "pool_switch_at", 9000)
        self.assertEqual(config.get(self.conn, self.cfg, "pool_switch_at"), 9000)
        with self.assertRaises(KeyError):
            config.set_value(self.conn, "port", 1)


class MainTest(unittest.TestCase):
    def test_init_creates_key_0600_and_db_and_keeps_existing_key(self):
        d = S.make_tmp_dir()
        self.assertEqual(main.run(["init", "--data-dir", d]), 0)
        kp = os.path.join(d, "pool.key")
        self.assertEqual(os.stat(kp).st_mode & 0o777, 0o600)
        with open(kp, "rb") as f:
            before = f.read()
        self.assertEqual(main.run(["init", "--data-dir", d]), 0)
        with open(kp, "rb") as f:
            self.assertEqual(f.read(), before)
        conn = db.connect(os.path.join(d, "pool.db"))
        self.assertTrue(conn.execute("SELECT name FROM sqlite_master WHERE name='leases'").fetchone())
        conn.close()

    def test_s4_init_makes_db_0600_even_with_open_umask(self):
        d = S.make_tmp_dir()
        old = os.umask(0o022)
        try:
            self.assertEqual(main.run(["init", "--data-dir", d]), 0)
        finally:
            os.umask(old)
        self.assertEqual(os.stat(os.path.join(d, "pool.db")).st_mode & 0o777, 0o600)

    def test_serve_refuses_without_tls_or_bad_key(self):
        d = S.make_tmp_dir()
        main.run(["init", "--data-dir", d])
        with redirect_stderr(io.StringIO()):
            self.assertEqual(main.run(["serve", "--data-dir", d]), 2)          # 没配证书
            os.chmod(os.path.join(d, "pool.key"), 0o644)
            os.environ["POOL_CERT_FILE"] = os.environ["POOL_KEY_FILE"] = os.path.join(d, "x.pem")
            try:
                self.assertEqual(main.run(["serve", "--data-dir", d]), 2)      # 密钥权限不对
            finally:
                del os.environ["POOL_CERT_FILE"], os.environ["POOL_KEY_FILE"]


class TlsTest(AppCase):
    def test_https_serves_health(self):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        import datetime
        k = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(x509.oid.NameOID.COMMON_NAME, "localhost")])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key())
                .serial_number(1).not_valid_before(now - datetime.timedelta(days=1))
                .not_valid_after(now + datetime.timedelta(days=1))
                .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), False)
                .sign(k, hashes.SHA256()))
        d = S.make_tmp_dir()
        cp, kp = os.path.join(d, "c.pem"), os.path.join(d, "k.pem")
        with open(cp, "wb") as f:
            f.write(cert.public_bytes(serialization.Encoding.PEM))
        with open(kp, "wb") as f:
            f.write(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()))
        srv = http_app.make_server(self.app, "127.0.0.1", 0, http_app.tls_context(cp, kp))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            c = http.client.HTTPSConnection("localhost", srv.server_address[1], timeout=10,
                                            context=ssl.create_default_context(cafile=cp))
            c.request("GET", "/health")
            r = c.getresponse()
            self.assertEqual((r.status, json.loads(r.read())["status"]), (200, "ok"))
            c.close()
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
