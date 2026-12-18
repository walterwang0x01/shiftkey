-- poolsvc/db.py _SCHEMA at schema version 1 (used by the upgrade test)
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
