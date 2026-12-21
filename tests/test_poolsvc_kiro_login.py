"""G：页面设备码登录加号。AWS 全部用替身（不联网、不登录任何真号）。"""
import base64
import http.client
import json
import threading

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from poolsvc import config, db, http_app, kiro_login, routes_kiro_login, skex

import account_store
import pool_agent
import pool_cmd_admin

ARN = "arn:aws:codewhisperer:us-east-1:123456789012:profile/ABCDEF123456"
ARN_EU = "arn:aws:codewhisperer:eu-central-1:123456789012:profile/ZZZZ99999999"
ACCESS, REFRESH, CLIENT_SECRET, DEVICE_CODE = "ACCESS-SECRET-1", "REFRESH-SECRET-1", "CLIENT-SECRET-1", "DEVICE-CODE-1"


class FakeAws:
    def __init__(self):
        self.calls = []
        self.pending = 1            # 前几次轮询回「还在等」
        self.token_error = None
        self.profiles = {"us-east-1": [ARN], "eu-central-1": [ARN_EU]}
        self.email = "Dev.User@example.com"
        self.list_error = None      # (状态码, 回包)：ListAvailableProfiles 报错
        self.usage_error = None     # 同上：GetUsageLimits 报错
        self.used = 120.5

    def __call__(self, url, headers, body):
        self.calls.append(url)
        data = json.loads(body)
        if url.endswith("/client/register"):
            return 200, json.dumps({"clientId": "CID", "clientSecret": CLIENT_SECRET, "clientSecretExpiresAt": 1900000000})
        if url.endswith("/device_authorization"):
            assert data["startUrl"].startswith("https://")
            return 200, json.dumps({"deviceCode": DEVICE_CODE, "userCode": "ABCD-EFGH", "interval": 5, "expiresIn": 600,
                                    "verificationUriComplete": "https://view.awsapps.com/start/#/device?user_code=ABCD-EFGH"})
        if url.endswith("/token"):
            if self.token_error:
                return 400, json.dumps({"error": self.token_error})
            if self.pending > 0:
                self.pending -= 1
                return 400, json.dumps({"error": "authorization_pending"})
            return 200, json.dumps({"accessToken": ACCESS, "refreshToken": REFRESH, "expiresIn": 3600})
        region = "eu-central-1" if "eu-central-1" in url else "us-east-1"
        listing = headers["X-Amz-Target"].endswith("ListAvailableProfiles")
        err = self.list_error if listing else self.usage_error
        if err:
            return err[0], json.dumps(err[1])
        if listing:
            return 200, json.dumps({"profiles": [{"arn": a, "profileName": "KiroProfile"} for a in self.profiles[region]]})
        return 200, json.dumps({"userInfo": {"email": self.email}, "usageBreakdownList": [
            {"resourceType": "CREDIT", "currentUsageWithPrecision": self.used, "usageLimitWithPrecision": 1000}]})


class LoginCase(S.PoolCase):
    def setUp(self):
        super().setUp()
        self.aws = FakeAws()
        self.cfg = config.load(overrides={"data_dir": self.tmp})
        self.app = http_app.App(self.cfg, self.key, clock=self.clock.now, services={"kiro_login_post": self.aws})
        routes_kiro_login.register(self.app)
        now = self.clock.now()
        for pid, role, tok in (("pa", "admin", "tok-a"), ("pb", "admin", "tok-b"), ("pu", "user", "tok-u")):
            db.add_person(self.conn, pid, pid, now=now, role=role)
            db.add_device(self.conn, "dev-" + pid, pid, tok, now=now)
        self.srv = http_app.make_server(self.app, "127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def call(self, path, body=None, token="tok-a"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", "/api/v1/admin/accounts/login/" + path, body=json.dumps(body or {}).encode(),
                  headers={"Authorization": "Bearer " + token} if token else {})
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r.status, json.loads(raw), raw.decode()

    def to_ready(self, token="tok-a"):
        self.assertEqual(self.call("start", token=token)[0], 200)
        self.clock.advance(6)
        self.assertEqual(self.call("poll", token=token)[1]["status"], "pending")      # AWS 回「还在等」
        self.clock.advance(6)
        st, js, _ = self.call("poll", token=token)
        self.assertEqual((st, js["status"]), (200, "ready"), js)
        return js


