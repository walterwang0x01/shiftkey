"""J：设备只拿短期令牌（没有长期刷新令牌）；号池自己用长期令牌刷新。旧客户端（不带 token_mode）一样只拿短期令牌。"""
import base64
import json
import time

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
import test_poolsvc_lease as TL
from poolsvc import db, kiro_login, short_token

ACCESS, REFRESH = "ACCESS-AAAA-1111", "REFRESH-LONG-ZZZZ-9999"
SESS = {"region": "us-east-1", "start_url": "https://view.awsapps.com/start", "client_id": "CID",
        "client_secret": "CSEC", "client_secret_expires_at": 1900000000}
PROFILE = {"email": "a.user@example.com", "name": "P", "arn": "arn:aws:codewhisperer:us-east-1:123456789012:profile/ABCDEF"}


def stored_bundle(expires_at, refresh=REFRESH, version=1):
    """入池时存进库的完整令牌包（和页面登录、sk pool push 同形）。"""
    tokens = {"access_token": ACCESS, "refresh_token": refresh, "expires_at": expires_at}
    cred = kiro_login.credential_of("srcA", kiro_login.build_files(SESS, tokens, PROFILE))
    return dict(cred, version=version)


def decode(cred):
    """令牌包 -> (令牌 JSON, auth_kv 里的令牌行 JSON, 全部文件)。"""
    files = json.loads(base64.b64decode(cred["data_b64"]))["accounts"]["srcA"]
    tok = json.loads(bytes.fromhex(base64.b64decode(files["token.hex"]).decode()))
    kv = base64.b64decode(files["auth_kv.tsv"]).decode().splitlines()
    row = next(l.split("\t")[1] for l in kv if l.startswith(short_token.TOKEN_ROW))
    return tok, json.loads(bytes.fromhex(row)), files


class ShortCase(TL.LeaseCase):
    def account(self, aid, used=0.0, tags=None, expires_in=3000, refresh=REFRESH):
        now = self.clock.now()
        self.stored_exp = now + expires_in
        db.upsert_account(self.conn, self.key, aid, "别名-" + aid,
                          json.dumps(stored_bundle(self.stored_exp, refresh)), now=now, tags=tags)
        db.update_account_usage(self.conn, aid, used=used, quota_limit=10000, overage=0, reset_day=None, read_at=now)


