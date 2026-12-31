"""Key 池租约调度：抢 Key、续租、释放、月度重置、滚动小时限流和告警条件。

独占由两层保证：
1. 部分唯一索引 UNIQUE(key_id) WHERE released_at IS NULL；
2. 事务内先清扫过期行（released_at 置为 expires_at + grace）再做条件插入 + IntegrityError 兜底。

额度策略（保守优先）：
- 自报用量取本次调用 turn_credits（trusted=1 才计入滚动小时限流与估算主账）；
- 停借线 = quota_limit * stop_pct/100 - node_reserve，且估算账面到 80% 时保守降速；
- quota_error 先冷却计数，连续多次且接近线才转 exhausted；
- 滚动小时窗口（key_spike_per_hour）是读不到控制面额度时的主防线。
"""
from __future__ import annotations

import json
import math
import random
import sqlite3
from datetime import datetime, timezone

from . import audit, config, crypto, db, key_store

ACTOR_SYSTEM = "system:keypool"
ALIAS_LABEL_SQL = "SELECT alias FROM key_accounts WHERE id=?"


class NoKeyAvailable(Exception):
    pass


class DeviceBusy(Exception):
    pass


def _s(conn, cfg, name):
    return config.get(conn, cfg, name)


def enabled(conn, cfg) -> bool:
    return int(_s(conn, cfg, "keypool_enabled")) == 1


def utc_day(now: float) -> str:
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")


def switch_line_cfg(conn, cfg, row) -> float | None:
    limit = row["quota_limit"] or 0
    if limit <= 0:
        return None
    return limit * (float(_s(conn, cfg, "keypool_switch_pct")) / 100.0)


def stop_line_cfg(conn, cfg, row) -> float | None:
    limit = row["quota_limit"] or 0
    if limit <= 0:
        return None
    line = limit * (float(_s(conn, cfg, "keypool_stop_pct")) / 100.0) - float(_s(conn, cfg, "keypool_node_reserve"))
    return max(0.0, line)


def parse_model_preferences(raw) -> dict:
    """解析模型偏好：JSON 对象 {请求模型: [备选模型...] 或 单个模型}；空串/None -> {}。"""
    if raw is None or raw == "":
        return {}
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except ValueError:
            raise ValueError("keypool_model_preferences 必须是合法 JSON 对象")
    else:
        data = raw
    if not isinstance(data, dict) or len(data) > 100:
        raise ValueError("keypool_model_preferences 必须是最多 100 项的 JSON 对象")
    out = {}
    for k, v in data.items():
        if not isinstance(k, str) or not k.strip() or len(k.strip()) > 80:
            raise ValueError("keypool_model_preferences 的键必须是 1~80 字符的模型 ID")
        vals = v if isinstance(v, list) else [v]
        cleaned = []
        for item in vals:
            if not isinstance(item, str) or not item.strip() or len(item.strip()) > 80:
                raise ValueError("keypool_model_preferences 的值必须是模型 ID 字符串列表")
            s = item.strip()
            if s not in cleaned:
                cleaned.append(s)
        if not cleaned or len(cleaned) > 20:
            raise ValueError("keypool_model_preferences 每个键需 1~20 个备选模型")
        out[k.strip()] = cleaned
    return out


def model_candidates(conn, cfg, model: str = "", models=None) -> list:
    """按请求的 model / models 展开模型偏好，得到有序候选模型列表（稳定、不随机）。"""
    base = []
    if isinstance(models, (list, tuple)):
        for m in models:
            m = str(m or "").strip()[:80]
            if m and m not in base:
                base.append(m)
    if not base and model:
        base = [model[:80]]
    if not base:
        return []
    try:
        prefs = parse_model_preferences(_s(conn, cfg, "keypool_model_preferences"))
    except ValueError:
        prefs = {}
    out = []
    for m in base:
        for cand in [m] + prefs.get(m, []):
            c = cand[:80]
            if c not in out:
                out.append(c)
    return out[:50]


