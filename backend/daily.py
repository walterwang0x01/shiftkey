"""每日用量 ~/.shiftkey/daily.json：每一格按本机日期记一条当天最后看到的读数。

每次刷新额度时随 record_pool 一起记（同格同天只留最后一条）；第一次建文件时用
usage_history 的采样点（只有最近 8 天）把前面的日子补上。只存数字，不存令牌。
"""
from __future__ import annotations

import datetime
import json
import os
import threading

import account_store
import pool_state
import usage_history

KEEP_DAYS = 400

_LOCK = threading.Lock()


def _path(root=None):
    return os.path.join(root or pool_state.ROOT, "daily.json")


def local_day(ts):
    """采样时刻对应的本机日期（ISO 字符串）。"""
    return datetime.datetime.fromtimestamp(ts).date().isoformat()


def load(root=None):
    """读日用量。文件不在、坏了、结构不对时返回空结构。"""
    try:
        with open(_path(root), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {"version": 1, "days": {}}
    if not isinstance(data, dict) or not isinstance(data.get("days"), dict):
        return {"version": 1, "days": {}}
    days = {}
    for day, slots in data["days"].items():
        if isinstance(day, str) and isinstance(slots, dict):
            days[day] = slots
    return {"version": 1, "days": days}


def save(data, root=None):
    """写回 daily.json（0600，先写临时文件再改名）。"""
    account_store.ensure_private_dir(root or pool_state.ROOT)
    account_store._replace_file(_path(root), json.dumps(data, ensure_ascii=False))


def record(root, email, arn, reading, day=None, now=None):
    """记一条日用量。day 为空按 now 的本机日期；同格同天只留最后一条。"""
    if not isinstance(reading, dict) or not email or not arn:
        return False
    now = int(now if now is not None else 0)
    day = day or local_day(now)
    key = pool_state.slot_key(email, arn)

    def number(name):
        try:
            return float(reading.get(name) or 0)
        except (TypeError, ValueError):
            return 0.0
    entry = {"used": number("used"), "limit": number("limit"),
             "plan": str(reading.get("plan") or ""),
             "overage": str(reading.get("overage") or ""),
             "overage_used": number("overage_used"),
             "resets": str(reading.get("resets") or ""),
             "seen_at": now}
    with _LOCK:
        data = load(root)
        days = data["days"]
        days.setdefault(day, {})[key] = entry
        for stale in sorted(days)[:-KEEP_DAYS]:
            days.pop(stale)
        try:
            save(data, root)
            return True
        except OSError:
            return False


def backfill_from_history(root=None, day_of=None):
    """第一次建 daily.json 时，用 history.json 的采样点补前面的日子。

    每格每天取最后一个点；套餐和超额状态拿不到就留空。已经有 daily.json 就不动。"""
    root = root or pool_state.ROOT
    if os.path.exists(_path(root)):
        return 0
    history = usage_history.load(root)
    with _LOCK:
        if os.path.exists(_path(root)):
            return 0
        days = {}
        for key, points in (history.get("slots") or {}).items():
            for point in points:
                day = (day_of or local_day)(point.get("at"))
                days.setdefault(day, {})[key] = {
                    "used": point.get("used") or 0.0, "limit": point.get("limit") or 0.0,
                    "plan": "", "overage": "", "overage_used": 0.0,
                    "resets": point.get("resets") or "",
                    "seen_at": point.get("at")}
        data = {"version": 1, "days": days}
        try:
            save(data, root)
        except OSError:
            return 0
        return sum(len(v) for v in days.values())
