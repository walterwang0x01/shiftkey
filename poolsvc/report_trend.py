"""报告页的趋势数据：每日用量曲线、本月对比上月同期、月底预测。

用量来源有两份：
  pool_reads：号池定时读额度时每天记的槽快照（slot_daily）。库里有任何快照、且没按人员筛选时用它。
    某槽某天的用量 = 当天最后读数 - 上一次读数；读数变小（月初重置）取新读数；这个槽本月第一次读数取读数本身（月初重置，读数就是本月已用）；
    没读数的日子不记 0，那几天的增量落在下一次有读数的那天。
    每个槽有史以来的第一份快照那一天：用量 = 当天最后读数 - 当天第一次读数（first_used）；接入之前累计的量不算。
    老行没有 first_used，当只有基线，不画点（全池用量卡仍含基线）。
  device_reports：设备上报的 usage 表。按人员筛选时一定用它（快照没有人员维度）；库里没有任何快照时也用它。
没用 used_delta：它按 UTC 日累加，切不成北京日，也没有人员维度。
时区：按天切分一律用北京时间（Asia/Shanghai，固定 UTC+8，中国不用夏令时）。
月份也按北京时间切，所以本模块的「本月」和现有 /reports 接口（按 UTC 切月）在月初月末 8 小时内可能差一点。
额度每月 1 号重置，这里按北京时间 1 号 00:00 算月底。
shortcut: 缺读数的日子增量并到下一次读数那天，曲线上那天会偏高；要精确得按天都读一次。
月底预测：没停借、没移出的槽还能借的额度合计（上限 - 已用，超额算 0）对比「近 7 天日均 x 到月底剩余天数」。
  日均的分母是有记录的天数（从第一份快照那天算起，最多 7 天），不是本月过了几天。
shortcut: 预测是按日均直线估的，没算周末、节假日、新入池的号；要更准再按星期几加权。
"""
from __future__ import annotations

import calendar
from datetime import datetime, timedelta, timezone

from . import config, db, scheduler

BEIJING = timezone(timedelta(hours=8))
MIN_DAYS_FOR_ALERT = 3     # 有记录的天数不到 3 天，日均不稳，不触发告警（接口仍返回预测）
WINDOW_DAYS = 7            # 日均看近 7 天（含今天）
_DAY_SQL = "strftime('%Y-%m-%d', u.period_end + 28800, 'unixepoch')"   # 28800 = 8 小时


def _month_start(year: int, month: int) -> float:
    return datetime(year, month, 1, tzinfo=BEIJING).timestamp()


def _next(year: int, month: int) -> tuple[int, int]:
    return (year + 1, 1) if month == 12 else (year, month + 1)


def _prev(year: int, month: int) -> tuple[int, int]:
    return (year - 1, 12) if month == 1 else (year, month - 1)


def current_month(now: float) -> tuple[int, int]:
    t = datetime.fromtimestamp(now, BEIJING)
    return t.year, t.month


def _where(account_id, person_id) -> tuple[str, list]:
    sql, args = "", []
    if account_id:
        sql += " AND u.account_id = ?"
        args.append(account_id)
    if person_id:
        sql += " AND u.person_id = ?"
        args.append(person_id)
    return sql, args


def _has_snapshots(conn) -> bool:
    return conn.execute("SELECT 1 FROM slot_daily LIMIT 1").fetchone() is not None


def _use_reads(conn, person_id) -> bool:
    return not person_id and _has_snapshots(conn)


def _day_key(year: int, month: int, d: int) -> str:
    return "%04d-%02d-%02d" % (year, month, d)


def first_snapshot_day(conn):
    """库里最早的一份槽快照的北京日（"2026-12-22"）；一份都没有返回 None。曲线下面写「从这天开始每天记录」。"""
    return conn.execute("SELECT MIN(day) FROM slot_daily").fetchone()[0]


