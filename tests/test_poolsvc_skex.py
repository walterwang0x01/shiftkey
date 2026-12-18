"""H：页面上传 .skex 入池。用 backend/export_import 造文件，保证两边格式一致。"""
import base64
import http.client
import json
import threading

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from poolsvc import config, db, http_app, routes_skex, skex

import export_import
import pool_cmd_admin

PASS = "correct horse battery staple"


def whoami(email, start="https://example.awsapps.com/start"):
    return base64.b64encode(json.dumps({"email": email, "startUrl": start, "region": "us-east-1"}).encode()).decode()


def files(email, **extra):
    """一个账号的文件，令牌是 kiro-cli 的真格式（token.hex 和登录表里的令牌行都是 JSON，带长期令牌）。"""
    tok = json.dumps({"access_token": "tok-" + email, "refresh_token": "ref-" + email, "expires_at": "2096-01-01T00:00:00.000000Z",
                      "region": "us-east-1", "start_url": "https://example.awsapps.com/start"}, separators=(",", ":"))
    kv = "kirocli:odic:token\t%s\n" % tok.encode().hex().upper()
    d = {"token.hex": base64.b64encode(tok.encode().hex().encode()).decode(),
         "auth_kv.tsv": base64.b64encode(kv.encode()).decode(), "whoami.json": whoami(email)}
    d.update(extra)
    return d


def make_skex(accounts, password=PASS):
    payload = json.dumps({"v": 1, "exported_at": 1, "accounts": accounts}).encode()
    return export_import.encrypt(payload, password)


