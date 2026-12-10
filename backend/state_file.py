"""把当前状态写成 ~/.shiftkey/state.json，给菜单栏工具（比如 SwiftBar）读。

只放账号名、备注、区域代码和名称、数字、状态：没有邮箱、ARN 和令牌。
给人看的那几行在 menu 里，SwiftBar 拿竖线当分隔符，所以备注里的竖线换成斜杠。
"""
from __future__ import annotations

import json
import os
import time

import account_store
import i18n
import notes
import pool_state
import profile_picker
import regions

VERSION = 1
FILE = "state.json"

# 一格的状态：页面上那几级提醒、登录过期、没开通 Kiro、别的错误、没有读数
OK, NEAR, FULL, OVER = "ok", "near", "full", "over"
EXPIRED, NO_KIRO, ERROR, UNKNOWN = "expired", "no_kiro", "error", "unknown"


def slot_status(slot, threshold):
    """这一格的状态，只按 kind、读数和提醒级别算，不拿文字比。"""
    level = pool_state.alert_level(slot.get("reading"), threshold)
    if level:
        return level
    error = slot.get("error") or {}
    kind = error.get("kind") if isinstance(error, dict) else ""
    if kind == "auth":
        return EXPIRED
    if kind == "no_kiro":
        return NO_KIRO
    if kind:
        return ERROR
    if not isinstance(slot.get("reading"), dict):
        return UNKNOWN
    return OK


def _pct(value):
    """百分比给菜单栏看：四舍五入成整数；没有读数返回 None。"""
    try:
        return str(int(round(float(value))))
    except (TypeError, ValueError):
        return None


def _identity(slot, note_of):
    """一格的「名字（备注）」和区域，current / next / slots 都用它。"""
    name = slot.get("name") or ""
    region = profile_picker.region_of(slot.get("arn") or "")
    return {"name": name, "note": note_of(name), "region": region,
            "region_label": regions.kiro_label(region)}


def _numbers(reading):
    return {"percentage": reading.get("percentage"), "used": reading.get("used"),
            "limit": reading.get("limit"), "resets": reading.get("resets") or ""}


def build(view, cfg, auto_status=None, store=None, now=None):
    """拼出 state.json 的内容。

    view 是 PoolState.view() 的结果，cfg 是 settings.load() 的结果，auto_status 是
    带 status 的那份状态（pool.json 或 AutoSwitch.status_view()）。store 只用来读备注。
    """
    threshold = cfg.get("threshold", pool_state.THRESHOLD)
    stamp = int(time.time() if now is None else now)

    def note_of(name):
        return notes.read(store, name) if store is not None else ""

    slots = view.get("slots") or []
    cur = next((s for s in slots if s.get("current")), None)
    data = {"version": VERSION, "updated_at": stamp,
            "current": None, "next": None,
            "auto_switch": {"enabled": bool(cfg.get("auto_switch")),
                            "threshold": threshold,
                            "pick": cfg.get("pick", "order"),
                            "status": str((auto_status or {}).get("status") or "")},
            "slots": []}
    for slot in slots:
        entry = _identity(slot, note_of)
        entry["current"] = bool(slot.get("current"))
        entry.update(_numbers(slot.get("reading") or {}))
        entry["status"] = slot_status(slot, threshold)
        data["slots"].append(entry)
    if cur is not None:
        entry = _identity(cur, note_of)
        entry.update(_numbers(cur.get("reading") or {}))
        entry["status"] = slot_status(cur, threshold)
        data["current"] = entry
    if view.get("next"):
        data["next"] = _identity(view["next"], note_of)
    data["menu"] = menu_of(data, stamp)
    return data


def _label(entry):
    """给菜单栏看的名字：有备注就写成「名字（备注）」，竖线换成斜杠。"""
    name = str(entry.get("name") or "")
    note = str(entry.get("note") or "").replace("|", "/")
    return i18n.t("state_file.with_note", name=name, note=note) if note else name


def _state_text(entry):
    """一格在菜单里写什么：已用多少，或者登录过期、没开通 Kiro、读不到。"""
    pct = _pct(entry.get("percentage"))
    if pct is not None:
        return i18n.t("state_file.used", pct=pct)
    status = entry.get("status")
    if status == EXPIRED:
        return i18n.t("state_file.expired")
    if status == NO_KIRO:
        return i18n.t("state_file.no_kiro")
    return i18n.t("state_file.unread")


def menu_of(data, now):
    """菜单栏上显示的第一行和下拉里的几行，用换行连起来。"""
    cur = data.get("current") or None
    pct = _pct((cur or {}).get("percentage"))
    lines = [i18n.t("state_file.title", pct=pct) if pct is not None
             else i18n.t("state_file.title_unknown"), "---"]
    if cur:
        lines.append(i18n.t("state_file.current", name=_label(cur),
                            region=cur.get("region_label") or "",
                            pct=pct or "?",
                            resets=cur.get("resets") or i18n.t("state_file.no_reset")))
    else:
        lines.append(i18n.t("state_file.no_current"))
    nxt = data.get("next")
    lines.append(i18n.t("state_file.next", name=_label(nxt), region=nxt.get("region_label") or "")
                 if nxt else i18n.t("state_file.no_next"))
    for entry in data.get("slots") or []:
        lines.append(i18n.t("state_file.slot", name=_label(entry),
                            region=entry.get("region_label") or "",
                            state=_state_text(entry)))
    auto = data.get("auto_switch") or {}
    lines.append(i18n.t("state_file.auto_on", line=auto.get("threshold")) if auto.get("enabled")
                 else i18n.t("state_file.auto_off"))
    clock = time.strftime("%H:%M", time.localtime(now))
    lines.append(i18n.t("state_file.updated", clock=clock))
    return "\n".join(lines)


def _comparable(data):
    """比「内容有没有变」时用的样子：去掉 updated_at 和「更新于」那一行。"""
    out = dict(data)
    out.pop("updated_at", None)
    lines = str(out.get("menu") or "").split("\n")
    if lines and lines[-1].startswith(i18n.t("state_file.updated", clock="")):
        lines = lines[:-1]
    out["menu"] = "\n".join(lines)
    return out


def _same_as_saved(path, data):
    try:
        with open(path, encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        return False
    return isinstance(old, dict) and _comparable(old) == _comparable(data)


def write(root, data):
    """写 <root>/state.json（权限 600，先写临时文件再改名）。写没写成都算了，不影响别的。

    除了 updated_at 和「更新于」那一行，内容和上次一样就不写，免得每分钟都动一次文件。
    """
    try:
        path = os.path.join(root, FILE)
        if _same_as_saved(path, data):
            return False
        os.makedirs(root, mode=0o700, exist_ok=True)
        account_store._replace_file(path, json.dumps(data, ensure_ascii=False))
        return True
    except Exception:
        return False
