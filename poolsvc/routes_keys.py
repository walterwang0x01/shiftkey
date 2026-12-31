"""Key 池接口：租约（专用令牌）+ 管理接口（网页管理员）+ 开关查询。

开关 keypool_enabled=0 时：
- GET /api/v1/admin/keys/enabled 始终可用（返回 enabled=False，供菜单隐藏）；
- 其余所有接口返回 503 keypool_disabled，并带 Retry-After: 30。
"""
from __future__ import annotations

import math
import sqlite3

from . import audit, auth, config, crypto, db, http_app, key_lease, key_store, keys_auth


def _wrap_key(fn):
    def handler(req):
        try:
            device = keys_auth.require_key_device(req)
        except auth.ApiError as e:
            if e.status == 503:
                return keys_auth.key_disabled_response()
            raise
        try:
            return fn(req, device)
        except key_lease.NoKeyAvailable as e:
            return keys_auth.no_key_response(30)
        except key_lease.DeviceBusy as e:
            raise auth.ApiError(409, "device_busy", str(e))
        except PermissionError:
            raise auth.ApiError(409, "lease_mismatch", "租约不属于这台设备")
        except TimeoutError:
            raise auth.ApiError(409, "lease_expired", "租约已过期或不存在")
        except ValueError as e:
            raise auth.ApiError(409, "lease_mismatch", str(e))
    return handler


def _need_enabled(req):
    if not key_lease.enabled(req.conn, req.app.cfg):
        return keys_auth.key_disabled_response()
    return None


def register(app):
    app.route("POST", "/api/v1/keys/lease", _wrap_key(lease_acquire), auth.PUBLIC, max_body=64 * 1024)
    app.route("POST", "/api/v1/keys/leases/{lease_id}/renew", _wrap_key(lease_renew), auth.PUBLIC, max_body=16 * 1024)
    app.route("POST", "/api/v1/keys/leases/{lease_id}/release", _wrap_key(lease_release), auth.PUBLIC, max_body=64 * 1024)
    app.route("GET", "/api/v1/admin/keys/enabled", admin_enabled, auth.VIEWER)
    app.route("GET", "/api/v1/admin/keys", admin_list, auth.VIEWER)
    app.route("POST", "/api/v1/admin/keys", admin_add, auth.ADMIN)
    app.route("POST", "/api/v1/admin/keys/{key_id}/pause", admin_pause, auth.ADMIN)
    app.route("POST", "/api/v1/admin/keys/{key_id}/resume", admin_resume, auth.ADMIN)
    app.route("POST", "/api/v1/admin/keys/{key_id}/revoked", admin_revoked, auth.ADMIN)
    app.route("POST", "/api/v1/admin/keys/{key_id}/delete", admin_delete, auth.ADMIN)
    app.route("POST", "/api/v1/admin/keys/{key_id}/calibrate", admin_calibrate, auth.ADMIN)
    app.route("POST", "/api/v1/admin/keys/{key_id}/models", admin_models, auth.ADMIN)
    app.route("POST", "/api/v1/admin/keys/{key_id}/probe-models", admin_probe_models, auth.ADMIN)
    app.route("GET", "/api/v1/admin/keys/settings", admin_settings_get, auth.ADMIN)
    app.route("PUT", "/api/v1/admin/keys/settings", admin_settings_put, auth.ADMIN)
    app.route("GET", "/api/v1/admin/key-devices", admin_devices_list, auth.VIEWER)
    app.route("POST", "/api/v1/admin/key-devices", admin_device_create, auth.ADMIN)
    app.route("POST", "/api/v1/admin/key-devices/{device_id}/revoke", admin_device_revoke, auth.ADMIN)
    app.route("POST", "/api/v1/admin/key-devices/{device_id}/limit", admin_device_limit, auth.ADMIN)


# ---------- 租约接口（Key 专用令牌） ----------

def lease_acquire(req, device):
    body = req.json()
    model = body.get("model") or ""
    if not isinstance(model, str) or len(model) > 80:
        raise auth.ApiError(400, "invalid_request", "model 不合法")
    models = body.get("models")
    if models is not None:
        if not isinstance(models, list) or len(models) > 20:
            raise auth.ApiError(400, "invalid_request", "models 必须是最多 20 项的模型列表")
        cleaned = []
        for m in models:
            if not isinstance(m, str) or len(m) > 80:
                raise auth.ApiError(400, "invalid_request", "models 里只能是模型 ID 字符串")
            s = m.strip()
            if s and s not in cleaned:
                cleaned.append(s)
        models = cleaned or None
    out = key_lease.acquire_for_app(
        req.app, req.conn, req.app.cfg, req.now, device=device,
        holder=body.get("holder") or "", session_id=body.get("session_id") or "",
        run_id=body.get("run_id") or "", node_id=body.get("node_id") or "", model=model,
        models=models, client_ip=req.client_ip())
    return http_app.json_response(out)


