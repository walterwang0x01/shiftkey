"""设备令牌模式的号池端测试公用：真实路由（app.handle）、真实账号编号的令牌包、网络替身记调用次数。"""
import base64
import io
import json

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from poolsvc import (auth, config, db, http_app, routes_accounts, routes_admin, routes_device_login,
                     routes_device_tokens, routes_lease, routes_web_a, skex)

START = "https://example.awsapps.com/start"
DEV_TOKEN = "dev-token-DEVMODE-"
CAPS = {"X-Client-Caps": "device-login"}


def aid_of(tag: str) -> str:
    return skex.account_id_of("%s@example.com" % tag, START)


def cred(tag: str, expires_at=4_000_000_000, refresh="REFRESH-SECRET-", access=None, client_id="CID") -> dict:
    """完整令牌包（S.full_cred 同款），可换访问令牌、过期时刻和设备注册的 client_id。"""
    from poolsvc import kiro_login
    sess = {"region": "us-east-1", "start_url": START, "client_id": client_id, "client_secret": "CSEC-SECRET",
            "client_secret_expires_at": 4_100_000_000}
    profile = {"email": "%s@example.com" % tag, "name": "P",
               "arn": "arn:aws:codewhisperer:us-east-1:123456789012:profile/ABCDEF"}
    tokens = {"access_token": access or ("ACCESS-SECRET-" + tag), "refresh_token": refresh + tag,
              "expires_at": expires_at}
    return dict(kiro_login.credential_of(tag, kiro_login.build_files(sess, tokens, profile)), version=1)


class Net:
    """oidc_post / kiro_login_post 替身：记调用，一律回 500。"""

    def __init__(self):
        self.calls = []

    def __call__(self, url, headers, body, timeout=15):
        self.calls.append(url)
        return 500, "{}"


class DeviceCase(S.PoolCase):
    OVERRIDES = {}

    def setUp(self):
        super().setUp()
        self.cfg = config.load(overrides=dict({"data_dir": self.tmp}, **self.OVERRIDES))
        self.app = http_app.App(self.cfg, self.key, clock=self.clock.now)
        for mod in (routes_lease, routes_admin, routes_accounts, routes_device_tokens, routes_device_login,
                    routes_web_a):
            mod.register(self.app)
        self.net = Net()
        self.app.services["oidc_post"] = self.net
        self.app.services["kiro_login_post"] = self.net
        self.tokens, self.sessions = {}, {}

    # ---------- 造数据 ----------
    def person(self, pid, devices=("d1",), role="user", caps=True):
        now = self.clock.now()
        db.add_person(self.conn, pid, "名" + pid, now=now, role=role)
        for d in devices:
            dev = "%s-%s" % (pid, d)
            self.tokens[dev] = DEV_TOKEN + dev
            db.add_device(self.conn, dev, pid, self.tokens[dev], now=now)
            if caps:
                self.conn.execute("UPDATE devices SET client_caps='device-login', seen_at=? WHERE id=?", (now, dev))

    def account(self, tag, mode="device", expires_at=4_000_000_000, used=0.0):
        aid = aid_of(tag)
        db.upsert_account(self.conn, self.key, aid, "别名-" + tag, json.dumps(cred(tag, expires_at)),
                          now=self.clock.now())
        db.update_account_usage(self.conn, aid, used=used, quota_limit=10000, overage=0, reset_day=None,
                                read_at=self.clock.now(), region="us-east-1")
        if mode is not None:
            self.conn.execute("UPDATE accounts SET token_mode=? WHERE id=?", (mode, aid))
        return aid

    def admin_session(self, pid="adm"):
        if not self.conn.execute("SELECT 1 FROM people WHERE id=?", (pid,)).fetchone():
            db.add_person(self.conn, pid, "名" + pid, now=self.clock.now(), role="admin")
        tok = auth.create_web_session(self.conn, pid, now=self.clock.now(), ttl=86400)
        self.sessions[pid] = tok
        return tok

    # ---------- 请求 ----------
    def call(self, dev, method, path, body=None, headers=None):
        raw = b"" if body is None else json.dumps(body).encode()
        h = {"Authorization": "Bearer " + self.tokens[dev]} if dev else {}
        h.update(headers or {})
        resp = self.app.handle(method, path, h, len(raw), io.BytesIO(raw))
        try:
            js = json.loads(resp.body)
        except ValueError:
            js = None
        self.last_body = resp.body
        return resp.status, js

    def web(self, method, path, body=None, sess="adm"):
        tok = self.sessions.get(sess) or self.admin_session(sess)
        h = {"Cookie": "%s=%s" % (auth.SESSION_COOKIE, tok)}
        if method != "GET":
            h["X-CSRF-Token"] = auth.csrf_for(tok)
        return self.call(None, method, path, body, h)

    def acquire(self, dev, caps=True, **body):
        return self.call(dev, "POST", "/api/v1/leases/acquire", body or None, CAPS if caps else None)

    def renew(self, dev, lease_id, quota=None, **extra):
        return self.call(dev, "POST", "/api/v1/leases/%s/renew" % lease_id, dict({"quota": quota}, **extra), CAPS)

    def switch(self, dev, lease_id, reason="quota_line", **extra):
        return self.call(dev, "POST", "/api/v1/leases/%s/switch" % lease_id, dict({"reason": reason}, **extra), CAPS)

    def push_back(self, dev, lease_id, c):
        return self.call(dev, "POST", "/api/v1/leases/%s/credential" % lease_id,
                         {"credential": {"kind": "full", "data_b64": c["data_b64"]}})

    # ---------- 读库 ----------
    def stored(self, aid) -> dict:
        return json.loads(db.read_account_token(self.conn, self.key, aid))

    def status(self, aid):
        return self.conn.execute("SELECT status FROM accounts WHERE id=?", (aid,)).fetchone()[0]

    def audits(self, action):
        return [(r[0], json.loads(r[1]) if r[1] else None, json.loads(r[2]) if r[2] else None)
                for r in self.conn.execute("SELECT target, before, after FROM audit WHERE action=? ORDER BY id",
                                           (action,))]

    def fail_count(self, dev):
        return self.conn.execute("SELECT install_fail_count FROM devices WHERE id=?", (dev,)).fetchone()[0]


def token_json(c) -> dict:
    files = json.loads(base64.b64decode(c["data_b64"]))["accounts"]
    return json.loads(bytes.fromhex(base64.b64decode(next(iter(files.values()))["token.hex"]).decode()))
