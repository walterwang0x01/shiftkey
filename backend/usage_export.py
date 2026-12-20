"""用量导出：把日用量导成 CSV，写到「导出」用的同一个目录。

CSV 每行是一格一天；used_that_day 是比前一个日历日多用了多少（前一天没有记录
就留空），中间重置过（已用变少）就用当天的已用，绝不出负数。表格软件的公式
注入按惯例在危险前缀前加一个 '。
"""
from __future__ import annotations

import csv
import datetime
import os

import account_store
import daily
import export_import
import i18n
import pool_state
import profile_picker
import regions
import os_select

RANGES = ("this_month", "last_month", "last_30_days")


def _fmt_cost(overage_used):
    """超额花费估算：每个 $0.04。"""
    return round(float(overage_used or 0) * pool_state.OVERAGE_PRICE, 2)


def _csv_safe(value):
    """以 = + - @ Tab 回车开头的格子文本前面加一个 '，免得被表格软件当公式。"""
    text = str(value if value is not None else "")
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _range_days(range_name, today=None):
    """把 range 换成 (起始日, 结束日) 的 ISO 字符串。range 不对返回 None。"""
    today = today or datetime.date.today()
    if range_name == "this_month":
        start = today.replace(day=1)
        return start.isoformat(), today.isoformat()
    if range_name == "last_month":
        first = today.replace(day=1)
        last_of_prev = first - datetime.timedelta(days=1)
        start = last_of_prev.replace(day=1)
        return start.isoformat(), last_of_prev.isoformat()
    if range_name == "last_30_days":
        start = today - datetime.timedelta(days=29)
        return start.isoformat(), today.isoformat()
    return None


def _name_of(store, email):
    """格子的备份名：按邮箱在账号列表里找；找不到就留空——CSV 不写邮箱。"""
    try:
        result = store.list_accounts()
    except Exception:
        return ""
    for acc in result.get("accounts", []):
        if (acc.get("email") or "").lower() == (email or "").lower():
            return acc.get("name") or ""
    return ""


def export_usage(store, range_name, root=None, now=None, day_range=None):
    """导出指定范围的用量 CSV。返回 (路径, 行数)；range 不对抛 ExportError。"""
    if range_name not in RANGES:
        raise export_import.ExportError(i18n.t("usage_export.bad_range"))
    root = root or pool_state.ROOT
    now = now if now is not None else datetime.datetime.now().timestamp()
    today = datetime.date.today()
    bounds = day_range or _range_days(range_name, today)
    start_day, end_day = bounds
    data = daily.load(root)
    names = {}

    rows = []
    for day in sorted(data["days"]):
        if not (start_day <= day <= end_day):
            continue
        for key, entry in sorted(data["days"][day].items()):
            email, _, arn = key.partition("|")
            email = email.lower()
            names.setdefault(email, _name_of(store, email))
            region = regions.kiro_label(profile_picker.region_of(arn))
            used = float(entry.get("used") or 0)
            limit = float(entry.get("limit") or 0)
            overage_used = float(entry.get("overage_used") or 0)
            rows.append({
                "date": day, "account": names[email], "region": region,
                "email": email, "plan": entry.get("plan") or "", "used": used,
                "limit": limit, "overage_used": overage_used,
                "overage_cost_usd_estimate": _fmt_cost(overage_used),
                "resets": entry.get("resets") or "",
            })

    # used_that_day：只和同一格（邮箱+区域）「前一个日历日」的那条比；前一天的
    # 记录在区间外也算（比如「最近 30 天」的第一天，就和它前一天比），前一天
    # 没有记录（daily.json 里没有，或后台那天没开）就留空，不填当天的累计，
    # 也不填几天的合计。已用变少（重置）就用当天的已用，绝不出负数。
    # email 只在内存里用，不写进 CSV。
    by_day = {}
    for day_iso, entries in data["days"].items():
        if not isinstance(entries, dict):
            continue
        slots = {}
        for key, entry in sorted(entries.items()):
            if not isinstance(entry, dict):
                continue
            email, _, arn = key.partition("|")
            try:
                used = float(entry.get("used") or 0)
            except (TypeError, ValueError):
                continue
            label = regions.kiro_label(profile_picker.region_of(arn))
            slots[email.lower() + "|" + label] = used
        by_day[day_iso] = slots
    for row in rows:
        prev_day = (datetime.date.fromisoformat(row["date"])
                    - datetime.timedelta(days=1)).isoformat()
        prev = by_day.get(prev_day, {}).get(row["email"] + "|" + row["region"])
        if prev is None:
            row["used_that_day"] = None            # 前一天没有记录：留空
        elif row["used"] - prev < 0:
            row["used_that_day"] = row["used"]     # 重置：用当天的已用
        else:
            row["used_that_day"] = row["used"] - prev

    directory = export_import.default_export_dir()
    base = datetime.datetime.fromtimestamp(now).strftime("%Y%m%d-%H%M%S")
    path = _write_csv(directory, f"shiftkey-usage-{base}", rows)
    return path, len(rows)


def _write_csv(directory, base, rows):
    """写 CSV；同名就换 <基础名>-1、-2 的序号名，扩展名始终是 .csv，绝不覆盖，
    权限 0600。"""
    path = os.path.join(directory, base + ".csv")
    i = 1
    while os.path.exists(path):
        path = os.path.join(directory, f"{base}-{i}.csv")
        i += 1
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["date", "account", "region", "plan", "used", "used_that_day",
                             "limit", "overage_used", "overage_cost_usd_estimate", "resets"])
            for row in rows:
                writer.writerow([
                    _csv_safe(row["date"]), _csv_safe(row["account"]),
                    _csv_safe(row["region"]), _csv_safe(row["plan"]),
                    row["used"], row["used_that_day"], row["limit"],
                    row["overage_used"], row["overage_cost_usd_estimate"],
                    _csv_safe(row["resets"]),
                ])
    except Exception:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise
    os_select.current().chmod_private(path, 0o600)
    return path
