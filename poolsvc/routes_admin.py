"""管理路由（T12）：设备列表、人员列表、吊销设备、审计查询、配置读写、管理员人数检查。

接口 18 到 24，见 api-contract.md 第 6 节。读接口给查看者，改动接口只给管理员（框架进门时校验）。
所有改动写审计（动作名见接口约定第 7 节），审计里没有令牌和邮箱。
没有任何接口返回设备令牌或账号令牌：库里本来就只有设备令牌的哈希。

最少 2 个管理员：角色来自飞书群，本文件不改角色。提供 ensure_min_admins 给会移除管理员的
调用方（T10 同步群成员）用；role-check 接口只报告人数。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from . import alerts, audit, auth, config, db, device_tokens, jobs_device_cleanup, relogin_guard, servers_db, token_mode
from .auth import ApiError
from .http_app import rfc3339

MIN_ADMINS = 2
DEFAULT_LIMIT, MAX_LIMIT = 100, 500
RENEW_INTERVAL_SECS = 600   # shortcut: 与 routes_lease.DEFAULT_RENEW_INTERVAL_SECS 同值；该项不可改，集成时若有统一来源再换

# 可改的配置项和各自的类型、下限（下限为开区间外：值必须大于 low，pool_max_users 例外按 >=1）
# pool_max_users：一个号同时在用设备数上限（键名沿用，含义从人数改为设备数）
WRITABLE = ("pool_switch_at", "pool_stop_at", "pool_max_users", "pool_spread", "pool_rebalance", "pool_cross_region", "alert_pool_low_threshold",
            "alert_recon_ratio", "alert_offline_secs", "revoked_device_keep_days", "token_mode", "device_fail_devices",
            "device_fail_window_secs")
READONLY = ("lease_ttl_secs", "grace_secs", "idle_review_days")
_ROLE_OUT = {"admin": "admin", "viewer": "viewer", "user": "member"}


def register(app):
    app.route("GET", "/api/v1/admin/devices", devices, auth.VIEWER)
    app.route("GET", "/api/v1/admin/people", people, auth.VIEWER)
    app.route("POST", "/api/v1/admin/devices/{device_id}/revoke", revoke_device, auth.ADMIN)
    app.route("POST", "/api/v1/admin/devices/{device_id}/delete", delete_device, auth.ADMIN)
    app.route("POST", "/api/v1/admin/devices/{device_id}/unpause", unpause_device, auth.ADMIN)
    app.route("PUT", "/api/v1/admin/devices/{device_id}/pin", pin_device, auth.ADMIN, max_body=1024)
    app.route("POST", "/api/v1/admin/people/{person_id}/revoke", revoke_person, auth.ADMIN)
    app.route("GET", "/api/v1/admin/audit", audit_list, auth.VIEWER)
    app.route("GET", "/api/v1/admin/config", config_get, auth.VIEWER)
    app.route("PUT", "/api/v1/admin/config", config_put, auth.ADMIN)
    app.route("GET", "/api/v1/admin/role-check", role_check, auth.VIEWER)


# ---------- 小工具 ----------

def _limit(req) -> int:
    raw = req.query.get("limit")
    if raw in (None, ""):
        return DEFAULT_LIMIT
    try:
        n = int(raw)
    except ValueError:
        raise ApiError(400, "invalid_request", "limit 必须是整数")
    if n < 1 or n > MAX_LIMIT:
        raise ApiError(400, "invalid_request", "limit 范围 1 到 %d" % MAX_LIMIT)
    return n


def _iso(ts):
    return None if ts is None else rfc3339(ts)


def _parse_time(value: str, field: str) -> float:
    try:
        d = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ApiError(400, "invalid_request", "%s 不是有效时间" % field)
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp()


def _page(rows: list, limit: int, cursor_of):
    """rows 多取了 1 行：多出来说明还有下一页。"""
    more = len(rows) > limit
    rows = rows[:limit]
    return rows, (cursor_of(rows[-1]) if more and rows else None)


def count_admins(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM people WHERE role='admin' AND status='active'").fetchone()[0]


def ensure_min_admins(conn, removing) -> None:
    """要把某人（或一批人）从管理员里移掉、或停用之前调用：移掉后不足 2 个管理员就抛 409。
    removing 是一个人员号，或一批人员号；其中本来就不是在职管理员的不算。"""
    ids = [removing] if isinstance(removing, str) else list(removing)
    gone = {pid for pid in ids if conn.execute(
        "SELECT 1 FROM people WHERE id=? AND role='admin' AND status='active'", (pid,)).fetchone()}
    if not gone:
        return
    if count_admins(conn) - len(gone) < MIN_ADMINS:
        raise ApiError(409, "invalid_request", "管理员至少要保留 %d 人，不能再移除" % MIN_ADMINS,
                       {"admin_count": count_admins(conn), "min_required": MIN_ADMINS})


# ---------- 读 ----------

def devices(req):
    conn, limit = req.conn, _limit(req)
    where, args = ["d.deleted_at IS NULL"], []
    if req.query.get("person_id"):
        where.append("d.person_id = ?"); args.append(req.query["person_id"])
    if req.query.get("include_revoked", "false").lower() != "true":
        where.append("d.revoked = 0")
    if req.query.get("cursor"):
        where.append("d.id > ?"); args.append(req.query["cursor"])
    sql = ("SELECT d.id, d.name, d.os, d.person_id, p.name, d.revoked, d.last_renew_at, "
           "(SELECT MAX(period_end) FROM usage u WHERE u.device_id = d.id), d.revoked_at, d.revoked_by, d.created_at, "
           "d.client_build FROM devices d JOIN people p ON p.id = d.person_id")
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY d.id LIMIT ?"
    rows = conn.execute(sql, args + [limit + 1]).fetchall()
    rows, nxt = _page(rows, limit, lambda r: r[0])
    items = []
    fails = db.install_fail_fields(conn, [r[0] for r in rows], req.now)
    for r in rows:
        lease = conn.execute(
            "SELECT l.id, l.account_id, a.alias FROM leases l "
            "JOIN accounts a ON a.id = l.account_id WHERE l.device_id = ? AND l.revoked_at IS NULL "
            "AND l.expires_at > ? ORDER BY l.id DESC LIMIT 1", (r[0], req.now)).fetchone()
        items.append({"device_id": r[0], "name": r[1], "os": r[2], "person_id": r[3], "person_name": r[4],
                      "revoked": bool(r[5]), "last_renew_at": _iso(r[6]), "last_report_at": _iso(r[7]),
                      "revoked_at": _iso(r[8]), "revoked_by": r[9], "joined_at": _iso(r[10]), "client_build": r[11],
                      "lease_id": str(lease[0]) if lease else None,
                      "account_id": lease[1] if lease else None, "alias": lease[2] if lease else None,
                      **fails.get(r[0], {})})
    return {"items": items, "next_cursor": nxt}


def people(req):
    conn, limit = req.conn, _limit(req)
    args = []
    sql = ("SELECT p.id, p.name, p.status, p.role, "
           "(SELECT COUNT(*) FROM devices d WHERE d.person_id = p.id AND d.revoked = 0), "
           "(SELECT MAX(d.last_renew_at) FROM devices d WHERE d.person_id = p.id) FROM people p")
    if req.query.get("cursor"):
        sql += " WHERE p.id > ?"; args.append(req.query["cursor"])
    sql += " ORDER BY p.id LIMIT ?"
    rows = conn.execute(sql, args + [limit + 1]).fetchall()
    rows, nxt = _page(rows, limit, lambda r: r[0])
    return {"items": [{"person_id": r[0], "name": r[1], "status": r[2], "role": _ROLE_OUT.get(r[3], r[3]),
                       "device_count": r[4], "last_renew_at": _iso(r[5])} for r in rows],
            "next_cursor": nxt}


def audit_list(req):
    conn, limit, q = req.conn, _limit(req), req.query
    where, args = [], []
    for name, col in (("actor", "a.actor"), ("action", "a.action"), ("target", "a.target")):
        if q.get(name):
            where.append(col + " = ?"); args.append(q[name])
    if q.get("from"):
        where.append("a.ts >= ?"); args.append(_parse_time(q["from"], "from"))
    if q.get("to"):
        where.append("a.ts <= ?"); args.append(_parse_time(q["to"], "to"))
    if q.get("cursor"):
        try:
            c_ts, c_id = q["cursor"].split(":", 1)
            c_ts, c_id = float(c_ts), int(c_id)
        except ValueError:
            raise ApiError(400, "invalid_request", "cursor 无效")
        where.append("(a.ts < ? OR (a.ts = ? AND a.id < ?))"); args += [c_ts, c_ts, c_id]
    sql = ("SELECT a.id, a.ts, a.actor, p.name, a.action, a.target, a.before, a.after "
           "FROM audit a LEFT JOIN people p ON p.id = a.actor")
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY a.ts DESC, a.id DESC LIMIT ?"
    rows = conn.execute(sql, args + [limit + 1]).fetchall()
    rows, nxt = _page(rows, limit, lambda r: "%r:%d" % (r[1], r[0]))
    return {"items": [{"audit_id": str(r[0]), "ts": rfc3339(r[1]), "actor": r[2], "actor_name": r[3],
                       "action": r[4], "target": r[5],
                       "before": json.loads(r[6]) if r[6] is not None else None,
                       "after": json.loads(r[7]) if r[7] is not None else None} for r in rows],
            "next_cursor": nxt}


def role_check(req):
    conn = req.conn
    n = count_admins(conn)
    v = conn.execute("SELECT COUNT(*) FROM people WHERE role='viewer' AND status='active'").fetchone()[0]
    return {"admin_count": n, "min_required": MIN_ADMINS, "ok": n >= MIN_ADMINS, "viewer_count": v}


# ---------- 吊销 ----------

FULL_TOKEN_NOTICE = ("在线设备 1 分钟内收回；关机的设备最晚 1 小时。%s拿过下面这些号的完整令牌（设备令牌模式，含长期令牌），"
                     "号池收不回已经在那台机器上的长期令牌：%s。建议在别的机器上对这些号发起「在这台机器上登录」重新登录。")


def _full_token_reply(out: dict, conn, device_ids, who_text: str) -> dict:
    """被吊销的设备拿过 device 号的完整包：列出这些号、改提示。没拿过时 out 原样（和以前逐字相同）。"""
    held = device_tokens.accounts_held_by(conn, device_ids)
    if held:
        out["full_token_accounts"] = held
        out["notice"] = FULL_TOKEN_NOTICE % (who_text, "、".join(a["alias"] or a["account_id"] for a in held))
    return out

def revoke_device(req):
    conn, who, now = req.conn, req.identity, req.now
    device_id = req.params["device_id"]
    with db.tx(conn):
        row = conn.execute("SELECT revoked FROM devices WHERE id=? AND deleted_at IS NULL", (device_id,)).fetchone()
        if row is None:
            raise ApiError(404, "not_found", "没有这台设备")
        lease_ids = [r[0] for r in conn.execute(
            "SELECT id FROM leases WHERE device_id = ? AND revoked_at IS NULL", (device_id,)).fetchall()]
        revoked = 0
        for lid in lease_ids:
            if db.revoke_lease(conn, lid, now=now, reason="revoked"):
                revoked += 1
                audit.write(conn, who.person_id, "lease_revoke", str(lid),
                            {"revoked": False}, {"revoked": True, "by": "device_revoke"}, now=now)
        if not row[0]:
            db.mark_device_revoked(conn, device_id, who.person_id, now=now)
            audit.write(conn, who.person_id, "device_revoke", device_id,
                        {"revoked": False}, {"revoked": True, "revoked_leases": revoked}, now=now)
    # central 号：设备手里只有短期令牌（长期令牌不出号池），号池不再续发，最晚 60 分钟失效，号不用重新登录。
    # 设备拿过 device 号的完整包：长期令牌已在那台机器上，提示里列出这些号
    return _full_token_reply({"device_id": device_id, "revoked_leases": revoked, "accounts_marked_relogin": [],
                              "notice": "在线设备 1 分钟内收回；关机的设备最晚 1 小时。号不用重新登录。"},
                             conn, [device_id], "这台设备")


def unpause_device(req):
    """管理员手动解除「连续装号失败、暂停借新号」（relogin_guard）：失败计数清零，关掉这台设备的装号失败告警，写审计。
    没在暂停的设备照样返回 200（was_paused=false），不写审计。之后再连续失败照样会再暂停。"""
    conn, who, now = req.conn, req.identity, req.now
    device_id = req.params["device_id"]
    with db.tx(conn):
        row = conn.execute("SELECT install_fail_count, install_fail_reason FROM devices "
                           "WHERE id=? AND deleted_at IS NULL", (device_id,)).fetchone()
        if row is None:
            raise ApiError(404, "not_found", "没有这台设备")
        paused = relogin_guard.blocked(conn, device_id, now)
        conn.execute("UPDATE devices SET install_fail_count=0, install_fail_reason='' WHERE id=?", (device_id,))
        if paused:
            closed = alerts.close_device_alerts(conn, device_id, now, who.person_id, types=(alerts.DEVICE_INSTALL_FAILED,),
                                                reason="device_unpaused")
            audit.write(conn, who.person_id, "device_unpause", device_id,
                        {"install_fail_count": row[0]}, {"install_fail_count": 0, "alerts_closed": closed}, now=now)
    return {"device_id": device_id, "was_paused": paused}


def pin_device(req):
    """给设备指定账号（或取消）。body: {"account_id": 账号 id 或 null, "mode": "prefer"（默认）或 "only"}。
    指定的号要存在且没移出。只改借号时的挑号顺序，停借线、名额、需重新登录照旧（scheduler._pin_allows）。"""
    conn, who, now = req.conn, req.identity, req.now
    device_id = req.params["device_id"]
    body = req.json() if req.body else {}
    if not isinstance(body, dict):
        raise ApiError(400, "invalid_request", "请求体必须是对象")
    aid, mode = body.get("account_id"), body.get("mode", "prefer")
    if aid is not None and not isinstance(aid, str):
        raise ApiError(400, "invalid_request", "account_id 必须是字符串或 null")
    if aid is not None and mode not in db.PIN_MODES:
        raise ApiError(400, "invalid_request", "mode 必须是 prefer 或 only")
    with db.tx(conn):
        if conn.execute("SELECT 1 FROM devices WHERE id=? AND deleted_at IS NULL", (device_id,)).fetchone() is None:
            raise ApiError(404, "not_found", "没有这台设备")
        if aid is not None:
            if conn.execute("SELECT 1 FROM accounts WHERE id=?", (aid,)).fetchone() is None:
                raise ApiError(404, "not_found", "没有这个账号")
            if db.account_removed(conn, aid):
                raise ApiError(409, "account_removed", "这个号已移出号池，不能指定")
        before = db.device_pin(conn, device_id)
        db.set_device_pin(conn, device_id, aid, mode)
        after = db.device_pin(conn, device_id)
        if before != after:
            audit.write(conn, who.person_id, "device_pin_set", device_id,
                        {"account_id": before[0] if before else None, "mode": before[1] if before else None},
                        {"account_id": after[0] if after else None, "mode": after[1] if after else None}, now=now)
        return {"device_id": device_id, "pin": db.pin_view(conn, after)}


def delete_device(req):
    """删除一台已吊销设备的记录（软删除）。正在用的设备 409；审计和用量保留。"""
    device_id, who = req.params["device_id"], req.identity
    jobs_device_cleanup.delete_device(req.conn, device_id, who.person_id, now=req.now, how="manual")
    return {"device_id": device_id, "deleted": True,
            "notice": "已删除这台设备的记录。列表里不再显示，审计和用量记录保留。"}


def revoke_person(req):
    """吊销一个人：他的全部设备和租约立刻失效，号池不再给他的设备发令牌（最晚 60 分钟失效），人标停用。
    不能吊销自己，不能让管理员少于 MIN_ADMINS。逻辑复用飞书同步的 revoke_person（同一条路径）。"""
    from . import jobs_feishu_sync      # 放在函数里：jobs_feishu_sync 也引用本模块
    conn, who, now, pid = req.conn, req.identity, req.now, req.params["person_id"]
    row = conn.execute("SELECT status FROM people WHERE id=?", (pid,)).fetchone()
    if row is None:
        raise ApiError(404, "not_found", "没有这个人")
    if pid == who.person_id:
        raise ApiError(409, "invalid_request", "不能吊销自己")
    if pid == servers_db.POOL_PERSON:       # 所有服务器设备挂在它名下，吊销了页面上没有办法恢复；单台服务器用「吊销」
        raise ApiError(409, "invalid_request", "这是服务器专用的人，不能整个吊销；要停某台服务器请吊销那台设备")
    ensure_min_admins(conn, pid)
    devices = [r[0] for r in conn.execute("SELECT id FROM devices WHERE person_id=?", (pid,)).fetchall()]
    res = jobs_feishu_sync.revoke_person(conn, pid, now=now, by=who.person_id)
    audit.write(conn, who.person_id, "person_revoke", pid, before={"status": row[0]},
                after={"status": "disabled", "devices_revoked": res["devices"], "leases_revoked": res["leases"],
                       "accounts_marked_relogin": res["accounts"]}, now=now)
    return _full_token_reply({"person_id": pid, "devices_revoked": res["devices"], "leases_revoked": res["leases"],
                              "accounts_marked_relogin": res["accounts"],
                              "notice": "在线设备 1 分钟内收回；关机的设备最晚 1 小时。他用过的号不用重新登录，同号的其他人不受影响。"},
                             conn, devices, "他的设备")


# ---------- 配置 ----------

def _default(key):
    return getattr(config.Config(), key)


def config_get(req):
    items = []
    for key in WRITABLE + READONLY:
        items.append({"key": key, "value": config.get(req.conn, req.app.cfg, key),
                      "writable": key in WRITABLE, "default": _default(key)})
    return {"items": items}


def _invalid(msg):
    return ApiError(422, "invalid_config", msg)


def _bad_mode(value) -> bool:
    return value not in ("central", "device")


def _check_value(key, value):
    if key == "token_mode":     # 字符串项，非法回 400（FR-0.1），不走下面的数字检查
        if _bad_mode(value):
            raise ApiError(400, "invalid_request", "token_mode 只能是 central 或 device")
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _invalid("%s 必须是数字" % key)
    if key in ("pool_spread", "pool_rebalance", "pool_cross_region"):
        if value != int(value) or value not in (0, 1):
            raise _invalid("%s 必须是 0 或 1" % key)
        return int(value)
    if key == "device_fail_window_secs":
        if value != int(value) or value < 60:
            raise _invalid("%s 必须是不小于 60 的整数" % key)
        return int(value)
    if key in ("pool_max_users", "revoked_device_keep_days", "device_fail_devices"):
        if value != int(value) or value < 1:
            raise _invalid("%s 必须是不小于 1 的整数" % key)
        return int(value)
    if key == "alert_pool_low_threshold":
        if value != int(value) or value < 0:
            raise _invalid("%s 必须是不小于 0 的整数" % key)
        return int(value)
    if value <= 0:
        raise _invalid("%s 必须大于 0" % key)
    if key == "alert_offline_secs":
        return int(value)
    return float(value)


def config_put(req):
    body = req.json()
    changes = body.get("changes")
    if not isinstance(changes, dict) or not changes:
        raise ApiError(400, "invalid_request", "changes 必须是非空对象")
    if "token_mode" in changes and _bad_mode(changes["token_mode"]):   # 先查它：和别的非法项同时出现时也回 400
        _check_value("token_mode", changes["token_mode"])
    new = {}
    for key, value in changes.items():
        if key not in WRITABLE:
            raise _invalid("%s 不存在或不可改" % key)
        new[key] = _check_value(key, value)
    conn, cfg, who, now = req.conn, req.app.cfg, req.identity, req.now
    with db.tx(conn):
        before = {k: config.get(conn, cfg, k) for k in WRITABLE}
        merged = dict(before)
        merged.update(new)
        if not merged["pool_switch_at"] < merged["pool_stop_at"]:
            raise _invalid("pool_switch_at 必须小于 pool_stop_at")
        changed = []
        for key, value in new.items():
            if value == before[key]:
                continue
            config.set_value(conn, key, value)
            after = config.get(conn, cfg, key)
            changed.append({"key": key, "before": before[key], "after": after})
            audit.write(conn, who.person_id, "config_update", key,
                        {"value": before[key]}, {"value": after}, now=now)
            if key == "token_mode":
                token_mode.on_global_change(conn, cfg, before[key], after, who.person_id, now)
    return {"changed": changed}
