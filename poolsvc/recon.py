"""对账：每号每日差额 = 号的总已用增量 − 各人上报之和（v8 第 7.2 节）。

差额单列，不摊到人头。IDE 里的用量、设备没上报的时段，都会落进差额。
日按 UTC 切（day 形如 "2026-12-16"）。一条用量算在它的 end_at 落的那一天。
号的总已用增量由调用方给（来自两次 Kiro 额度读数之差），本模块不读时钟、不连 Kiro。
shortcut: 号的总已用增量不在本模块算，T11/T27 按读数取；以后要自己存读数再加。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone


def day_bounds(day: str) -> tuple[float, float]:
    """某天的 [起, 止) epoch 秒（UTC）。day 格式不对抛 ValueError。"""
    start = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return start.timestamp(), (start + timedelta(days=1)).timestamp()


def reported_sum(conn, account_id: str, day: str) -> float:
    """某号某天所有人上报的 credit 之和。"""
    lo, hi = day_bounds(day)
    row = conn.execute("SELECT COALESCE(SUM(credit), 0) FROM usage WHERE account_id=? "
                       "AND period_end >= ? AND period_end < ?", (account_id, lo, hi)).fetchone()
    return float(row[0])


def reconcile(conn, day: str, account_id: str, account_delta: float) -> dict:
    """算并存一号一天的差额（同一天重算会覆盖）。返回 recon 行内容。
    shortcut: 上报的用量不带区域，差额按账号算，存成区域为空的一行；客户端上报带区域后再按槽拆。"""
    rsum = reported_sum(conn, account_id, day)
    diff = float(account_delta) - rsum
    conn.execute("INSERT OR REPLACE INTO recon(day, account_id, region, account_delta, reported_sum, diff) "
                 "VALUES (?,?,'',?,?,?)", (day, account_id, float(account_delta), rsum, diff))
    return {"day": day, "account_id": account_id, "account_delta": float(account_delta),
            "reported_sum": rsum, "diff": diff}


def reconcile_day(conn, day: str, account_deltas: dict) -> list[dict]:
    """一天里多个号一起对。account_deltas: {account_id: 当天总已用增量}。"""
    return [reconcile(conn, day, aid, d) for aid, d in sorted(account_deltas.items())]


def person_totals(conn, account_id: str, day: str) -> dict:
    """某号某天每个人的上报合计 {person_id: credit}（对账页、测试用）。"""
    lo, hi = day_bounds(day)
    return {r[0]: float(r[1]) for r in conn.execute(
        "SELECT person_id, SUM(credit) FROM usage WHERE account_id=? AND period_end >= ? "
        "AND period_end < ? GROUP BY person_id", (account_id, lo, hi))}
