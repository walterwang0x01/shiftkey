"""记账路由：收设备上报的用量包，按人、按设备、按号记账（v8 第 7.2 节，接口 4.7、4.8）。

公开函数 accept_usage_report(conn, person_id, device_id, report) -> dict：
  - 本文件的 POST /api/v1/usage/report 调它；
  - T08 的续租路由收到嵌入的 usage_report 时也调它（由 T27 集成时接上）。
  返回 {"accepted": bool, "recorded_credit": number}。
  包不合法抛 ApiError(400 invalid_request)；items 里有这个人从没借过的号，
  抛 ApiError(403 account_not_leased)，整包不记。
  在已开启的事务里调用时沿用外层事务；否则自己开一个事务（整包同成同败）。

人由设备令牌决定，包里没有 person_id，所以记不到别人名下。
usage 表的主键是 report_id，而一个包可有多个号，所以每一项存成一行，
行主键 = "<person_id>|<report_id>#<序号>"。按人加前缀，两个人撞同一个 report_id 不会互相吞掉。
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone

from . import auth, db, routes_device_self
from .auth import ApiError

_REPORT_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")   # 不许含 # 和 |，行主键靠它们分段
MAX_ITEMS = 200


def _bad(msg: str) -> ApiError:
    return ApiError(400, "invalid_request", msg)


def _parse_time(value, field: str) -> float:
    if not isinstance(value, str):
        raise _bad("%s 须是时间字符串" % field)
    s = value.strip()
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        raise _bad("%s 不是 RFC 3339 时间" % field)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _validate(report) -> tuple[str, list[tuple[str, float, float, float]]]:
    """校验上报包。返回 (report_id, [(account_id, start, end, credit), ...])。"""
    if not isinstance(report, dict):
        raise _bad("上报包须是对象")
    rid = report.get("report_id")
    if not isinstance(rid, str) or not _REPORT_ID_RE.match(rid):
        raise _bad("report_id 不合法")
    p0 = _parse_time(report.get("period_start"), "period_start")
    p1 = _parse_time(report.get("period_end"), "period_end")
    if p1 < p0:
        raise _bad("period_end 早于 period_start")
    items = report.get("items")
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        raise _bad("items 须是数组（最多 %d 项）" % MAX_ITEMS)
    out = []
    for it in items:
        if not isinstance(it, dict):
            raise _bad("items 每项须是对象")
        aid = it.get("account_id")
        if not isinstance(aid, str) or not aid or len(aid) > 128:
            raise _bad("account_id 不合法")
        s = _parse_time(it.get("start_at"), "start_at")
        e = _parse_time(it.get("end_at"), "end_at")
        if e < s:
            raise _bad("end_at 早于 start_at")
        credit = it.get("credit")
        if isinstance(credit, bool) or not isinstance(credit, (int, float)) \
                or not math.isfinite(credit) or credit < 0:
            raise _bad("credit 须是不小于 0 的数")
        turns = it.get("turns", 0)
        if isinstance(turns, bool) or not isinstance(turns, int) or turns < 0:
            raise _bad("turns 须是不小于 0 的整数")
        region = it.get("region") or ""       # 可选：设备当时所在区域，老客户端不带
        if not isinstance(region, str) or len(region) > 64:
            raise _bad("region 不合法")
        out.append((aid, s, e, float(credit), region))
    return rid, out


def accept_usage_report(conn, person_id: str, device_id: str, report) -> dict:
    """收一个上报包。见文件头说明。"""
    rid, items = _validate(report)
    own_tx = not conn.in_transaction
    if own_tx:
        conn.execute("BEGIN IMMEDIATE")
    try:
        prefix = "%s|%s#" % (person_id, rid)
        if conn.execute("SELECT 1 FROM usage WHERE substr(report_id,1,?)=? LIMIT 1",
                        (len(prefix), prefix)).fetchone():
            result = {"accepted": False, "recorded_credit": 0}
        else:
            for aid in {i[0] for i in items}:     # 先整包查一遍：有没借过的号就一项都不记
                if conn.execute("SELECT 1 FROM leases WHERE person_id=? AND account_id=? LIMIT 1",
                                (person_id, aid)).fetchone() is None:
                    raise ApiError(403, "account_not_leased", "上报里有你没借过的号")
            total = 0.0
            for n, (aid, s, e, credit, region) in enumerate(items):
                conn.execute("INSERT INTO usage(report_id, period_start, period_end, person_id, "
                             "device_id, account_id, credit, region) VALUES (?,?,?,?,?,?,?,?)",
                             (prefix + str(n), s, e, person_id, device_id, aid, credit, region))
                total += credit
            result = {"accepted": True, "recorded_credit": total}
    except BaseException:
        if own_tx:
            conn.execute("ROLLBACK")
        raise
    if own_tx:
        conn.execute("COMMIT")
    return result


def _report(req):
    ident = req.identity
    result = accept_usage_report(req.conn, ident.person_id, ident.device_id, req.json())
    with db.tx(req.conn):       # 设备自报的主机名变了就改显示名（上报被拒时不到这里）
        routes_device_self.sync_hostname(req)
    return result


def register(app):
    app.route("POST", "/api/v1/usage/report", _report, auth.DEVICE)
