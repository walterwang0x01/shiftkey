"""池服务数据层：SQLite（WAL）建表、账号令牌加密存取、租约占名额。

连接是自动提交模式（isolation_level=None）；要多条语句一起成功用 tx(conn)。
一个线程一条连接，不共享。时间一律由调用方传入（epoch 秒），本模块不读时钟。
"""
from __future__ import annotations

import contextlib
import json
import time
import sqlite3

from . import crypto

SCHEMA_VERSION = 1
DEFAULT_MAX_USERS = 3

ACCOUNT_STATUSES = ("available", "relogin", "disabled")   # 可借、需重新登录、停用
PERSON_STATUSES = ("active", "disabled")                  # 在职、停用
ROLES = ("admin", "viewer", "user")                       # 管理员、查看者、普通

_SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
  id TEXT PRIMARY KEY,                    -- 账号指纹
  alias TEXT NOT NULL,                    -- 只存别名，不存邮箱
  tags TEXT NOT NULL DEFAULT '[]',        -- JSON 数组
  token_cipher BLOB NOT NULL,             -- 令牌密文，绝不存明文
  status TEXT NOT NULL DEFAULT 'available'
    CHECK (status IN ('available','relogin','disabled')),
  used REAL NOT NULL DEFAULT 0,
  quota_limit REAL NOT NULL DEFAULT 0,
  overage REAL NOT NULL DEFAULT 0,
  reset_day TEXT,
  read_at REAL,                           -- 额度读数时间
  last_lease_at REAL,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS people (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  feishu_id TEXT UNIQUE,
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','disabled')),
  role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('admin','viewer','user')),
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS devices (
  id TEXT PRIMARY KEY,
  person_id TEXT NOT NULL REFERENCES people(id),
  name TEXT NOT NULL DEFAULT '',
  os TEXT NOT NULL DEFAULT '',
  token_hash TEXT NOT NULL UNIQUE,        -- 设备令牌只存哈希
  revoked INTEGER NOT NULL DEFAULT 0,
  last_renew_at REAL,
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS leases (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  account_id TEXT NOT NULL REFERENCES accounts(id),
  person_id TEXT NOT NULL REFERENCES people(id),
  expires_at REAL NOT NULL,
  created_at REAL NOT NULL,
  revoked_at REAL                         -- 非空表示已撤销
);
CREATE INDEX IF NOT EXISTS idx_leases_account ON leases(account_id, revoked_at, expires_at);
CREATE INDEX IF NOT EXISTS idx_leases_person ON leases(person_id, revoked_at, expires_at);
CREATE TABLE IF NOT EXISTS lease_devices (
  lease_id INTEGER NOT NULL REFERENCES leases(id),
  device_id TEXT NOT NULL REFERENCES devices(id),
  PRIMARY KEY (lease_id, device_id)
);
CREATE TABLE IF NOT EXISTS usage (
  report_id TEXT PRIMARY KEY,             -- 上报包 id，重复上报靠它去重
  period_start REAL NOT NULL,
  period_end REAL NOT NULL,
  person_id TEXT NOT NULL,
  device_id TEXT NOT NULL,
  account_id TEXT NOT NULL,
  credit REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_account ON usage(account_id, period_end);
CREATE TABLE IF NOT EXISTS recon (
  day TEXT NOT NULL,
  account_id TEXT NOT NULL,
  account_delta REAL NOT NULL,
  reported_sum REAL NOT NULL,
  diff REAL NOT NULL,
  PRIMARY KEY (day, account_id)
);
CREATE TABLE IF NOT EXISTS used_delta (   -- 设备读数带来的号已用增量，按 UTC 日累加；对账任务读它
  day TEXT NOT NULL,
  account_id TEXT NOT NULL,
  delta REAL NOT NULL,
  PRIMARY KEY (day, account_id)
);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts REAL NOT NULL,
  actor TEXT NOT NULL,
  action TEXT NOT NULL,
  target TEXT NOT NULL DEFAULT '',
  before TEXT,
  after TEXT
);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit(ts);
CREATE TABLE IF NOT EXISTS alerts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  type TEXT NOT NULL,
  target TEXT NOT NULL DEFAULT '',
  created_at REAL NOT NULL,
  sent INTEGER NOT NULL DEFAULT 0,
  handled INTEGER NOT NULL DEFAULT 0
);
-- 以下三张是登录、配置用的辅助表（v8 第 4 节说「其余实现时补」）
CREATE TABLE IF NOT EXISTS config (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS device_auth (   -- 设备授权申请（T05 用）
  device_code_hash TEXT PRIMARY KEY,        -- 轮询码只存哈希
  user_code TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',   -- pending / confirming / approved / used / denied
  person_id TEXT,
  device_name TEXT NOT NULL DEFAULT '',
  device_os TEXT NOT NULL DEFAULT '',
  token_cipher BLOB,                        -- 批准后待取走的设备令牌（密文，取走即清空）
  confirm_hash TEXT,                        -- 设备端显示的 6 位确认码的哈希（设备授权用）
  confirm_tries INTEGER NOT NULL DEFAULT 0, -- 确认码已输错的次数
  created_at REAL NOT NULL,
  expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS web_sessions (   -- 网页登录会话（T05 用）
  token_hash TEXT PRIMARY KEY,
  person_id TEXT NOT NULL REFERENCES people(id),
  created_at REAL NOT NULL,
  expires_at REAL NOT NULL
);
"""


def connect(path: str) -> sqlite3.Connection:
    """打开一条连接（WAL、外键开、忙等 5 秒）。每个线程自己开一条。"""
    conn = sqlite3.connect(path, timeout=5.0, isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    """建全部表。可重复调用。"""
    conn.executescript(_SCHEMA)
    have = {r[1] for r in conn.execute("PRAGMA table_info(device_auth)")}
    for col, ddl in (("confirm_hash", "TEXT"), ("confirm_tries", "INTEGER NOT NULL DEFAULT 0")):
        if col not in have:         # 旧库补列
            conn.execute("ALTER TABLE device_auth ADD COLUMN %s %s" % (col, ddl))
    conn.execute("PRAGMA user_version=%d" % SCHEMA_VERSION)


@contextlib.contextmanager
def tx(conn: sqlite3.Connection):
    """一组语句同成同败。BEGIN IMMEDIATE 先拿写锁，避免读后写的快照冲突。"""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


# ---------- 账号 ----------

def _aad(account_id: str) -> bytes:
    return ("account:" + account_id).encode("utf-8")


def upsert_account(conn, key: bytes, account_id: str, alias: str, token: str, *, now: float,
                   tags=None) -> bool:
    """入池或更新令牌。令牌加密后才落库。返回 True 表示新增，False 表示更新。

    更新时：换令牌，状态回到可借；已有的用量读数、标签（tags 为 None 时）保持不变。"""
    cipher = crypto.encrypt(key, token, _aad(account_id))
    exists = conn.execute("SELECT 1 FROM accounts WHERE id=?", (account_id,)).fetchone()
    if exists:
        if tags is None:
            conn.execute("UPDATE accounts SET alias=?, token_cipher=?, status='available', updated_at=? "
                         "WHERE id=?", (alias, cipher, now, account_id))
        else:
            conn.execute("UPDATE accounts SET alias=?, token_cipher=?, status='available', tags=?, "
                         "updated_at=? WHERE id=?",
                         (alias, cipher, json.dumps(list(tags), ensure_ascii=False), now, account_id))
        return False
    conn.execute("INSERT INTO accounts(id, alias, tags, token_cipher, created_at, updated_at) "
                 "VALUES (?,?,?,?,?,?)",
                 (account_id, alias, json.dumps(list(tags or []), ensure_ascii=False), cipher, now, now))
    return True


def read_account_token(conn, key: bytes, account_id: str) -> str:
    """解密取令牌。账号不存在抛 KeyError，密文被动过抛 crypto.DecryptError。"""
    row = conn.execute("SELECT token_cipher FROM accounts WHERE id=?", (account_id,)).fetchone()
    if row is None:
        raise KeyError(account_id)
    return crypto.decrypt(key, row[0], _aad(account_id)).decode("utf-8")


def set_account_status(conn, account_id: str, status: str, *, now: float) -> bool:
    if status not in ACCOUNT_STATUSES:
        raise ValueError("bad account status: %s" % status)
    cur = conn.execute("UPDATE accounts SET status=?, updated_at=? WHERE id=?", (status, now, account_id))
    return cur.rowcount == 1


def update_account_usage(conn, account_id: str, *, used: float, quota_limit: float, overage: float,
                         reset_day: str | None, read_at: float) -> bool:
    cur = conn.execute("UPDATE accounts SET used=?, quota_limit=?, overage=?, reset_day=?, read_at=? "
                       "WHERE id=?", (used, quota_limit, overage, reset_day, read_at, account_id))
    return cur.rowcount == 1


def add_used_delta(conn, account_id: str, prev_used: float, used: float, now: float) -> None:
    """记一次设备读数的已用增量（读数变小说明月初重置，增量取新读数）。"""
    delta = used - prev_used if used >= prev_used else used
    if delta <= 0:
        return
    day = time.strftime("%Y-%m-%d", time.gmtime(now))
    conn.execute("INSERT INTO used_delta(day, account_id, delta) VALUES (?,?,?) "
                 "ON CONFLICT(day, account_id) DO UPDATE SET delta = delta + excluded.delta",
                 (day, account_id, delta))


# ---------- 人员、设备 ----------

def add_person(conn, person_id: str, name: str, *, now: float, feishu_id: str | None = None,
               role: str = "user", status: str = "active") -> None:
    conn.execute("INSERT INTO people(id, name, feishu_id, status, role, created_at) VALUES (?,?,?,?,?,?)",
                 (person_id, name, feishu_id, status, role, now))


def add_device(conn, device_id: str, person_id: str, token: str, *, now: float,
               name: str = "", os_name: str = "") -> None:
    """登记设备。库里只存令牌的哈希。"""
    conn.execute("INSERT INTO devices(id, person_id, name, os, token_hash, created_at) VALUES (?,?,?,?,?,?)",
                 (device_id, person_id, name, os_name, crypto.hash_token(token), now))


def find_device_by_token(conn, token: str):
    """用令牌找设备。返回 dict（id、person_id、revoked、person_status、role）或 None。"""
    row = conn.execute(
        "SELECT d.id, d.person_id, d.revoked, p.status, p.role FROM devices d "
        "JOIN people p ON p.id = d.person_id WHERE d.token_hash=?", (crypto.hash_token(token),)).fetchone()
    if row is None:
        return None
    return {"id": row[0], "person_id": row[1], "revoked": bool(row[2]),
            "person_status": row[3], "role": row[4]}


# ---------- 租约 ----------

def active_lease_count(conn, account_id: str, *, now: float) -> int:
    """某号当前有效租约数：没撤销且没到期。"""
    return conn.execute("SELECT COUNT(*) FROM leases WHERE account_id=? AND revoked_at IS NULL "
                        "AND expires_at > ?", (account_id, now)).fetchone()[0]


def get_active_lease(conn, account_id: str, person_id: str, *, now: float) -> int | None:
    row = conn.execute("SELECT id FROM leases WHERE account_id=? AND person_id=? AND revoked_at IS NULL "
                       "AND expires_at > ? ORDER BY id LIMIT 1", (account_id, person_id, now)).fetchone()
    return row[0] if row else None


# 占名额：一条带条件的 INSERT。条件在同一条语句里判断，SQLite 对写语句整体加写锁，
# 所以「数一数再插入」不会被别的连接插进来。不要拆成先查后插。
_CLAIM_SQL = """
INSERT INTO leases(account_id, person_id, expires_at, created_at)
SELECT ?1, ?2, ?3, ?4
WHERE EXISTS (SELECT 1 FROM accounts WHERE id = ?1 AND status = 'available')
  AND NOT EXISTS (SELECT 1 FROM leases WHERE account_id = ?1 AND person_id = ?2
                  AND revoked_at IS NULL AND expires_at > ?4)
  AND (SELECT COUNT(*) FROM leases WHERE account_id = ?1
       AND revoked_at IS NULL AND expires_at > ?4) < ?5
"""


def claim_lease(conn, account_id: str, person_id: str, *, now: float, ttl: float,
                max_users: int = DEFAULT_MAX_USERS) -> int | None:
    """借号。返回租约 id，或 None（号不可借，或名额已满）。

    同一个人在同一个号上已有有效租约时，不新建，直接返回那条的 id（一人多台设备只占 1 个名额）。"""
    cur = conn.execute(_CLAIM_SQL, (account_id, person_id, now + ttl, now, int(max_users)))
    if cur.rowcount == 1:
        conn.execute("UPDATE accounts SET last_lease_at=? WHERE id=?", (now, account_id))
        return cur.lastrowid
    return get_active_lease(conn, account_id, person_id, now=now)


def renew_lease(conn, lease_id: int, *, now: float, ttl: float) -> bool:
    """续租。已撤销或已过期的不能续（返回 False）。"""
    cur = conn.execute("UPDATE leases SET expires_at=? WHERE id=? AND revoked_at IS NULL AND expires_at > ?",
                       (now + ttl, lease_id, now))
    return cur.rowcount == 1


def revoke_lease(conn, lease_id: int, *, now: float) -> bool:
    cur = conn.execute("UPDATE leases SET revoked_at=? WHERE id=? AND revoked_at IS NULL", (now, lease_id))
    return cur.rowcount == 1


def revoke_leases_of_account(conn, account_id: str, *, now: float) -> int:
    """收回某号的全部有效租约，返回条数。"""
    return conn.execute("UPDATE leases SET revoked_at=? WHERE account_id=? AND revoked_at IS NULL",
                        (now, account_id)).rowcount


def revoke_leases_of_person(conn, person_id: str, *, now: float) -> int:
    """收回某人的全部有效租约，返回条数。"""
    return conn.execute("UPDATE leases SET revoked_at=? WHERE person_id=? AND revoked_at IS NULL",
                        (now, person_id)).rowcount


def link_lease_device(conn, lease_id: int, device_id: str) -> None:
    conn.execute("INSERT OR IGNORE INTO lease_devices(lease_id, device_id) VALUES (?,?)", (lease_id, device_id))
