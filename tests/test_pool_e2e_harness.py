"""账号池端到端验收（T29）公用件：真起池服务（本机 HTTPS 随机端口、临时库、假时钟）加多台假设备。

放在 test_pool_e2e_*.py 里是因为 T29 只许新增这个名字的文件；本文件自己只有一条自检用例。

组成：
    FakeFeishu   飞书替身：code -> 人，停用名单，两个群的成员，可模拟飞书挂掉
    FakeKiro     Kiro 额度接口替身：按邮箱给读数
    PoolServer   真起的池服务：poolsvc.main.cmd_init 建库和密钥，main.build 装配路由和任务，
                 http_app.make_server 开 HTTPS（自签证书，只加进客户端信任）；时间用假时钟
    Device       一台假设备：自己的数据目录、自己的 HOME、自己的假钥匙串和 kiro 登录库、自己的用量库；
                 join/tick/命令都走真代码（pool_cmd_join、pool_agent、pool_cmd_admin、pool_client）
    E2ECase      测试基类：setUp 起服务和飞书替身，给出 env.new_device / env.pool_account / env.web_login 等

不联网、不碰真钥匙串（先导入 _support，整进程守门生效）、不调真 osascript。
"""
from __future__ import annotations

import contextlib
import http.client
import io
import json
import os
import re
import shutil
import sqlite3
import ssl
import subprocess
import threading
import unittest
import urllib.parse
from collections import namedtuple
from unittest import mock

import _poolsvc_support as S   # 必须第一个导入：它先导入 _support（整进程防护）并把仓库根加进 sys.path
import _support
from _support import FakeKeychain, US_ARN, cli_from_db, fake_cli, make_db, save_backup, set_profile, whoami_text

import account_store
import backup_crypto
import keychain
import pool_agent
import pool_client
import pool_cmd_admin
import pool_cmd_join
import pool_state
import pool_usage
import settings
import update_check
from poolsvc import config, crypto, db, http_app
from poolsvc import main as poolmain

START = 1_800_000_000.0      # 2027-01-15 08:00:00 UTC，和 test_pool_usage 的 T0（毫秒）对齐

# 飞书替身里的人：键 -> (授权 code, open_id, 名字)
PEOPLE = {
    "alice": ("code-alice", "ou_alice", "Alice"),   # 管理员群
    "bob": ("code-bob", "ou_bob", "Bob"),           # 管理员群
    "vera": ("code-vera", "ou_vera", "Vera"),       # 查看者群
    "carl": ("code-carl", "ou_carl", "Carl"),
    "dan": ("code-dan", "ou_dan", "Dan"),
    "eve": ("code-eve", "ou_eve", "Eve"),
    "fay": ("code-fay", "ou_fay", "Fay"),
    "gus": ("code-gus", "ou_gus", "Gus"),
}

PoolAccount = namedtuple("PoolAccount", "key id alias email token")

_CERT = None


def cert_paths():
    """一张给 127.0.0.1 的自签证书（整个测试进程只生成一次，放在会自动清理的临时目录）。"""
    global _CERT
    if _CERT is None:
        folder = S.make_tmp_dir()
        key, crt = os.path.join(folder, "k.pem"), os.path.join(folder, "c.pem")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", crt,
                        "-days", "2", "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1"],
                       check=True, capture_output=True)
        _CERT = (crt, key)
    return _CERT


def trusting_context():
    ctx = ssl.create_default_context()
    ctx.load_verify_locations(cert_paths()[0])
    return ctx


class FakeFeishu:
    """code -> 人；open_id -> 是否停用；两个群的成员。down=True 时所有调用都像飞书挂了。"""

    def __init__(self):
        self.people = {code: (oid, name) for code, oid, name in PEOPLE.values()}
        self.disabled = set()
        self.admins, self.viewers = {"ou_alice", "ou_bob"}, {"ou_vera"}
        self.down = False

    def _check(self):
        from poolsvc.feishu_client import FeishuError
        if self.down:
            raise FeishuError("feishu_unreachable")

    def login_with_code(self, code):
        self._check()
        from poolsvc.feishu_client import FeishuError
        if code not in self.people:
            raise FeishuError("feishu_code_20003")
        oid, name = self.people[code]
        return {"open_id": oid, "name": name, "union_id": ""}

    def get_user(self, open_id):
        self._check()
        return {"open_id": open_id, "name": "", "disabled": open_id in self.disabled}

    def list_chat_members(self, chat_id):
        self._check()
        return set(self.admins if chat_id == "g-admin" else self.viewers)


