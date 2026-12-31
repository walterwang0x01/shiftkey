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

SCHEMA_VERSION = 2
NO_REGION = ""      # 区域未读到：老客户端、老数据。页面写「区域未读到」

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
  read_at REAL,                           -- 额度读数时间（v1 的账号级读数；v2 起读数在 account_slots）
  last_lease_at REAL,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL,
  allow_overage INTEGER NOT NULL DEFAULT 0,  -- 管理员单独打开：该号可借进付费超额（只改号池借出规则）
  overage_set_at REAL                        -- 打开的时间；之后槽的重置日一过就自动关回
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
  created_at REAL NOT NULL,
  revoked_at REAL,                        -- 吊销时间；老数据没记过，为空
  revoked_by TEXT,                        -- 吊销人（人员 id，或 system:xxx）
  deleted_at REAL,                        -- 软删除：只在已吊销设备上设；列表不再显示，行和用量、租约引用都留着
  deleted_by TEXT
);
CREATE TABLE IF NOT EXISTS leases (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  account_id TEXT NOT NULL REFERENCES accounts(id),
  person_id TEXT NOT NULL REFERENCES people(id),
  expires_at REAL NOT NULL,
  created_at REAL NOT NULL,
  revoked_at REAL,                        -- 非空表示已撤销
  region TEXT NOT NULL DEFAULT '',        -- 设备借号时所在区域；空 = 区域未读到
  device_id TEXT,                         -- 一台设备一条租约；空 = v1 老租约（没挂设备）
  end_reason TEXT                         -- 怎么结束的：released/switched/revoked/install_failed/expired；老数据和没结束的为空
);
-- 新列上的索引在 _migrate 补列之后建（老库这时还没有这些列）
CREATE INDEX IF NOT EXISTS idx_leases_account ON leases(account_id, revoked_at, expires_at);
CREATE INDEX IF NOT EXISTS idx_leases_person ON leases(person_id, revoked_at, expires_at);
CREATE TABLE IF NOT EXISTS lease_devices (   -- v1 的「一条租约挂多台设备」，v2 升级时拆进 leases.device_id 后不再写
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
  credit REAL NOT NULL,
  region TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_usage_account ON usage(account_id, period_end);
CREATE TABLE IF NOT EXISTS recon (
  day TEXT NOT NULL,
  account_id TEXT NOT NULL,
  account_delta REAL NOT NULL,
  reported_sum REAL NOT NULL,
  diff REAL NOT NULL,
  region TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (day, account_id, region)
);
CREATE TABLE IF NOT EXISTS used_delta (   -- 设备读数带来的槽已用增量，按 UTC 日累加；对账任务读它
  day TEXT NOT NULL,
  account_id TEXT NOT NULL,
  delta REAL NOT NULL,
  region TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (day, account_id, region)
);
CREATE TABLE IF NOT EXISTS account_slots (  -- 额度按「账号 + 区域」记，一行一个槽
  account_id TEXT NOT NULL REFERENCES accounts(id),
  region TEXT NOT NULL,                     -- 空 = 区域未读到（老客户端、v1 老数据）
  used REAL NOT NULL DEFAULT 0,             -- 含超额
  quota_limit REAL NOT NULL DEFAULT 0,      -- <= 0 表示上限未知
  overage REAL NOT NULL DEFAULT 0,
  reset_day TEXT,
  read_at REAL,
  read_source TEXT,                         -- 读数来源：job = 号池定时读；空 = 设备上报或入池带的
  profile_arn TEXT,                         -- 这个区域的 Kiro 配置 ARN（号池读额度时记）；空 = 不知道
  profile_name TEXT,                        -- 配置名；空 = 不知道
  models_json TEXT,                         -- 这个区域能用的模型 ID（JSON 数组，号池读额度时顺手探测）；空 = 还没探测到
  models_at REAL,                           -- 模型列表的探测时刻
  PRIMARY KEY (account_id, region)
);
CREATE TABLE IF NOT EXISTS region_blocks (  -- 设备报「这个号在这个区域没有 Kiro 配置」：封这个（号, 区域）；该区域有读数时清除
  account_id TEXT NOT NULL REFERENCES accounts(id),
  region TEXT NOT NULL,
  at REAL NOT NULL,
  PRIMARY KEY (account_id, region)
);
CREATE TABLE IF NOT EXISTS slot_daily (     -- 号池定时读额度时每天记一份每个槽的已用快照（北京日，当天最后一次读数）；报告页用量趋势读它
  day TEXT NOT NULL,                        -- 北京时间 YYYY-MM-DD
  account_id TEXT NOT NULL,                 -- 不设外键、删号不删：删掉的号当月用过的量仍算在月报里
  region TEXT NOT NULL,
  used REAL NOT NULL,
  read_at REAL NOT NULL,
  first_used REAL,                          -- 当天第一次读数；老行为空（槽第一天的用量 = used - first_used，为空就当只有基线）
  PRIMARY KEY (day, account_id, region)
);
CREATE TABLE IF NOT EXISTS handoffs (       -- 一起换号：同一个号上的设备换号时先试这个目标号（只是偏好，不占位）
  account_id TEXT PRIMARY KEY,
  target_account TEXT NOT NULL,
  expires_at REAL NOT NULL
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
  handled INTEGER NOT NULL DEFAULT 0,
  handled_at REAL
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
  confirm_cookie_hash TEXT,                 -- 飞书回调时发给本人浏览器的 Cookie 的哈希（确认时必须带）
  created_at REAL NOT NULL,
  expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS web_sessions (   -- 网页登录会话（T05 用）
  token_hash TEXT PRIMARY KEY,
  person_id TEXT NOT NULL REFERENCES people(id),
  created_at REAL NOT NULL,
  expires_at REAL NOT NULL
);
-- Key 账号池（默认关闭，独立于旧 accounts/leases；init_db 每次启动都会 executescript _SCHEMA）
CREATE TABLE IF NOT EXISTS key_accounts (
  id TEXT PRIMARY KEY,
  alias TEXT NOT NULL,
  key_cipher BLOB NOT NULL,
  key_fp TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'available'
    CHECK (status IN ('available','paused','exhausted','revoked','disabled')),
  used REAL NOT NULL DEFAULT 0,
  quota_limit REAL NOT NULL DEFAULT 0,
  reset_day TEXT NOT NULL DEFAULT '',
  period TEXT NOT NULL DEFAULT '',
  read_source TEXT NOT NULL DEFAULT '',
  read_at REAL,
  calibrated_at REAL,
  cooldown_until REAL NOT NULL DEFAULT 0,
  quota_fail_count INTEGER NOT NULL DEFAULT 0,
  overage_off_by TEXT NOT NULL DEFAULT '',
  overage_off_at REAL,
  models_json TEXT,
  models_updated_at REAL,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_key_accounts_alias_live ON key_accounts(alias) WHERE status != 'disabled';
CREATE TABLE IF NOT EXISTS key_devices (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  token_hash TEXT NOT NULL,
  max_leases INTEGER NOT NULL DEFAULT 1,
  revoked INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL,
  revoked_at REAL,
  revoked_by TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_key_devices_token ON key_devices(token_hash);
CREATE TABLE IF NOT EXISTS key_leases (
  id TEXT PRIMARY KEY,
  key_id TEXT NOT NULL,
  device_id TEXT NOT NULL,
  holder TEXT NOT NULL DEFAULT '',
  session_id TEXT NOT NULL DEFAULT '',
  run_id TEXT NOT NULL DEFAULT '',
  node_id TEXT NOT NULL DEFAULT '',
  model TEXT NOT NULL DEFAULT '',
  created_at REAL NOT NULL,
  expires_at REAL NOT NULL,
  released_at REAL,
  end_reason TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_key_leases_active ON key_leases(key_id) WHERE released_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_key_leases_device_active ON key_leases(device_id, released_at);
CREATE INDEX IF NOT EXISTS idx_key_leases_session ON key_leases(session_id, released_at);
CREATE TABLE IF NOT EXISTS key_usage (
  lease_id TEXT PRIMARY KEY,
  key_id TEXT NOT NULL,
  credits REAL NOT NULL DEFAULT 0,
  trusted INTEGER NOT NULL DEFAULT 0,
  at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_key_usage_key_at ON key_usage(key_id, at);
CREATE TABLE IF NOT EXISTS key_egress_ips (   -- 每把 Key 见过的出口 IP（租约请求来源），用于 IP 异常告警
  key_id TEXT NOT NULL,
  ip TEXT NOT NULL,
  first_at REAL NOT NULL,
  last_at REAL NOT NULL,
  leases INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY (key_id, ip)
);
CREATE INDEX IF NOT EXISTS idx_key_egress_last ON key_egress_ips(key_id, last_at);
-- 以下三张是设备令牌模式用的（poolsvc/device_login.py、device_tokens.py）
CREATE TABLE IF NOT EXISTS device_logins (   -- 管理员让某台设备在本机登录一个号的待办
  id TEXT PRIMARY KEY,                  -- "dl_" + 24 位十六进制
  device_id TEXT NOT NULL,
  account_id TEXT,                      -- 选的号；NULL = 新号
  result_account_id TEXT,               -- 设备 authorized 时报的、号池核过的账号编号
  start_url TEXT NOT NULL,
  region TEXT NOT NULL,
  created_by TEXT NOT NULL,             -- 发起的管理员 person_id
  session_hash TEXT NOT NULL,           -- 发起会话令牌的哈希；只有这个会话看得到网址和码
  status TEXT NOT NULL,                 -- queued/waiting/authorized/success/denied/expired/failed/cancelled
  url TEXT, code TEXT, code_expires_at REAL,
  reason TEXT NOT NULL DEFAULT '',      -- 失败原因一句话，已抹邮箱和像令牌的串
  created_at REAL NOT NULL, claimed_at REAL, authorized_at REAL, finished_at REAL,
  cancelled_by TEXT,
  result_lease_id INTEGER               -- 成功时接管的租约编号；没接管为 NULL
);
CREATE INDEX IF NOT EXISTS idx_dl_created ON device_logins(created_at);
CREATE TABLE IF NOT EXISTS full_grants (    -- 完整令牌包持有记录：号池给过哪些设备这个号的完整包
  account_id TEXT NOT NULL,
  device_id TEXT NOT NULL,
  first_at REAL NOT NULL,
  last_at REAL NOT NULL,
  version INTEGER NOT NULL,                 -- 号池最后一次给这台设备（或它回传被接受）的包版本
  held INTEGER NOT NULL DEFAULT 1,          -- 1 = 号池最后发给它的是完整包；0 = 已换成短期包
  resend_n INTEGER NOT NULL DEFAULT 0,      -- 报失效时因版本落后连续重发的次数（到上限就按设备失败处理）
  PRIMARY KEY (account_id, device_id)
);
CREATE TABLE IF NOT EXISTS device_fail_reports (   -- 设备令牌模式下各设备报登录失效（一台设备只留最近一次）
  account_id TEXT NOT NULL,
  device_id TEXT NOT NULL,
  at REAL NOT NULL,
  PRIMARY KEY (account_id, device_id)
);
CREATE TABLE IF NOT EXISTS device_relogin_marks (  -- 设备令牌模式下多台设备报失效标的「需重新登录」：标记时库里的包版本
  account_id TEXT PRIMARY KEY,
  version INTEGER NOT NULL,
  at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS device_recoveries (    -- 设备令牌模式下回传把计数标的「需重新登录」自动恢复的时刻（冷却期用）
  account_id TEXT PRIMARY KEY,
  at REAL NOT NULL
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
    """建全部表并把老库升级到 SCHEMA_VERSION。可重复调用。
    老库（user_version 小于当前且已有表）升级前先用 VACUUM INTO 在库文件旁边备份一份。"""
    old = conn.execute("PRAGMA user_version").fetchone()[0]
    had_tables = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='accounts'").fetchone()
    if had_tables and old < SCHEMA_VERSION:
        _backup(conn, old)
    conn.executescript(_SCHEMA)
    _migrate(conn, old if had_tables else SCHEMA_VERSION)
    conn.execute("PRAGMA user_version=%d" % SCHEMA_VERSION)


def _backup(conn, old_version: int) -> str | None:
    """升级前备份：<库文件>.v<老版本>-backup[.n]。内存库不备份。返回备份路径。"""
    import os
    path = next((r[2] for r in conn.execute("PRAGMA database_list") if r[1] == "main"), "")
    if not path:
        return None
    dest, n = "%s.v%d-backup" % (path, old_version), 0
    while os.path.exists(dest):
        n += 1
        dest = "%s.v%d-backup.%d" % (path, old_version, n)
    conn.execute("VACUUM INTO ?", (dest,))
    os.chmod(dest, 0o600)        # 备份里有加密令牌包和人员表，权限不能比库宽（VACUUM INTO 的权限跟 umask）
    return dest


def _cols(conn, table: str) -> set:
    return {r[1] for r in conn.execute("PRAGMA table_info(%s)" % table)}


def _add_col(conn, table: str, col: str, ddl: str) -> None:
    """老库补列：先查 table_info，没有才 ALTER。"""
    if col not in _cols(conn, table):
        conn.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, col, ddl))


def _rebuild_with_region(conn, table: str, create_sql: str, cols: str) -> None:
    """主键要加 region：SQLite 改不了主键，建新表、拷数据（region 记空）、删旧表、改名，同一事务。"""
    if "region" in _cols(conn, table):
        return
    with tx(conn):
        conn.execute(create_sql.replace("CREATE TABLE IF NOT EXISTS %s " % table,
                                        "CREATE TABLE %s_v2 " % table, 1))
        conn.execute("INSERT INTO %s_v2(%s, region) SELECT %s, '' FROM %s" % (table, cols, cols, table))
        conn.execute("DROP TABLE %s" % table)
        conn.execute("ALTER TABLE %s_v2 RENAME TO %s" % (table, table))


def _table_sql(table: str) -> str:
    start = _SCHEMA.index("CREATE TABLE IF NOT EXISTS %s " % table)
    return _SCHEMA[start:_SCHEMA.index(");", start) + 2]


def _migrate(conn, old: int) -> None:
    """每一步都可重复执行；新列先补，索引最后建。old 是升级前的 user_version（新库传当前版本）。"""
    have = _cols(conn, "device_auth")
    for col, ddl in (("confirm_hash", "TEXT"), ("confirm_tries", "INTEGER NOT NULL DEFAULT 0"),
                     ("confirm_cookie_hash", "TEXT")):
        if col not in have:
            conn.execute("ALTER TABLE device_auth ADD COLUMN %s %s" % (col, ddl))
    _add_col(conn, "leases", "region", "TEXT NOT NULL DEFAULT ''")
    _add_col(conn, "usage", "region", "TEXT NOT NULL DEFAULT ''")
    _add_col(conn, "leases", "device_id", "TEXT")
    _add_col(conn, "leases", "end_reason", "TEXT")
    _add_col(conn, "leases", "home_region", "TEXT NOT NULL DEFAULT ''")      # 跨区域借出时设备自己的区域；空 = 和 region 相同
    for col, ddl in (("revoked_at", "REAL"), ("revoked_by", "TEXT"), ("deleted_at", "REAL"), ("deleted_by", "TEXT")):
        _add_col(conn, "devices", col, ddl)
    _add_col(conn, "accounts", "allow_overage", "INTEGER NOT NULL DEFAULT 0")
    _add_col(conn, "accounts", "overage_set_at", "REAL")
    _add_col(conn, "account_slots", "read_source", "TEXT")
    _add_col(conn, "account_slots", "profile_arn", "TEXT")       # 按租约区域发令牌包时换进去的配置；空 = 不知道
    _add_col(conn, "account_slots", "profile_name", "TEXT")
    _add_col(conn, "account_slots", "models_json", "TEXT")      # 区域可用模型 ID（JSON 数组）；空 = 还没探测到
    _add_col(conn, "account_slots", "models_at", "REAL")        # 模型列表探测时刻
    _add_col(conn, "slot_daily", "first_used", "REAL")
    _add_col(conn, "accounts", "token_expires_at", "REAL")      # 访问令牌过期时刻（短期令牌，挑号时用）；未知为空
    _add_col(conn, "devices", "install_fail_count", "INTEGER NOT NULL DEFAULT 0")   # 连续装号失败次数（relogin_guard）
    _add_col(conn, "devices", "install_fail_at", "REAL")                              # 最近一次装号失败的时刻
    _add_col(conn, "devices", "install_fail_reason", "TEXT NOT NULL DEFAULT ''")      # 原因（一句话，不含令牌、邮箱）
    _add_col(conn, "devices", "name_manual", "INTEGER NOT NULL DEFAULT 0")            # 1 = 管理员手动改过名，不再被主机名覆盖
    _add_col(conn, "devices", "client_build", "TEXT NOT NULL DEFAULT ''")             # 客户端程序版本（请求头 X-Client-Build）；老客户端不报，为空
    _add_col(conn, "devices", "client_pending_build", "TEXT NOT NULL DEFAULT ''")    # 磁盘上已换好、进程还没重启的版本（X-Client-Pending-Build）；空 = 没有
    _add_col(conn, "devices", "upgrade_fail_at", "REAL")                              # 最近一次客户端自动升级失败的时刻；成功后清空
    _add_col(conn, "devices", "upgrade_fail_reason", "TEXT NOT NULL DEFAULT ''")      # 失败原因（一句话）
    _add_col(conn, "devices", "usage_probe", "TEXT")                                  # 最近一次续租带来的 usage_probe（客户端读本机用量读到了什么，JSON）；老客户端不报，为空
    _add_col(conn, "devices", "usage_probe_at", "REAL")                               # 收到它的时刻
    _add_col(conn, "alerts", "handled_at", "REAL")                                     # 告警恢复/静默收尾的时刻
    _add_col(conn, "accounts", "recover_fail_n", "INTEGER NOT NULL DEFAULT 0")
    _add_col(conn, "accounts", "recover_fail_why", "TEXT NOT NULL DEFAULT ''")
    _add_col(conn, "accounts", "recover_fail_at", "REAL")
    _add_col(conn, "accounts", "dedicated", "INTEGER NOT NULL DEFAULT 0")   # 专用：只借给指定了这个号的设备
    _add_col(conn, "devices", "pin_account", "TEXT")                       # 管理员给这台设备指定的号；空 = 没指定
    _add_col(conn, "devices", "pin_mode", "TEXT")                          # prefer（优先）/ only（只借这个）
    _add_col(conn, "accounts", "token_mode", "TEXT")                       # 令牌模式覆盖值：NULL 跟随全局 / central / device
    _add_col(conn, "accounts", "origin_device", "TEXT")                    # 最近一次设备登录入池的设备
    _add_col(conn, "accounts", "origin_login", "TEXT")                     # 对应的 device_logins.id
    _add_col(conn, "devices", "client_caps", "TEXT NOT NULL DEFAULT ''")   # X-Client-Caps（逗号分隔）；只有 sk watch 发
    _add_col(conn, "devices", "seen_at", "REAL")                           # 最近一次带 X-Client-Caps 的借号/续租/换号
    _split_v1_leases(conn)
    _rebuild_with_region(conn, "used_delta", _table_sql("used_delta"), "day, account_id, delta")
    _rebuild_with_region(conn, "recon", _table_sql("recon"), "day, account_id, account_delta, reported_sum, diff")
    if old < 2:     # v1 的账号级读数变成「区域未读到」的槽
        conn.execute("INSERT INTO account_slots(account_id, region, used, quota_limit, overage, reset_day, "
                     "read_at) SELECT id, '', used, quota_limit, overage, reset_day, read_at FROM accounts a "
                     "WHERE NOT EXISTS (SELECT 1 FROM account_slots s WHERE s.account_id = a.id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_leases_slot ON leases(account_id, region, revoked_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_leases_device ON leases(device_id, revoked_at)")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_dl_device_active ON device_logins(device_id) "
                 "WHERE status IN ('queued','waiting','authorized')")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_dl_account_active ON device_logins(account_id) "
                 "WHERE account_id IS NOT NULL AND status IN ('queued','waiting','authorized')")


def _split_v1_leases(conn) -> None:
    """v1 一条租约挂多台设备 -> 一台设备一条。原租约号留给最近续租的那台（老客户端本地存的就是它），
    其余设备各建一条，到期、撤销时间照抄。拆完超过上限的不撤销，只是新借会被拦住。
    没挂设备的老租约不动（device_id 留空，到期自然消失）。"""
    rows = conn.execute("SELECT DISTINCT ld.lease_id FROM lease_devices ld JOIN leases l ON l.id = ld.lease_id "
                        "WHERE l.device_id IS NULL").fetchall()
    if not rows:
        return
    with tx(conn):
        for (lid,) in rows:
            devs = [r[0] for r in conn.execute(
                "SELECT ld.device_id FROM lease_devices ld LEFT JOIN devices d ON d.id = ld.device_id "
                "WHERE ld.lease_id=? ORDER BY d.last_renew_at IS NULL, d.last_renew_at DESC, ld.device_id",
                (lid,))]
            conn.execute("UPDATE leases SET device_id=? WHERE id=?", (devs[0], lid))
            for dev in devs[1:]:
                conn.execute("INSERT INTO leases(account_id, person_id, expires_at, created_at, revoked_at, "
                             "region, device_id) SELECT account_id, person_id, expires_at, created_at, revoked_at, "
                             "region, ? FROM leases WHERE id=?", (dev, lid))
            conn.execute("DELETE FROM lease_devices WHERE lease_id=?", (lid,))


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


def _expiry_of(token: str):
    """令牌包里访问令牌的过期时刻；认不出（不是 kiro-cli 令牌包）返回 None。"""
    from . import short_token       # 放在函数里：short_token 经 kiro_login 引用别的模块
    try:
        return short_token.access_expiry(json.loads(token))
    except (ValueError, TypeError, AttributeError):
        return None


# 号回到可借时清掉自动恢复的失败计数（jobs_token_refresh.recover_relogin 按它退避）
RECOVER_FAIL_CLEAR = "recover_fail_n=0, recover_fail_why='', recover_fail_at=NULL"


def upsert_account(conn, key: bytes, account_id: str, alias: str, token: str, *, now: float,
                   tags=None) -> bool:
    """入池或更新令牌。令牌加密后才落库。返回 True 表示新增，False 表示更新。

    更新时：换令牌，状态回到可借，自动恢复的失败计数清零；已有的用量读数、标签（tags 为 None 时）保持不变。"""
    cipher = crypto.encrypt(key, token, _aad(account_id))
    exists = conn.execute("SELECT 1 FROM accounts WHERE id=?", (account_id,)).fetchone()
    if exists:
        if tags is None:
            conn.execute("UPDATE accounts SET alias=?, token_cipher=?, status='available', updated_at=?, "
                         + RECOVER_FAIL_CLEAR + " WHERE id=?", (alias, cipher, now, account_id))
        else:
            conn.execute("UPDATE accounts SET alias=?, token_cipher=?, status='available', tags=?, "
                         "updated_at=?, " + RECOVER_FAIL_CLEAR + " WHERE id=?",
                         (alias, cipher, json.dumps(list(tags), ensure_ascii=False), now, account_id))
        conn.execute("UPDATE accounts SET token_expires_at=? WHERE id=?", (_expiry_of(token), account_id))
        return False
    conn.execute("INSERT INTO accounts(id, alias, tags, token_cipher, created_at, updated_at) "
                 "VALUES (?,?,?,?,?,?)",
                 (account_id, alias, json.dumps(list(tags or []), ensure_ascii=False), cipher, now, now))
    conn.execute("UPDATE accounts SET token_expires_at=? WHERE id=?", (_expiry_of(token), account_id))
    return True


class TokenWiped(crypto.DecryptError):
    """号已移出，令牌已从库里删掉（token_cipher 是空 blob）。要重新 push 才能再用。"""


def read_account_token(conn, key: bytes, account_id: str) -> str:
    """解密取令牌。账号不存在抛 KeyError，已移出（令牌已删）抛 TokenWiped，密文被动过抛 crypto.DecryptError。"""
    row = conn.execute("SELECT token_cipher FROM accounts WHERE id=?", (account_id,)).fetchone()
    if row is None:
        raise KeyError(account_id)
    if not row[0]:
        raise TokenWiped("account token was wiped on remove: %s" % account_id)
    return crypto.decrypt(key, row[0], _aad(account_id)).decode("utf-8")


def read_account_token_with_cipher(conn, key: bytes, account_id: str):
    """(令牌明文, 当时的密文)。刷新任务读完去联网，写回时用这份密文做比对，中途被改过（重新入池）就放弃写回。"""
    row = conn.execute("SELECT token_cipher FROM accounts WHERE id=?", (account_id,)).fetchone()
    if row is None:
        raise KeyError(account_id)
    if not row[0]:
        raise TokenWiped("account token was wiped on remove: %s" % account_id)
    return crypto.decrypt(key, row[0], _aad(account_id)).decode("utf-8"), bytes(row[0])


def write_account_token(conn, key: bytes, account_id: str, token: str, *, now: float,
                        expect_cipher: bytes | None = None) -> bool:
    """只换令牌密文（刷新访问令牌用）：状态、别名、标签不动。账号不存在返回 False。调用方负责事务。
    给了 expect_cipher 时只在库里密文还是它的时候才写（比对和写入同一条 UPDATE），否则返回 False。"""
    sql = "UPDATE accounts SET token_cipher=?, updated_at=?, token_expires_at=? WHERE id=? AND length(token_cipher) > 0"
    args = [crypto.encrypt(key, token, _aad(account_id)), now, _expiry_of(token), account_id]
    if expect_cipher is not None:
        sql += " AND token_cipher=?"
        args.append(expect_cipher)
    return conn.execute(sql, args).rowcount == 1


def wipe_account_token(conn, account_id: str, *, now: float) -> bool:
    """移出：令牌密文写成空 blob（列约束不改），状态置停用。调用方负责事务和收回租约。"""
    cur = conn.execute("UPDATE accounts SET token_cipher=?, status='disabled', updated_at=?, "
                       "token_expires_at=NULL WHERE id=?", (b"", now, account_id))
    return cur.rowcount == 1


PAUSED_SQL = "(a.status = 'disabled' AND length(a.token_cipher) > 0)"    # 暂停借出的号（别名 a）：停用但令牌还在
LIVE_TOKEN_SQL = "status IN ('available', 'disabled') AND length(token_cipher) > 0"   # 后台照常刷新令牌、读额度的号（可借 + 暂停）
REMOVED_SQL = "(a.status = 'disabled' AND length(a.token_cipher) = 0)"   # 已移出的号（别名 a）；account_removed 同一规则


def account_removed(conn, account_id: str) -> bool:
    """已移出：停用且令牌已删（wipe_account_token 的结果）。"""
    r = conn.execute("SELECT status, length(token_cipher) FROM accounts WHERE id=?", (account_id,)).fetchone()
    return r is not None and r[0] == "disabled" and not r[1]


def account_paused(conn, account_id: str) -> bool:
    """暂停借出：停用但令牌还在（移出会删令牌）。"""
    r = conn.execute("SELECT status, length(token_cipher) FROM accounts WHERE id=?", (account_id,)).fetchone()
    return r is not None and r[0] == "disabled" and bool(r[1])


def delete_account(conn, account_id: str) -> bool:
    """彻底删除：账号行和它的槽、租约、用量、对账、换号偏好、保留标记；审计不动。调用方负责事务和先查已移出。"""
    conn.execute("DELETE FROM lease_devices WHERE lease_id IN (SELECT id FROM leases WHERE account_id=?)", (account_id,))
    for table in ("leases", "usage", "recon", "used_delta", "account_slots", "region_blocks"):
        conn.execute("DELETE FROM %s WHERE account_id=?" % table, (account_id,))
    conn.execute("DELETE FROM handoffs WHERE account_id=? OR target_account=?", (account_id, account_id))
    conn.execute("DELETE FROM config WHERE key=?", ("review_until:" + account_id,))
    for table in ("full_grants", "device_fail_reports", "device_relogin_marks", "device_recoveries"):
        conn.execute("DELETE FROM %s WHERE account_id=?" % table, (account_id,))
    conn.execute("DELETE FROM device_logins WHERE account_id=? OR result_account_id=?", (account_id, account_id))
    return conn.execute("DELETE FROM accounts WHERE id=?", (account_id,)).rowcount == 1


def set_account_status(conn, account_id: str, status: str, *, now: float) -> bool:
    if status not in ACCOUNT_STATUSES:
        raise ValueError("bad account status: %s" % status)
    clear = ", " + RECOVER_FAIL_CLEAR if status == "available" else ""      # 回到可借：自动恢复的失败计数清零
    cur = conn.execute("UPDATE accounts SET status=?, updated_at=?" + clear + " WHERE id=?", (status, now, account_id))
    conn.execute("DELETE FROM device_relogin_marks WHERE account_id=?", (account_id,))     # 状态换了，旧标记作废
    return cur.rowcount == 1


def _slot_row(r) -> dict | None:
    if r is None:
        return None
    return {"account_id": r[0], "region": r[1], "used": r[2], "limit": r[3], "overage": r[4],
            "reset_day": r[5], "read_at": r[6], "models_json": r[7] if len(r) > 7 else None,
            "models_at": r[8] if len(r) > 8 else None}


_SLOT_COLS = "account_id, region, used, quota_limit, overage, reset_day, read_at"   # update_account_usage 的 INSERT 列（8 个占位符）
_SLOT_READ = _SLOT_COLS + ", models_json, models_at"                                  # 读槽时多带模型列表


def _clean_models_json(raw) -> list | None:
    """槽里的模型列表（JSON 数组 of 字符串）；坏数据当没有。"""
    if not raw:
        return None
    try:
        val = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(val, list):
        return None
    out = [m for m in val if isinstance(m, str) and 0 < len(m) <= 80]
    return out or None


def set_slot_models(conn, account_id: str, region: str, models, now: float) -> None:
    """记这个槽所在区域能用的模型 ID（槽要已存在；不存在就什么都不写）。"""
    out = [m for m in (models or []) if isinstance(m, str) and 0 < len(m) <= 80]
    conn.execute("UPDATE account_slots SET models_json=?, models_at=? WHERE account_id=? AND region=?",
                 (json.dumps(out[:200], ensure_ascii=False) if out else None, now, account_id, region))


def slots_of(conn, account_id: str) -> list:
    """某号的全部槽，有区域的在前（按区域名），「区域未读到」排最后。"""
    return [_slot_row(r) for r in conn.execute(
        "SELECT %s FROM account_slots WHERE account_id=? ORDER BY region = '', region" % _SLOT_READ,
        (account_id,))]


def slot_for(conn, account_id: str, region: str | None) -> dict | None:
    """规则用哪个槽的读数：有这个区域的槽用它；否则用「区域未读到」的槽（账号级老规则）；
    区域为空且号只有区域槽时，用已用最多的那个（保守）。都没有返回 None（读数缺失）。"""
    if region:
        r = conn.execute("SELECT %s FROM account_slots WHERE account_id=? AND region=?" % _SLOT_READ,
                         (account_id, region)).fetchone()
        if r is not None:
            return _slot_row(r)
    r = conn.execute("SELECT %s FROM account_slots WHERE account_id=? AND region=''" % _SLOT_READ,
                     (account_id,)).fetchone()
    if r is not None or region:
        return _slot_row(r)
    return _slot_row(conn.execute("SELECT %s FROM account_slots WHERE account_id=? ORDER BY used DESC LIMIT 1"
                                  % _SLOT_READ, (account_id,)).fetchone())


def update_account_usage(conn, account_id: str, *, used: float, quota_limit: float, overage: float,
                         reset_day: str | None, read_at: float, region: str | None = None,
                         source: str | None = None) -> bool:
    """写一个槽的读数。region 为空写「区域未读到」的槽。
    带区域的读数：写这个区域的槽，并删掉「区域未读到」的槽（不改名：那份读数不知道来自哪个区域）。
    调用方负责事务（两步要一起成功）。账号不存在返回 False。"""
    if conn.execute("SELECT 1 FROM accounts WHERE id=?", (account_id,)).fetchone() is None:
        return False
    region = region or NO_REGION
    conn.execute("INSERT INTO account_slots(%s, read_source) VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(account_id, region) "
                 "DO UPDATE SET used=excluded.used, "
                 "quota_limit=CASE WHEN excluded.quota_limit > 0 THEN excluded.quota_limit ELSE account_slots.quota_limit END, "
                 "overage=excluded.overage, "
                 "reset_day=excluded.reset_day, read_at=excluded.read_at, read_source=excluded.read_source" % _SLOT_COLS,
                 (account_id, region, used, quota_limit, overage, reset_day, read_at, source))
    if region != NO_REGION:
        conn.execute("DELETE FROM account_slots WHERE account_id=? AND region=''", (account_id,))
        conn.execute("DELETE FROM region_blocks WHERE account_id=? AND region=?", (account_id, region))     # 有读数了：解封
    return True


def set_slot_profile(conn, account_id: str, region: str, arn: str, name: str) -> None:
    """记这个槽所在区域的配置 ARN 和名字（槽要已存在；不存在就什么都不写）。"""
    conn.execute("UPDATE account_slots SET profile_arn=?, profile_name=? WHERE account_id=? AND region=?",
                 (arn, name, account_id, region))


def slot_profile(conn, account_id: str, region: str | None):
    """租约区域的槽记着的 (配置 ARN, 配置名)；区域为空、没有槽、没记过都返回 None。"""
    if not region:
        return None
    r = conn.execute("SELECT profile_arn, profile_name FROM account_slots WHERE account_id=? AND region=?",
                     (account_id, region)).fetchone()
    return (r[0], r[1] or "") if r and r[0] else None


def block_region(conn, account_id: str, region: str, now: float) -> bool:
    """封一个（号, 区域）。该号在这个区域确实没有格子才封（精确查，不走 slot_for 的回退）；返回是否写了封锁。"""
    if not region or any(s["region"] == region for s in slots_of(conn, account_id)):
        return False
    conn.execute("INSERT INTO region_blocks(account_id, region, at) VALUES (?,?,?) ON CONFLICT(account_id, region) "
                 "DO UPDATE SET at=excluded.at", (account_id, region, now))
    return True


def region_blocked(conn, account_id: str, region: str) -> bool:
    return bool(region) and conn.execute("SELECT 1 FROM region_blocks WHERE account_id=? AND region=?",
                                         (account_id, region)).fetchone() is not None


def record_slot_daily(conn, account_id: str, region: str, used: float, now: float) -> None:
    """记一个槽当天（北京时间）的已用快照；同一天再读就覆盖，留当天最后一次读数，同时记下当天第一次读数（first_used）。
    老行没有 first_used：第二次读时拿它原来的读数补上（比真正的第一次读数晚，用量会少算一点；老行只在升级当天有）。
    只给号池定时读额度调用。"""
    day = time.strftime("%Y-%m-%d", time.gmtime(now + 8 * 3600))
    conn.execute("INSERT INTO slot_daily(day, account_id, region, used, read_at, first_used) VALUES (?,?,?,?,?,?) "
                 "ON CONFLICT(day, account_id, region) DO UPDATE SET used=excluded.used, read_at=excluded.read_at, "
                 "first_used=COALESCE(slot_daily.first_used, slot_daily.used)",
                 (day, account_id, region or NO_REGION, used, now, used))


def add_used_delta(conn, account_id: str, prev_used: float, used: float, now: float, region: str = "") -> None:
    """记一次设备读数的槽已用增量（读数变小说明月初重置，增量取新读数）。"""
    delta = used - prev_used if used >= prev_used else used
    if delta <= 0:
        return
    day = time.strftime("%Y-%m-%d", time.gmtime(now))
    conn.execute("INSERT INTO used_delta(day, account_id, region, delta) VALUES (?,?,?,?) "
                 "ON CONFLICT(day, account_id, region) DO UPDATE SET delta = delta + excluded.delta",
                 (day, account_id, region or NO_REGION, delta))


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


def revoke_lease(conn, lease_id: int, *, now: float, reason: str | None = None) -> bool:
    cur = conn.execute("UPDATE leases SET revoked_at=?, end_reason=? WHERE id=? AND revoked_at IS NULL",
                       (now, reason, lease_id))
    return cur.rowcount == 1


def revoke_leases_of_account(conn, account_id: str, *, now: float, reason: str = "revoked") -> int:
    """收回某号的全部有效租约，返回条数。"""
    return conn.execute("UPDATE leases SET revoked_at=?, end_reason=? WHERE account_id=? AND revoked_at IS NULL",
                        (now, reason, account_id)).rowcount


def revoke_leases_of_person(conn, person_id: str, *, now: float) -> int:
    """收回某人的全部有效租约，返回条数。"""
    return conn.execute("UPDATE leases SET revoked_at=?, end_reason='revoked' WHERE person_id=? AND revoked_at IS NULL",
                        (now, person_id)).rowcount


def link_lease_device(conn, lease_id: int, device_id: str) -> None:
    """把租约记在这台设备名下（一台设备一条）。已记了别的设备的不改。"""
    conn.execute("UPDATE leases SET device_id=? WHERE id=? AND device_id IS NULL", (device_id, lease_id))


def revoke_leases_of_device(conn, device_id: str, *, now: float) -> int:
    """收回某台设备的全部有效租约，返回条数。"""
    return conn.execute("UPDATE leases SET revoked_at=?, end_reason='revoked' WHERE device_id=? AND revoked_at IS NULL",
                        (now, device_id)).rowcount


PIN_MODES = ("prefer", "only")       # 指定账号的两种模式：优先借它 / 只借它


def device_pin(conn, device_id) -> tuple | None:
    """这台设备被指定的号：(账号 id, 模式)；没指定、设备不存在返回 None。"""
    if not device_id:
        return None
    r = conn.execute("SELECT pin_account, pin_mode FROM devices WHERE id=?", (device_id,)).fetchone()
    if not r or not r[0]:
        return None
    return r[0], (r[1] if r[1] in PIN_MODES else "prefer")


def set_device_pin(conn, device_id: str, account_id, mode) -> None:
    """指定或取消（account_id 为 None）。调用方负责校验、事务和审计。"""
    conn.execute("UPDATE devices SET pin_account=?, pin_mode=? WHERE id=?",
                 (account_id, mode if account_id else None, device_id))


def pin_view(conn, pin) -> dict | None:
    """接口里的指定账号：{account_id, alias, mode}；没指定为 None。"""
    if pin is None:
        return None
    row = conn.execute("SELECT alias FROM accounts WHERE id=?", (pin[0],)).fetchone()
    return {"account_id": pin[0], "alias": row[0] if row else None, "mode": pin[1]}


def account_dedicated(conn, account_id: str) -> bool:
    r = conn.execute("SELECT dedicated FROM accounts WHERE id=?", (account_id,)).fetchone()
    return bool(r and r[0])


def mark_device_revoked(conn, device_id: str, by: str, *, now: float) -> bool:
    """把设备标成已吊销并记下时间和吊销人。已经吊销的不动（保留第一次的时间）。返回是否真的改了。"""
    return conn.execute("UPDATE devices SET revoked=1, revoked_at=?, revoked_by=? WHERE id=? AND revoked=0",
                        (now, by, device_id)).rowcount > 0


INSTALL_PAUSE_FAILS, INSTALL_PAUSE_SECS = 2, 3600     # 和 relogin_guard 的 MAX_FAILS、BLOCK_SECS 同值


def install_fail_fields(conn, device_ids, now: float) -> dict:
    """设备「装号失败」三列（relogin_guard 加的）：返回 {设备id: {install_fail_count, install_fail_at, install_fail_reason, install_paused}}。
    shortcut: 那三列由另一条线的迁移加；库里还没有时返回空 dict（接口不带这些字段），两条线合并后这个判断可以删。"""
    if "install_fail_count" not in _cols(conn, "devices"):
        return {}
    from .http_app import rfc3339       # 放函数里：http_app 不依赖本模块，但这里不想在导入时拉起 HTTP 层
    out = {}
    for did in device_ids:
        r = conn.execute("SELECT install_fail_count, install_fail_at, install_fail_reason FROM devices WHERE id=?",
                         (did,)).fetchone()
        if r is None:
            continue
        out[did] = {"install_fail_count": r[0], "install_fail_at": rfc3339(r[1]) if r[1] is not None else None, "install_fail_reason": r[2],
                    "install_paused": bool(r[0] >= INSTALL_PAUSE_FAILS and r[1] is not None
                                           and now - r[1] < INSTALL_PAUSE_SECS)}
    return out
