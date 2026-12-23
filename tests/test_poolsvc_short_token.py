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
        self.conn.execute("UPDATE accounts SET token_expires_at=NULL")      # 老库还没补上过期时刻：挑号看不出，发令牌时兜底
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


class PickSkipsExpiringTokenTests(ShortCase):
    def test_account_whose_token_is_about_to_expire_is_not_picked_and_does_not_block_others(self):
        """一个号刷新暂时失败、访问令牌快过期：挑号直接跳过它，别的号照常借；只剩它时是「没有可借的号」不是 503。"""
        self.person("p1", devices=("d1", "d2"))
        self.account("a1", expires_in=60)               # 快过期，且挑号时排在最前（已用最少）
        self.account("a2", used=500)
        st, js = self.acquire("p1-d1")
        self.assertEqual((st, js["lease"]["account_id"]), (200, "a2"))
        self.conn.execute("UPDATE accounts SET status='disabled' WHERE id='a2'")
        st, js = self.acquire("p1-d2")
        self.assertEqual((st, js["code"]), (409, "no_available_account"))

    def test_page_shows_why_and_account_is_lent_again_after_refresh(self):
        from poolsvc import scheduler, short_token as st_mod
        self.account("a1", expires_in=60)
        acct = scheduler._account(self.conn, "a1")
        self.assertEqual(scheduler.lend_state(self.conn, acct, "", scheduler.resolve_cfg(None), now=self.clock.now()),
                         (False, "token_refreshing"))
        self.assertEqual(scheduler.why_text("token_refreshing", {"pool_max_users": 3}), "令牌刷新中，稍后可借")
        new = stored_bundle(self.clock.now() + 3600)
        db.write_account_token(self.conn, self.key, "a1", json.dumps(new), now=self.clock.now())
        self.assertEqual(self.conn.execute("SELECT token_expires_at FROM accounts WHERE id='a1'").fetchone()[0],
                         self.clock.now() + 3600)
        self.assertTrue(scheduler.lend_state(self.conn, acct, "", scheduler.resolve_cfg(None), now=self.clock.now())[0])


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

    def test_recorded_life_is_capped_at_one_hour(self):
        new = short_token.refresh(self.stored(), self.post(200, {"accessToken": "N", "expiresIn": 86400}), self.clock.now())
        self.assertEqual(int(short_token.access_expiry(new)), int(self.clock.now() + 3600))
        self.assertEqual(decode(new)[0]["expires_at"], decode(new)[1]["expires_at"])      # token.hex 和令牌行一致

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

    def test_job_fills_in_the_expiry_column_for_old_rows(self):
        self.account("a1", expires_in=3000)
        self.conn.execute("UPDATE accounts SET token_expires_at=NULL")
        self.job.refresh_due(self.ctx)
        self.assertEqual(self.conn.execute("SELECT token_expires_at FROM accounts").fetchone()[0], self.stored_exp)

    def test_account_re_pushed_while_refreshing_is_not_overwritten(self):
        """联网刷新期间管理员重新入池了同一个号：旧令牌换来的结果不能盖掉新令牌，这一轮放弃。"""
        self.account("a1", expires_in=600)
        new_cred = dict(stored_bundle(self.clock.now() + 3000, refresh="REFRESH-NEW"), version=2)

        def post(url, headers, raw):
            db.upsert_account(self.conn, self.key, "a1", "别名-a1", json.dumps(new_cred), now=self.clock.now())
            return 200, json.dumps({"accessToken": "ACCESS-FROM-OLD", "expiresIn": 3600})
        self.japp.services["oidc_post"] = post
        out = self.job.refresh_due(self.ctx)
        self.assertEqual((out["refreshed"], out["conflict"]), ([], ["a1"]))
        tok = decode(self.stored("a1"))[0]
        self.assertEqual((tok["access_token"], tok["refresh_token"]), (ACCESS, "REFRESH-NEW"))
        self.assertEqual(self.stored("a1")["version"], 2)

    def test_job_is_registered_with_the_startup_loader(self):
        from poolsvc import jobs_runner
        runner = jobs_runner.JobRunner(self.japp)
        self.assertIn("jobs_token_refresh", jobs_runner.discover(self.japp, runner))
        self.assertIn("token_refresh", runner.jobs)