class FakeKiro:
    """Kiro 额度接口替身：邮箱 -> 读数（字段名同 pool_agent._quota 读的那几个）。"""

    def __init__(self):
        self.data = {}

    def set(self, email, used, limit=10000.0, overage=0.0, resets="2027-02-01"):
        self.data[email] = {"used": float(used), "limit": float(limit), "overage_used": float(overage),
                            "resets": resets}

    def read(self, email):
        if email not in self.data:
            return False, "no reading", None
        return True, "", dict(self.data[email])


class PoolServer:
    """真起的池服务。init 和 build 走 poolsvc.main 的真入口；开 HTTPS 用 http_app.make_server。"""

    def __init__(self, tmp, clock, feishu):
        self.clock = clock
        crt, key = cert_paths()
        data_dir = os.path.join(tmp, "pool-data")
        self.cfg = config.load(env={}, overrides={
            "data_dir": data_dir, "host": "127.0.0.1", "port": 0, "cert_file": crt, "key_file": key,
            "public_url": "https://pool.example.test", "feishu_app_id": "cli_e2e",
            "feishu_admin_group": "g-admin", "feishu_viewer_group": "g-viewer"})
        with contextlib.redirect_stdout(io.StringIO()):
            assert poolmain.cmd_init(self.cfg) == 0
        self.key_bytes = crypto.load_key(self.cfg.key_path)
        self.app, self.runner = poolmain.build(self.cfg, self.key_bytes, clock=clock.now)
        self.sent = []                                   # 发进告警群的消息
        self.app.services.update({"feishu": feishu, "alert_sender": self.sent.append})
        self.port = 0
        self.srv = None

    def start(self):
        ctx = http_app.tls_context(self.cfg.cert_file, self.cfg.key_file)
        self.srv = http_app.make_server(self.app, "127.0.0.1", self.port, ssl_context=ctx)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def stop(self):
        if self.srv is not None:
            self.srv.shutdown()
            self.srv.server_close()
            self.srv = None

    @property
    def url(self):
        return "https://127.0.0.1:%d" % self.port

    def conn(self):
        return db.connect(self.cfg.db_path)

    def sql(self, query, args=()):
        c = self.conn()
        try:
            return c.execute(query, args).fetchall()
        finally:
            c.close()

    def db_bytes(self):
        out = b""
        for name in sorted(os.listdir(self.cfg.data_dir)):
            if name.startswith("pool.db"):
                with open(os.path.join(self.cfg.data_dir, name), "rb") as f:
                    out += f.read()
        return out


