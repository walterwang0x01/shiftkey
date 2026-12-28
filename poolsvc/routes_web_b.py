"""管理网页 B 的数据接口：人员和设备、审计、报告（接口约定 8.4、8.5、8.6）。

都是只读，查看者和管理员可调。响应里没有令牌、令牌哈希、令牌密文、邮箱：
SQL 只选名单里的列，审计的前后值读出时再清洗一遍。
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from . import audit, auth, client_package, db, device_login, device_settings, jobs_reports, report_trend, token_mode
from .auth import ApiError
from .http_app import json_response, rfc3339

_ROLE_OUT = {"user": "member"}      # 库里叫 user，接口约定叫 member
_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")


def register(app):
    app.route("GET", "/api/v1/web/people", people, auth.VIEWER)
    app.route("GET", "/api/v1/web/audit", audit_list, auth.VIEWER)
    app.route("GET", "/api/v1/web/audit/options", audit_options, auth.VIEWER)
    app.route("GET", "/api/v1/web/reports", reports, auth.VIEWER)
    app.route("GET", "/api/v1/web/reports/trend", reports_trend, auth.VIEWER)


def _paging(req) -> int:
    raw = req.query.get("limit", "100")
    if not raw.isdigit() or not 1 <= int(raw) <= 500:
        raise ApiError(400, "invalid_request", "limit 要在 1 到 500 之间")
    return int(raw)


def _ts(v):
    return rfc3339(v) if v is not None else None


def _month_bounds(year: int, month: int) -> tuple[float, float]:
    start = datetime(year, month, 1, tzinfo=timezone.utc)
    nxt = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=timezone.utc)
    return start.timestamp(), nxt.timestamp()


# ---------- 人员和设备 ----------

def _device_month(conn, device_id, start, end):
    """(这台设备本月上报的用量合计，没有上报为 None; 这台设备最早一条租约的时间，从没借过为 None)。"""
    credit, n = conn.execute("SELECT SUM(credit), COUNT(*) FROM usage WHERE device_id=? AND period_end >= ? AND period_end < ?",
                             (device_id, start, end)).fetchone()
    first = conn.execute("SELECT MIN(created_at) FROM leases WHERE device_id=?", (device_id,)).fetchone()[0]
    return (round(credit, 6) if n else None), _ts(first)


def people(req):
    conn, now = req.conn, req.now
    limit = _paging(req)
    cursor = req.query.get("cursor", "")
    t = datetime.fromtimestamp(now, timezone.utc)
    start, end = _month_bounds(t.year, t.month)
    pkg = client_package.latest(req.app)
    rows = conn.execute("SELECT id, name, status, role FROM people WHERE id > ? ORDER BY id LIMIT ?",
                        (cursor, limit + 1)).fetchall()
    more = len(rows) > limit
    modes_on = token_mode.in_use(conn, req.app.cfg)
    items = []
    for pid, name, status, role in rows[:limit]:
        fails = db.install_fail_fields(conn, [r[0] for r in conn.execute(
            "SELECT id FROM devices WHERE person_id=? AND deleted_at IS NULL", (pid,))], now)
        devices = [{"device_id": did, "name": dname, "os": dos, "revoked": bool(revoked),
                    "last_report_at": _ts(last), "last_renew_at": _ts(renew), "ever_connected": renew is not None,
                    "joined_at": _ts(joined), "revoked_at": _ts(rat), "revoked_by": rby_name or rby,
                    "client_build": cbuild, "client_outdated": client_package.client_outdated(pkg, cbuild, revoked),
                    "client_latest_build": pkg["build"] if pkg else None,       # 号池现在提供的版本，悬停提示里和设备的比
                    "client_pending_build": cpending,                            # 磁盘上已换好、进程还没重启的版本
                    "client_restart_pending": bool(cpending) and client_package.restart_pending(pkg, cbuild, cpending, revoked),
                    "upgrade_fail_reason": ufail_why, "upgrade_fail_at": _ts(ufail_at),   # 最近一次自动升级失败；成功后清空
                    "replaced_revoked": old_at is not None or old_n > 0,
                    "replaced_revoked_at": _ts(old_at),
                    "pin": db.pin_view(conn, db.device_pin(conn, did)),     # 管理员指定的号；没指定为 null
                    **device_settings.device_view(conn, did, now), **fails.get(did, {})}
                   for did, dname, dos, revoked, last, joined, rat, rby, rby_name, old_n, old_at, renew, cbuild, cpending, ufail_at, ufail_why in conn.execute(
                       "SELECT d.id, d.name, d.os, d.revoked, "
                       "(SELECT MAX(u.period_end) FROM usage u WHERE u.device_id = d.id), "
                       "d.created_at, d.revoked_at, d.revoked_by, (SELECT name FROM people WHERE id = d.revoked_by), "
                       # 同一个人、同名的、更早接入且已吊销（没删）的设备：新设备是它的替换
                       "(SELECT COUNT(*) FROM devices o WHERE d.revoked=0 AND o.person_id=d.person_id AND o.name=d.name "
                       "AND o.revoked=1 AND o.deleted_at IS NULL AND o.created_at < d.created_at), "
                       "(SELECT MAX(o.revoked_at) FROM devices o WHERE d.revoked=0 AND o.person_id=d.person_id "
                       "AND o.name=d.name AND o.revoked=1 AND o.deleted_at IS NULL AND o.created_at < d.created_at), "
                       "d.last_renew_at, d.client_build, d.client_pending_build, d.upgrade_fail_at, d.upgrade_fail_reason "
                       "FROM devices d WHERE d.person_id=? AND d.deleted_at IS NULL ORDER BY d.id", (pid,))]
        for dv in devices:      # 本月用量按这台设备自己的上报算；没有上报是 None（页面写 --），不是 0
            dv["month_credit"], dv["first_lease_at"] = _device_month(conn, dv["device_id"], start, end)
            if modes_on:        # 「在这台机器上登录」；全 central 时不多带这三项（和以前一样）
                dv.update(device_login.device_fields(conn, dv["device_id"], now))
        month_usage = [{"account_id": aid, "alias": alias or aid, "credit": round(credit, 6)}
                       for aid, alias, credit in conn.execute(
                           "SELECT u.account_id, a.alias, SUM(u.credit) FROM usage u "
                           "LEFT JOIN accounts a ON a.id = u.account_id "
                           "WHERE u.person_id=? AND u.period_end >= ? AND u.period_end < ? "
                           "GROUP BY u.account_id ORDER BY u.account_id", (pid, start, end))]
        items.append({"person_id": pid, "name": name, "status": status, "role": _ROLE_OUT.get(role, role),
                      "devices": devices, "month_usage": month_usage})
    return json_response({"items": items, "next_cursor": items[-1]["person_id"] if more else None})


# ---------- 审计 ----------

def _parse_time(req, name: str):
    raw = req.query.get(name)
    if raw is None or raw == "":
        return None
    try:
        return datetime.strptime(raw, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        raise ApiError(400, "invalid_request", "%s 要写成 2026-12-16T09:30:00Z 这样" % name)


def _parse_cursor(raw: str):
    if not raw:
        return None
    try:
        ts, rid = raw.split("|", 1)
        return float(ts), int(rid)
    except ValueError:
        raise ApiError(400, "invalid_request", "cursor 无效")


def _obj(raw):
    if raw is None:
        return None
    try:
        return audit._clean(json.loads(raw))
    except ValueError:
        return None


AUDIT_Q_MAX = 100       # 搜索词最长字数
AUDIT_TARGET_MAX = 200
# 对象名：账号（别名）、设备、人员、租约（借的那个号）；都只用主键连接，没有就留空
_AUDIT_FROM = ("FROM audit a LEFT JOIN people p ON p.id = a.actor "
               "LEFT JOIN accounts ac ON ac.id = a.target "
               "LEFT JOIN devices dv ON dv.id = a.target "
               "LEFT JOIN people tp ON tp.id = a.target "
               "LEFT JOIN leases ls ON a.action = 'lease_revoke' AND CAST(ls.id AS TEXT) = a.target "
               "LEFT JOIN accounts la ON la.id = ls.account_id")
_AUDIT_NAME = "COALESCE(ac.alias, dv.name, tp.name, la.alias)"


def _like(raw: str) -> str:
    return "%" + raw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _audit_text(req, name: str, limit: int) -> str:
    raw = req.query.get(name, "")
    if len(raw) > limit or any(ord(c) < 32 for c in raw):
        raise ApiError(400, "invalid_request", "%s 太长或含控制字符（最多 %d 个字）" % (name, limit))
    return raw.strip()


def audit_options(req):
    """「谁」和「动作」下拉的选项：只列审计里真有的，名字取自人员表。"""
    conn = req.conn
    actors = [{"actor": a, "name": n} for a, n in conn.execute(
        "SELECT x.actor, p.name FROM (SELECT DISTINCT actor FROM audit) x "
        "LEFT JOIN people p ON p.id = x.actor ORDER BY x.actor")]
    actions = [r[0] for r in conn.execute("SELECT DISTINCT action FROM audit ORDER BY action")]
    return json_response({"actors": actors, "actions": actions})


def audit_list(req):
    conn = req.conn
    limit = _paging(req)
    where, args = [], []
    # 「谁」「动作」只认审计里出现过的值（白名单），其余 400；对象精确匹配
    for param, col in (("actor", "actor"), ("action", "action")):
        v = _audit_text(req, param, AUDIT_TARGET_MAX)
        if v:
            if conn.execute("SELECT 1 FROM audit WHERE %s = ? LIMIT 1" % col, (v,)).fetchone() is None:
                raise ApiError(400, "invalid_request", "%s 不在可选范围内" % param)
            where.append("a.%s = ?" % col)
            args.append(v)
    target = _audit_text(req, "target", AUDIT_TARGET_MAX)
    if target:
        where.append("a.target = ?")
        args.append(target)
    q = _audit_text(req, "q", AUDIT_Q_MAX)
    if q:
        lk = _like(q)
        where.append("(" + " OR ".join(c + " LIKE ? ESCAPE '\\'" for c in (
            "a.target", "a.action", "p.name", "ac.alias", "dv.name", "tp.name", "la.alias")) + ")")
        args += [lk] * 7
    since, until = _parse_time(req, "from"), _parse_time(req, "to")
    if since is not None:
        where.append("a.ts >= ?")
        args.append(since)
    if until is not None:
        where.append("a.ts <= ?")
        args.append(until)
    filt = (" WHERE " + " AND ".join(where)) if where else ""
    total = conn.execute("SELECT COUNT(*) " + _AUDIT_FROM + filt, args).fetchone()[0]
    cur = _parse_cursor(req.query.get("cursor", ""))
    if cur is not None:
        filt += (" AND " if where else " WHERE ") + "(a.ts < ? OR (a.ts = ? AND a.id < ?))"
        args += [cur[0], cur[0], cur[1]]
    sql = ("SELECT a.id, a.ts, a.actor, p.name, a.action, a.target, a.before, a.after, " + _AUDIT_NAME + " "
           + _AUDIT_FROM + filt + " ORDER BY a.ts DESC, a.id DESC LIMIT ?")
    rows = conn.execute(sql, args + [limit + 1]).fetchall()
    more = len(rows) > limit
    items = []
    for rid, ts, actor, actor_name, action, target, before, after, tname in rows[:limit]:
        items.append({"audit_id": rid, "ts": rfc3339(ts), "actor": audit._clean(actor),
                      "actor_name": actor_name, "action": action, "target": audit._clean(target),
                      "target_name": audit._clean(tname) if tname else None,
                      "before": _obj(before), "after": _obj(after)})
    nxt = None
    if more:
        last = rows[limit - 1]
        nxt = "%r|%d" % (last[1], last[0])
    return json_response({"items": items, "next_cursor": nxt, "total": total})


# ---------- 报告 ----------

def reports(req):
    conn, now = req.conn, req.now
    raw = req.query.get("month")
    if raw:
        m = _MONTH_RE.match(raw)
        if not m or not 1 <= int(m.group(2)) <= 12:
            raise ApiError(400, "invalid_request", "month 要写成 2026-12 这样")
        year, month = int(m.group(1)), int(m.group(2))
    else:
        t = datetime.fromtimestamp(now, timezone.utc)
        year, month = t.year, t.month
    start, end = _month_bounds(year, month)
    label = "%04d-%02d" % (year, month)
    span = "u.period_end >= ? AND u.period_end < ?"

    per_person = [{"person_id": pid, "name": name or pid, "credit": round(c, 6)} for pid, name, c in conn.execute(
        "SELECT u.person_id, p.name, SUM(u.credit) FROM usage u LEFT JOIN people p ON p.id = u.person_id "
        "WHERE " + span + " GROUP BY u.person_id ORDER BY u.person_id", (start, end))]
    # 每台设备的用量。设备行软删除后还在，名字照样查得到；查不到行的（只有测试造数据会这样）按已删除处理
    per_device = [{"device_id": did, "name": name, "person_name": pname or pid,
                   "deleted": dele is not None or name is None, "credit": round(c, 6)}
                  for did, name, pid, pname, dele, c in conn.execute(
        "SELECT u.device_id, d.name, u.person_id, p.name, COALESCE(d.deleted_at, CASE WHEN d.id IS NULL THEN 0 END), "
        "SUM(u.credit) FROM usage u LEFT JOIN devices d ON d.id = u.device_id "
        "LEFT JOIN people p ON p.id = u.person_id WHERE " + span +
        " GROUP BY u.device_id, u.person_id ORDER BY u.device_id", (start, end))]
    per_account = [{"account_id": aid, "alias": alias or aid, "credit": round(c, 6)} for aid, alias, c in conn.execute(
        "SELECT u.account_id, a.alias, SUM(u.credit) FROM usage u LEFT JOIN accounts a ON a.id = u.account_id "
        "WHERE " + span + " GROUP BY u.account_id ORDER BY u.account_id", (start, end))]
    reported = round(conn.execute("SELECT COALESCE(SUM(u.credit),0) FROM usage u WHERE " + span,
                                  (start, end)).fetchone()[0], 6)             # 设备上报合计
    total = report_trend.snapshot_month_total(conn, year, month)       # 号池定时读额度的快照；一份都没有时用设备上报
    source = "snapshot" if total is not None else "reported"
    if total is None:
        total = reported

    recon = []
    for aid, alias, delta, rep_sum in conn.execute(
            "SELECT r.account_id, a.alias, SUM(r.account_delta), SUM(r.reported_sum) FROM recon r "
            "LEFT JOIN accounts a ON a.id = r.account_id WHERE r.day >= ? AND r.day < ? "
            "AND (a.id IS NULL OR NOT " + db.REMOVED_SQL + ") GROUP BY r.account_id ORDER BY r.account_id",
            (label + "-01", "%04d-%02d-01" % (year + (month == 12), month % 12 + 1))):
        diff = delta - rep_sum
        recon.append({"account_id": aid, "alias": alias or aid, "used_delta": round(delta, 6),
                      "reported_sum": round(rep_sum, 6), "diff": round(diff, 6),
                      "diff_ratio": round(diff / delta, 6) if delta else 0.0})

    stop_count = jobs_reports.stop_count(conn, start, end)      # 本月停借过的「号|区」个数，服务器读额度发现的也算
    review = jobs_reports.review_list(conn, req.app.cfg, now)    # 规则只此一份，在 T11
    return {"month": label, "pool_usage_total": total, "pool_usage_reported": reported, "pool_usage_source": source,
            "per_person": per_person, "per_device": per_device,
            "per_account": per_account, "recon": recon, "stop_count": stop_count, "review_list": review}


def reports_trend(req):
    """每日用量曲线、本月对比上月同期、月底预测。只加不改：/reports 的返回不变。
    查询参数：month=2026-12（默认本月，北京时间）、account_id、person_id（只筛曲线和对比）。"""
    raw = req.query.get("month")
    if raw:
        m = _MONTH_RE.match(raw)
        if not m or not 1 <= int(m.group(2)) <= 12:
            raise ApiError(400, "invalid_request", "month 要写成 2026-12 这样")
        year, month = int(m.group(1)), int(m.group(2))
    else:
        year, month = report_trend.current_month(req.now)
    acc, per = req.query.get("account_id") or None, req.query.get("person_id") or None
    if any(v is not None and len(v) > 128 for v in (acc, per)):
        raise ApiError(400, "invalid_request", "account_id、person_id 太长")
    return report_trend.trend(req.conn, req.now, year, month, acc, per)
