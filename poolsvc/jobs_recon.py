"""每日对账任务（v8 第 7.2 节）：号当天已用增量（设备读数累加）减各人上报之和，差额写 recon 表。

每天 UTC 00:10 对账所有已过去、还没对过的日子，服务停过几天也会补上。
"""
from __future__ import annotations

import time

from . import recon


def register(runner):
    runner.add("recon", reconcile_pending, daily_at="00:10")


def reconcile_pending(ctx) -> int:
    today = time.strftime("%Y-%m-%d", time.gmtime(ctx.now))
    rows = ctx.conn.execute(      # 各区域的槽增量合成账号的增量（上报不带区域）
        "SELECT d.day, d.account_id, SUM(d.delta) FROM used_delta d WHERE d.day < ? AND NOT EXISTS "
        "(SELECT 1 FROM recon r WHERE r.day=d.day AND r.account_id=d.account_id) "
        "GROUP BY d.day, d.account_id ORDER BY d.day, d.account_id", (today,)).fetchall()
    for day, aid, delta in rows:
        recon.reconcile(ctx.conn, day, aid, delta)
    return len(rows)