class Device:
    """一台假设备：自己的数据目录（root）、HOME、kiro 登录库、备份目录、用量库。"""

    def __init__(self, env, name, own_account=True):
        self.env, self.name = env, name
        self.tmp = S.make_tmp_dir()
        self.root = os.path.join(self.tmp, "shiftkey")
        os.makedirs(self.root, mode=0o700)
        self.accounts_root = os.path.join(self.tmp, "accounts")
        os.makedirs(self.accounts_root)
        self.db = os.path.join(self.tmp, "data.sqlite3")
        make_db(self.db)
        set_profile(self.db, US_ARN)
        self.kc = FakeKeychain({keychain.SERVICE_TOKEN: b'{"token":"abc"}\n',
                                keychain.SERVICE_DEVREG: b'{"dev":"x"}\n'})
        self.store = account_store.AccountStore(root=self.accounts_root, db_path=self.db,
                                                cli_path="/fake/kiro-cli", cli_runner=fake_cli(),
                                                keychain_runner=self.kc)
        self.usage_db = os.path.join(self.tmp, "kiro-usage.sqlite3")
        conn = sqlite3.connect(self.usage_db)
        conn.execute("CREATE TABLE conversations_v2 (key TEXT, conversation_id TEXT, value TEXT, "
                     "created_at INTEGER, updated_at INTEGER, PRIMARY KEY (key, conversation_id))")
        conn.commit()
        conn.close()
        self.lines = []
        self.person_id = None
        self.own_email = None
        if own_account:
            self.own_email = "mine.%s@example.com" % name
            self.add("mine", "TOKEN-MINE-" + name, self.own_email)

    # —— 本机账号 ——
    def add(self, name, token, email):
        """token 是个标识字符串；本机登录行写成 kiro-cli 的真格式（JSON，带长期令牌），号池才认得出、去得掉长期令牌。
        设备借到的是去掉长期令牌后的那一行，假 kiro-cli 的 whoami 表要两种文字都认。"""
        real = json.dumps({"access_token": token, "refresh_token": "REFRESH-" + token, "expires_at": "2096-01-01T00:00:00.000000Z",
                           "region": "us-east-1", "start_url": "https://example.awsapps.com/start", "oauth_flow": "DeviceCode",
                           "scopes": ["codewhisperer:completions"]}, separators=(",", ":"))
        short = json.dumps({k: v for k, v in json.loads(real).items() if k != "refresh_token"}, separators=(",", ":"))
        text = whoami_text(email, US_ARN)
        save_backup(self.store, self.db, name, real, text)
        self.env.who[real] = self.env.who[short] = text
        self.store.cli_runner = cli_from_db(self.db, self.env.who)

    def names(self):
        return list(self.store.names())

    def current_email(self):
        cur = self.store.current()
        return cur["email"] if cur else None

    def agent_state(self):
        return pool_agent.load_state(self.root)

    def borrowed(self):
        return self.agent_state()["borrowed"]

    def lease_id(self):
        lease = self.agent_state()["lease"]
        return lease["lease_id"] if lease else None

    # —— 在这台设备上下文里跑代码 ——
    @contextlib.contextmanager
    def active(self):
        with contextlib.ExitStack() as st:
            for target in (pool_state, settings, update_check):
                st.enter_context(mock.patch.object(target, "ROOT", self.root))
            st.enter_context(mock.patch.dict(os.environ, {"HOME": self.tmp}))
            st.enter_context(mock.patch.object(pool_usage, "db_path", return_value=self.usage_db))
            st.enter_context(mock.patch.object(pool_cmd_admin, "_CONTEXT", self.env.ctx))
            st.enter_context(mock.patch.object(pool_cmd_join, "CONTEXT", self.env.ctx))
            st.enter_context(mock.patch.object(pool_client, "hostname", return_value=self.name))   # 本机主机名就是设备名
            yield

    def set_pool_url(self, url):
        with open(settings._path(self.root), "w", encoding="utf-8") as f:
            json.dump({"pool_url": url}, f)

    def join(self, person_key):
        """sk pool join：打印链接，本人（测试代点）在飞书授权，设备拿到令牌。返回退出码。"""
        code = PEOPLE[person_key][0]
        out, clicked = [], []

        def sleep(_secs):
            if clicked:
                return
            url = re.search(r"https://\S+", "\n".join(out)).group(0)
            state = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["state"][0]
            status, _js, hdrs, _raw = self.env.http("GET", "/auth/feishu/callback?state=%s&code=%s"
                                                    % (urllib.parse.quote(state), code))
            assert status == 200, status
            browser_cookie = re.search(r"pool_confirm=([^;]+)", hdrs["set-cookie"]).group(1)   # 本人浏览器收到的
            shown = re.search(r"\b(\d{6})\b", "\n".join(out)).group(1)       # 设备上显示的确认码，本人在确认页输入
            form = urllib.parse.urlencode({"state": state, "code": shown})
            status = self.env.http("POST", "/auth/device/confirm", body=form,
                                   headers={"Content-Type": "application/x-www-form-urlencoded",
                                            "Cookie": "pool_confirm=" + browser_cookie})[0]
            assert status == 200, status
            clicked.append(1)

        with self.active(), mock.patch.object(pool_cmd_join, "SLEEP", sleep), \
                mock.patch.object(pool_cmd_join, "_device_name", return_value=self.name):
            rc = pool_cmd_join.run([], out.append)
        self.join_out = out
        if rc == 0:
            res = pool_client.me(root=self.root, context=self.env.ctx)
            self.person_id = res.data["person"]["person_id"]
            self.device_id = res.data["device"]["device_id"]
        return rc

    def read_quota(self):
        return self.env.kiro.read(self.current_email())

    def tick(self):
        """跑一个小代理周期（等于 sk watch 里的一轮），返回这一轮打出的行。"""
        lines = []
        with self.active():
            pool_agent.tick(lines.append, root=self.root, context=self.env.ctx, store=self.store,
                            read_quota=self.read_quota, clock=self.env.clock.now)
        self.lines.extend(lines)
        return lines

    def command(self, sub, *args):
        """sk pool <sub> ...：返回 (退出码, 输出行)。"""
        out = []
        with self.active():
            rc = pool_cmd_admin.run(sub, list(args), out.append)
        return rc, out

    def call(self, fn, *args, **kw):
        """直接调 pool_client 的函数（用本设备的令牌文件和地址）。"""
        return fn(*args, root=self.root, context=self.env.ctx, **kw)

    # —— 本机用量库（假的 kiro-cli conversations_v2）——
    def add_turn(self, credits, key="conv-1", cont="c1", at_ms=None):
        """写或更新一行对话；同一个 key 再写一次就是同一轮的 credit 变多了。"""
        at = int(self.env.clock.now() * 1000) if at_ms is None else int(at_ms)
        value = json.dumps({"conversation_id": key, "user_turn_metadata": {
            "continuation_id": cont,
            "usage_info": [{"value": c, "unit": "credit", "unit_plural": "credits"} for c in credits]}})
        conn = sqlite3.connect(self.usage_db)
        conn.execute("INSERT OR REPLACE INTO conversations_v2 VALUES (?,?,?,?,?)", (key, key, value, at, at))
        conn.commit()
        conn.close()

    def usage_total(self):
        """本机库里全部 credit 合计（自己解析，不走 pool_usage）。"""
        conn = sqlite3.connect(self.usage_db)
        try:
            total = 0.0
            for (value,) in conn.execute("SELECT value FROM conversations_v2"):
                for item in json.loads(value)["user_turn_metadata"]["usage_info"]:
                    total += item["value"]
            return total
        finally:
            conn.close()


