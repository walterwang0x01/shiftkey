"""Key 池定时任务：租约过期清扫、月度账本重置、滚动小时限流。全部受 keypool_enabled 开关控制。

租约过期清理会写审计（动作字面量 key_lease_expire）。
Key 可用模型列表定时探测（key_models_probe）也挂在这里，实现见 key_models_probe.py。
"""
from __future__ import annotations

from . import audit, config, db, key_lease, key_models_probe

ACTOR = "system:keypool_expire"


def register(runner):
    runner.add("key_lease_expire", expire_leases, every_secs=300)
    runner.add("key_cycle_reset", reset_cycle, every_secs=3600)
    runner.add("key_spike", check_spike, every_secs=300)
    key_models_probe.register(runner)


def expire_leases(ctx) -> dict:
    if not key_lease.enabled(ctx.conn, ctx.app.cfg):
        return {"skipped": True}
    grace = float(config.get(ctx.conn, ctx.app.cfg, "keypool_grace_secs"))
    now = ctx.now
    rows = ctx.conn.execute(
        "SELECT id, key_id, device_id FROM key_leases WHERE released_at IS NULL AND expires_at + ? <= ?",
        (grace, now)).fetchall()
    with db.tx(ctx.conn):
        for lid, kid, did in rows:
            ctx.conn.execute("UPDATE key_leases SET released_at = ?, end_reason = COALESCE(end_reason, 'expired') "
                             "WHERE id = ? AND released_at IS NULL", (now, lid))
            audit.write(ctx.conn, ACTOR, "key_lease_expire", kid,
                        {"lease_id": lid, "device_id": did}, {"released_at": now}, now=now)
    return {"expired": len(rows)}


def reset_cycle(ctx) -> dict:
    if not key_lease.enabled(ctx.conn, ctx.app.cfg):
        return {"skipped": True}
    with db.tx(ctx.conn):
        return key_lease.maintain_once(ctx.conn, ctx.app.cfg, ctx.now)


def check_spike(ctx) -> dict:
    if not key_lease.enabled(ctx.conn, ctx.app.cfg):
        return {"skipped": True}
    with db.tx(ctx.conn):
        return key_lease.spike_once(ctx.conn, ctx.app.cfg, ctx.now)
