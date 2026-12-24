"""usage_probe：客户端每次续租带来的「本机读用量读到了什么」。按设备只存最近一次。

只收白名单里的字段，类型不对的数字当 0、不是类型名的 error 当空、太长的字符串截掉；
整份不是对象就当没带。永远不让续租因为它失败。人员和设备页通过 view() 拿到它。
"""
from __future__ import annotations

import json
import re

from .http_app import rfc3339

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,59}$")
_INTS = ("sessions", "rows", "v2_turns", "dropped")
_EXTRA_INTS = ("homes", "homes_read", "sessions", "rows", "by_fp", "by_segment", "dropped")
_TIME = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")


def _text(v, limit):
    if not isinstance(v, str) or any(ord(c) < 32 or ord(c) == 127 for c in v):
        return ""
    return v[:limit]


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 10_000_000 else 0


def _clean_extra(raw):
    """其他 HOME（Loop 等）的读取情况：只收计数、最多 6 条 {glob, homes}、出错类型名。"""
    if not isinstance(raw, dict) or not any(k in raw for k in _EXTRA_INTS):
        return None
    out = {k: _int(raw.get(k)) for k in _EXTRA_INTS}
    roots = raw.get("roots")
    out["roots"] = [{"glob": _text(r.get("glob"), 120), "homes": _int(r.get("homes"))}
                    for r in roots[:6] if isinstance(r, dict)] if isinstance(roots, list) else []
    err = raw.get("error")
    out["error"] = err if isinstance(err, str) and _NAME.match(err) else ""
    return out


def clean(raw):
    """收到的 usage_probe -> 干净的 dict；不是对象返回 None。"""
    if not isinstance(raw, dict):
        return None
    out = {"v": 1, "home": _text(raw.get("home"), 200), "user": _text(raw.get("user"), 64),
           "v2_db": raw.get("v2_db") is True, "v3_dir": raw.get("v3_dir") is True}
    for k in _INTS:
        v = raw.get(k)
        out[k] = v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 10_000_000 else 0
    last = raw.get("last_turn_at")
    out["last_turn_at"] = last if isinstance(last, str) and _TIME.match(last) else None
    err = raw.get("error")
    out["error"] = err if isinstance(err, str) and _NAME.match(err) else ""
    extra = _clean_extra(raw.get("extra"))
    if extra is not None:
        out["extra"] = extra
    return out


def store(conn, device_id, raw, now):
    """续租里带了 usage_probe 就覆盖这台设备上一次的；没带或不合格什么都不改。"""
    probe = clean(raw)
    if probe is None or not device_id:
        return
    conn.execute("UPDATE devices SET usage_probe=?, usage_probe_at=? WHERE id=?",
                 (json.dumps(probe, sort_keys=True), now, device_id))


def view(conn, device_id):
    """人员页给每台设备带的 usage_probe：没收到过（老客户端）返回 None。"""
    row = conn.execute("SELECT usage_probe, usage_probe_at FROM devices WHERE id=?", (device_id,)).fetchone()
    if not row or not row[0]:
        return None
    try:
        probe = json.loads(row[0])
    except ValueError:
        return None
    probe["at"] = rfc3339(row[1]) if row[1] is not None else None
    return probe
