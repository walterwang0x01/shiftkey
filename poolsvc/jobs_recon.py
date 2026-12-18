"""每日对账任务（v8 第 7.2 节）：号当天已用增量（设备读数累加）减各人上报之和，差额写 recon 表。

每天 UTC 00:10 对账所有已过去、还没对过的日子，服务停过几天也会补上。
"""
from __future__ import annotations

import time

from . import audit, db, recon, scheduler

OVERAGE_ACTOR = "system:overage_reset"


def register(runner):
    runner.add("recon", reconcile_pending, daily_at="00:10")
    runner.add("overage_reset", expire_overage, every_secs=3600)


def expire_overage(ctx) -> int:
    """「允许超额」每月重置日自动关回：打开之后，该号任一槽的重置日已过，就关掉并写审计。返回关掉的个数。"""
    n = 0
    for aid, set_at in ctx.conn.execute(
            "SELECT id, overage_set_at FROM accounts WHERE allow_overage=1").fetchall():
        resets = [scheduler._reset_ts(sl["reset_day"]) for sl in db.slots_of(ctx.conn, aid)]
        if not any(rt is not None and (set_at or 0) < rt <= ctx.now for rt in resets):
            continue
        with db.tx(ctx.conn):
            ctx.conn.execute("UPDATE accounts SET allow_overage=0, overage_set_at=NULL, updated_at=? WHERE id=?",
                             (ctx.now, aid))
            audit.write(ctx.conn, OVERAGE_ACTOR, "account_overage", aid, before={"allow_overage": True},
                        after={"allow_overage": False, "by": "reset_day"}, now=ctx.now)
        n += 1
    return n


def reconcile_pending(ctx) -> int:
    today = time.strftime("%Y-%m-%d", time.gmtime(ctx.now))
    rows = ctx.conn.execute(      # 各区域的槽增量合成账号的增量（上报不带区域）
        "SELECT d.day, d.account_id, SUM(d.delta) FROM used_delta d WHERE d.day < ? AND NOT EXISTS "
        "(SELECT 1 FROM recon r WHERE r.day=d.day AND r.account_id=d.account_id) "
        "GROUP BY d.day, d.account_id ORDER BY d.day, d.account_id", (today,)).fetchall()
    for day, aid, delta in rows:
        recon.reconcile(ctx.conn, day, aid, delta)
    return len(rows)