def lease_renew(req, device):
    req.json()  # 校验 JSON（可为空对象 {}）
    out = key_lease.renew_for_app(req.app, req.conn, req.app.cfg, req.now,
                                 lease_id=req.params["lease_id"], device=device)
    return http_app.json_response(out)


def lease_release(req, device):
    body = req.json()
    reason = body.get("reason") or "done"
    turn_credits = body.get("turn_credits", 0.0)
    if isinstance(turn_credits, bool) or not isinstance(turn_credits, (int, float)):
        turn_credits = 0.0
    models = body.get("models")
    if models is not None:
        try:
            models = key_store.clean_models(models)
        except ValueError as e:
            raise auth.ApiError(400, "invalid_request", str(e))
    out = key_lease.release_for_app(
        req.conn, req.app.cfg, req.now, lease_id=req.params["lease_id"], device=device,
        turn_credits=turn_credits, trusted=bool(body.get("trusted")), reason=reason, models=models)
    return http_app.json_response(out)


# ---------- 管理与开关接口 ----------

def admin_enabled(req):
    return {"enabled": key_lease.enabled(req.conn, req.app.cfg)}


def admin_list(req):
    off = _need_enabled(req)
    if off is not None:
        return off
    cols = [d[0] for d in req.conn.execute("SELECT * FROM key_accounts LIMIT 0").description]
    out = []
    for tup in req.conn.execute("SELECT * FROM key_accounts ORDER BY created_at, id").fetchall():
        row = dict(zip(cols, tup))
        out.append(key_store.row_to_public(row, req.conn))
    return {"items": out}


def admin_add(req):
    off = _need_enabled(req)
    if off is not None:
        return off
    body = req.json()
    if body.get("confirm_overage_off") is not True:
        raise auth.ApiError(400, "overage_not_confirmed", "请勾选确认已在 Kiro 侧关闭该账号的超额/加购自动扣费")
    try:
        token = key_store.validate_api_key(body.get("api_key"))
        models = key_store.clean_models(body.get("models"))
    except ValueError as e:
        raise auth.ApiError(400, "invalid_key", str(e))
    quota_limit = body.get("quota_limit", 0)
    if isinstance(quota_limit, bool) or not isinstance(quota_limit, (int, float)) or not math.isfinite(quota_limit) or quota_limit < 0:
        raise auth.ApiError(400, "invalid_request", "quota_limit 必须是不小于 0 的数字")
    reset_day = str(body.get("reset_day") or "").strip()[:10]
    alias = str(body.get("alias") or "").strip()
    now = req.now
    try:
        with db.tx(req.conn):
            key_id = key_store.insert_key(req.conn, req.app.key, token, alias, now=now,
                                          quota_limit=float(quota_limit), reset_day=reset_day, models=models)
            req.conn.execute("UPDATE key_accounts SET overage_off_by=?, overage_off_at=? WHERE id=?",
                             (req.identity.person_id, now, key_id))
            audit.write(req.conn, req.identity.person_id, "key_add", key_id,
                        None, {"key_id": key_id, "alias": alias, "overage_off_confirmed": True}, now=now)
    except sqlite3.IntegrityError:
        raise auth.ApiError(409, "alias_exists", "该别名已存在，请换一个别名")
    except ValueError as e:
        raise auth.ApiError(400, "invalid_request", str(e))
    return _after_add(req.conn, key_id)


def _after_add(conn, key_id: str):
    row_t = conn.execute("SELECT * FROM key_accounts WHERE id=?", (key_id,)).fetchone()
    cols = [d[0] for d in conn.execute("SELECT * FROM key_accounts LIMIT 0").description]
    return {"item": key_store.row_to_public(dict(zip(cols, row_t)), conn)}


def _existing_live_id(conn, key_id: str):
    row = conn.execute("SELECT status FROM key_accounts WHERE id=?", (key_id,)).fetchone()
    if row is None or row[0] == "disabled":
        raise auth.ApiError(404, "not_found", "Key 不存在")
    return row[0]


