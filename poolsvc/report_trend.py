"""报告页的趋势数据：每日用量曲线、本月对比上月同期、月底预测。

只读 usage 表（设备上报的用量包，和现有报告的「全池用量」同一份数据），不新增上报。
没用 used_delta：它按 UTC 日累加，切不成北京日，也没有人员维度。
时区：按天切分一律用北京时间（Asia/Shanghai，固定 UTC+8，中国不用夏令时）。
月份也按北京时间切，所以本模块的「本月」和现有 /reports 接口（按 UTC 切月）在月初月末 8 小时内可能差一点。
额度每月 1 号重置，这里按北京时间 1 号 00:00 算月底。
shortcut: 预测是按日均直线估的，没算周末、节假日、新入池的号；要更准再按星期几加权。
"""
from __future__ import annotations

import calendar
from datetime import datetime, timedelta, timezone

BEIJING = timezone(timedelta(hours=8))
MIN_DAYS_FOR_ALERT = 3     # 本月过了不到 3 天，日均不稳，不触发告警（接口仍返回预测）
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


def _sum(conn, lo: float, hi: float, account_id=None, person_id=None) -> tuple[float, int]:
    """[lo, hi) 内的用量合计和行数。"""
    extra, args = _where(account_id, person_id)
    total, n = conn.execute("SELECT COALESCE(SUM(u.credit),0), COUNT(*) FROM usage u "
                            "WHERE u.period_end >= ? AND u.period_end < ?" + extra, [lo, hi] + args).fetchone()
    return float(total), int(n)


def daily(conn, year: int, month: int, account_id=None, person_id=None) -> list[dict]:
    """本月每一天（没用量的天补 0）：[{"day": "2026-12-03", "credit": 12.5}, ...]。"""
    lo, hi = _month_start(year, month), _month_start(*_next(year, month))
    extra, args = _where(account_id, person_id)
    got = {d: c for d, c in conn.execute(
        "SELECT %s, SUM(u.credit) FROM usage u WHERE u.period_end >= ? AND u.period_end < ?%s GROUP BY 1"
        % (_DAY_SQL, extra), [lo, hi] + args)}
    return [{"day": "%04d-%02d-%02d" % (year, month, d), "credit": round(got.get("%04d-%02d-%02d" % (year, month, d), 0.0), 6)}
            for d in range(1, calendar.monthrange(year, month)[1] + 1)]


def compare(conn, now: float, year: int, month: int, account_id=None, person_id=None) -> dict:
    """本月 1 号到「今天」对比上月 1 号到同一号（含当天）。看过去的月份时，本月取整月。
    上月比本月短（如 3 月 31 号比 2 月）时，上月取到月底。上月没有用量记录时 pct 为 None。"""
    cy, cm = current_month(now)
    days_this = calendar.monthrange(year, month)[1]
    upto = datetime.fromtimestamp(now, BEIJING).day if (year, month) == (cy, cm) else days_this
    py, pm = _prev(year, month)
    prev_upto = min(upto, calendar.monthrange(py, pm)[1])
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
    """号池总额度：没停用的号、上限已知（> 0）的槽的上限之和。返回 (总额度或 None, 上限未知的槽数)。"""
    total, known, unknown = 0.0, 0, 0
    for limit, in conn.execute("SELECT s.quota_limit FROM account_slots s JOIN accounts a ON a.id = s.account_id "
                               "WHERE a.status != 'disabled'"):
        if limit and limit > 0:
            total += limit
            known += 1
        else:
            unknown += 1
    return (total if known else None), unknown


def forecast(conn, now: float) -> dict:
    """按本月到现在的日均速度（直线）估月底用量，和号池总额度比。全池口径，不带账号、人员筛选。"""
    year, month = current_month(now)
    lo, hi = _month_start(year, month), _month_start(*_next(year, month))
    days_in_month = calendar.monthrange(year, month)[1]
    elapsed = max((now - lo) / 86400, 1e-9)            # 到现在过了几天（带小数）
    used, rows = _sum(conn, lo, min(hi, now + 1))
    avg = used / elapsed
    predicted = avg * days_in_month
    quota, unknown_slots = pool_quota_total(conn)
    out = {"month": "%04d-%02d" % (year, month), "method": "linear_daily_average",
           "elapsed_days": round(elapsed, 2), "days_in_month": days_in_month,
           "used_so_far": round(used, 6), "daily_avg": round(avg, 6),
           "predicted_month_total": round(predicted, 6),
           "quota_total": quota, "unknown_limit_slots": unknown_slots,
           "enough_data": rows > 0 and elapsed >= MIN_DAYS_FOR_ALERT,
           "will_run_out": False, "exhaust_date": None, "resets_on": "%04d-%02d-01" % _next(year, month)}
    if quota is not None and avg > 0:
        if used >= quota:
            out["will_run_out"], out["exhaust_date"] = True, datetime.fromtimestamp(now, BEIJING).strftime("%Y-%m-%d")
        else:
            at = now + (quota - used) / avg * 86400
            if at < hi:
                out["will_run_out"], out["exhaust_date"] = True, datetime.fromtimestamp(at, BEIJING).strftime("%Y-%m-%d")
    return out


def trend(conn, now: float, year: int, month: int, account_id=None, person_id=None) -> dict:
    cy, cm = current_month(now)
    return {"month": "%04d-%02d" % (year, month), "timezone": "Asia/Shanghai",
            "daily": daily(conn, year, month, account_id, person_id),
            "compare": compare(conn, now, year, month, account_id, person_id),
            "forecast": forecast(conn, now) if (year, month) == (cy, cm) else None}
