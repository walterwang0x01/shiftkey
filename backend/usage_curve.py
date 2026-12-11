"""额度曲线：一个账号最近 7 天或 30 天每天用掉了多少，按 Kiro 区域各画一条线。

数据就是导出用量用的那份 daily.json（days[本机日期]["邮箱|ARN"]），这里只读不写。
每个点只有百分比和当天用了多少；邮箱和 ARN 只在内存里用，不出现在结果里。
"""
from __future__ import annotations

import datetime
import os

import account_store
import daily
import profile_picker
import regions

# 页面只提供这两档
RANGE_DAYS = (7, 30)


def _day_list(days, today):
    """从早到晚排的日期（ISO 字符串）：today 和它前面的 days-1 天，一共 days 天。"""
    end = today or datetime.date.today()
    return [(end - datetime.timedelta(days=back)).isoformat()
            for back in range(days - 1, -1, -1)]


def _previous_day(day):
    """前一个日历日的 ISO 字符串。"""
    return (datetime.date.fromisoformat(day) - datetime.timedelta(days=1)).isoformat()


def _number(value):
    """是数字（int / float，不算 bool）就返回 float，否则返回 None。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _email_of(store, name):
    """这份备份自己的 whoami.json 里的邮箱（小写）；读不到返回空串。

    只读文件，不跑 kiro-cli whoami，也不用账号列表（那个会跑 whoami，很慢）。"""
    path = os.path.join(store.acct_dir(name), "whoami.json")
    who = account_store.parse_whoami(store._read_text(path))
    return (who.get("email") or "").strip().lower()


def _slots_of_email(data, email):
    """这个邮箱每一格每一天的读数：{区域代码: {日期: (seen_at, used, limit)}}。

    同一个邮箱、同一个区域有几个 ARN 时合成一条线：同一天取 seen_at 最大的那条。
    条目不是字典、used 或 limit 不是数字的那一格那一天，当作没有记录。"""
    slots = {}
    for day, entries in (data.get("days") or {}).items():
        if not isinstance(day, str) or not isinstance(entries, dict):
            continue
        for key, entry in entries.items():
            if not isinstance(key, str) or "|" not in key:
                continue
            key_email, _sep, arn = key.partition("|")
            if key_email.strip().lower() != email or not isinstance(entry, dict):
                continue
            used = _number(entry.get("used"))
            if used is None:
                continue
            limit = _number(entry.get("limit"))
            if limit is None:
                continue
            seen_at = _number(entry.get("seen_at")) or 0.0
            region = profile_picker.region_of(arn)
            cells = slots.setdefault(region, {})
            seen = cells.get(day)
            if seen is None or seen_at >= seen[0]:
                cells[day] = (seen_at, used, limit)
    return slots


def _points(dates, cells):
    """一条线的点：范围里的每一天一个；那天没有记录就是 None（页面上断开）。

    used_that_day 和导出 CSV 的算法一样：只和同一格前一个日历日的那条比（前一天在
    范围外也比），前一天没有记录是 None，比前一天少（重置）就用当天的 used。"""
    points = []
    for day in dates:
        cell = cells.get(day)
        if cell is None:
            points.append(None)
            continue
        _seen_at, used, limit = cell
        before = cells.get(_previous_day(day))
        if before is None:
            used_that_day = None
        elif used - before[1] < 0:
            used_that_day = used
        else:
            used_that_day = used - before[1]
        points.append({"date": day, "used": used, "limit": limit,
                       "pct": round(used / limit * 100, 1) if limit > 0 else None,
                       "used_that_day": used_that_day})
    return points


def curve(store, name, days, root=None, today=None):
    """这个账号最近 days 天每天的额度：{"days": [...], "series": [...]}。

    没有这份备份返回 None；days 只认 7 和 30，别的抛 ValueError。读不到邮箱、
    这段时间一条记录都没有时 series 是空列表。范围里一个点都没有的区域不出线；
    别的线按区域代码排序。结果里不放邮箱，也不放 ARN。"""
    if days not in RANGE_DAYS:
        raise ValueError("days must be 7 or 30")
    if not store.exists(name):
        return None
    dates = _day_list(days, today)
    email = _email_of(store, name)
    if not email:
        return {"days": dates, "series": []}
    slots = _slots_of_email(daily.load(root), email)
    series = []
    for region, cells in sorted(slots.items()):
        points = _points(dates, cells)
        if all(point is None for point in points):
            continue
        series.append({"region": region, "label": regions.kiro_label(region),
                       "points": points})
    return {"days": dates, "series": series}
