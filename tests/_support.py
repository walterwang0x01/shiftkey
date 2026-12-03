"""测试公用件：import 路径、假进程、假钥匙串、临时数据库。

所有测试都不碰真钥匙串、真 data.sqlite3、真网关。
"""
from __future__ import annotations

import hashlib
import hmac
import http.client
import io
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BACKEND = os.path.join(ROOT, "backend")
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

import account_store  # noqa: E402
import backup_crypto  # noqa: E402
import pool_state  # noqa: E402
import settings  # noqa: E402
import update_check  # noqa: E402
import keychain  # noqa: E402
import proxy_guard  # noqa: E402
import server  # noqa: E402


FORBIDDEN_NOTIFY_CALLS = []
FORBIDDEN_SECURITY_CALLS = []


def _forbidden_notify(text):
    """真的系统通知在测试里一次都不许弹：记一笔再抛错，临时线程吞掉异常也能查到。"""
    FORBIDDEN_NOTIFY_CALLS.append(str(text)[:100])
    raise AssertionError("测试里调到了真的系统通知（osascript）：" + str(text)[:100])


# 模块级替换：PoolState 在构造时才取 pool_state.notify，所以这里换掉就生效。
# 之前 notifier=notify 是默认参数，定义时就绑死了，只换模块里的名字挡不住。
pool_state.notify = _forbidden_notify

# 测试里不连真的 Kiro Crew 网关：清掉网关地址后，默认的推送会立刻失败，
# 通知照常走假 notifier。要测推送的用例自己传 env 和假 opener。
for _name in ("KIROCREW_GATEWAY_ORIGIN", "KIROCREW_GATEWAY_ORIGIN_PROOF"):
    os.environ.pop(_name, None)

WHOAMI = (
    '{"accountType":"IamIdentityCenter",'
    '"startUrl":"https://d-1234567890.awsapps.com/start/",'
    '"region":"us-east-1","email":"test.user@example.com"}\n'
    "\n"
    "Profile:\n"
    "KiroProfile-eu-central-1\n"
    "arn:aws:codewhisperer:eu-central-1:123456789012:profile/ABCDEF123456\n"
)

AUTH_KV_ROWS = [
    ("kirocli:odic:token", "TOKEN-IN-DB"),
    ("kirocli:odic:device-registration", "DEVREG-IN-DB"),
    ("kirocli:auth:last-forced-refresh-at", "1700000000"),
]

STATE_ROWS = [
    # 真实 kiro-cli 把登录区域存成 JSON 字符串：值是带双引号的 "us-east-1"。
    ("auth.idc.region", '"us-east-1"'),
    ("auth.idc.start-url", "https://d-1234567890.awsapps.com/start/"),
    ("api.codewhisperer.profile",
     "arn:aws:codewhisperer:eu-central-1:123456789012:profile/ABCDEF123456"),
    ("desktop.auth-watcher.logged-in", "true"),
]


class Proc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class FakeProc:
    """假的 Popen：输出固定文本，是否“还活着”由 alive 控制。"""

    def __init__(self, output="", alive=True):
        self.stdout = io.StringIO(output)
        self.alive = alive
        self.terminated = False
        self.killed = False

    def poll(self):
        if self.terminated or not self.alive:
            return 0
        return None

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True
        self.terminated = True

    def wait(self, timeout=None):
        return 0



class FakeKeychain:
    """假的 `security`：read 返回原样字节（不 strip），write 记录十六进制。

    ShiftKey 备份钥匙（shiftkey-backup-key）单独管：默认「暂时读不到」
    （backup_key_fail=52），备份照旧写明文；备份加密的测试把它设成 None
    （走生成流程）或一段十六进制（钥匙已经在钥匙串里）。
    """

    def __init__(self, initial=None):
        self.items = dict(initial or {})
        self.writes = []
        self.fail_write = False
        self.backup_key = None        # shiftkey-backup-key 的十六进制
        self.backup_key_fail = 52     # 非 0 = find 一直用这个退出码失败

    def __call__(self, args, timeout=20):
        if "find-generic-password" in args:
            svc = args[args.index("-s") + 1]
            if svc == backup_crypto.KEY_SERVICE:
                if self.backup_key_fail:
                    return Proc(self.backup_key_fail, b"")
                if self.backup_key:
                    return Proc(0, self.backup_key.encode("utf-8"))
                return Proc(backup_crypto.NOT_FOUND, b"")
            if svc in self.items:
                return Proc(0, self.items[svc])
            return Proc(44, b"")
        if "add-generic-password" in args:
            if self.fail_write:
                return Proc(1, b"")
            assert "-a" in args, "写钥匙串必须带 -a"
            svc = args[args.index("-s") + 1]
            if svc == backup_crypto.KEY_SERVICE:
                hexval = args[args.index("-w") + 1]
                self.writes.append((svc, hexval))
                self.backup_key = hexval
                return Proc(0, b"")
            hexval = args[args.index("-X") + 1]
            self.writes.append((svc, hexval))
            self.items[svc] = bytes.fromhex(hexval)
            return Proc(0, b"")
        return Proc(1, b"")


