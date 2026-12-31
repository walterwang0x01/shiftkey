"""容器/主机通用的库内自动备份与过期提醒（不碰密钥文件）。

背景：systemd 部署靠 cron + deploy/pool/backup.sh；Docker/Compose 容器里通常没有 cron。
本任务每小时检查一次：距上次成功备份超过 20 小时就写一份本地备份（sqlite3 在线 backup API，
保留最近 7 份，权限 0600）。备份不含 pool.key（密钥必须单独离线保管）。

超过 36 小时没有成功备份时，通过现有 notify.send 发飞书/Webhook 文本（每个 UTC 天最多一条），
并写审计日志。不进 alerts 卡片表，避免改动旧告警类型映射。
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from datetime import datetime, timezone

from . import notify

KEEP = 7
DUE_AFTER_SECS = 20 * 3600
STALE_SECS = 36 * 3600
PREFIX = "pool-backup-"
SUFFIX = ".db"


def register(runner):
    runner.add("pool_backup", run_job, every_secs=3600)


def backup_dir(cfg, override: str | None = None) -> str:
    return override or os.environ.get("POOL_BACKUP_DIR", "").strip() or os.path.join(cfg.data_dir, "backup")


def _status_path(bdir: str) -> str:
    return os.path.join(bdir, "backup_status.json")


def read_status(bdir: str) -> dict:
    try:
        with open(_status_path(bdir), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_status(bdir: str, data: dict) -> None:
    p = _status_path(bdir)
    tmp = p + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, json.dumps(data, ensure_ascii=False).encode("utf-8"))
    finally:
        os.close(fd)
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)


def make_backup(db_path: str, bdir: str, now: float | None = None) -> str:
    """在线备份到临时文件后原子改名；只清理本任务前缀的 .db 文件，保留最近 KEEP 份。"""
    now = time.time() if now is None else now
    os.makedirs(bdir, mode=0o700, exist_ok=True)
    stamp = datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    final = os.path.join(bdir, "%s%s%s" % (PREFIX, stamp, SUFFIX))
    tmp = os.path.join(bdir, ".tmp-%s-%d%s" % (PREFIX, os.getpid(), SUFFIX))
    try:
        src = sqlite3.connect(db_path)
        try:
            dst = sqlite3.connect(tmp)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        os.chmod(tmp, 0o600)
        # 同秒多次执行不覆盖已有文件：重命名时若存在则追加随机序号
        if os.path.exists(final):
            final = final[:-3] + "-%d.db" % int(now * 1000 % 100000)
        os.replace(tmp, final)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass

    files = [os.path.join(bdir, n) for n in os.listdir(bdir)
             if n.startswith(PREFIX) and n.endswith(SUFFIX) and os.path.isfile(os.path.join(bdir, n))]
    files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    for old in files[KEEP:]:
        try:
            os.unlink(old)
        except OSError:
            pass
    return final


def run_backup_now(db_path: str, bdir: str, now: float | None = None) -> str:
    now = time.time() if now is None else now
    st = read_status(bdir)
    st.setdefault("started_at", now)
    final = make_backup(db_path, bdir, now)
    st.update({"last_ok_at": now, "last_file": os.path.basename(final)})
    st.pop("last_error", None)
    _write_status(bdir, st)
    return final


def run_job(ctx) -> dict:
    bdir = backup_dir(ctx.app.cfg)
    now = ctx.now
    st = read_status(bdir)
    st.setdefault("started_at", now)
    ran = False
    try:
        last_ok = st.get("last_ok_at") or 0
        if not last_ok or now - last_ok >= DUE_AFTER_SECS:
            run_backup_now(ctx.app.cfg.db_path, bdir, now)
            st = read_status(bdir)
            ran = True
    except Exception as e:  # noqa: BLE001 - 备份失败不能让服务挂掉；写状态并在过期时告警
        st["last_error"] = type(e).__name__
    baseline = st.get("last_ok_at") or st.get("started_at") or now
    notified = False
    day = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")
    if now - baseline > STALE_SECS and st.get("last_alert_day") != day:
        hours = round((now - baseline) / 3600.0, 1)
        text = "[号池备份提醒] 已超过 %s 小时没有新的本地数据库备份（目录：%s）。请检查 POOL_BACKUP_DIR 权限/挂载，并人工执行 poolsvc.main backup。" % (hours, bdir)
        if notify.send(ctx.app, text):
            st["last_alert_day"] = day
            notified = True
    st["updated_at"] = now
    _write_status(bdir, st)
    return {"ran": ran, "notified": notified}
