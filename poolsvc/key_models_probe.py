"""Key 账号池（ksk_ API Key）自动检测可用模型。

服务端没有「用 ksk_ 列模型」的公开接口，方法是在号池主机上用本机 kiro-cli 的
`kiro-cli chat --list-models --format json`（B00 实测验证过）跑一次，临时 HOME 隔离，
KIRO_API_KEY 只进子进程环境；明文 Key 只在内存里，不落日志、不进审计。
号池主机没装 kiro-cli 时：调用方会把它当成「这台机器探测不了」（返回 None），不影响租约。

定时任务：每 30 分钟看一遍 keypool_enabled=1 且已超过「模型列表检测间隔」(keypool_models_probe_secs) 的 Key
（模型列表为空的排最前），最多 MAX_PER_RUN 个；单个 Key 探测超时或失败不会中断别的 Key。
写回只改该 Key 的 models_json / models_updated_at，并写一条审计 key_models_probe。
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import tempfile

from . import audit, config, crypto, db, key_lease, key_store

log = logging.getLogger("poolsvc")
ACTOR = "system:key-models-probe"
MAX_PER_RUN = 5
TIMEOUT_SECS = 90
MAX_MODELS = 200


def register(runner):
    runner.add("key_models_probe", probe_due, every_secs=1800)


def _kiro_bin(req_or_cfg_bin: str | None = None) -> str | None:
    """本机 kiro-cli 路径：配置 keypool_kiro_cli（非空就固定用它）或 PATH 里找 kiro-cli。"""
    if req_or_cfg_bin:
        return req_or_cfg_bin if os.path.isfile(req_or_cfg_bin) and os.access(req_or_cfg_bin, os.X_OK) else None
    return shutil.which("kiro-cli")


def _clean_models(models) -> list:
    out = []
    for m in models or []:
        if isinstance(m, str):
            m = m.strip()
            if m and len(m) <= 80 and m not in out:
                out.append(m)
        if len(out) >= MAX_MODELS:
            break
    return out


def parse_models_json(out: str) -> list:
    """kiro-cli chat --list-models --format json 的输出 -> 模型 ID 列表。
    认 {"models": [{"model_id"|"modelId"|"id"}]}、裸数组、以及 {"models": ["id"]}；认不出返回 []。"""
    try:
        data = json.loads(out or "")
    except ValueError:
        return []
    models = data.get("models", data) if isinstance(data, dict) else data
    ids = []
    if isinstance(models, list):
        for m in models:
            if isinstance(m, dict):
                mid = m.get("model_id") or m.get("modelId") or m.get("id")
            else:
                mid = m
            if isinstance(mid, str) and mid.strip():
                ids.append(mid.strip())
    return _clean_models(ids)


def probe(kiro_bin: str, key: str, timeout: float = TIMEOUT_SECS) -> list | None:
    """用 kiro-cli 在临时 HOME 里跑一次 --list-models。成功返回模型 ID 列表（可能为空）；失败返回 None。
    明文 key 只进子进程 env；不把 key 写进任何文件。"""
    tmp = tempfile.mkdtemp(prefix="shiftkey-models-")
    home = os.path.join(tmp, "home")
    os.makedirs(home, mode=0o700, exist_ok=True)
    env = {"HOME": home, "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "KIRO_API_KEY": key,
           "KIRO_NO_AUTO_UPDATE": "1", "XDG_DATA_HOME": os.path.join(home, ".local", "share"), "LANG": "en_US.UTF-8"}
    try:
        r = subprocess.run([kiro_bin, "chat", "--list-models", "--format", "json"], env=env, capture_output=True,
                           text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if r.returncode != 0:
        return None
    return parse_models_json(r.stdout or "")


def _setting(conn, cfg, name):
    return config.get(conn, cfg, name)


def probe_one(app, conn, key_id: str, now: float, kiro_bin: str | None = None) -> dict:
    """探测一个 Key 并写回 models_json。返回 {ok, models, reason}（reason 不含明文 Key）。"""
    row = conn.execute("SELECT id, key_cipher FROM key_accounts WHERE id=?", (key_id,)).fetchone()
    if row is None:
        return {"ok": False, "models": [], "reason": "not_found"}
    if not row[1]:
        return {"ok": False, "models": [], "reason": "no_key"}
    if kiro_bin is None:
        kiro_bin = _kiro_bin(config.get(conn, app.cfg, "keypool_kiro_cli") or None)
    if not kiro_bin:
        return {"ok": False, "models": [], "reason": "kiro_cli_missing"}
    try:
        key = crypto.decrypt(app.key, row[1], key_store.aad(key_id)).decode("utf-8")
    except Exception:
        return {"ok": False, "models": [], "reason": "decrypt_failed"}
    try:
        models = probe(kiro_bin, key)
    finally:
        key = None
    if models is None:
        return {"ok": False, "models": [], "reason": "probe_failed"}
    with db.tx(conn):
        conn.execute("UPDATE key_accounts SET models_json=?, models_updated_at=?, updated_at=? WHERE id=?",
                     (key_store.dumps_models(models), now, now, key_id))
        audit.write(conn, ACTOR, "key_models_probe", key_id, None, {"count": len(models)}, now=now)
    return {"ok": True, "models": models, "reason": ""}


def probe_due(ctx) -> dict:
    """定时任务：按 keypool_models_probe_secs 间隔，挑到期的 Key 探测模型列表。"""
    conn, now = ctx.conn, ctx.now
    if not key_lease.enabled(conn, ctx.app.cfg):
        return {"skipped": True}
    every = float(_setting(conn, ctx.app.cfg, "keypool_models_probe_secs"))
    if every <= 0:
        return {"skipped": True}
    kiro_bin = _kiro_bin(ctx.app.cfg.keypool_kiro_cli or None)
    if not kiro_bin:
        return {"skipped": True, "reason": "kiro_cli_missing"}
    rows = conn.execute(
        "SELECT id, models_json, models_updated_at, created_at FROM key_accounts "
        "WHERE status IN ('available','paused','exhausted') ORDER BY (models_json IS NULL) DESC, "
        "COALESCE(models_updated_at, 0), created_at, id").fetchall()
    out = {"probed": [], "failed": []}
    for kid, models_json, updated_at, created_at in rows:
        if len(out["probed"]) + len(out["failed"]) >= MAX_PER_RUN:
            break
        # 刚创建的 Key 先等一个间隔再探测（新建时可手动填模型）；上次探测失败的不更新 models_updated_at，不反复重试
        last = updated_at if updated_at is not None else created_at
        if last is not None and now - last < every:
            continue
        try:
            res = probe_one(ctx.app, conn, kid, now, kiro_bin)
        except Exception as e:      # 一个 Key 失败不影响别的 Key；日志不带 Key
            log.warning("key_models_probe: failed key=%s type=%s", kid, type(e).__name__)
            out["failed"].append(kid)
            continue
        if res["ok"]:
            out["probed"].append(kid)
        else:
            out["failed"].append(kid)
    return out
