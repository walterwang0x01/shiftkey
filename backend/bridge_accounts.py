"""多厂商账号库（模型网关 P1）。

一张 SQLite 表存所有厂商的账号：WorkBuddy、WorkBuddy AI、Loomy 等，
凭据用当前用户的 DPAPI / Keychain 加密（和 pool-device-token 同一套路），
额度读数、签到记录、状态机（ready / expired / short_token / banned / unknown）
和最近事件都落在这里。所有写操作串行化，读随便并发。

路径约定：默认 `~/.shiftkey/bridge/bridge.db`，测试传 root= 覆盖
（和数据路径守门一致：忘了传 root 会把假数据写进真实目录，所以每个入口都显式收 root）。
"""
import hashlib
import json
import os
import sqlite3
import threading
import time
import uuid

import atomic
import i18n
import os_select

# 必须与 pool_client.DPAPI_MAGIC 一致；这里刻意不 import pool_client——
# 「pool 关闭时不加载 pool 模块」的守卫（test_pool_off_same_as_193）钉住了
# server.py 的传递依赖里不许出现 pool_*。
DPAPI_MAGIC = b"SKDPAPI1\n"

STATUSES = ("ready", "expired", "short_token", "banned", "unknown")
EVENT_KEEP = 400          # 事件表最多留多少条
QUOTA_STALE_SECS = 3600   # 读数超过一小时就算旧

_lock = threading.Lock()
_init_done = set()


def _dir(root):
    return root or os.path.join(os.path.expanduser("~/.shiftkey"), "bridge")


def db_path(root):
    return os.path.join(_dir(root), "bridge.db")