class ServeShortTests(ShortCase):
    def check_short(self, cred, raw):
        self.assertNotIn(REFRESH, raw)                      # 长期令牌在响应的任何地方都不出现
        self.assertNotIn(base64.b64encode(REFRESH.encode()).decode(), raw)
        tok, row, files = decode(cred)
        self.assertNotIn("refresh_token", tok)
        self.assertNotIn("refresh_token", row)
        self.assertEqual((tok["access_token"], tok["region"], tok["start_url"]), (ACCESS, "us-east-1", SESS["start_url"]))
        self.assertEqual(row, tok)                          # 登录表的令牌行和 token.hex 一致，整行字段齐全
        self.assertTrue({"scopes", "region", "start_url", "expires_at", "oauth_flow"} <= set(row))
        self.assertIn("devreg.hex", files)
        self.assertEqual(cred["version"], int(self.stored_exp))
        self.assertEqual(cred["kind"], "short")

    def test_acquire_gives_only_short_token_new_and_old_client(self):
        self.person("p1", devices=("d1", "d2"))
        self.account("a1")
        for dev, body in (("p1-d1", {"token_mode": "short"}), ("p1-d2", {})):     # 老客户端不带 token_mode
            st, js = self.acquire(dev, **body)
            self.assertEqual(st, 200, js)
            self.check_short(js["credential"], json.dumps(js))
        self.assertTrue(short_token.has_refresh_token(json.loads(db.read_account_token(self.conn, self.key, "a1"))))  # 库里还在

    def test_switch_also_short(self):
        self.person("p1")
        self.account("a1")
        self.account("a2")
        st, js = self.acquire("p1-d1")
        st, js = self.switch("p1-d1", js["lease"]["lease_id"], reason="manual")
        self.assertEqual(st, 200, js)
        self.check_short(js["credential"], json.dumps(js))

    def test_expiring_access_token_refuses_acquire_and_leaves_no_lease(self):
        self.person("p1")
        self.account("a1", expires_in=60)
        st, js = self.acquire("p1-d1")
        self.assertEqual((st, js["code"]), (503, "token_refreshing"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM leases").fetchone()[0], 0)

    def test_renew_sends_new_token_only_when_version_is_newer_and_never_blocks(self):
        self.person("p1")
        self.account("a1")
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        st, js = self.renew("p1-d1", lid, credential_version=int(self.stored_exp))
        self.assertNotIn("credential", js)                  # 设备已是最新
        st, js = self.renew("p1-d1", lid, credential_version=0)      # 设备说登录行没了：整包再发
        self.assertEqual(st, 200)
        self.check_short(js["credential"], json.dumps(js))
        self.clock.advance(2900)                            # 号池没刷新到，库里的令牌只剩 100 秒
        st, js = self.renew("p1-d1", lid, credential_version=0)
        self.assertEqual(st, 200)
        self.assertNotIn("credential", js)


class RefreshTests(S.PoolCase):
    def post(self, status, body):
        self.sent = []

        def post(url, headers, raw):
            self.sent.append((url, json.loads(raw)))
            return status, json.dumps(body)
        return post

    def stored(self):
        return stored_bundle(self.clock.now() + 600)

    def test_refresh_replaces_access_token_and_keeps_long_token(self):
        new = short_token.refresh(self.stored(), self.post(200, {"accessToken": "ACCESS-NEW", "expiresIn": 3600}),
                                  self.clock.now())
        tok, row, _ = decode(new)
        self.assertEqual((tok["access_token"], tok["refresh_token"]), ("ACCESS-NEW", REFRESH))
        self.assertEqual(row, tok)
        self.assertEqual(int(short_token.access_expiry(new)), int(self.clock.now() + 3600))
        url, body = self.sent[0]
        self.assertEqual((url, body["grantType"], body["refreshToken"], body["clientId"]),
                         ("https://oidc.us-east-1.amazonaws.com/token", "refresh_token", REFRESH, "CID"))

    def test_rotated_long_token_is_stored(self):
        new = short_token.refresh(self.stored(), self.post(200, {"accessToken": "N", "refreshToken": "R2", "expiresIn": 3600}),
                                  self.clock.now())
        self.assertEqual(decode(new)[0]["refresh_token"], "R2")

    def test_permanent_and_transient_failures(self):
        for status, body, permanent in ((400, {"error": "invalid_grant"}, True), (401, {"error": "invalid_client"}, True),
                                        (400, {"error": "slow_down"}, False), (500, {}, False), (429, {}, False)):
            with self.assertRaises(short_token.RefreshError) as cm:
                short_token.refresh(self.stored(), self.post(status, body), self.clock.now())
            self.assertEqual(cm.exception.permanent, permanent, (status, body))

    def test_network_error_is_transient_and_bundle_without_refresh_token_is_permanent(self):
        def boom(url, headers, raw):
            raise kiro_login.LoginError("failed", "连不上 AWS")
        with self.assertRaises(short_token.RefreshError) as cm:
            short_token.refresh(self.stored(), boom, time.time())
        self.assertFalse(cm.exception.permanent)
        with self.assertRaises(short_token.RefreshError) as cm:
            short_token.refresh(short_token.short_of(self.stored()), boom, time.time())
        self.assertTrue(cm.exception.permanent)


class RefreshJobTests(ShortCase):
    def setUp(self):
        super().setUp()
        from poolsvc import config, http_app, jobs_runner, jobs_token_refresh
        self.job = jobs_token_refresh
        self.japp = http_app.App(config.load(overrides={"data_dir": self.tmp}), self.key, clock=self.clock.now)
        self.reply = (200, {"accessToken": "ACCESS-NEW", "expiresIn": 3600})
        self.japp.services["oidc_post"] = lambda url, headers, raw: (self.reply[0], json.dumps(self.reply[1]))
        self.ctx = jobs_runner.JobContext(self.japp, self.conn, self.clock.now())

    def status(self, aid):
        return self.conn.execute("SELECT status FROM accounts WHERE id=?", (aid,)).fetchone()[0]

    def stored(self, aid):
        return json.loads(db.read_account_token(self.conn, self.key, aid))

    def test_refreshes_only_tokens_close_to_expiry_and_keeps_long_token(self):
        self.account("soon", expires_in=1800)
        self.account("later", expires_in=3000)
        out = self.job.refresh_due(self.ctx)
        self.assertEqual(out["refreshed"], ["soon"])
        tok = decode(self.stored("soon"))[0]
        self.assertEqual((tok["access_token"], tok["refresh_token"]), ("ACCESS-NEW", REFRESH))
        self.assertEqual(int(short_token.access_expiry(self.stored("soon"))), int(self.clock.now() + 3600))
        self.assertEqual(decode(self.stored("later"))[0]["access_token"], ACCESS)
        self.assertEqual(self.stored("soon")["version"], 1)             # 入池版本号不动

    def test_permanent_failure_marks_relogin_alerts_and_stops_lending(self):
        self.account("a1", expires_in=600)
        self.reply = (400, {"error": "invalid_grant"})
        out = self.job.refresh_due(self.ctx)
        self.assertEqual((out["relogin"], self.status("a1")), (["a1"], "relogin"))
        self.assertEqual(self.conn.execute("SELECT type, target FROM alerts").fetchall(), [("token_invalid", "a1")])
        self.assertEqual(self.conn.execute("SELECT actor, action FROM audit WHERE action='account_relogin'").fetchall(),
                         [("system:token-refresh", "account_relogin")])
        self.person("p1")
        st, js = self.acquire("p1-d1")                                  # 不再借出
        self.assertEqual((st, js["code"]), (409, "no_available_account"))
        self.assertEqual(self.job.refresh_due(self.ctx)["relogin"], [])  # 已标需重新登录的号不再重复处理

    def test_transient_failure_keeps_account_and_retries(self):
        self.account("a1", expires_in=600)
        for reply in ((500, {}), (429, {}), (400, {"error": "slow_down"})):
            self.reply = reply
            self.assertEqual(self.job.refresh_due(self.ctx)["retry"], ["a1"])
            self.assertEqual(self.status("a1"), "available")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0], 0)
        self.reply = (200, {"accessToken": "ACCESS-NEW", "expiresIn": 3600})
        self.assertEqual(self.job.refresh_due(self.ctx)["refreshed"], ["a1"])

    def test_job_is_registered_with_the_startup_loader(self):
        from poolsvc import jobs_runner
        runner = jobs_runner.JobRunner(self.japp)
        self.assertIn("jobs_token_refresh", jobs_runner.discover(self.japp, runner))
        self.assertIn("token_refresh", runner.jobs)