class E2ECase(unittest.TestCase):
    """基类：每个用例一套新服务、新飞书替身、新假时钟。"""

    def setUp(self):
        backup_crypto.reset_cached_key()
        self.addCleanup(backup_crypto.reset_cached_key)
        self.tmp = S.make_tmp_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.clock = S.FakeClock(START)
        self.feishu = FakeFeishu()
        self.kiro = FakeKiro()
        self.who = {}
        self.ctx = trusting_context()
        self.server = PoolServer(self.tmp, self.clock, self.feishu)
        self.server.start()
        self.addCleanup(self.server.stop)
        self.env = self
        self.devices = {}
        self._seed = None
        self._admin = None
        self.accounts = {}

    # —— HTTP（浏览器和测试代点用，不带设备令牌文件）——
    def http(self, method, path, body=None, token=None, cookie=None, headers=None):
        c = http.client.HTTPSConnection("127.0.0.1", self.server.port, timeout=15, context=self.ctx)
        h = dict(headers or {})
        if token:
            h["Authorization"] = "Bearer " + token
        if cookie:
            h["Cookie"] = "pool_session=" + cookie
        data = None if body is None else (body.encode("utf-8") if isinstance(body, str) else json.dumps(body).encode("utf-8"))
        try:
            c.request(method, path, body=data, headers=h)
            r = c.getresponse()
            raw = r.read()
            hdrs = {k.lower(): v for k, v in r.getheaders()}
        finally:
            c.close()
        try:
            js = json.loads(raw)
        except ValueError:
            js = None
        return r.status, js, hdrs, raw

    def web_login(self, person_key):
        """网页登录：/auth/web/login 跳飞书，测试代本人回调，拿到 Cookie 和 CSRF。"""
        _st, _js, hdrs, _ = self.http("GET", "/auth/web/login")
        state = urllib.parse.parse_qs(urllib.parse.urlsplit(hdrs["location"]).query)["state"][0]
        st, _js, hdrs, _ = self.http("GET", "/auth/feishu/callback?state=%s&code=%s"
                                     % (urllib.parse.quote(state), PEOPLE[person_key][0]))
        self.assertEqual(st, 302)
        cookie = re.search(r"pool_session=([^;]+)", hdrs["set-cookie"]).group(1)
        st, js, _h, _ = self.http("GET", "/api/v1/web/session", cookie=cookie)
        self.assertEqual(st, 200, js)
        return Web(self, cookie, js["csrf_token"], js["person"])

    # —— 设备 ——
    def new_device(self, name, person_key, own_account=True):
        dev = Device(self, name, own_account)
        dev.set_pool_url(self.server.url)
        self.assertEqual(dev.join(person_key), 0, dev.join_out)
        self.devices[name] = dev
        return dev

    @property
    def admin(self):
        """管理员 Alice 的设备（第一次用到才建）。"""
        if self._admin is None:
            self._admin = self.new_device("admin-mac", "alice", own_account=False)
        return self._admin

    @property
    def seed(self):
        """只用来做令牌包的本机（不加入池）。"""
        if self._seed is None:
            self._seed = Device(self, "seed", own_account=False)
        return self._seed

    def pool_account(self, key, used=0.0, limit=10000.0, reset="2027-02-01", quota=True):
        """造一个号并由管理员入池（走 pool_client.account_push，令牌包是设备端真格式）。"""
        acc = PoolAccount(key, "acct_" + key, "alias-" + key, "pool.%s@example.com" % key, "TOKEN-POOL-" + key)
        name = "src-" + key
        self.seed.add(name, acc.token, acc.email)
        cred = {"kind": "full", "version": 1, "data_b64": pool_agent.pack_credential(self.seed.store, name)}
        q = {"used": used, "limit": limit, "overage": 0, "reset_at": reset} if quota else None
        res = self.admin.call(pool_client.account_push, acc.id, acc.alias, cred, quota=q)
        self.assertTrue(res.ok, res)
        self.kiro.set(acc.email, used, limit=limit, resets=reset)
        self.accounts[key] = acc
        return acc

    def set_reading(self, acc, used):
        """Kiro 那边这个号的已用变了（设备下次续租时读到）。"""
        self.kiro.set(acc.email, used, resets=self.kiro.data.get(acc.email, {}).get("resets", "2027-02-01"))

    def holders(self, account_id):
        """现在占着名额的人：没撤销，且到期时间加宽限期还没过。"""
        rows = self.server.sql("SELECT person_id FROM leases WHERE account_id=? AND revoked_at IS NULL "
                               "AND expires_at + ? > ?", (account_id, self.server.cfg.grace_secs, self.clock.now()))
        return {r[0] for r in rows}

    def leases(self, account_id, active=True):
        q = "SELECT id, person_id, expires_at, revoked_at FROM leases WHERE account_id=?"
        if active:
            q += " AND revoked_at IS NULL"
        return self.server.sql(q, (account_id,))


class Web:
    """一个网页会话：Cookie、CSRF，读写都带对应的头。"""

    def __init__(self, env, cookie, csrf, person):
        self.env, self.cookie, self.csrf, self.person = env, cookie, csrf, person

    def get(self, path):
        st, js, _h, _ = self.env.http("GET", path, cookie=self.cookie)
        return st, js

    def send(self, method, path, body=None, csrf=True):
        headers = {"X-CSRF-Token": self.csrf} if csrf else {}
        st, js, _h, _ = self.env.http(method, path, body=body, cookie=self.cookie, headers=headers)
        return st, js


class HarnessSelfCheck(E2ECase):
    """公用件自检：服务真起来了、设备能加入、令牌文件只在设备数据目录里。"""

    def test_harness_server_health_and_device_join(self):
        st, js, _h, _ = self.http("GET", "/health")
        self.assertEqual((st, js["status"]), (200, "ok"))
        dev = self.new_device("mac-1", "carl")
        self.assertTrue(pool_client.has_token(dev.root))
        self.assertTrue(dev.person_id)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "pool-device-token")))


if __name__ == "__main__":
    unittest.main()