def variant(drop=None, kv=None, tok_hex=None):
    """完整令牌包的变体：去掉一个文件，或换掉登录表、token.hex 的内容。"""
    cred = stored_bundle(4_000_000_000)
    data = json.loads(base64.b64decode(cred["data_b64"]))
    files = next(iter(data["accounts"].values()))
    if drop:
        del files[drop]
    if kv is not None:
        files["auth_kv.tsv"] = base64.b64encode(kv.encode()).decode()
    if tok_hex is not None:
        files["token.hex"] = base64.b64encode(tok_hex.encode()).decode()
    return dict(cred, data_b64=base64.b64encode(json.dumps(data).encode()).decode())


def row(key, obj):
    return "%s\t%s\n" % (key, json.dumps(obj).encode().hex().upper())


class UnsupportedBundleTests(ShortCase):
    """认不出的令牌包：不发给设备、不入池，长期令牌不会从任何路径出去。"""

    def cases(self):
        leaky = {"access_token": "A", "refresh_token": REFRESH, "region": "us-east-1"}
        return {
            "only auth_kv": variant(drop="token.hex"),
            "only token.hex": variant(drop="auth_kv.tsv"),
            "token row under another key": variant(kv=row("kirocli:social:token", leaky)),
            "refresh token in another row": variant(kv=row("kirocli:odic:token", {"access_token": "A"})
                                                    + row("kirocli:social:token", leaky)),
            "token row not json": variant(kv="kirocli:odic:token\t%s\n" % b"opaque".hex().upper()),
            "token.hex not json": variant(tok_hex="zz"),
        }

    def test_short_of_refuses_every_variant_and_never_returns_the_long_token(self):
        for name, cred in self.cases().items():
            with self.assertRaises(short_token.Unsupported, msg=name):
                short_token.short_of(cred)
            with self.assertRaises(short_token.Unsupported, msg=name):
                short_token.check(cred)
            self.assertIsNone(short_token.access_expiry(cred), name)

    def test_complete_bundle_is_accepted(self):
        short_token.check(stored_bundle(4_000_000_000))

    def test_acquire_and_switch_answer_503_credential_unsupported_and_log_only_the_account_id(self):
        self.person("p1")
        for name, cred in self.cases().items():
            self.conn.execute("DELETE FROM leases")
            db.upsert_account(self.conn, self.key, "a1", "别名", json.dumps(dict(cred, version=1)), now=self.clock.now())
            db.update_account_usage(self.conn, "a1", used=0, quota_limit=10000, overage=0, reset_day=None,
                                    read_at=self.clock.now())
            with self.assertLogs("poolsvc", level="WARNING") as logs:
                st, js = self.acquire("p1-d1")
            self.assertEqual((st, js["code"]), (503, "credential_unsupported"), name)
            self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM leases").fetchone()[0], 0, name)
            text = "\n".join(logs.output)
            self.assertIn("account=a1", text)
            self.assertNotIn(REFRESH, text)
            self.assertNotIn("data_b64", text)

    def test_renew_does_not_break_when_the_bundle_is_unsupported(self):
        self.person("p1")
        self.account("a1")
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        db.upsert_account(self.conn, self.key, "a1", "别名", json.dumps(dict(variant(drop="token.hex"), version=1)),
                          now=self.clock.now())
        st, js = self.renew("p1-d1", lid, credential_version=0)
        self.assertEqual(st, 200)
        self.assertNotIn("credential", js)

    def test_push_refuses_them_with_a_reason(self):
        from poolsvc import config, http_app, routes_accounts, routes_admin
        from poolsvc import auth
        app = http_app.App(config.load(overrides={"data_dir": self.tmp}), self.key, clock=self.clock.now)
        routes_accounts.register(app)
        db.add_person(self.conn, "adm", "admin", now=self.clock.now(), role="admin")
        sess = auth.create_web_session(self.conn, "adm", now=self.clock.now(), ttl=3600)
        import io
        for name, cred in self.cases().items():
            raw = json.dumps({"account_id": "acc_x", "alias": "x", "credential": {"kind": "full", "data_b64": cred["data_b64"]}}).encode()
            resp = app.handle("POST", "/api/v1/admin/accounts/push",
                              {"Cookie": "pool_session=" + sess, "X-CSRF-Token": auth.csrf_for(sess),
                               "Content-Type": "application/json"}, len(raw), io.BytesIO(raw))
            js = json.loads(resp.body)
            self.assertEqual((resp.status, js["code"]), (400, "credential_unsupported"), name)
            self.assertIn("令牌包格式认不出", js["message"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM accounts WHERE id='acc_x'").fetchone()[0], 0)
