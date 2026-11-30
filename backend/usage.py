"""今日用量：`~/.kiro/crew/usage/tokens/<今天>.jsonl` 的整机合计。

文件里每行没有账号字段（只有 agent/model/provider/slot/cost/credits/...），
所以分不到具体账号，只能给一个整机合计。读不出来就返回 None，页面显示「—」，
绝不编数字。
"""
from __future__ import annotations

import datetime
import json
import os

HOME = os.path.expanduser("~")
USAGE_DIR = os.path.join(HOME, ".kiro", "crew", "usage", "tokens")


def today_path(day=None, directory=None):
    day = day or datetime.date.today().isoformat()
    return os.path.join(directory or USAGE_DIR, f"{day}.jsonl")


def today_usage(path=None, day=None, directory=None):
    """返回 {credits, cost, rows}；文件不存在或读不了返回 None。"""
    target = path or today_path(day=day, directory=directory)
    if not os.path.isfile(target):
        return None
    credits = 0.0
    cost = 0.0
    rows = 0
    try:
        with open(target, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                if not isinstance(row, dict):
                    continue
                rows += 1
                value = row.get("credits")
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    credits += float(value)
                value = row.get("cost")
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    cost += float(value)
    except Exception:
        return None
    if rows == 0:
        return None
    return {"credits": round(credits, 4), "cost": round(cost, 6), "rows": rows}