def admin_pause(req):
    return _set_status(req, "paused", "key_pause")


def admin_resume(req):
    return _set_status(req, "available", "key_resume", clear=True)


def admin_revoked(req):
    return _set_status(req, "revoked", "key_revoke")


def admin_delete(req):
    return _set_status(req, "disabled", "key_delete")


def _set_status(req, status: str, action: str, clear: bool = False):
    off = _need_enabled(req)
    if off is not None:
        return off
    kid = req.params["key_id"]
    _existing_live_id(req.conn, kid)
    now = req.now
    with db.tx(req.conn):
        if clear:
            req.conn.execute("UPDATE key_accounts SET status=?, cooldown_until=0, quota_fail_count=0, updated_at=? WHERE id=?",
                             (status, now, kid))
        else:
            req.conn.execute("UPDATE key_accounts SET status=?, updated_at=? WHERE id=?", (status, now, kid))
        if status in ("paused", "revoked", "disabled"):
            req.conn.execute("UPDATE key_leases SET released_at=COALESCE(released_at, ?), end_reason=COALESCE(end_reason, ?) "
                             "WHERE key_id=? AND released_at IS NULL", (now, "key_" + status, kid))
        if action == "key_pause":
            audit.write(req.conn, req.identity.person_id, "key_pause", kid, None, {"status": status}, now=now)
        elif action == "key_resume":
            audit.write(req.conn, req.identity.person_id, "key_resume", kid, None, {"status": status}, now=now)
        elif action == "key_revoke":
            audit.write(req.conn, req.identity.person_id, "key_revoke", kid, None, {"status": status}, now=now)
        else:
            audit.write(req.conn, req.identity.person_id, "key_delete", kid, None, {"status": status}, now=now)
    return {"ok": True}


def admin_calibrate(req):
    off = _need_enabled(req)
    if off is not None:
        return off
    body = req.json()
    used, limit = body.get("used"), body.get("quota_limit")
    for v in (used, limit):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
            raise auth.ApiError(400, "invalid_request", "used 和 quota_limit 必须是不小于 0 的数字")
    kid = req.params["key_id"]
    status = _existing_live_id(req.conn, kid)
    reset_day = str(body.get("reset_day", "") or "").strip()[:10]
    now = req.now
    with db.tx(req.conn):
        row = req.conn.execute("SELECT used, reset_day, period, status FROM key_accounts WHERE id=?", (kid,)).fetchone()
        new_reset = reset_day or (row[1] if row else "")
        period = key_store.period_for(new_reset, now) if reset_day else (row[2] if row else key_store.period_for(new_reset, now))
        new_status = status
        if status == "exhausted":
            # 校准后回到 available（后续 acquire 的线判断仍把关）
            new_status = "available"
        req.conn.execute(
            "UPDATE key_accounts SET used=?, quota_limit=?, reset_day=?, period=?, read_at=?, read_source='manual', "
            "calibrated_at=?, status=?, updated_at=? WHERE id=?",
            (float(used), float(limit), new_reset, period, now, now, new_status, now, kid))
        audit.write(req.conn, req.identity.person_id, "key_calibrate", kid,
                    {"used": row[0] if row else None}, {"used": float(used), "quota_limit": float(limit)}, now=now)
    return {"ok": True}


def admin_models(req):
    off = _need_enabled(req)
    if off is not None:
        return off
    body = req.json()
    try:
        models = key_store.clean_models(body.get("models"))
    except ValueError as e:
        raise auth.ApiError(400, "invalid_request", str(e))
    if models is None:
        raise auth.ApiError(400, "invalid_request", "models 必填")
    kid = req.params["key_id"]
    _existing_live_id(req.conn, kid)
    now = req.now
    req.conn.execute("UPDATE key_accounts SET models_json=?, models_updated_at=?, updated_at=? WHERE id=?",
                     (key_store.dumps_models(models), now, now, kid))
    audit.write(req.conn, req.identity.person_id, "key_models", kid, None, {"count": len(models)}, now=now)
    return {"ok": True, "count": len(models)}