class FlowTests(LoginCase):
    def test_full_flow_and_stored_credential_installs_like_a_pushed_one(self):
        st, js, raw = self.call("start")
        self.assertEqual((st, js["code"], js["interval"]), (200, "ABCD-EFGH", 5))
        self.assertIn("view.awsapps.com", js["url"])
        self.call("cancel")
        ready = self.to_ready()
        self.assertEqual((ready["alias"], ready["email_masked"]), ("Dev.User", "D***@example.com"))
        self.assertEqual([(r["region"], r["used"], r["limit"]) for r in ready["regions"]],
                         [("us-east-1", 120.5, 1000.0), ("eu-central-1", 120.5, 1000.0)])
        st, js, raw = self.call("confirm", {})
        self.assertEqual((st, js["result"]), (200, "created"))
        aid = pool_cmd_admin.account_id_of({"email": "dev.user@example.com", "startUrl": kiro_login.DEFAULT_START_URL})
        self.assertEqual(js["account_id"], aid)                  # 编号服务端自己算，和客户端 push 的算法一致
        cred = json.loads(db.read_account_token(self.conn, self.key, aid))
        files = pool_agent._unpack(cred)                         # 客户端装号用的解包
        self.assertEqual(sorted(files), ["auth_kv.tsv", "devreg.hex", "state.tsv", "token.hex", "whoami.json"])
        tok = json.loads(bytes.fromhex(base64.b64decode(files["token.hex"]).decode()))
        self.assertEqual((tok["access_token"], tok["refresh_token"], tok["oauth_flow"]), (ACCESS, REFRESH, "DeviceCode"))
        devreg = json.loads(bytes.fromhex(base64.b64decode(files["devreg.hex"]).decode()))
        self.assertEqual((devreg["client_id"], devreg["client_secret"]), ("CID", CLIENT_SECRET))
        kv = base64.b64decode(files["auth_kv.tsv"]).decode().splitlines()
        self.assertEqual([r.split("\t")[0] for r in kv], ["kirocli:odic:token", "kirocli:odic:device-registration"])
        self.assertEqual(bytes.fromhex(kv[0].split("\t")[1]).decode(), json.dumps(tok, separators=(",", ":")))
        info = account_store.parse_whoami(base64.b64decode(files["whoami.json"]).decode())
        self.assertEqual((info["email"], info["kiro_region"], info["arn"]), ("Dev.User@example.com", "us-east-1", ARN))
        self.assertEqual(account_store.login_key(info), ("dev.user@example.com", kiro_login.DEFAULT_START_URL))
        row = self.conn.execute("SELECT alias, status FROM accounts WHERE id=?", (aid,)).fetchone()
        self.assertEqual(row, ("Dev.User", "available"))
        slots = self.conn.execute("SELECT region, used, quota_limit FROM account_slots WHERE account_id=? ORDER BY region",
                                  (aid,)).fetchall()
        self.assertEqual(slots, [("eu-central-1", 120.5, 1000.0), ("us-east-1", 120.5, 1000.0)])   # 每个区域一个槽
        self.assertEqual(skex.account_id_of("dev.user@example.com", kiro_login.DEFAULT_START_URL), aid)

    def test_tokens_never_reach_browser_audit_or_plain_db(self):
        out = [self.call("start")[2]]
        self.clock.advance(6)
        out.append(self.call("poll")[2])
        self.clock.advance(6)
        out.append(self.call("poll")[2])
        out.append(self.call("confirm", {})[2])
        for text in out:
            for secret in (ACCESS, REFRESH, CLIENT_SECRET, DEVICE_CODE, "Dev.User@example.com"):
                self.assertNotIn(secret, text)
        audit = json.dumps(self.conn.execute("SELECT actor, action, target, before, after FROM audit").fetchall())
        for secret in (ACCESS, REFRESH, CLIENT_SECRET, "example.com"):
            self.assertNotIn(secret, audit)
        for secret in (ACCESS, REFRESH, CLIENT_SECRET):
            self.assertNotIn(secret.encode(), self.db_bytes())

    def test_poll_does_not_hit_aws_faster_than_interval(self):
        self.call("start")
        self.clock.advance(6)
        self.call("poll")
        n = len(self.aws.calls)
        for _ in range(5):
            self.assertEqual(self.call("poll")[1], {"status": "pending"})
        self.assertEqual(len(self.aws.calls), n)

    def test_existing_account_needs_overwrite_confirmation(self):
        self.to_ready()
        self.call("confirm", {})
        self.aws.pending = 1
        self.to_ready()
        st, js, _ = self.call("confirm", {})
        self.assertEqual((st, js["code"]), (409, "overwrite_confirm"))
        st, js, _ = self.call("confirm", {"confirm_overwrite": True})
        self.assertEqual((st, js["result"]), (200, "updated"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM audit WHERE action='account_login_import'").fetchone()[0], 2)


class GuardTests(LoginCase):
    def test_only_one_login_at_a_time_and_it_belongs_to_the_starter(self):
        self.assertEqual(self.call("start")[0], 200)
        self.assertEqual(self.call("start", token="tok-b")[1]["code"], "login_busy")
        self.assertEqual(self.call("start")[1]["code"], "login_busy")
        for path in ("poll", "confirm", "cancel"):
            self.assertEqual(self.call(path, token="tok-b")[0], 403, path)
        self.assertEqual(self.call("cancel")[0], 200)
        self.assertEqual(self.call("start", token="tok-b")[0], 200)

    def test_other_admin_cannot_confirm_a_ready_login(self):
        self.to_ready()
        self.assertEqual(self.call("confirm", {}, token="tok-b")[0], 403)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0], 0)

    def test_non_admin_and_anonymous(self):
        for path in ("start", "poll", "confirm", "cancel"):
            self.assertEqual(self.call(path, token="tok-u")[0], 403)
            self.assertEqual(self.call(path, token=None)[0], 401)
        self.assertEqual(self.aws.calls, [])

    def test_confirm_before_ready_and_without_login(self):
        self.assertEqual(self.call("confirm", {})[1]["code"], "login_not_found")
        self.call("start")
        self.assertEqual(self.call("confirm", {})[1]["code"], "login_not_ready")

    def test_expiry_clears_waiting_and_ready_sessions(self):
        self.call("start")
        self.clock.advance(601)
        self.assertEqual(self.call("poll")[1]["code"], "login_not_found")
        self.to_ready()
        self.clock.advance(601)
        self.assertEqual(self.call("confirm", {})[1]["code"], "login_not_found")
        self.assertEqual(self.call("start")[0], 200)

    def test_denied_and_expired_code_free_the_slot(self):
        for err, code in (("access_denied", "login_denied"), ("expired_token", "login_expired")):
            self.aws.token_error = err
            self.call("start")
            self.clock.advance(6)
            st, js, _ = self.call("poll")
            self.assertEqual((st, js["code"]), (400, code))
            self.assertEqual(self.call("start")[0], 200)
            self.call("cancel")

    def test_bad_start_params_make_no_network_call(self):
        for body in ({"start_url": "http://evil.example/x"}, {"start_url": "https://a.example/\n"},
                     {"start_url": "https://" + "a" * 300}, {"region": "us-east-1.evil.example/"}, {"region": 5},
                     {"start_url": 5}):
            self.assertEqual(self.call("start", body)[0], 400, body)
        self.assertEqual(self.aws.calls, [])

    def test_account_without_kiro_profile_or_email_fails_and_frees_slot(self):
        self.aws.profiles = {"us-east-1": [], "eu-central-1": []}
        self.aws.pending = 0
        self.call("start")
        self.clock.advance(6)
        st, js, _ = self.call("poll")
        self.assertEqual((st, js["code"]), (502, "login_failed"))
        self.assertEqual(self.call("start")[0], 200)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0], 0)

    def poll_error(self):
        self.aws.pending = 0
        self.call("start")
        self.clock.advance(6)
        with self.assertLogs("poolsvc.routes_kiro_login", "WARNING") as logs:
            st, js, raw = self.call("poll")
        self.assertEqual((st, js["code"]), (502, "login_failed"))
        self.assertEqual(self.call("start")[0], 200)
        self.assertNotIn(ACCESS, raw + "".join(logs.output))
        return js["message"], "".join(logs.output)

    def test_no_profile_in_both_regions_says_so_with_each_status(self):
        self.aws.list_error = (403, {"__type": "com.amazon#AccessDeniedException", "message": "User x@example.com has no access"})
        text, log = self.poll_error()
        self.assertIn("us-east-1 和 eu-central-1 都没有 Kiro 配置", text)
        self.assertIn("us-east-1：403 AccessDeniedException User ***", text)
        self.assertIn("eu-central-1：403", text)
        self.assertNotIn("x@example.com", text + log)
        self.assertIn("都没有 Kiro 配置", log)

    def test_usage_error_carries_kiro_status_type_and_message(self):
        self.aws.usage_error = (400, {"__type": "ValidationException", "message": "bad request. " * 20})
        text, log = self.poll_error()
        self.assertIn("找到了 Kiro 配置，但读额度时 Kiro 报错：us-east-1 400 ValidationException " + ("bad request. " * 20)[:200], text)
        self.assertNotIn(("bad request. " * 20)[:201], text)
        self.assertIn("读额度时 Kiro 报错", log)

    def test_usage_ok_without_email_has_its_own_text(self):
        self.aws.email = ""
        text, log = self.poll_error()
        self.assertIn("没有返回这个号的邮箱", text)
        self.assertIn("没有返回这个号的邮箱", log)

    def test_used_up_account_still_joins(self):
        self.aws.used = 1000
        ready = self.to_ready()
        self.assertEqual([(r["used"], r["limit"]) for r in ready["regions"]], [(1000.0, 1000.0)] * 2)
        self.assertEqual(self.call("confirm", {})[1]["result"], "created")

    def test_bad_alias(self):
        self.to_ready()
        for alias in ("a@b.com", "x" * 65):
            self.assertEqual(self.call("confirm", {"alias": alias})[0], 400)
        self.assertEqual(self.call("confirm", {"alias": "my-alias"})[1]["alias"], "my-alias")