def _snap_days(conn, year: int, month: int, account_id=None, with_baseline=False) -> dict:
    """本月（北京月）每天的槽快照增量：{"2026-12-03": 增量}。只含有读数的日子。
    每个槽有史以来的第一份快照那天：接入号池之前已经用掉的量不算，只算当天最后读数减当天第一次读数
    （老行没有第一次读数就整天不算）；用量是 0 的日子不出现在结果里，曲线上不画点。
    with_baseline=True 是「本月累计」口径（全池用量卡），基线照算。"""
    firsts = {(a, r): d for a, r, d in conn.execute("SELECT account_id, region, MIN(day) FROM slot_daily GROUP BY 1, 2")}
    lo, hi = _day_key(year, month, 1), _day_key(*_next(year, month), 1)
    sql, args = "", [lo, hi]
    if account_id:
        sql, args = " AND account_id = ?", args + [account_id]
    out, prev, last_slot = {}, None, None
    for day, aid, region, used, first_used in conn.execute(
            "SELECT day, account_id, region, used, first_used FROM slot_daily WHERE day >= ? AND day < ?" + sql +
            " ORDER BY account_id, region, day", args):
        if (aid, region) != last_slot:
            last_slot, prev = (aid, region), None
        if not with_baseline and firsts.get((aid, region)) == day:
            prev = used
            if first_used is not None and used > first_used:
                out[day] = out.get(day, 0.0) + used - first_used
            continue
        delta = used if prev is None or used < prev else used - prev
        out[day] = out.get(day, 0.0) + delta
        prev = used
    return out


def _today(now: float) -> str:
    return datetime.fromtimestamp(now, BEIJING).strftime("%Y-%m-%d")


def _sum(conn, lo: float, hi: float, account_id=None, person_id=None) -> tuple[float, int]:
    """[lo, hi) 内的用量合计和行数。"""
    extra, args = _where(account_id, person_id)
    total, n = conn.execute("SELECT COALESCE(SUM(u.credit),0), COUNT(*) FROM usage u "
                            "WHERE u.period_end >= ? AND u.period_end < ?" + extra, [lo, hi] + args).fetchone()
    return float(total), int(n)


def daily(conn, year: int, month: int, account_id=None, person_id=None, now: float | None = None) -> list[dict]:
    """本月每一天：[{"day": "2026-12-03", "credit": 12.5}, ...]。
    今天之后的日子 credit 为 None（不画点，不当 0）。device_reports 来源里过去没用量的天补 0；
    pool_reads 来源里没读数的天也是 None（没读到不等于没用）。"""
    today = _today(now) if now is not None else None
    last = calendar.monthrange(year, month)[1]
    if _use_reads(conn, person_id):
        got = _snap_days(conn, year, month, account_id)
        return [{"day": _day_key(year, month, d),
                 "credit": round(got[_day_key(year, month, d)], 6) if _day_key(year, month, d) in got else None}
                for d in range(1, last + 1)]
    lo, hi = _month_start(year, month), _month_start(*_next(year, month))
    extra, args = _where(account_id, person_id)
    got = {d: c for d, c in conn.execute(
        "SELECT %s, SUM(u.credit) FROM usage u WHERE u.period_end >= ? AND u.period_end < ?%s GROUP BY 1"
        % (_DAY_SQL, extra), [lo, hi] + args)}
    return [{"day": _day_key(year, month, d),
             "credit": None if today is not None and _day_key(year, month, d) > today
             else round(got.get(_day_key(year, month, d), 0.0), 6)}
            for d in range(1, last + 1)]


