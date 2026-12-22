"""账号池额度采样与用完预测；只保存数字，不保存令牌。

历史文件和 pool.json 共用调用方传入的配置根目录。写入采用同目录临时文件
加 os.replace，避免读取额度时看到半截 JSON。
"""
from __future__ import annotations

import datetime
import json
import math
import os
import tempfile
import threading

import os_select

SAMPLE_INTERVAL = 5 * 60
KEEP_SECONDS = 8 * 24 * 60 * 60
RATE_WINDOW = 2 * 60 * 60
DAY_SECONDS = 24 * 60 * 60
MIN_RATE_SPAN = 20 * 60
RATE_EPSILON = 1e-6
_LOCK = threading.RLock()


def _path(root):
    """返回指定配置根目录下的 history.json 路径。"""
    return os.path.join(root, "history.json")


def _blank():
    """返回空的历史数据结构。"""
    return {"version": 1, "slots": {}}


def _number(value):
    """把有限数字转成 float；无效输入返回 None。"""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _point(value):
    """校验并规范化一个采样点，损坏的数据返回 None。"""
    if not isinstance(value, dict):
        return None
    at = _number(value.get("at"))
    used = _number(value.get("used"))
    limit = _number(value.get("limit"))
    if at is None or used is None or limit is None or limit <= 0:
        return None
    resets = value.get("resets")
    return {"at": at, "used": used, "limit": limit, "resets": resets if isinstance(resets, str) else ""}


def load(root):
    """读取历史；文件不存在、损坏或结构不对时返回空历史。"""
    try:
        with open(_path(root), encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, ValueError):
        return _blank()
    if not isinstance(raw, dict) or not isinstance(raw.get("slots"), dict):
        return _blank()
    slots = {}
    for key, values in raw["slots"].items():
        if not isinstance(key, str) or not isinstance(values, list):
            continue
        points = [_point(item) for item in values]
        slots[key] = sorted((item for item in points if item is not None), key=lambda item: item["at"])
    return {"version": 1, "slots": slots}


def _save(root, data):
    """以 0600 权限原子写入历史，失败时清理临时文件并保留旧文件。"""
    path = _path(root)
    OS = os_select.current()
    os.makedirs(root, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=root, prefix=".history-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, allow_nan=False)
        OS.chmod_private(tmp, 0o600)
        OS.replace_file(tmp, path)
    except (OSError, ValueError):
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def record(root, key, reading, now):
    """记录一格的额度采样；五分钟内去重、只丢八天以前的，写失败不影响读额度。"""
    at = _number(now)
    point = _point(dict(reading or {}, at=at)) if at is not None else None
    if point is None or not isinstance(key, str) or not key:
        return False
    with _LOCK:
        data = load(root)
        points = data["slots"].get(key, [])
        cutoff = at - KEEP_SECONDS
        # 时间往回拨时，比这次更晚的点也要留着；只清掉真的过期的。
        kept = [item for item in points if item["at"] >= cutoff]
        if any(abs(at - item["at"]) < SAMPLE_INTERVAL for item in kept):
            if len(kept) != len(points):
                data["slots"][key] = kept
                try:
                    _save(root, data)
                except (OSError, ValueError):
                    return False
            return False
        kept.append(point)
        kept.sort(key=lambda item: item["at"])
        data["slots"][key] = kept
        try:
            _save(root, data)
        except (OSError, ValueError):
            return False
        return True


def _monotonic_suffix(points):
    """去掉最后一次用量下降之前的点，使重置后的速度和用量不为负。"""
    start = 0
    for index in range(1, len(points)):
        if points[index]["used"] < points[index - 1]["used"]:
            start = index
    return points[start:]


def _reset_timestamp(text):
    """把 YYYY-MM-DD 重置日期按本机午夜转成时间戳，无效日期返回 None。"""
    try:
        day = datetime.date.fromisoformat(text)
        return datetime.datetime.combine(day, datetime.time.min).timestamp()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def forecast(data, key, reading, now, line=95, amount=None):
    """从这次读数出发预测到切换线（line，默认 95）的时间，并计算同周期最近 24 小时用量。

    周期取这次读数的重置日，估算也从这次已用起算；速度仍用当前周期最近两小时的
    历史点，最后一次用量下降被视为新的单调区段。返回结构可直接放入 API，
    estimate_at 是 Unix 时间戳；line 和 window_hours 一并返回，页面据此说话。
    amount 是固定用量线（只给显示用）：给了就按已用量到这个数算，并原样返回 amount。
    """
    at = _number(now)
    current = _point(dict(reading or {}, at=at)) if at is not None else None
    result = {"status": "insufficient", "estimate_at": None,
              "seconds_remaining": None, "used_24h": None,
              "line": line, "window_hours": int(RATE_WINDOW / 3600)}
    if amount:
        result["amount"] = amount
    if at is None or current is None:
        return result
    raw_points = data.get("slots", {}).get(key, []) if isinstance(data, dict) else []
    points = [_point(item) for item in raw_points] if isinstance(raw_points, list) else []
    points = sorted((item for item in points if item is not None and item["at"] <= at),
                    key=lambda item: item["at"])
    points = sorted(points + [current], key=lambda item: item["at"])

    period = current["resets"]
    same_period = [item for item in points if item["resets"] == period]
    day_points = _monotonic_suffix([item for item in same_period
                                    if at - DAY_SECONDS <= item["at"] <= at])
    if day_points:
        result["used_24h"] = max(0.0, day_points[-1]["used"] - day_points[0]["used"])

    target = current["limit"] * line / 100
    if amount:
        target = amount
    if current["used"] >= target:
        result["status"] = "passed"
        return result

    rate_points = _monotonic_suffix([item for item in same_period
                                     if at - RATE_WINDOW <= item["at"] <= at])
    if len(rate_points) < 2 or at - rate_points[0]["at"] < MIN_RATE_SPAN:
        return result
    elapsed = rate_points[-1]["at"] - rate_points[0]["at"]
    if elapsed <= 0:
        return result
    rate = (rate_points[-1]["used"] - rate_points[0]["used"]) / elapsed
    if rate <= RATE_EPSILON:
        result["status"] = "inactive"
        return result

    estimate_at = at + (target - current["used"]) / rate
    result["estimate_at"] = int(round(estimate_at))
    result["seconds_remaining"] = max(0, int(round(estimate_at - at)))
    reset_at = _reset_timestamp(period)
    if reset_at is not None and estimate_at > reset_at:
        result["status"] = "beyond_reset"
    else:
        result["status"] = "estimate"
    return result
