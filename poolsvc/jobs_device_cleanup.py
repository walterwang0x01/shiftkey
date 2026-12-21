"""已吊销设备的记录清理：手动删除和每天自动删共用一条路径。

「删除」是软删除：devices 表里的行留着（设了 deleted_at），列表和各页面不再显示它。
为什么不真删：lease_devices 有外键指向 devices，真删会被外键挡住；租约和用量里的 device_id 是裸文本，
真删之后它们就找不到设备的原名，报告页没法写「已删除设备（原名 xxx）」。软删除两头都不丢。
设备令牌的哈希也留着，已吊销的令牌继续被拒。
任务 revoked_device_cleanup 每天 UTC 03:00 跑一次：吊销满 revoked_device_keep_days 天（默认 90，管理员可改）的设备自动删，写审计。
"""
from __future__ import annotations

import logging

from . import audit, config, db, servers_db
from .auth import ApiError

log = logging.getLogger("poolsvc")

ACTOR = "system:device_cleanup"


def register(runner):
    runner.add("revoked_device_cleanup", cleanup, daily_at="03:00")


def delete_device(conn, device_id: str, actor: str, *, now: float, how: str) -> None:
    """软删除一台已吊销的设备并写审计。找不到或已删 404，没吊销或是服务器设备 409。"""
    with db.tx(conn):
        row = conn.execute("SELECT name, os, person_id, revoked, revoked_at, deleted_at FROM devices WHERE id=?",
                           (device_id,)).fetchone()
        if row is None or row[5] is not None:
            raise ApiError(404, "not_found", "没有这台设备")
        if not row[3]:
            raise ApiError(409, "device_not_revoked", "这台设备还在使用，要先吊销才能删除记录")
        if row[2] == servers_db.POOL_PERSON:
            raise ApiError(409, "invalid_request", "服务器设备的记录在「服务器」页管理，这里不能删")
        conn.execute("UPDATE devices SET deleted_at=?, deleted_by=? WHERE id=?", (now, actor, device_id))
        audit.write(conn, actor, "device_delete", device_id,
                    {"name": row[0], "os": row[1], "person_id": row[2], "revoked_at": row[4]},
                    {"deleted": True, "by": how}, now=now)


def cleanup(ctx) -> dict:
    conn, now = ctx.conn, ctx.now
    # 老数据没记过吊销时间：第一次看到时盖上今天，从今天起算保留期，不会一上线就把老记录全删
    conn.execute("UPDATE devices SET revoked_at=? WHERE revoked=1 AND revoked_at IS NULL AND deleted_at IS NULL", (now,))
    days = int(config.get(conn, ctx.app.cfg, "revoked_device_keep_days"))
    rows = conn.execute("SELECT id FROM devices WHERE revoked=1 AND deleted_at IS NULL AND revoked_at <= ? "
                        "AND person_id <> ? ORDER BY id", (now - days * 86400, servers_db.POOL_PERSON)).fetchall()
    gone = []
    for (did,) in rows:
        try:
            delete_device(conn, did, ACTOR, now=now, how="auto_cleanup")
            gone.append(did)
        except ApiError:
            log.warning("device_cleanup: skip device=%s", did)
    return {"deleted": gone}
