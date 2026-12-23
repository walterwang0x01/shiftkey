"""租约过期记录：租约过了宽限期（再也不能续）还没被撤销，就标「过期」，并写一条审计 lease_expire。

过期没有任何事件触发，只能定时扫。只写记录，不改租约有效与否的判断（名额、续租还是看 expires_at 加宽限期）。
刚上线时库里有很多早就过期的老租约：只给最近一天内过期的写审计，更早的只标原因，不刷屏。
"""
from __future__ import annotations

from . import audit, config, db

ACTOR = "system:lease_expire"
AUDIT_WINDOW_SECS = 86400


def register(runner):
    runner.add("lease_expire", mark_expired, every_secs=300)


def mark_expired(ctx) -> dict:
    conn, now = ctx.conn, ctx.now
    grace = int(config.get(conn, ctx.app.cfg, "grace_secs"))
    rows = conn.execute(
        "SELECT l.id, l.account_id, l.device_id, l.region, l.expires_at, a.alias, d.name FROM leases l "
        "LEFT JOIN accounts a ON a.id = l.account_id LEFT JOIN devices d ON d.id = l.device_id "
        "WHERE l.revoked_at IS NULL AND l.end_reason IS NULL AND l.expires_at + ? <= ? ORDER BY l.id",
        (grace, now)).fetchall()
    done = []
    with db.tx(conn):
        for lid, aid, did, region, exp, alias, dname in rows:
            end = exp + grace
            conn.execute("UPDATE leases SET end_reason='expired' WHERE id=? AND end_reason IS NULL", (lid,))
            if end >= now - AUDIT_WINDOW_SECS:
                audit.write(conn, ACTOR, "lease_expire", did or "", {"lease_id": lid, "account_id": aid,
                            "alias": alias or "", "region": region, "device": dname or ""},
                            {"expired": True}, now=end)
                done.append(lid)
    return {"expired": done}
