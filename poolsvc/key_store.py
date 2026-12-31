"""Key 账号、专用令牌设备、Key 租约与用量的存取和加解密。

复用现有 crypto（AES-256-GCM），aad 绑定 key:<id>，密文落 BLOB。
明文 Key 只在入参和返回值里出现，不落日志、不进审计。
"""
from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timezone

from . import crypto

KEY_STATUSES = ("available", "paused", "exhausted", "revoked", "disabled")
RELEASE_REASONS = ("done", "failed", "quota_error", "lease_lost", "expired", "revoked")


def aad(key_id: str) -> bytes:
    return ("key:" + key_id).encode("utf-8")


def new_id() -> str:
    return secrets.token_hex(16)


def fingerprint(token: str) -> str:
    """不可还原的展示/对账指纹（SHA-256 前 16 位），不用最后几位以免误认明文片段。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]


def validate_api_key(token) -> str:
    if not isinstance(token, str):
        raise ValueError("api_key 必须是字符串")
    token = token.strip()
    if not token.startswith("ksk_") or len(token) < 12 or any(c.isspace() for c in token):
        raise ValueError("api_key 格式不对（应为 ksk_ 开头的 Kiro API Key）")
    return token


def clean_models(models):
    if models is None:
        return None
    if not isinstance(models, list) or len(models) > 200:
        raise ValueError("models 必须是最多 200 项的数组")
    out = []
    for m in models:
        if not isinstance(m, str) or not m.strip() or len(m) > 80:
            raise ValueError("模型 ID 不合法")
        m = m.strip()
        if m not in out:
            out.append(m)
    return out


def dumps_models(models) -> str | None:
    cleaned = clean_models(models)
    return None if cleaned is None else json.dumps(cleaned, ensure_ascii=False)


def load_models(raw: str | None):
    if not raw:
        return None
    try:
        val = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return val if isinstance(val, list) else None


def row_to_public(row, conn=None) -> dict:
    """给管理页/审计看的公开字段，绝不含密文或明文 Key。"""
    active_device = None
    if conn is not None:
        r = conn.execute(
            "SELECT kd.name FROM key_leases kl JOIN key_devices kd ON kd.id = kl.device_id "
            "WHERE kl.key_id = ? AND kl.released_at IS NULL LIMIT 1", (row["id"],)).fetchone()
        active_device = r[0] if r else None
    return {
        "id": row["id"], "alias": row["alias"], "key_fp": row["key_fp"], "status": row["status"],
        "used": row["used"], "quota_limit": row["quota_limit"], "reset_day": row["reset_day"] or "",
        "period": row["period"] or "", "read_source": row["read_source"] or "", "read_at": row["read_at"],
        "calibrated_at": row["calibrated_at"], "cooldown_until": row["cooldown_until"] or 0,
        "models": load_models(row["models_json"]), "models_updated_at": row["models_updated_at"],
        "overage_off_at": row["overage_off_at"], "active_device": active_device, "created_at": row["created_at"],
    }


def insert_key(conn, app_key: bytes, token: str, alias: str, *, now: float, quota_limit=0.0,
               reset_day="", models=None) -> str:
    token = validate_api_key(token)
    alias = (alias or "").strip()
    if not alias or len(alias) > 80:
        raise ValueError("别名不能为空且不超过 80 字")
    key_id = new_id()
    period = period_for(reset_day or "", now)
    conn.execute(
        "INSERT INTO key_accounts(id, alias, key_cipher, key_fp, status, used, quota_limit, reset_day, period, "
        "models_json, models_updated_at, created_at, updated_at, overage_off_at) "
        "VALUES(?,?,?,?, 'available', 0, ?, ?, ?, ?, ?, ?, ?, ?)",
        (key_id, alias, crypto.encrypt(app_key, token, aad(key_id)), fingerprint(token),
         float(quota_limit or 0), reset_day or "", period,
         dumps_models(models), now if models is not None else None, now, now, now))
    return key_id


def current_month(now: float) -> str:
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m")


def period_for(reset_day: str, now: float) -> str:
    """额度周期标识：未填 reset_day 按自然月（UTC）；填了 'YYYY-MM-DD' 按其「日」作为重置日。"""
    if not reset_day:
        return current_month(now)
    try:
        day = int(reset_day.split("-")[2])
    except (IndexError, ValueError):
        return current_month(now)
    dt = datetime.fromtimestamp(now, timezone.utc)
    # 以当月 reset_day 日为界：day 当天之前属于上一段
    base = datetime(dt.year, dt.month, 1, tzinfo=timezone.utc)
    start_month = dt.month - 1 if dt.day < day else dt.month
    year = dt.year if start_month >= 1 else dt.year - 1
    m = start_month if start_month >= 1 else 12
    return "%04d-%02d@%02d" % (year, m, day)
