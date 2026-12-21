"""添加服务器用的表和小工具：一次性码、待批准申请、服务器附加信息。

不改 db.py。init(conn) 可重复调用：main 在 init_db 之后调一次，请求里也会再确认一次，旧库升级后直接可用。
码和轮询码只存哈希。待批准的设备不进 devices 表，批准后设备第一次轮询时才建设备行并发令牌。
服务器设备挂在专用的人 server-pool 名下（role=user，不是真人），负责人只记在 server_meta.owner，
这样飞书同步吊销负责人时不会连带吊销服务器。
"""
from __future__ import annotations

import secrets

CODE_TTL_SECS = 600            # 一次性码 10 分钟有效
REQUEST_TTL_SECS = 86400       # 登记后等管理员批准的时间：24 小时
MAX_PENDING = 20               # 同时待批准的上限，防公开接口被灌满
POOL_PERSON = "server-pool"
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"        # 32 个字符，每个 5 位；去掉容易看错的 I O 0 1
CODE_CHARS = 26                                       # 26 x 5 = 130 位随机

_SCHEMA = """
CREATE TABLE IF NOT EXISTS join_codes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  code_hash TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,                 -- 管理员定的名称，设备自报的不覆盖
  owner TEXT NOT NULL,                -- 负责人（真人）
  created_by TEXT NOT NULL,
  created_at REAL NOT NULL,
  expires_at REAL NOT NULL,
  used INTEGER NOT NULL DEFAULT 0,
  needs_approval INTEGER NOT NULL DEFAULT 0   -- 0：管理员生成码即批准；1：粘贴后还要在页面批准
);
CREATE TABLE IF NOT EXISTS server_requests (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  poll_hash TEXT NOT NULL UNIQUE,
  code_id INTEGER NOT NULL,
  name TEXT NOT NULL,
  owner TEXT NOT NULL,
  reported_name TEXT NOT NULL DEFAULT '',   -- 设备自报，只作参考
  reported_os TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending',   -- pending / approved / denied / used
  created_at REAL NOT NULL,
  expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS server_meta (
  device_id TEXT PRIMARY KEY,
  owner TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'active'     -- active / pending_transfer
);
"""


def init(conn) -> None:
    """建表（CREATE IF NOT EXISTS）。不能在事务里调用（executescript 会先提交）。"""
    conn.executescript(_SCHEMA)
    if "needs_approval" not in [r[1] for r in conn.execute("PRAGMA table_info(join_codes)")]:   # 旧库补列
        conn.execute("ALTER TABLE join_codes ADD COLUMN needs_approval INTEGER NOT NULL DEFAULT 0")
        conn.commit()


def init_for_app(app) -> None:
    """启动时建表。库文件还不存在（还没 init）就先不建，请求时会再确认。"""
    import os
    if os.path.exists(app.cfg.db_path):
        conn = app.open_conn()
        try:
            init(conn)
        finally:
            conn.close()


def new_code() -> str:
    """26 个字符约 130 位随机，每 5 个一段，方便抄写。"""
    raw = "".join(secrets.choice(_ALPHABET) for _ in range(CODE_CHARS))
    return "-".join(raw[i:i + 5] for i in range(0, CODE_CHARS, 5))


def normalize_code(text) -> str:
    """去掉分隔符和空白、转大写，带不带横线、大小写都能用。"""
    return "".join(c for c in str(text).upper() if c.isalnum())


def ensure_pool_person(conn, now: float) -> str:
    """专用的人 server-pool（role=user，没有飞书身份，同步任务碰不到它）。"""
    conn.execute("INSERT OR IGNORE INTO people(id, name, feishu_id, status, role, created_at) "
                 "VALUES (?,?,NULL,'active','user',?)", (POOL_PERSON, POOL_PERSON, now))
    return POOL_PERSON