class SkexCase(S.PoolCase):
    def setUp(self):
        super().setUp()
        self.cfg = config.load(overrides={"data_dir": self.tmp})
        self.app = http_app.App(self.cfg, self.key, clock=self.clock.now)
        routes_skex.register(self.app)
        now = self.clock.now()
        for pid, role, tok in (("pa", "admin", "tok-a"), ("pa2", "admin", "tok-a2"), ("pu", "user", "tok-u")):
            db.add_person(self.conn, pid, pid, now=now, role=role)
            db.add_device(self.conn, "dev-" + pid, pid, tok, now=now)
        self.srv = http_app.make_server(self.app, "127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def upload(self, blob, password=PASS, token="tok-a", confirm=False, raw=None):
        body = raw if raw is not None else {"file_b64": base64.b64encode(blob).decode(), "passphrase": password,
                                            "confirm_overwrite": confirm}
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        c.request("POST", "/api/v1/admin/accounts/skex", body=json.dumps(body).encode(),
                  headers={"Authorization": "Bearer " + token} if token else {})
        r = c.getresponse()
        data = json.loads(r.read())
        c.close()
        return r.status, data


class UploadTests(SkexCase):
    def test_import_stores_encrypted_credential_with_server_computed_id(self):
        st, js = self.upload(make_skex({"alice": files("a@example.com")}))
        self.assertEqual((st, js["results"]), (200, [{"alias": "alice", "result": "created"}]))
        aid = pool_cmd_admin.account_id_of({"email": "a@example.com", "startUrl": "https://example.awsapps.com/start"})
        self.assertEqual(skex.account_id_of("A@Example.com", "https://example.awsapps.com/start/"), aid)
        cred = json.loads(db.read_account_token(self.conn, self.key, aid))
        self.assertEqual((cred["kind"], cred["version"]), ("full", 1))
        pack = json.loads(base64.b64decode(cred["data_b64"]))
        self.assertEqual(list(pack["accounts"]), ["alice"])                  # 和客户端 pack_credential 同形
        self.assertEqual(pack["accounts"]["alice"]["token.hex"], files("a@example.com")["token.hex"])
        self.assertNotIn(b"ref-a@example.com", self.db_bytes())               # 库里没有明文令牌

    def test_passphrase_not_stored_or_audited(self):
        self.upload(make_skex({"alice": files("a@example.com")}))
        self.assertNotIn(PASS.encode(), self.db_bytes())
        rows = json.dumps(self.conn.execute("SELECT actor, action, target, before, after FROM audit").fetchall())
        self.assertIn("account_skex_import", rows)
        self.assertNotIn(PASS, rows)
        self.assertNotIn("a@example.com", rows)

    def test_wrong_passphrase_and_damaged_file_give_the_same_fixed_error(self):
        blob = make_skex({"alice": files("a@example.com")})
        bad = [self.upload(blob, password="nope"), self.upload(blob[:-5]), self.upload(b"hello"),
               self.upload(blob, password="")]
        for st, js in bad:
            self.assertEqual((st, js["code"], js["message"]), (400, "skex_failed", skex.MESSAGE))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0], 0)

    def test_bad_requests(self):
        self.assertEqual(self.upload(None, raw={"file_b64": "!!!", "passphrase": PASS})[0], 400)
        self.assertEqual(self.upload(None, raw={"passphrase": PASS})[0], 400)
        self.assertEqual(self.upload(None, raw={"file_b64": "aGk=", "passphrase": 5})[0], 400)

    def test_only_admin(self):
        blob = make_skex({"alice": files("a@example.com")})
        self.assertEqual(self.upload(blob, token="tok-u")[0], 403)
        self.assertEqual(self.upload(blob, token=None)[0], 401)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0], 0)

    def test_existing_fingerprint_needs_confirmation_then_overwrites_with_audit(self):
        blob = make_skex({"alice": files("a@example.com")})
        self.assertEqual(self.upload(blob)[0], 200)
        st, js = self.upload(blob)
        self.assertEqual((st, js["code"], js["details"]["aliases"]), (409, "overwrite_confirm", ["alice"]))
        st, js = self.upload(blob, confirm=True)
        self.assertEqual((st, js["results"][0]["result"]), (200, "updated"))
        aid = skex.account_id_of("a@example.com", "https://example.awsapps.com/start")
        self.assertEqual(json.loads(db.read_account_token(self.conn, self.key, aid))["version"], 2)
        after = self.conn.execute("SELECT after FROM audit WHERE action='account_skex_import' ORDER BY id DESC").fetchone()[0]
        self.assertEqual(json.loads(after)["overwritten"], 1)

    def test_same_login_twice_in_one_file_and_missing_identity_rejected(self):
        for accounts in ({"a": files("a@example.com"), "b": files("A@example.com")},
                         {"a": {"token.hex": "aGk="}}, {"a": {"whoami.json": whoami("a@example.com")}},
                         {"a": {"token.hex": "aGk=", "whoami.json": base64.b64encode(b"{}").decode()}}, {}):
            st, js = self.upload(make_skex(accounts))
            self.assertEqual((st, js["code"]), (400, "skex_failed"), accounts)

    def test_unsupported_token_bundles_are_refused_with_a_reason(self):
        """认不出的令牌包不入池：只有 token.hex、只有 auth_kv.tsv、令牌行是别的键、别的行带刷新令牌。"""
        ok = files("a@example.com")
        cases = {
            "only token.hex": {k: v for k, v in ok.items() if k != "auth_kv.tsv"},
            "only auth_kv": {k: v for k, v in ok.items() if k != "token.hex"},
            "token row under another key": dict(ok, **{"auth_kv.tsv": base64.b64encode(
                ("kirocli:social:token\t%s\n" % b'{"refresh_token":"x"}'.hex().upper()).encode()).decode()}),
            "refresh token in another row": dict(ok, **{"auth_kv.tsv": base64.b64encode(base64.b64decode(ok["auth_kv.tsv"])
                + ("kirocli:social:token\t%s\n" % b'{"refresh_token":"x"}'.hex().upper()).encode()).decode()}),
            "token row not JSON": dict(ok, **{"auth_kv.tsv": base64.b64encode(
                ("kirocli:odic:token\t%s\n" % b"opaque".hex().upper()).encode()).decode()}),
        }
        for name, f in cases.items():
            st, js = self.upload(make_skex({"a": f}))
            self.assertEqual((st, js["code"]), (400, "credential_unsupported"), name)
            self.assertIn("令牌包格式认不出", js["message"], name)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0], 0)

    def test_too_many_accounts_and_oversize_file(self):
        many = {"n%d" % i: files("u%d@example.com" % i) for i in range(skex.MAX_ACCOUNTS + 1)}
        self.assertEqual(self.upload(make_skex(many))[1]["code"], "skex_failed")
        big = {"a": files("a@example.com", **{"state.tsv": "A" * (skex.MAX_FILE_B64 + 1)})}
        self.assertEqual(self.upload(make_skex(big))[1]["code"], "skex_failed")
        try:                       # 超限的体服务端不读就回 413 并断开，客户端可能先收到断开
            self.assertEqual(self.upload(b"x" * (3 * 1024 * 1024))[0], 413)
        except (BrokenPipeError, ConnectionResetError):
            pass
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0], 0)

    def test_email_like_name_replaced_by_id_and_unknown_files_dropped(self):
        st, js = self.upload(make_skex({"a@example.com": files("a@example.com", **{"evil.sh": "aGk="})}))
        self.assertEqual(st, 200)
        self.assertTrue(js["results"][0]["alias"].startswith("acc_"))
        aid = skex.account_id_of("a@example.com", "https://example.awsapps.com/start")
        pack = json.loads(base64.b64decode(json.loads(db.read_account_token(self.conn, self.key, aid))["data_b64"]))
        self.assertNotIn("evil.sh", list(pack["accounts"].values())[0])

    def test_rate_limit_per_admin(self):
        for _ in range(routes_skex.ATTEMPTS_PER_MIN):
            self.assertEqual(self.upload(b"x", token="tok-a")[0], 400)
        self.assertEqual(self.upload(b"x", token="tok-a")[0], 429)
        self.assertEqual(self.upload(b"x", token="tok-a2")[0], 400)          # 另一个管理员不受影响
        self.clock.advance(61)
        self.assertEqual(self.upload(b"x", token="tok-a")[0], 400)

    def test_hostile_kdf_parameters_rejected_fast(self):
        blob = make_skex({"a": files("a@example.com")})
        hl = int.from_bytes(blob[10:14], "big")
        header = json.loads(blob[14:14 + hl])
        header["n"] = 2 ** 30
        hb = json.dumps(header, sort_keys=True, separators=(",", ":")).encode()
        forged = blob[:10] + len(hb).to_bytes(4, "big") + hb + blob[14 + hl:]
        self.assertEqual(self.upload(forged)[1]["code"], "skex_failed")