def pick_model(conn, cfg, row, candidates: list) -> tuple:
    """返回 (该 Key 是否可借, 实际使用的模型)。候选为空表示不按模型过滤。"""
    if not candidates:
        return True, ""
    models = key_store.load_models(row["models_json"])
    if models is None:
        if int(_s(conn, cfg, "keypool_require_models_known")):
            return False, ""
        return True, candidates[0]
    for c in candidates:
        if c in models:
            return True, c
    return False, ""


def model_allowed(conn, cfg, row, model: str) -> bool:
    model = (model or "").strip()
    if not model:
        return True
    ok, _chosen = pick_model(conn, cfg, row, [model])
    return ok


def lendable_row(conn, cfg, now: float, row, model: str = "", for_switch: bool = False,
                 candidates=None, last_lease_at: float | None = None, sticky: bool = False) -> tuple[bool, float | None]:
    """返回 (是否可借, 剩余估算额度)。for_switch=True 时按换号线（比停借线早）过滤。

    candidates 不为 None 时按候选模型列表过滤；last_lease_at 给出时，非粘性租约需满足
    keypool_min_interval_secs 的最小间隔（粘性续用同一会话不受限）。
    """
    if row["status"] != "available" or (row["cooldown_until"] or 0) > now:
        return False, None
    if candidates is None:
        candidates = [model.strip()] if (model or "").strip() else []
    ok_model, _chosen = pick_model(conn, cfg, row, candidates)
    if not ok_model:
        return False, None
    if not sticky and last_lease_at is not None:
        min_iv = float(_s(conn, cfg, "keypool_min_interval_secs"))
        if min_iv > 0 and now - last_lease_at < min_iv:
            return False, None
    limit = row["quota_limit"] or 0
    used = row["used"] or 0
    line = switch_line_cfg(conn, cfg, row) if for_switch else stop_line_cfg(conn, cfg, row)
    if line is not None and used >= line:
        return False, None
    remaining = (limit - used) if limit > 0 else None
    return True, remaining


def sweep_expired(conn, now: float, grace: float, device_id: str | None = None) -> int:
    """把过了宽限期的活跃租约标记释放（released_at 回填为 expires_at + grace）。返回条数。"""
    cur = conn.execute(
        "UPDATE key_leases SET released_at = expires_at + ?, end_reason = COALESCE(end_reason, 'expired') "
        "WHERE released_at IS NULL AND expires_at + ? <= ?" + (" AND device_id = ?" if device_id else ""),
        ((grace, grace, now, device_id) if device_id else (grace, grace, now)))
    return cur.rowcount


