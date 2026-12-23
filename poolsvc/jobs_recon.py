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


def _first_snapshots(conn) -> dict:
    """每个槽第一份快照那天的 (日, 当天第一次读数, 当天最后读数)：{(账号, 区域): (...)}。"""
    return {(aid, region): (day, first_used, used) for aid, region, day, first_used, used in conn.execute(
        "SELECT s.account_id, s.region, s.day, s.first_used, s.used FROM slot_daily s WHERE s.day = "
        "(SELECT MIN(day) FROM slot_daily WHERE account_id = s.account_id AND region = s.region)")}


def _slot_delta(firsts: dict, day: str, aid: str, region: str, delta: float) -> float:
    """一个槽一天的增量，和报告页每日曲线同一口径：第一份快照那天之前的不算，那天只算当天最后读数减第一次读数。
    第一次读数的跳变（接入或第一次读到时已经累计的量）因此不进差额。
    shortcut: used_delta 按 UTC 日、快照按北京日，两边在 8 小时内会差一点；要精确得 used_delta 也按北京日记。"""
    first = firsts.get((aid, region))
    if first is None or day > first[0]:
        return delta
    if day < first[0]:
        return 0.0
    return max(first[2] - first[1], 0.0) if first[1] is not None else 0.0


def reconcile_pending(ctx) -> int:
    """对账所有已过去的日子里还没对过的，以及已对过但含「第一次读数跳变」的（口径改正后重算一次）。返回写了几行。"""
    today = time.strftime("%Y-%m-%d", time.gmtime(ctx.now))
    firsts = _first_snapshots(ctx.conn)
    totals = {}                       # (日, 号) -> [增量原值, 按曲线口径的增量]
    for day, aid, region, delta in ctx.conn.execute(      # 各区域的槽增量合成账号的增量（上报不带区域）
            "SELECT day, account_id, region, delta FROM used_delta WHERE day < ? ORDER BY day, account_id, region", (today,)):
        t = totals.setdefault((day, aid), [0.0, 0.0])
        t[0] += delta
        t[1] += _slot_delta(firsts, day, aid, region, delta)
    done = {(d, a): v for d, a, v in ctx.conn.execute("SELECT day, account_id, account_delta FROM recon")}
    n = 0
    for (day, aid), (raw, adj) in sorted(totals.items()):
        old = done.get((day, aid))
        if old is None or (adj != raw and abs(old - adj) > 1e-9):
            recon.reconcile(ctx.conn, day, aid, adj)
            n += 1
    return n
