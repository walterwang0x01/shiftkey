"""月报、闲置复核、告警定时任务。

build_report 的返回值字段见 api-contract 8.6（T14 的报告页直接调用）。
月按 UTC 切；用量按上报包 period_end 落在哪个月算。
停借次数 = 本月 alerts 表里 account_stopped 的「号|区」去重个数（设备上报越线和服务器自己读额度越线都会记告警）。
shortcut: 同一个号区一个月内停借、恢复、再停借只算 1 次；要数每一次得有单独的停借事件表。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from . import alerts, config, notify
from .http_app import rfc3339


def month_bounds(month: str) -> tuple[float, float]:
    start = datetime.strptime(month, "%Y-%m").replace(tzinfo=timezone.utc)
    nxt = start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1)
    return start.timestamp(), nxt.timestamp()


def prev_month(now: float) -> str:
    cur = datetime.fromtimestamp(now, timezone.utc)
    return "%04d-12" % (cur.year - 1) if cur.month == 1 else "%04d-%02d" % (cur.year, cur.month - 1)


def stop_count(conn, lo: float, hi: float) -> int:
    """[lo, hi) 内停借过的「号|区」个数（去重）。告警每天会重记一条，不能按行数数。"""
    return conn.execute("SELECT COUNT(DISTINCT target) FROM alerts WHERE type=? AND created_at >= ? AND created_at < ?",
                        (alerts.ACCOUNT_STOP, lo, hi)).fetchone()[0]


def review_list(conn, cfg, now: float) -> list[dict]:
    """闲置复核名单：最后一次被借已经 >= idle_review_days 天（没借过的从入池算）。
    管理员点了「保留」（T06 写的 config 键 review_until:<号>）且还没到期的号不在名单里。
    T13 账号页的 in_review 和 T14 报告页的名单都调这个函数，只此一份规则。"""
    days = config.get(conn, cfg, "idle_review_days")
    out = []
    for aid, alias, created, last_lease, max_created in conn.execute(
            "SELECT a.id, a.alias, a.created_at, a.last_lease_at, "
            "(SELECT MAX(created_at) FROM leases WHERE account_id=a.id) FROM accounts a "
            "WHERE a.status != 'disabled' ORDER BY a.id"):
        last = max([t for t in (last_lease, max_created) if t is not None], default=None)
        kept = conn.execute("SELECT value FROM config WHERE key=?", ("review_until:" + aid,)).fetchone()
        if kept is not None and float(json.loads(kept[0])) > now:
            continue
        if now - (last if last is not None else created) >= days * 86400:
            out.append({"account_id": aid, "alias": alias,
                        "last_borrowed_at": rfc3339(last) if last is not None else None})
    return out


def build_report(conn, cfg, month: str, now: float) -> dict:
    lo, hi = month_bounds(month)
    per_person = [{"person_id": p, "name": n, "credit": c} for p, n, c in conn.execute(
        "SELECT u.person_id, COALESCE(p.name, u.person_id), SUM(u.credit) FROM usage u "
        "LEFT JOIN people p ON p.id=u.person_id WHERE u.period_end >= ? AND u.period_end < ? "
        "GROUP BY u.person_id ORDER BY u.person_id", (lo, hi))]
    per_account = [{"account_id": a, "alias": n, "credit": c} for a, n, c in conn.execute(
        "SELECT u.account_id, COALESCE(a.alias, u.account_id), SUM(u.credit) FROM usage u "
        "LEFT JOIN accounts a ON a.id=u.account_id WHERE u.period_end >= ? AND u.period_end < ? "
        "GROUP BY u.account_id ORDER BY u.account_id", (lo, hi))]
    total = conn.execute("SELECT COALESCE(SUM(credit),0) FROM usage WHERE period_end >= ? AND period_end < ?",
                         (lo, hi)).fetchone()[0]
    d0, d1 = month + "-01", ("%04d-%02d-01" % ((int(month[:4]) + 1, 1) if month.endswith("-12")
                                               else (int(month[:4]), int(month[5:]) + 1)))
    recon = []
    for aid, alias, delta, rsum, diff in conn.execute(
            "SELECT r.account_id, COALESCE(a.alias, r.account_id), SUM(r.account_delta), SUM(r.reported_sum), "
            "SUM(r.diff) FROM recon r LEFT JOIN accounts a ON a.id=r.account_id "
            "WHERE r.day >= ? AND r.day < ? GROUP BY r.account_id ORDER BY r.account_id", (d0, d1)):
        recon.append({"account_id": aid, "alias": alias, "used_delta": delta, "reported_sum": rsum,
                      "diff": diff, "diff_ratio": (diff / delta) if delta else 0.0})
    stops = stop_count(conn, lo, hi)
    return {"month": month, "pool_usage_total": total, "per_person": per_person, "per_account": per_account,
            "recon": recon, "stop_count": stops, "review_list": review_list(conn, cfg, now)}


def _summary(rep: dict) -> str:
    return "[号池月报 %s] 全池用量 %g；停借 %d 次；闲置待复核 %d 个；差额号 %d 个" % (
        rep["month"], rep["pool_usage_total"], rep["stop_count"], len(rep["review_list"]), len(rep["recon"]))


def monthly_report(ctx) -> dict:
    """每月 1 日：出上一个月的月报，推告警群。"""
    rep = build_report(ctx.conn, ctx.app.cfg, prev_month(ctx.now), ctx.now)
    notify.send(ctx.app, _summary(rep))
    return rep


def alert_check(ctx) -> dict:
    return alerts.check_alerts(ctx.conn, ctx.app, ctx.now)


def register(runner):
    runner.add("alerts", alert_check, every_secs=300)
    runner.add("monthly_report", monthly_report, monthly=(1, "01:00"))