def fake_cli(output=WHOAMI, returncode=0):
    calls = []

    def runner(args, inp=None):
        calls.append(list(args))
        return Proc(returncode, output)

    runner.calls = calls
    return runner


def make_db(path, auth_rows=None, state_rows=None):
    """建一个最小可用的 data.sqlite3（只有 auth_kv 与 state）。"""
    stmts = [
        "CREATE TABLE auth_kv (key TEXT PRIMARY KEY, value TEXT);",
        "CREATE TABLE state (key TEXT PRIMARY KEY, value BLOB);",
    ]
    for k, v in (AUTH_KV_ROWS if auth_rows is None else auth_rows):
        stmts.append(f"INSERT INTO auth_kv VALUES ('{k}', '{v}');")
    for k, v in (STATE_ROWS if state_rows is None else state_rows):
        stmts.append(f"INSERT INTO state VALUES ('{k}', '{v}');")
    subprocess.run(["sqlite3", path], input="\n".join(stmts), text=True, check=True)


def read_kv(path):
    out = subprocess.run(["sqlite3", path, "SELECT key, hex(value) FROM auth_kv ORDER BY key;"],
                         capture_output=True, text=True, check=True).stdout
    return dict(line.split("|", 1) for line in out.splitlines() if "|" in line)


def read_state(path):
    out = subprocess.run(["sqlite3", path, "SELECT key, hex(value) FROM state ORDER BY key;"],
                         capture_output=True, text=True, check=True).stdout
    return dict(line.split("|", 1) for line in out.splitlines() if "|" in line)


# 同一个账号的两个 Kiro 区域（假的 ARN）
EU_ARN = "arn:aws:codewhisperer:eu-central-1:123456789012:profile/ABCDEF123456"
US_ARN = "arn:aws:codewhisperer:us-east-1:123456789012:profile/USPROFILE01"
START_URL = "https://d-1234567890.awsapps.com/start/"


def whoami_text(email, arn="", start_url=START_URL):
    """造一段 whoami -f json 的输出。arn 为空就是「登上了、还没选 Kiro 区域」。"""
    head = json.dumps({"accountType": "IamIdentityCenter", "startUrl": start_url,
                       "region": "us-east-1", "email": email}, separators=(",", ":"))
    if not arn:
        return head + "\n"
    name = "KiroProfile-" + arn.split(":")[3]
    return f"{head}\n\nProfile:\n{name}\n{arn}\n"


def set_state_region(path, value):
    """改 state 表里的登录区域；真实 kiro-cli 存的是 JSON 字符串（带双引号）。"""
    sql = ("INSERT INTO state(key, value) VALUES('auth.idc.region', '"
           + str(value).replace("'", "''")
           + "') ON CONFLICT(key) DO UPDATE SET value=excluded.value;")
    subprocess.run(["sqlite3", path], input=sql, text=True, check=True)