def admin_probe_models(req):
    """现在就用本机 kiro-cli 探测这把 Key 能用的模型列表，写回 models_json。"""
    off = _need_enabled(req)
    if off is not None:
        return off
    kid = req.params["key_id"]
    _existing_live_id(req.conn, kid)
    from . import key_models_probe
    res = key_models_probe.probe_one(req.app, req.conn, kid, req.now,
                                     kiro_bin=key_models_probe._kiro_bin(config.get(req.conn, req.app.cfg, "keypool_kiro_cli") or None))
    if not res["ok"]:
        msg = {"kiro_cli_missing": "号池主机上没有 kiro-cli，无法自动检测模型（可手动填写）",
               "probe_failed": "kiro-cli 检测模型失败（Kiro 暂时不可达或 Key 无效）",
               "no_key": "这把 Key 没有可用的明文", "decrypt_failed": "Key 解密失败"}.get(res["reason"], "检测失败")
        return {"ok": False, "count": 0, "models": [], "message": msg}
    return {"ok": True, "count": len(res["models"]), "models": res["models"]}


_SETTING_DEFAULTS = {
    "keypool_enabled": int, "keypool_switch_pct": int, "keypool_stop_pct": int,
    "keypool_lease_ttl": int, "keypool_renew_secs": int, "keypool_grace_secs": int,
    "keypool_spike_per_hour": float, "keypool_quota_fail_n": int, "keypool_cooldown_secs": int,
    "keypool_node_reserve": float, "keypool_resume_across_keys": int, "keypool_max_lease_secs": int,
    "keypool_low_threshold": int, "keypool_require_models_known": int,
    "keypool_min_interval_secs": float, "keypool_start_jitter_secs": float,
    "keypool_model_preferences": str, "keypool_egress_max_ips": int,
    "keypool_egress_window_secs": int, "keypool_quiet_start_hour": int, "keypool_quiet_end_hour": int,
    "keypool_quiet_share_pct": int, "keypool_quiet_min_leases": int, "keypool_utc_offset_hours": int,
    "keypool_models_probe_secs": int,
}


def admin_settings_get(req):
    off = _need_enabled(req)
    if off is not None:
        return off
    return {"items": {name: config.get(req.conn, req.app.cfg, name) for name in _SETTING_DEFAULTS}}


def admin_settings_put(req):
    body = req.json()
    changes = body.get("changes")
    if not isinstance(changes, dict) or not changes:
        raise auth.ApiError(400, "invalid_request", "changes 必须是非空对象")
    cfg = req.app.cfg
    merged = {name: config.get(req.conn, cfg, name) for name in _SETTING_DEFAULTS}
    for k, v in changes.items():
        if k not in _SETTING_DEFAULTS:
            raise auth.ApiError(400, "invalid_config", "未知设置项：" + str(k))
        kind = _SETTING_DEFAULTS[k]
        if kind is str:
            if not isinstance(v, str):
                raise auth.ApiError(400, "invalid_config", str(k) + " 必须是字符串")
            merged[k] = v
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise auth.ApiError(400, "invalid_config", str(k) + " 必须是数字")
        if kind is int and v != int(v):
            raise auth.ApiError(400, "invalid_config", str(k) + " 必须是整数")
        merged[k] = int(v) if kind is int else float(v)
    for flag in ("keypool_enabled", "keypool_resume_across_keys", "keypool_require_models_known"):
        if merged[flag] not in (0, 1):
            raise auth.ApiError(400, "invalid_config", flag + " 只能是 0 或 1")
    if not (1 <= merged["keypool_switch_pct"] < merged["keypool_stop_pct"] <= 100):
        raise auth.ApiError(400, "invalid_config", "需满足 1 <= switch_pct < stop_pct <= 100")
    for positive in ("keypool_lease_ttl", "keypool_renew_secs", "keypool_quota_fail_n", "keypool_max_lease_secs",
                     "keypool_low_threshold"):
        if merged[positive] < 1:
            raise auth.ApiError(400, "invalid_config", positive + " 必须 >= 1")
    if merged["keypool_grace_secs"] < 0 or merged["keypool_cooldown_secs"] < 0 or merged["keypool_node_reserve"] < 0 or merged["keypool_spike_per_hour"] < 0:
        raise auth.ApiError(400, "invalid_config", "时间宽限/预留/小时阈值不能为负")
    for nonneg in ("keypool_min_interval_secs", "keypool_start_jitter_secs", "keypool_egress_max_ips",
                   "keypool_egress_window_secs", "keypool_quiet_share_pct", "keypool_quiet_min_leases",
                   "keypool_models_probe_secs"):
        if merged[nonneg] < 0:
            raise auth.ApiError(400, "invalid_config", nonneg + " 不能为负")
    for hour_key in ("keypool_quiet_start_hour", "keypool_quiet_end_hour"):
        if not (0 <= merged[hour_key] <= 23):
            raise auth.ApiError(400, "invalid_config", hour_key + " 必须在 0~23")
    if not (-12 <= merged["keypool_utc_offset_hours"] <= 14):
        raise auth.ApiError(400, "invalid_config", "keypool_utc_offset_hours 必须在 -12~14")
    if merged["keypool_quiet_share_pct"] > 100:
        raise auth.ApiError(400, "invalid_config", "keypool_quiet_share_pct 不能超过 100")
    try:
        key_lease.parse_model_preferences(merged["keypool_model_preferences"])
    except ValueError as e:
        raise auth.ApiError(400, "invalid_config", str(e))
    if merged["keypool_renew_secs"] >= merged["keypool_lease_ttl"]:
        raise auth.ApiError(400, "invalid_config", "renew_secs 必须小于 lease_ttl，避免续租间隔大于租期")
    now = req.now
    with db.tx(req.conn):
        before = {k: config.get(req.conn, cfg, k) for k in changes}
        for k in changes:
            config.set_value(req.conn, k, merged[k])
        audit.write(req.conn, req.identity.person_id, "key_settings_set", "keypool", before, changes, now=now)
    # 直接返回设置快照，不能再走 admin_settings_get（刚把开关关掉时会被当成未启用回 503）
    return http_app.json_response({"items": {name: config.get(req.conn, cfg, name) for name in _SETTING_DEFAULTS}})