def compare(conn, now: float, year: int, month: int, account_id=None, person_id=None) -> dict:
    """本月 1 号到「今天」对比上月 1 号到同一号（含当天）。看过去的月份时，本月取整月。
    上月比本月短（如 3 月 31 号比 2 月）时，上月取到月底。上月没有用量记录时 pct 为 None。"""
    cy, cm = current_month(now)
    days_this = calendar.monthrange(year, month)[1]
    upto = datetime.fromtimestamp(now, BEIJING).day if (year, month) == (cy, cm) else days_this
    py, pm = _prev(year, month)
    prev_upto = min(upto, calendar.monthrange(py, pm)[1])
    if _use_reads(conn, person_id):
        def upto_sum(y, m, n):
            got = {k: v for k, v in _snap_days(conn, y, m, account_id).items() if k <= _day_key(y, m, n)}
            return sum(got.values()), len(got)
        this_total, _ = upto_sum(year, month, upto)
        prev_total, prev_rows = upto_sum(py, pm, prev_upto)
    else:
        this_total, _ = _sum(conn, _month_start(year, month), _month_start(year, month) + upto * 86400,
                             account_id, person_id)
        prev_total, prev_rows = _sum(conn, _month_start(py, pm), _month_start(py, pm) + prev_upto * 86400,
                                     account_id, person_id)
    has_prev = prev_rows > 0 and prev_total > 0
    return {"this_month": "%04d-%02d" % (year, month), "prev_month": "%04d-%02d" % (py, pm),
            "this_days": upto, "prev_days": prev_upto,
            "this_total": round(this_total, 6), "prev_total": round(prev_total, 6),
            "diff": round(this_total - prev_total, 6),
            "prev_has_data": has_prev,
            "pct": round((this_total - prev_total) / prev_total * 100, 2) if has_prev else None}


def pool_quota_total(conn) -> tuple[float | None, int]:
    """号池总额度：没移出的号（含需重新登录的）、上限已知（> 0）的槽的上限之和。一个号有几个区域槽就加几份
    （美东、欧洲各是一份独立额度）。上限未知（<= 0）的槽不加，只数个数。返回 (总额度或 None, 上限未知的槽数)。"""
    total, known, unknown = 0.0, 0, 0
    for limit, status in conn.execute("SELECT s.quota_limit, a.status FROM account_slots s JOIN accounts a ON a.id = s.account_id "
                               "WHERE NOT " + db.REMOVED_SQL):
        if status == "relogin":
            continue
        if limit and limit > 0:
            total += limit
            known += 1
        else:
            unknown += 1
    return (total if known else None), unknown


def remaining_quota(conn, now: float, cfg=None) -> float:
    """现在还能借的额度合计：没移出、没到停借线的槽，上限 - 已用（超额算 0）。上限未知的槽不算。
    停借线和调度同一规则（scheduler.lines）；读数用 scheduler.effective_reading（重置日已过的旧读数按 0）。"""
    cfg = cfg or config.Config()
    sc = {"pool_stop_at": config.get(conn, cfg, "pool_stop_at"), "pool_switch_at": config.get(conn, cfg, "pool_switch_at")}
    total = 0.0
    for aid, over, used, limit, read_at, reset_day, status in conn.execute(
            "SELECT s.account_id, a.allow_overage, s.used, s.quota_limit, s.read_at, s.reset_day, a.status FROM account_slots s "
            "JOIN accounts a ON a.id = s.account_id WHERE NOT " + db.REMOVED_SQL):
        if status in ("relogin", "disabled"):       # 需重新登录、暂停借出的号借不出去，不算「还能借」
            continue
        if not limit or limit <= 0:
            continue
        slot = {"used": used, "read_at": read_at, "reset_day": reset_day, "limit": limit}
        used_now = scheduler.effective_reading(slot, now)[0]
        if used_now >= scheduler.lend_line({"allow_overage": bool(over)}, slot, sc):
            continue
        total += max(scheduler.lend_line({"allow_overage": bool(over)}, slot, sc) - used_now, 0.0)
    return total