def _connect(root):
    path = db_path(root)
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def _ensure(root):
    key = db_path(root)
    if key in _init_done:
        return
    with _lock:
        if key in _init_done:
            return
        conn = _connect(root)
        try:
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS accounts (
                id          TEXT PRIMARY KEY,
                vendor      TEXT NOT NULL,
                label       TEXT NOT NULL,
                identity    TEXT NOT NULL DEFAULT '',
                cred        BLOB,
                cred_hash   TEXT NOT NULL DEFAULT '',
                status      TEXT NOT NULL DEFAULT 'unknown',
                status_detail TEXT NOT NULL DEFAULT '',
                quota_json  TEXT NOT NULL DEFAULT '{}',
                quota_at    REAL NOT NULL DEFAULT 0,
                checkin_json TEXT NOT NULL DEFAULT '{}',
                last_used_at REAL NOT NULL DEFAULT 0,
                created_at  REAL NOT NULL DEFAULT 0,
                updated_at  REAL NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS events (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id  TEXT NOT NULL DEFAULT '',
                kind        TEXT NOT NULL,
                ok          INTEGER NOT NULL DEFAULT 1,
                detail      TEXT NOT NULL DEFAULT '',
                at          REAL NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_events_at ON events(at);
            """)
            conn.commit()
        finally:
            conn.close()
        try:
            os_select.current().chmod_private(key, 0o600)
        except OSError:
            pass
        _init_done.add(key)


def _hash_cred(cred):
    return hashlib.sha256(
        json.dumps(cred, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:32]


def _seal(cred):
    """凭据 dict → 加密字节。有 protect_secret（Windows DPAPI）就加密，
    没有的平台按明文落库，由 0600 的库文件兜底（与 pool-device-token 同一信任边界）。"""
    raw = json.dumps(cred, ensure_ascii=False).encode("utf-8")
    protect = getattr(os_select.current(), "protect_secret", None)
    if callable(protect):
        return DPAPI_MAGIC + protect(raw)
    return raw


def _unseal(blob):
    if blob is None:
        return None
    if blob.startswith(DPAPI_MAGIC):
        unprotect = getattr(os_select.current(), "unprotect_secret", None)
        if not callable(unprotect):
            raise OSError(i18n.t("bridge.cred_unseal_unsupported"))
        return json.loads(unprotect(blob[len(DPAPI_MAGIC):]).decode("utf-8"))
    return json.loads(bytes(blob).decode("utf-8"))


def _event(conn, account_id, kind, ok, detail, now):
    conn.execute(
        "INSERT INTO events(account_id, kind, ok, detail, at) VALUES(?,?,?,?,?)",
        (account_id, kind, 1 if ok else 0, detail[:400], now))
    conn.execute(
        "DELETE FROM events WHERE id NOT IN "
        "(SELECT id FROM events ORDER BY at DESC, id DESC LIMIT ?)", (EVENT_KEEP,))


def add_account(vendor, label, identity="", credential=None, root=None, now=None):
    """新增账号。返回 (ok, msg, id)。同名（vendor+label）不重复建。"""
    now = time.time() if now is None else now
    if credential is None or not isinstance(credential, dict) or not credential:
        return False, i18n.t("bridge.cred_required"), ""
    if vendor not in ("workbuddy", "workbuddy-ai", "loomy"):
        return False, i18n.t("bridge.vendor_unknown", vendor=vendor), ""
    label = (label or "").strip()
    if not label:
        return False, i18n.t("bridge.label_required"), ""
    _ensure(root)
    with _lock:
        conn = _connect(root)
        try:
            dup = conn.execute(
                "SELECT id FROM accounts WHERE vendor=? AND label=?",
                (vendor, label)).fetchone()
            if dup:
                return False, i18n.t("bridge.duplicate", label=label), ""
            aid = uuid.uuid4().hex[:16]
            conn.execute(
                "INSERT INTO accounts(id, vendor, label, identity, cred, cred_hash,"
                " status, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (aid, vendor, label, identity or "", _seal(credential),
                 _hash_cred(credential), "unknown", now, now))
            _event(conn, aid, "added", True, label, now)
            conn.commit()
            return True, i18n.t("bridge.added", label=label), aid
        finally:
            conn.close()


def list_accounts(root=None, now=None):
    """账号表（不含凭据）。quota_at 超过 QUOTA_STALE_SECS 的读数标记 stale。"""
    now = time.time() if now is None else now
    _ensure(root)
    conn = _connect(root)
    try:
        rows = conn.execute(
            "SELECT id, vendor, label, identity, status, status_detail,"
            " quota_json, quota_at, checkin_json, last_used_at, updated_at"
            " FROM accounts ORDER BY vendor, label").fetchall()
        out = []
        for r in rows:
            quota = json.loads(r["quota_json"])
            checkin = json.loads(r["checkin_json"])
            out.append({
                "id": r["id"], "vendor": r["vendor"], "label": r["label"],
                "identity": r["identity"], "status": r["status"],
                "status_detail": r["status_detail"],
                "quota": quota, "quota_stale": bool(
                    r["quota_at"] and now - r["quota_at"] > QUOTA_STALE_SECS),
                "checkin": checkin,
                "last_used_at": r["last_used_at"], "updated_at": r["updated_at"],
            })
        return out
    finally:
        conn.close()


def get_credential(aid, root=None):
    """取凭据（仅供适配器内部使用；绝不能进日志和 API 响应）。"""
    _ensure(root)
    conn = _connect(root)
    try:
        r = conn.execute("SELECT cred FROM accounts WHERE id=?", (aid,)).fetchone()
        return _unseal(r["cred"]) if r else None
    finally:
        conn.close()


def set_credential(aid, credential, expect_prev_hash="", root=None, now=None):
    """CAS 写回凭据（refresh 轮换后用）：expect_prev_hash 对不上就不写，返回 (ok, msg)。"""
    now = time.time() if now is None else now
    if not credential or not isinstance(credential, dict):
        return False, i18n.t("bridge.cred_required")
    _ensure(root)
    with _lock:
        conn = _connect(root)
        try:
            r = conn.execute("SELECT label, cred_hash FROM accounts WHERE id=?",
                             (aid,)).fetchone()
            if not r:
                return False, i18n.t("bridge.no_account")
            if expect_prev_hash and r["cred_hash"] != expect_prev_hash:
                _event(conn, aid, "cred_refresh", False,
                       i18n.t("bridge.cred_race"), now)
                conn.commit()
                return False, i18n.t("bridge.cred_race")
            conn.execute(
                "UPDATE accounts SET cred=?, cred_hash=?, updated_at=? WHERE id=?",
                (_seal(credential), _hash_cred(credential), now, aid))
            _event(conn, aid, "cred_refresh", True, r["label"], now)
            conn.commit()
            return True, ""
        finally:
            conn.close()


def set_status(aid, status, detail="", root=None, now=None):
    if status not in STATUSES:
        return False, i18n.t("bridge.bad_status", status=status)
    now = time.time() if now is None else now
    _ensure(root)
    with _lock:
        conn = _connect(root)
        try:
            r = conn.execute("SELECT label FROM accounts WHERE id=?", (aid,)).fetchone()
            if not r:
                return False, i18n.t("bridge.no_account")
            conn.execute(
                "UPDATE accounts SET status=?, status_detail=?, updated_at=? WHERE id=?",
                (status, detail[:300], now, aid))
            _event(conn, aid, "status", True,
                   i18n.t("bridge.status_set", label=r["label"], status=status), now)
            conn.commit()
            return True, ""
        finally:
            conn.close()


def record_quota(aid, readings, root=None, now=None):
    """记一次额度读数（dict 原样存 JSON）。"""
    now = time.time() if now is None else now
    _ensure(root)
    with _lock:
        conn = _connect(root)
        try:
            conn.execute(
                "UPDATE accounts SET quota_json=?, quota_at=?, updated_at=? WHERE id=?",
                (json.dumps(readings, ensure_ascii=False), now, now, aid))
            conn.commit()
        finally:
            conn.close()


def record_checkin(aid, ok, detail="", extra=None, root=None, now=None):
    """记一次签到结果。extra 里可带 streak 等厂商字段。"""
    now = time.time() if now is None else now
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    _ensure(root)
    with _lock:
        conn = _connect(root)
        try:
            r = conn.execute("SELECT checkin_json FROM accounts WHERE id=?",
                             (aid,)).fetchone()
            prev = json.loads(r["checkin_json"]) if r else {}
            entry = {"date": day, "ok": bool(ok), "detail": detail[:200]}
            if extra:
                entry.update(extra)
            conn.execute(
                "UPDATE accounts SET checkin_json=?, updated_at=? WHERE id=?",
                (json.dumps(entry, ensure_ascii=False), now, aid))
            _event(conn, aid, "checkin", ok, detail or day, now)
            conn.commit()
            return bool(prev.get("date") == day and prev.get("ok")), ""
        finally:
            conn.close()


def touch_used(aid, root=None, now=None):
    now = time.time() if now is None else now
    _ensure(root)
    with _lock:
        conn = _connect(root)
        try:
            conn.execute("UPDATE accounts SET last_used_at=? WHERE id=?", (now, aid))
            conn.commit()
        finally:
            conn.close()


def remove_account(aid, root=None, now=None):
    now = time.time() if now is None else now
    _ensure(root)
    with _lock:
        conn = _connect(root)
        try:
            r = conn.execute("SELECT label FROM accounts WHERE id=?", (aid,)).fetchone()
            if not r:
                return False, i18n.t("bridge.no_account")
            conn.execute("DELETE FROM accounts WHERE id=?", (aid,))
            _event(conn, "", "removed", True, r["label"], now)
            conn.commit()
            return True, ""
        finally:
            conn.close()


def recent_events(limit=30, root=None):
    _ensure(root)
    conn = _connect(root)
    try:
        rows = conn.execute(
            "SELECT account_id, kind, ok, detail, at FROM events"
            " ORDER BY at DESC, id DESC LIMIT ?", (int(limit),)).fetchall()
        return [{"account_id": r["account_id"], "kind": r["kind"],
                 "ok": bool(r["ok"]), "detail": r["detail"], "at": r["at"]}
                for r in rows]
    finally:
        conn.close()


def export_for_ui(root=None, now=None):
    """给网关页 / MCP 用的汇总：账号列表 + 事件。绝不带凭据。"""
    return {"accounts": list_accounts(root=root, now=now),
            "events": recent_events(root=root)}


def write_export(path, data):
    """导出状态文件（bridge_state.json 式），0600 原子写。"""
    atomic.write_text(path, json.dumps(data, ensure_ascii=False))


def reset_cache():
    """测试用：进程内「库已建好」标记清空（换 root 后必须重跑 _ensure）。"""
    _init_done.clear()