def admin_devices_list(req):
    rows = req.conn.execute("SELECT id, name, max_leases, revoked, created_at FROM key_devices ORDER BY created_at").fetchall()
    return {"items": [{"id": r[0], "name": r[1], "max_leases": r[2], "revoked": bool(r[3]), "created_at": r[4]} for r in rows]}


def admin_device_create(req):
    off = _need_enabled(req)
    if off is not None:
        return off
    body = req.json()
    name = str(body.get("name") or "").strip()[:80]
    if not name:
        raise auth.ApiError(400, "invalid_request", "设备名称不能为空")
    max_leases = body.get("max_leases", 1)
    if isinstance(max_leases, bool) or not isinstance(max_leases, int) or not (1 <= max_leases <= 32):
        raise auth.ApiError(400, "invalid_request", "max_leases 必须是 1 到 32 的整数")
    token = crypto.new_token()
    did = key_store.new_id()
    now = req.now
    with db.tx(req.conn):
        req.conn.execute("INSERT INTO key_devices(id, name, token_hash, max_leases, revoked, created_at) "
                         "VALUES(?,?,?,?,0,?)", (did, name, crypto.hash_token(token), max_leases, now))
        audit.write(req.conn, req.identity.person_id, "key_device_create", did, None, {"name": name, "max_leases": max_leases}, now=now)
    # token 仅此一次明文返回给网页弹窗展示，绝不写审计/日志
    return http_app.json_response({"id": did, "name": name, "max_leases": max_leases, "token": token})


def admin_device_revoke(req):
    did = req.params["device_id"]
    now = req.now
    cur = req.conn.execute("UPDATE key_devices SET revoked=1, revoked_at=?, revoked_by=? WHERE id=? AND revoked=0",
                           (now, req.identity.person_id, did))
    if cur.rowcount != 1:
        raise auth.ApiError(404, "not_found", "设备不存在或已吊销")
    req.conn.execute("UPDATE key_leases SET released_at=COALESCE(released_at, ?), end_reason=COALESCE(end_reason, 'device_revoked') "
                     "WHERE device_id=? AND released_at IS NULL", (now, did))
    audit.write(req.conn, req.identity.person_id, "key_device_revoke", did, None, {"revoked": True}, now=now)
    return {"ok": True}


def admin_device_limit(req):
    did = req.params["device_id"]
    body = req.json()
    n = body.get("max_leases")
    if isinstance(n, bool) or not isinstance(n, int) or not (1 <= n <= 32):
        raise auth.ApiError(400, "invalid_request", "max_leases 必须是 1 到 32 的整数")
    cur = req.conn.execute("UPDATE key_devices SET max_leases=? WHERE id=?", (n, did))
    if cur.rowcount != 1:
        raise auth.ApiError(404, "not_found", "设备不存在")
    audit.write(req.conn, req.identity.person_id, "key_device_limit", did, None, {"max_leases": n}, now=req.now)
    return {"ok": True}