def _first_record_ts(conn, use_reads: bool):
    """有记录的第一天的北京 0 点（epoch 秒）；一条记录都没有返回 None。"""
    if use_reads:
        day = first_snapshot_day(conn)
        return datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=BEIJING).timestamp() if day else None
    first = conn.execute("SELECT MIN(period_end) FROM usage").fetchone()[0]
    if first is None:
        return None
    return datetime.fromtimestamp(first, BEIJING).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def forecast(conn, now: float, cfg=None) -> dict:
    """月底预测，全池口径，不带账号、人员筛选。
    还能借的额度（remaining_quota）对比「近 7 天日均 x 到月底剩余天数」；日均的分母是有记录的天数。
    cfg 不传就用默认配置读停借线（库里 config 表调过的值照样生效）。"""
    year, month = current_month(now)
    lo, hi = _month_start(year, month), _month_start(*_next(year, month))
    days_in_month = calendar.monthrange(year, month)[1]
    elapsed = max((now - lo) / 86400, 1e-9)            # 本月到现在过了几天（带小数）
    reads = _use_reads(conn, None)
    first = _first_record_ts(conn, reads)
    today_start = datetime.fromtimestamp(now, BEIJING).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    win_start = max(today_start - (WINDOW_DAYS - 1) * 86400, lo, first if first is not None else lo)
    recorded = max((now - win_start) / 86400, 1e-9) if first is not None else 0.0
    if reads:
        got = _snap_days(conn, year, month)
        # 已用含接入号池之前的用量（和报告页「本月已用」同口径）；日均只看接入后的增量（got）。
        used, rows = sum(_snap_days(conn, year, month, with_baseline=True).values()), len(got)
        win_used = sum(v for k, v in got.items() if k >= datetime.fromtimestamp(win_start, BEIJING).strftime("%Y-%m-%d"))
    else:
        used, rows = _sum(conn, lo, min(hi, now + 1))
        win_used = _sum(conn, win_start, min(hi, now + 1))[0]
    avg = win_used / recorded if recorded > 0 else 0.0
    days_left = max((hi - now) / 86400, 0.0)
    projected = avg * days_left
    quota, unknown_slots = pool_quota_total(conn)
    remaining = remaining_quota(conn, now, cfg)
    out = {"month": "%04d-%02d" % (year, month), "method": "recent_avg_vs_remaining_quota",
           "source": "pool_reads" if reads else "device_reports",
           "elapsed_days": round(elapsed, 2), "recorded_days": round(recorded, 4), "days_left": round(days_left, 4),
           "days_in_month": days_in_month,
           "used_so_far": round(used, 6), "daily_avg": round(avg, 6),
           "predicted_month_total": round(used + projected, 6),
           "quota_total": quota, "remaining_quota": round(remaining, 6), "unknown_limit_slots": unknown_slots,
           "enough_data": rows > 0 and recorded >= MIN_DAYS_FOR_ALERT,
           "will_run_out": False, "exhaust_date": None, "resets_on": "%04d-%02d-01" % _next(year, month)}
    if quota is not None and avg > 0 and projected > remaining:
        at = now + remaining / avg * 86400
        out["will_run_out"], out["exhaust_date"] = True, datetime.fromtimestamp(at, BEIJING).strftime("%Y-%m-%d")
    return out


def trend(conn, now: float, year: int, month: int, account_id=None, person_id=None) -> dict:
    cy, cm = current_month(now)
    return {"month": "%04d-%02d" % (year, month), "timezone": "Asia/Shanghai",
            "today": _today(now), "as_of": datetime.fromtimestamp(now, BEIJING).strftime("%H:%M"),
            "source": "pool_reads" if _use_reads(conn, person_id) else "device_reports",
            "daily": daily(conn, year, month, account_id, person_id, now),
            "first_snapshot_day": first_snapshot_day(conn) if _use_reads(conn, person_id) else None,
            "compare": compare(conn, now, year, month, account_id, person_id),
            "forecast": forecast(conn, now) if (year, month) == (cy, cm) else None}


def snapshot_month_total(conn, year: int, month: int) -> float | None:
    """某北京月的全池用量（槽快照口径）；库里一份快照都没有时返回 None，调用方改用设备上报。"""
    if not _has_snapshots(conn):
        return None
    return round(sum(_snap_days(conn, year, month, with_baseline=True).values()), 6)
