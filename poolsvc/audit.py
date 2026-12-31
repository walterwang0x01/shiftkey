"""审计：谁、何时、动作、对象、前值、后值。令牌和邮箱不进审计。

写入前先清洗：名字像令牌/密码的键整个丢掉，值里像邮箱的串替换掉。
时间一律由调用方传入（epoch 秒），本模块不读时钟。
"""
from __future__ import annotations

import json
import re
import sqlite3

RETENTION_DAYS = 365
REDACTED = "[redacted]"

# 键名含这些片段就丢掉整个值
_SECRET_KEY_PARTS = ("token", "secret", "password", "passwd", "authorization",
                     "cipher", "email", "mail", "api_key", "apikey", "cookie")
_EMAIL_RE = re.compile(r"[^\s@\"'<>,;]+@[^\s@\"'<>,;]+\.[^\s@\"'<>,;]+")
_KSK_RE = re.compile(r"ksk_[A-Za-z0-9_\-]{6,}")


def _clean(value):
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if any(p in str(k).lower() for p in _SECRET_KEY_PARTS):
                out[str(k)] = REDACTED
            else:
                out[str(k)] = _clean(v)
        return out
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if isinstance(value, str):
        return _KSK_RE.sub(REDACTED, _EMAIL_RE.sub(REDACTED, value))
    return value


def _dump(value) -> str | None:
    if value is None:
        return None
    return json.dumps(_clean(value), ensure_ascii=False, sort_keys=True)


def write(conn: sqlite3.Connection, actor: str, action: str, target: str = "",
          before=None, after=None, *, now: float) -> int:
    """写一条审计，返回行号。before/after 可以是 dict、list、字符串或 None。"""
    cur = conn.execute(
        "INSERT INTO audit(ts, actor, action, target, before, after) VALUES (?,?,?,?,?,?)",
        (now, _KSK_RE.sub(REDACTED, _EMAIL_RE.sub(REDACTED, str(actor))), str(action),
         _KSK_RE.sub(REDACTED, _EMAIL_RE.sub(REDACTED, str(target))), _dump(before), _dump(after)))
    return cur.lastrowid


def query(conn: sqlite3.Connection, *, actor: str | None = None, action: str | None = None,
          since: float | None = None, until: float | None = None, limit: int = 200) -> list[dict]:
    """按时间倒序读审计。before/after 以解析后的对象返回。"""
    where, args = [], []
    if actor is not None:
        where.append("actor = ?"); args.append(actor)
    if action is not None:
        where.append("action = ?"); args.append(action)
    if since is not None:
        where.append("ts >= ?"); args.append(since)
    if until is not None:
        where.append("ts <= ?"); args.append(until)
    sql = "SELECT id, ts, actor, action, target, before, after FROM audit"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY ts DESC, id DESC LIMIT ?"
    args.append(int(limit))
    rows = []
    for r in conn.execute(sql, args).fetchall():
        rows.append({"id": r[0], "ts": r[1], "actor": r[2], "action": r[3], "target": r[4],
                     "before": json.loads(r[5]) if r[5] is not None else None,
                     "after": json.loads(r[6]) if r[6] is not None else None})
    return rows


def purge(conn: sqlite3.Connection, *, now: float, keep_days: int = RETENTION_DAYS) -> int:
    """删掉超过保留期（默认 1 年）的审计，返回删除条数。"""
    cur = conn.execute("DELETE FROM audit WHERE ts < ?", (now - keep_days * 86400,))
    return cur.rowcount
