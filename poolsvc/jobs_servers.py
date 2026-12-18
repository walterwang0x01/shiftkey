"""服务器定时检查（F）：负责人在飞书停用（本地已是 disabled）的服务器进「待转交」，不吊销；顺手清掉过期的码和申请。

飞书同步任务（jobs_feishu_sync）把人置成 disabled，本任务只读 people 表，不碰飞书。
告警直接用 notify.send 发（不进 alerts 表：alerts 任务会把不认识的类型当「已恢复」直接标已处理，永远发不出去）。
"""
from __future__ import annotations

from . import audit, db, notify, servers_db

DAY = 86400


def register(runner):
    runner.add("servers_check", check, every_secs=3600)


def check(ctx) -> dict:
    conn, now = ctx.conn, ctx.now
    servers_db.init(conn)
    rows = conn.execute("SELECT m.device_id, m.owner FROM server_meta m JOIN devices d ON d.id = m.device_id "
                        "LEFT JOIN people p ON p.id = m.owner WHERE m.status='active' AND d.revoked=0 "
                        "AND (p.id IS NULL OR p.status<>'active')").fetchall()
    with db.tx(conn):
        for device_id, owner in rows:
            conn.execute("UPDATE server_meta SET status='pending_transfer' WHERE device_id=?", (device_id,))
            audit.write(conn, "system:servers", "server_pending_transfer", device_id, after={"owner": owner}, now=now)
        conn.execute("DELETE FROM join_codes WHERE expires_at < ?", (now - DAY,))
        conn.execute("DELETE FROM server_requests WHERE expires_at < ? AND status<>'approved'", (now - DAY,))
    if rows:
        notify.send(ctx.app, "[号池告警] 有 %d 台服务器的负责人已停用，进了待转交，请在「服务器」页转交或吊销" % len(rows))
    return {"pending_transfer": [d for d, _ in rows]}
