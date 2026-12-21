"""没人起名的号，用邮箱 @ 前面那段当名字（和本机 backend/pool_cmd_admin._default_alias 同一条规则）。

只存名字，不存邮箱。人手起过的名字不动：只有等于旧自动名（acct- 加账号编号 6 位）的才会被改。
"""
from __future__ import annotations

from . import audit

ACTOR = "pool"


def from_email(email) -> str | None:
    """邮箱 @ 前面那段；空、过长或带 @ 返回 None（调用方退回旧名）。"""
    if not isinstance(email, str) or "@" not in email:
        return None
    local = email.partition("@")[0].strip()
    return local if local and len(local) <= 64 and "@" not in local else None


def old_default(account_id: str) -> str:
    return "acct-" + account_id[4:10]


def unique(conn, base: str, account_id: str) -> str:
    """池里别的号已经叫这个名字就加 -2、-3……，总长不超过 64。"""
    taken = {r[0] for r in conn.execute("SELECT alias FROM accounts WHERE id<>?", (account_id,))}
    name, n = base, 1
    while name in taken:
        n += 1
        suffix = "-%d" % n
        name = base[:64 - len(suffix)] + suffix
    return name


def rename_if_auto(conn, account_id: str, email, now: float) -> str | None:
    """号还叫旧自动名，且拿到了邮箱：改成邮箱前缀并写审计。返回新名；没改返回 None。调用方负责事务。"""
    base = from_email(email)
    row = conn.execute("SELECT alias FROM accounts WHERE id=?", (account_id,)).fetchone()
    if base is None or row is None or row[0] != old_default(account_id):
        return None
    new = unique(conn, base, account_id)
    conn.execute("UPDATE accounts SET alias=?, updated_at=? WHERE id=?", (new, now, account_id))
    audit.write(conn, ACTOR, "account_rename", account_id, before={"alias": row[0]},
                after={"alias": new, "reason": "auto_alias_from_email"}, now=now)
    return new