def acquire_for_app(app, conn, cfg, now: float, **kw) -> dict:
    grace = float(_s(conn, cfg, "keypool_grace_secs"))
    ttl = float(_s(conn, cfg, "keypool_lease_ttl"))
    model = (kw.get("model") or "").strip()
    models_req = kw.get("models")
    session_id = (kw.get("session_id") or "")[:200]
    device = kw["device"]
    holder = (kw.get("holder") or "")[:200]
    run_id = (kw.get("run_id") or "")[:200]
    node_id = (kw.get("node_id") or "")[:200]
    client_ip = str(kw.get("client_ip") or "").strip()[:64]
    with db.tx(conn):
        sweep_expired(conn, now, grace)
        in_use = conn.execute(
            "SELECT COUNT(*) FROM key_leases WHERE device_id=? AND released_at IS NULL", (device["id"],)).fetchone()[0]
        if in_use >= int(device["max_leases"]):
            raise DeviceBusy("这台设备已达同时持有 Key 租约上限（%d）" % int(device["max_leases"]))

        candidates = model_candidates(conn, cfg, model, models_req)
        last_lease = {r[0]: r[1] for r in conn.execute(
            "SELECT key_id, MAX(created_at) FROM key_leases GROUP BY key_id").fetchall()}

        last_key = None
        if session_id:
            r = conn.execute(
                "SELECT key_id FROM key_leases WHERE session_id=? ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (session_id,)).fetchone()
            last_key = r[0] if r else None

        rows = conn.execute("SELECT * FROM key_accounts WHERE status='available'").fetchall()
        cols = [d[0] for d in conn.execute("SELECT * FROM key_accounts LIMIT 0").description]
        sticky = None
        others = []
        for tup in rows:
            row = dict(zip(cols, tup))
            if session_id and row["id"] == last_key:
                ok_sw, _ = lendable_row(conn, cfg, now, row, for_switch=True, candidates=candidates,
                                        last_lease_at=last_lease.get(row["id"]), sticky=True)
                if ok_sw:
                    _ok_m, chosen = pick_model(conn, cfg, row, candidates)
                    sticky = (row, chosen)
                    continue
            ok_stop, rem_stop = lendable_row(conn, cfg, now, row, for_switch=False, candidates=candidates,
                                             last_lease_at=last_lease.get(row["id"]))
            if not ok_stop:
                continue
            _ok_m, chosen = pick_model(conn, cfg, row, candidates)
            rank = candidates.index(chosen) if chosen in candidates else 0
            others.append((rank, -(rem_stop if rem_stop is not None else float("inf")), row, chosen))
        others.sort(key=lambda item: (item[0], item[1]))
        ordered = ([(sticky[0], True, sticky[1])] if sticky else []) + [(row, False, chosen) for _rk, _rem, row, chosen in others]
        if not ordered:
            raise NoKeyAvailable("暂无可用 Key（可能全部到线、冷却中、最小间隔未到或模型不匹配）")

        jitter = float(_s(conn, cfg, "keypool_start_jitter_secs"))
        start_delay = round(random.uniform(0.0, jitter), 2) if jitter > 0 else 0.0

        for row, same_key, chosen_model in ordered:
            lease_id = key_store.new_id()
            try:
                cur = conn.execute(
                    "INSERT INTO key_leases(id, key_id, device_id, holder, session_id, run_id, node_id, model, "
                    "created_at, expires_at) SELECT ?,?,?,?,?,?,?,?,?,? "
                    "WHERE EXISTS (SELECT 1 FROM key_accounts WHERE id=? AND status='available' AND cooldown_until<=?)",
                    (lease_id, row["id"], device["id"], holder, session_id, run_id, node_id, chosen_model[:80], now, now + ttl,
                     row["id"], now))
            except sqlite3.IntegrityError:
                continue
            if cur.rowcount != 1:
                continue
            if client_ip:
                conn.execute(
                    "INSERT INTO key_egress_ips(key_id, ip, first_at, last_at, leases) VALUES(?,?,?,?,1) "
                    "ON CONFLICT(key_id, ip) DO UPDATE SET last_at=excluded.last_at, leases=leases+1",
                    (row["id"], client_ip, now, now))
            resume_ok = bool(same_key or int(_s(conn, cfg, "keypool_resume_across_keys")))
            token = crypto.decrypt(app.key, row["key_cipher"], key_store.aad(row["id"])).decode("utf-8")
            audit.write(conn, device["id"], "key_lease_acquire", row["id"],
                        {"key_id": row["id"], "alias": row["alias"], "holder": holder, "model": model},
                        {"lease_id": lease_id, "sticky": same_key, "resume_ok": resume_ok, "model": chosen_model}, now=now)
            return {
                "lease_id": lease_id, "key_id": row["id"], "key": token, "expires_in_secs": int(ttl),
                "renew_secs": int(_s(conn, cfg, "keypool_renew_secs")), "resume_ok": resume_ok,
                "status": row["status"], "model": chosen_model, "start_delay_secs": start_delay,
            }
    raise NoKeyAvailable("Key 已被并发租走，请重试")


def _load_own_lease(conn, lease_id: str, device_id: str):
    row = conn.execute("SELECT * FROM key_leases WHERE id=?", (lease_id,)).fetchone()
    if row is None:
        raise PermissionError("lease_mismatch")
    cols = [d[0] for d in conn.execute("SELECT * FROM key_leases LIMIT 0").description]
    item = dict(zip(cols, row))
    if item["device_id"] != device_id:
        raise PermissionError("lease_mismatch")
    return item


def renew_for_app(app, conn, cfg, now: float, *, lease_id: str, device: dict) -> dict:
    ttl = float(_s(conn, cfg, "keypool_lease_ttl"))
    max_secs = float(_s(conn, cfg, "keypool_max_lease_secs"))
    grace = float(_s(conn, cfg, "keypool_grace_secs"))
    with db.tx(conn):
        sweep_expired(conn, now, grace, device["id"])
        try:
            item = _load_own_lease(conn, lease_id, device["id"])
        except PermissionError:
            raise ValueError("lease_mismatch")
        if item["released_at"] is not None or now >= item["expires_at"]:
            raise TimeoutError("lease_expired")
        if now >= item["created_at"] + max_secs:
            return {"state": "stop", "reason": "max_lease"}
        row_t = conn.execute("SELECT * FROM key_accounts WHERE id=?", (item["key_id"],)).fetchone()
        cols = [d[0] for d in conn.execute("SELECT * FROM key_accounts LIMIT 0").description]
        row = dict(zip(cols, row_t))
        if row["status"] in ("paused", "revoked", "disabled"):
            return {"state": "stop", "reason": "key_" + row["status"]}
        new_exp = min(now + ttl, item["created_at"] + max_secs)
        cur = conn.execute("UPDATE key_leases SET expires_at=? WHERE id=? AND released_at IS NULL", (new_exp, lease_id))
        if cur.rowcount != 1:
            raise TimeoutError("lease_expired")
        stop_line = stop_line_cfg(conn, cfg, row)
        switch_at = switch_line_cfg(conn, cfg, row)
        if row["status"] == "exhausted" or (stop_line is not None and row["used"] >= stop_line):
            return {"state": "stop", "reason": "quota_stop", "expires_in_secs": 0}
        state = "switch_next" if (switch_at is not None and row["used"] >= switch_at) else "ok"
        return {"state": state, "expires_in_secs": max(0, int(new_exp - now)),
                "renew_secs": int(_s(conn, cfg, "keypool_renew_secs"))}


def release_for_app(conn, cfg, now: float, *, lease_id: str, device: dict, turn_credits: float = 0.0,
                    trusted: bool = False, reason: str = "done", models=None) -> dict:
    reason = reason if reason in ("done", "failed", "quota_error", "lease_lost") else "failed"
    credits = float(turn_credits or 0.0)
    if not math.isfinite(credits) or credits < 0:
        credits = 0.0
    credits = min(credits, 100000.0)
    with db.tx(conn):
        item = _load_own_lease(conn, lease_id, device["id"])
        # 幂等：已写过 key_usage 就不重复累加
        cur = conn.execute("INSERT OR IGNORE INTO key_usage(lease_id, key_id, credits, trusted, at) VALUES(?,?,?,?,?)",
                           (lease_id, item["key_id"], credits, 1 if trusted else 0, now))
        first = cur.rowcount == 1
        conn.execute("UPDATE key_leases SET released_at=COALESCE(released_at, ?), end_reason=COALESCE(end_reason, ?) "
                     "WHERE id=?", (now, reason, lease_id))
        if models is not None:
            conn.execute("UPDATE key_accounts SET models_json=?, models_updated_at=?, updated_at=? WHERE id=?",
                         (key_store.dumps_models(models), now, now, item["key_id"]))
        if first and trusted:
            row_t = conn.execute("SELECT * FROM key_accounts WHERE id=?", (item["key_id"],)).fetchone()
            cols = [d[0] for d in conn.execute("SELECT * FROM key_accounts LIMIT 0").description]
            row = dict(zip(cols, row_t))
            used = (row["used"] or 0.0) + credits
            fail_n = row["quota_fail_count"] or 0
            cooldown = row["cooldown_until"] or 0
            status = row["status"]
            if reason == "quota_error":
                fail_n += 1
                cooldown = max(cooldown, now + float(_s(conn, cfg, "keypool_cooldown_secs")))
                stop_line = stop_line_cfg(conn, cfg, row)
                if fail_n >= int(_s(conn, cfg, "keypool_quota_fail_n")) and stop_line is not None and used >= 0.9 * stop_line:
                    status = "exhausted" if status == "available" else status
            elif reason == "done":
                fail_n = 0
            stop_line = stop_line_cfg(conn, cfg, row)
            if status == "available" and stop_line is not None and used >= stop_line:
                status = "exhausted"
            conn.execute("UPDATE key_accounts SET used=?, quota_fail_count=?, cooldown_until=?, status=?, updated_at=? "
                         "WHERE id=?", (used, fail_n, cooldown, status, now, item["key_id"]))
            audit.write(conn, device["id"], "key_lease_release", item["key_id"],
                        {"key_id": item["key_id"], "credits": round(credits, 4), "reason": reason, "trusted": True},
                        None, now=now)
        elif first:
            audit.write(conn, device["id"], "key_lease_release", item["key_id"],
                        {"key_id": item["key_id"], "credits": 0, "reason": reason, "trusted": False}, None, now=now)
        return {"released": True, "counted": bool(first and trusted)}


def maintain_once(conn, cfg, now: float) -> dict:
    """每小时维护：月度周期重置（不清 paused/revoked 状态）；也可在开关打开时手动触发。"""
    changed = 0
    cols = [d[0] for d in conn.execute("SELECT * FROM key_accounts LIMIT 0").description]
    for row_t in conn.execute("SELECT * FROM key_accounts WHERE status IN ('available','exhausted')").fetchall():
        row = dict(zip(cols, row_t))
        rid, reset_day, period = row["id"], row["reset_day"], row["period"]
        cur_period = key_store.period_for(reset_day or "", now)
        if period and cur_period != period:
            conn.execute("UPDATE key_accounts SET used=0, quota_fail_count=0, period=?, updated_at=?, "
                         "status=CASE WHEN status='exhausted' THEN 'available' ELSE status END WHERE id=?",
                         (cur_period, now, rid))
            audit.write(conn, ACTOR_SYSTEM, "key_cycle_reset", rid, None, {"period": cur_period}, now=now)
            changed += 1
    return {"reset": changed}


def recent_hour_usage(conn, now: float) -> dict:
    rows = conn.execute(
        "SELECT key_id, COALESCE(SUM(credits),0) FROM key_usage WHERE trusted=1 AND at>=? GROUP BY key_id",
        (now - 3600,)).fetchall()
    return {r[0]: float(r[1]) for r in rows}


def spike_once(conn, cfg, now: float) -> dict:
    """滚动小时限流主防线：1 小时自报用量达到阈值就冷却并触发 key_spike 告警条件。"""
    threshold = float(_s(conn, cfg, "keypool_spike_per_hour"))
    if threshold <= 0:
        return {"cooled": 0}
    cooled = 0
    cool_secs = max(600.0, float(_s(conn, cfg, "keypool_cooldown_secs")))
    for kid, total in recent_hour_usage(conn, now).items():
        if total >= threshold:
            conn.execute("UPDATE key_accounts SET cooldown_until=MAX(cooldown_until, ?), updated_at=? "
                         "WHERE id=? AND status='available'", (now + cool_secs, now, kid))
            cooled += 1
    return {"cooled": cooled}


def _in_quiet_hour(ts: float, start: int, end: int, offset_hours: int) -> bool:
    if start == end:
        return False
    hour = int(((ts + offset_hours * 3600) % 86400) // 3600)
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


def alert_conditions(conn, cfg, now: float) -> dict:
    """给 alerts._conditions 合并：{(类型, key_id): 文本}。开关关着时为空（旧告警自动恢复）。"""
    if not enabled(conn, cfg):
        return {}
    out = {}
    live_rows = conn.execute("SELECT id, alias, status, used, quota_limit, cooldown_until, read_source, read_at, "
                             "calibrated_at FROM key_accounts WHERE status IN ('available','paused','exhausted')").fetchall()
    lendable = 0
    hour_usage = recent_hour_usage(conn, now)
    spike_threshold = float(_s(conn, cfg, "keypool_spike_per_hour"))
    stale_max = 24 * 3600.0  # 保守模式（自报账本）超过 24 小时未人工校准告警

    # 出口 IP 异常：窗口内同一 Key 出现过的不同来源 IP 数超过上限
    egress_max = int(_s(conn, cfg, "keypool_egress_max_ips"))
    egress_win = float(_s(conn, cfg, "keypool_egress_window_secs"))
    ip_counts = {}
    if egress_max > 0 and egress_win > 0:
        ip_counts = {r[0]: int(r[1]) for r in conn.execute(
            "SELECT key_id, COUNT(*) FROM key_egress_ips WHERE last_at>=? GROUP BY key_id",
            (now - egress_win,)).fetchall()}

    # 时段分布异常：最近 24 小时租约里落在安静时段的比例过高
    q_start = int(_s(conn, cfg, "keypool_quiet_start_hour"))
    q_end = int(_s(conn, cfg, "keypool_quiet_end_hour"))
    q_pct = int(_s(conn, cfg, "keypool_quiet_share_pct"))
    q_min = int(_s(conn, cfg, "keypool_quiet_min_leases"))
    q_off = int(_s(conn, cfg, "keypool_utc_offset_hours"))
    quiet_on = q_pct > 0 and q_min > 0 and q_start != q_end
    quiet_stats = {}
    if quiet_on:
        for kid_q, created_at in conn.execute(
                "SELECT key_id, created_at FROM key_leases WHERE created_at>=?", (now - 86400,)).fetchall():
            st = quiet_stats.setdefault(kid_q, [0, 0])
            st[0] += 1
            if _in_quiet_hour(created_at, q_start, q_end, q_off):
                st[1] += 1

    for kid, alias, status, used, limit, cd, source, read_at, cal_at in live_rows:
        row = {"status": status, "cooldown_until": cd or 0, "quota_limit": limit or 0, "used": used or 0,
               "models_json": None}
        ok, _ = lendable_row(conn, cfg, now, row)
        if ok:
            lendable += 1
        low = int(_s(conn, cfg, "keypool_low_threshold"))
        if status == "exhausted":
            out[("key_stop", kid)] = "Key %s 已到停借线，等额度重置" % alias
        if status == "available" and limit > 0 and used > limit:
            out[("key_overage", kid)] = "Key %s 账本用量 %g 超过订阅额度 %g（请检查是否超额）" % (alias, used, limit)
        if spike_threshold > 0 and hour_usage.get(kid, 0.0) >= spike_threshold and status == "available":
            out[("key_spike", kid)] = "Key %s 最近 1 小时用量 %g 超过阈值 %g，已冷却" % (alias, hour_usage[kid], spike_threshold)
        if source != "job" and (cal_at is None or now - cal_at > stale_max):
            out[("key_stale", kid)] = "Key %s 已超过 24 小时未人工校准额度，当前为自报估算值" % alias
        if egress_max > 0 and ip_counts.get(kid, 0) > egress_max:
            out[("key_ip_anomaly", kid)] = "Key %s 最近 %d 小时内从 %d 个不同出口 IP 租用（上限 %d）" % (
                alias, int(egress_win // 3600), ip_counts[kid], egress_max)
        if quiet_on and kid in quiet_stats:
            total_q, quiet_q = quiet_stats[kid]
            if total_q >= q_min and quiet_q * 100 >= q_pct * total_q:
                out[("key_time_anomaly", kid)] = "Key %s 最近 24 小时 %d/%d 次租约落在 %02d:00-%02d:00 安静时段（%d%%）" % (
                    alias, quiet_q, total_q, q_start, q_end, int(quiet_q * 100 / total_q))
    low_n = int(_s(conn, cfg, "keypool_low_threshold"))
    if lendable < low_n:
        out[("key_low", "keypool")] = "可借 Key 只剩 %d 个（阈值 %d），LOOP 节点可能排队或失败" % (lendable, low_n)
    return out
