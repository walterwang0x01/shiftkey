"""服务端（poolsvc）测试公用件。后面所有服务端测试 import 它。

用法：
    import _poolsvc_support as S      # 必须第一个 import，它会把仓库根加进 sys.path
    from poolsvc import db, crypto, audit

    class MyTest(S.PoolCase):
        def test_x(self):
            conn = self.conn                   # 本测试线程的连接，库已建好
            self.clock.advance(60)             # 假时钟前进 60 秒
            db.add_person(conn, "p1", "甲", now=self.clock.now())

公开接口：
    ROOT                  仓库根路径
    FakeClock(start=1_700_000_000.0)   .now() / .advance(秒) / .set(秒)
    make_tmp_dir()        临时目录，进程结束自动删
    make_key_file(dir)    在 dir 里生成 0600 密钥文件，返回 (路径, 密钥字节)
    open_db(path)         新开一条连接（线程里用：每个线程自己开）
    PoolCase              unittest.TestCase 子类，setUp 给出：
        self.tmp 临时目录 / self.db_path 库文件路径 / self.key_path, self.key 密钥
        self.clock 假时钟 / self.conn 已建表的连接（tearDown 自动关）
        self.new_conn() 再开一条连接（自动关）
        self.db_bytes() 库文件及 -wal/-shm 的全部字节拼起来（查明文用）

服务端代码不碰真钥匙串、真 Kiro；这里先 import _support 是为了沿用它对 HOME、
钥匙串的整进程防护。
"""
from __future__ import annotations

import atexit
import glob
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import _support  # noqa: E402,F401  进程级 HOME 改向和钥匙串防护

from poolsvc import crypto, db, kiro_login, scheduler  # noqa: E402


def _no_network(url, headers, body, timeout=15):
    """整进程防护：服务端测试绝不连真 AWS / Kiro。要联网行为的测试自己在 app.services 放替身（oidc_post、kiro_login_post）。"""
    raise AssertionError("test tried a real HTTP call to " + str(url).split("/")[2])


_real_http_post = kiro_login.http_post
kiro_login.http_post = _no_network
from poolsvc import short_token as _short_token  # noqa: E402
for _fn in (kiro_login.start, kiro_login.poll, kiro_login.profiles_and_usage, _short_token.refresh):
    _fn.__defaults__ = tuple(_no_network if d is _real_http_post else d for d in (_fn.__defaults__ or ()))

_TMP_DIRS: list[str] = []


def _cleanup():
    for d in _TMP_DIRS:
        shutil.rmtree(d, True)


atexit.register(_cleanup)


class FakeClock:
    """假时钟：测试里所有「现在」都从它取，再作为 now= 传给 poolsvc 函数。"""

    def __init__(self, start: float = 1_700_000_000.0):
        self._t = float(start)

    def now(self) -> float:
        return self._t

    def advance(self, seconds: float) -> float:
        self._t += seconds
        return self._t

    def set(self, t: float) -> None:
        self._t = float(t)


def make_tmp_dir() -> str:
    d = tempfile.mkdtemp(prefix="poolsvc-test-")
    _TMP_DIRS.append(d)
    return d


def make_key_file(directory: str) -> tuple[str, bytes]:
    path = os.path.join(directory, "pool.key")
    crypto.generate_key_file(path)
    return path, crypto.load_key(path)


def open_db(path: str):
    return db.connect(path)


def claim_lease(conn, account_id: str, person_id: str, *, now: float, ttl: float, max_users: int = 3):
    """测试造数据用：给某人在某号上占一个租约，不看宽限期；这个人已有有效租约就返回那条。
    占名额的 SQL 和服务实际用的是同一条（scheduler._claim）。"""
    lid = scheduler._claim(conn, account_id, person_id,
                           {"lease_ttl_secs": ttl, "pool_max_users": max_users, "lease_grace_secs": 0}, now=now)
    return lid if lid is not None else db.get_active_lease(conn, account_id, person_id, now=now)


def full_cred(tag, secret="REFRESH-", expires_at=4_000_000_000, version=1):
    """入池时存进库的完整令牌包（页面登录和 sk pool push 出来的真格式）：访问令牌 ACCESS-<tag>，
    长期令牌 <secret><tag>，过期时间默认在 2096 年（不被刷新任务、借号的过期检查碰到）。"""
    from poolsvc import kiro_login
    sess = {"region": "us-east-1", "start_url": "https://example.awsapps.com/start", "client_id": "CID",
            "client_secret": "CSEC", "client_secret_expires_at": 4_100_000_000}
    profile = {"email": "%s@example.com" % tag, "name": "P", "arn": "arn:aws:codewhisperer:us-east-1:123456789012:profile/ABCDEF"}
    tokens = {"access_token": "ACCESS-" + tag, "refresh_token": secret + tag, "expires_at": expires_at}
    cred = kiro_login.credential_of(tag, kiro_login.build_files(sess, tokens, profile))
    return dict(cred, version=version)


def token_of(cred):
    """令牌包里 token.hex 的令牌 JSON（给测试看设备拿到的是什么）。"""
    import base64
    import json
    files = json.loads(base64.b64decode(cred["data_b64"]))["accounts"]
    return json.loads(bytes.fromhex(base64.b64decode(next(iter(files.values()))["token.hex"]).decode()))


class PoolCase(unittest.TestCase):
    def setUp(self):
        self.tmp = make_tmp_dir()
        self.db_path = os.path.join(self.tmp, "pool.db")
        self.key_path, self.key = make_key_file(self.tmp)
        self.clock = FakeClock()
        self._conns = []
        self.conn = self.new_conn()
        db.init_db(self.conn)

    def tearDown(self):
        for c in self._conns:
            try:
                c.close()
            except Exception:
                pass
        shutil.rmtree(self.tmp, True)

    def new_conn(self):
        c = open_db(self.db_path)
        self._conns.append(c)
        return c

    def db_bytes(self) -> bytes:
        out = b""
        for p in sorted(glob.glob(self.db_path + "*")):
            with open(p, "rb") as f:
                out += f.read()
        return out