def set_profile(path, arn, name=""):
    """像 kiro-cli 3.x 那样在 state 表里记下选中的 Kiro 配置（JSON）。arn 为空就删掉那一行。"""
    if not arn:
        sql = "DELETE FROM state WHERE key='api.codewhisperer.profile';"
    else:
        value = json.dumps({"arn": arn, "profile_name": name or "KiroProfile-" + arn.split(":")[3],
                            "device_code_disabled": False}).replace("'", "''")
        sql = ("INSERT INTO state(key, value) VALUES('api.codewhisperer.profile', '" + value + "') "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value;")
    subprocess.run(["sqlite3", path], input=sql, text=True, check=True)


class TempCase(unittest.TestCase):
    """每个用例一套独立的临时目录 + 临时数据库 + 假钥匙串 + 假 CLI。

    数据路径守门：settings / pool_state / update_check 的 ROOT 在导入时就指向真实的
    ~/.shiftkey，忘了传 root 的测试会把假数据写进真实目录（1.1.0 出过一次），所以
    这里统一指到临时目录，并把 HOME 也指过去。真的 /usr/bin/security 一次都不许跑：
    走 keychain 的代码必须显式传 runner（假钥匙串），漏传的当场抛错，后台线程吞掉
    异常时 tearDown 兜底。"""

    def setUp(self):
        FORBIDDEN_NOTIFY_CALLS.clear()
        FORBIDDEN_SECURITY_CALLS.clear()
        self.tmp = tempfile.mkdtemp(prefix="shiftkey-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        # 备份加密的内存缓存跨测试会串味：每个用例前后都清一次
        backup_crypto.reset_cached_key()
        self.addCleanup(backup_crypto.reset_cached_key)
        self.root = os.path.join(self.tmp, "accounts")
        os.makedirs(self.root)
        self.db = os.path.join(self.tmp, "data.sqlite3")
        make_db(self.db)
        self.kc = FakeKeychain({
            keychain.SERVICE_TOKEN: b'{"token":"abc"}\n',
            keychain.SERVICE_DEVREG: b'{"dev":"x"}\n',
        })
        self.cli = fake_cli()
        self.store = account_store.AccountStore(
            root=self.root, db_path=self.db, cli_path="/fake/kiro-cli",
            cli_runner=self.cli, keychain_runner=self.kc,
        )

        # 数据路径守门（每个测试都有，不只起 HTTP 服务的那部分）
        import pool_state
        for target, name, value in ((pool_state, "ROOT", self.tmp),
                                    (settings, "ROOT", self.tmp),
                                    (update_check, "ROOT", self.tmp)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        home = mock.patch.dict(os.environ, {"HOME": self.tmp})
        home.start()
        self.addCleanup(home.stop)

        # 钥匙串守门：runner 为空 = 代码想跑真的 /usr/bin/security，直接失败
        real_run = keychain._run

        def guarded_run(args, runner=None, timeout=20):
            if runner is None:
                FORBIDDEN_SECURITY_CALLS.append(" ".join(args))
                raise AssertionError("测试里调到了真的 /usr/bin/security：" + " ".join(args))
            return real_run(args, runner, timeout)

        p = mock.patch.object(keychain, "_run", guarded_run)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        calls = list(FORBIDDEN_NOTIFY_CALLS)
        FORBIDDEN_NOTIFY_CALLS.clear()
        if calls:
            self.fail("测试调到了真的系统通知，即使异常被后台线程吞掉也算失败："
                      + "；".join(calls))
        sec_calls = list(FORBIDDEN_SECURITY_CALLS)
        FORBIDDEN_SECURITY_CALLS.clear()
        if sec_calls:
            self.fail("测试调到了真的 /usr/bin/security，即使异常被后台线程吞掉也算失败："
                      + "；".join(sec_calls))


def sign(secret, method, target, body=b"", ts=None, nonce=None):
    """按网关的算法造一对 (X-KiroCrew-Proxy-V2, X-KiroCrew-Proxy-Nonce)。"""
    ts = str(int(time.time()) if ts is None else ts)
    nonce = nonce or secrets.token_hex(16)
    body_hash = hashlib.sha256(body or b"").hexdigest()
    message = f"v2:{ts}:{nonce}:{method}:{target}:{body_hash}"
    sig = hmac.new(secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{ts}:{sig}", nonce


class IdlePool:
    """测试用的账号池：不联网。点「刷新」只记一笔次数。"""

    def __init__(self):
        self.lock = threading.Lock()
        self.store = None
        self.pool_state = None
        self.started = 0

    def refresh_in_background(self):
        self.started += 1
        return True

    def read_current(self):
        return False, "测试里不读额度", None


class ServerCase(TempCase):
    """起一个真的回环 HTTP 服务，用真签名打进去；数据和钥匙串都是假的。"""

    SECRET = "unit-test-secret"

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(server, "STORE_OBJ", self.store)
        patcher.start()
        self.addCleanup(patcher.stop)
        # 数据路径和 HOME 的守门在 TempCase 里（每个测试都有）；这里只换账号池
        # 默认为不联网的假的，要测它的用例自己再换
        for target, name, value in ((server, "POOL_STATE", None),
                                    (server, "POOL", IdlePool())):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.pool = server.POOL

        env = mock.patch.dict(os.environ, {"KIROCREW_PROXY_SECRET": self.SECRET})
        env.start()
        self.addCleanup(env.stop)
        proxy_guard.reset_replays()

        self.srv = server.make_server(port=0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def request(self, method, path, body=b"", headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body=body or None, headers=headers or {})
            resp = conn.getresponse()
            return resp.status, resp.read()
        finally:
            conn.close()

    def signed(self, method, path, body=b"", **kw):
        sig, nonce = sign(self.SECRET, method, path, body, **kw)
        return {"X-KiroCrew-Proxy-V2": sig, "X-KiroCrew-Proxy-Nonce": nonce}

    def post(self, path, payload):
        body = json.dumps(payload).encode("utf-8")
        headers = self.signed("POST", path, body)
        headers["Content-Type"] = "application/json"
        status, raw = self.request("POST", path, body, headers)
        return status, json.loads(raw or b"{}")

