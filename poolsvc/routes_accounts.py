"""入池路由（接口约定第 5 节）：push、import、移出、改标签、保留。仅管理员，每项写审计。

令牌包 credential 序列化成 JSON 后整体加密再入库；响应、日志、审计里都不出现它。
"""
from __future__ import annotations

import json
import re

from . import (alerts, audit, auth, crypto, db, device_login, device_tokens, jobs_quota, relogin_guard, scheduler,
               short_token, skex, token_mode)
from .auth import ApiError
from .http_app import rfc3339

_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_LABEL_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_KINDS = ("full", "access_only")
KEEP_SECS = 30 * 86400          # 保留后重新计 30 天
IMPORT_MAX_ITEMS = 50


def register(app):
    base = "/api/v1/admin/accounts"
    app.route("POST", base + "/push", push, auth.ADMIN)
    app.route("POST", base + "/import", import_, auth.ADMIN, max_body=1 << 20)
    app.route("POST", base + "/{account_id}/remove", remove, auth.ADMIN)
    app.route("POST", base + "/{account_id}/delete", delete, auth.ADMIN)
    app.route("POST", base + "/{account_id}/pause", pause, auth.ADMIN)
    app.route("POST", base + "/{account_id}/resume", resume, auth.ADMIN)
    app.route("PUT", base + "/{account_id}/labels", labels, auth.ADMIN)
    app.route("POST", base + "/{account_id}/keep", keep, auth.ADMIN)
    app.route("POST", base + "/{account_id}/overage", overage, auth.ADMIN)
    app.route("POST", base + "/{account_id}/dedicated", dedicated, auth.ADMIN)
    app.route("POST", base + "/read-quota", read_quota, auth.ADMIN)


def _bad(msg):
    return ApiError(400, "invalid_request", msg)


def _check_item(item) -> dict:
    """校验一个入池条目，返回干净的 dict；不合格抛 400。"""
    if not isinstance(item, dict):
        raise _bad("条目必须是对象")
    account_id, alias = item.get("account_id"), item.get("alias")
    if not isinstance(account_id, str) or not _ID_RE.match(account_id):
        raise _bad("account_id 不合法")
    if not isinstance(alias, str) or not alias.strip() or len(alias) > 64 or "@" in alias:
        raise _bad("alias 必须是 1 到 64 字的别名，不能是邮箱")
    cred = item.get("credential")
    if (not isinstance(cred, dict) or cred.get("kind") not in _KINDS
            or not isinstance(cred.get("data_b64"), str) or not cred["data_b64"]):
        raise _bad("credential 不合法")
    try:
        short_token.check(cred)         # 号池要能去掉长期令牌才收，认不出的包不入池
    except short_token.Unsupported:
        raise ApiError(400, "credential_unsupported", skex.UNSUPPORTED_MESSAGE) from None
    labels = item.get("labels")
    if labels is not None:
        labels = _check_labels(labels)
    quota = item.get("quota")
    if quota is not None:
        if not isinstance(quota, dict):
            raise _bad("quota 不合法")
        for k in ("used", "limit", "overage"):
            v = quota.get(k, 0)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
                raise _bad("quota 不合法")
        reset = quota.get("reset_at")
        if reset is not None and (not isinstance(reset, str) or len(reset) > 64):
            raise _bad("quota 不合法")
    return {"account_id": account_id, "alias": alias.strip(), "labels": labels,
            "credential": {"kind": cred["kind"], "data_b64": cred["data_b64"]}, "quota": quota}


def _check_labels(labels) -> list:
    if (not isinstance(labels, list) or len(labels) > 20
            or any(not isinstance(x, str) or not _LABEL_RE.match(x) for x in labels)):
        raise _bad("labels 不合法")
    return list(dict.fromkeys(labels))


def _store(req, item) -> str:
    """一个条目入池，返回 created 或 updated。调用方负责事务和审计。"""
    conn, now, aid = req.conn, req.now, item["account_id"]
    version = 1
    if conn.execute("SELECT 1 FROM accounts WHERE id=?", (aid,)).fetchone():
        try:
            version = json.loads(db.read_account_token(conn, req.app.key, aid)).get("version", 0) + 1
        except (crypto.DecryptError, ValueError, AttributeError):
            version = 1
    cred = dict(item["credential"], version=version)
    created = db.upsert_account(conn, req.app.key, aid, item["alias"], json.dumps(cred), now=now,
                                tags=item["labels"])
    device_tokens.clear_failures(conn, aid)     # 重新入池：设备令牌模式的失效报告作废
    device_tokens.clear_recovery(conn, aid)     # 自动恢复的冷却期也作废
    q = item["quota"]
    if q:
        db.update_account_usage(conn, aid, used=q.get("used", 0), quota_limit=q.get("limit", 0),
                                overage=q.get("overage", 0), reset_day=q.get("reset_at"), read_at=now)
    return "created" if created else "updated"


def _status(conn, aid) -> str:
    return conn.execute("SELECT status FROM accounts WHERE id=?", (aid,)).fetchone()[0]


def push(req):
    item = _check_item(req.json())
    with db.tx(req.conn):
        result = _store(req, item)
        audit.write(req.conn, req.identity.person_id, "account_push", item["account_id"],
                    after={"alias": item["alias"], "result": result}, now=req.now)
    return {"account_id": item["account_id"], "result": result, "status": _status(req.conn, item["account_id"])}


def import_(req):
    items = req.json().get("items")
    if not isinstance(items, list) or not items or len(items) > IMPORT_MAX_ITEMS:
        raise _bad("items 必须是 1 到 %d 项的数组" % IMPORT_MAX_ITEMS)
    results = []
    for raw in items:
        aid = raw.get("account_id") if isinstance(raw, dict) else None
        try:
            item = _check_item(raw)
            with db.tx(req.conn):
                result = _store(req, item)
                audit.write(req.conn, req.identity.person_id, "account_import", item["account_id"],
                            after={"alias": item["alias"], "result": result}, now=req.now)
            results.append({"account_id": aid, "result": result, "error_code": None})
        except ApiError:
            results.append({"account_id": aid if isinstance(aid, str) else None, "result": "failed",
                            "error_code": "invalid_request"})
    return {"results": results}


def _must_exist(conn, aid):
    if not conn.execute("SELECT 1 FROM accounts WHERE id=?", (aid,)).fetchone():
        raise ApiError(404, "not_found", "没有这个账号")


def _remove_body(req) -> dict:
    """移除接口兼容老调用方：无 body、空 body 或非 JSON 都走默认无缝换号。"""
    raw = getattr(req, "body", b"")
    if not raw:
        return {}
    try:
        body = req.json()
    except ApiError as e:
        if e.code == "invalid_request":
            return {}
        raise
    return body if isinstance(body, dict) else {}


def remove(req):
    conn, aid, actor = req.conn, req.params["account_id"], req.identity.person_id
    body = _remove_body(req)
    immediate = body.get("immediate", False)
    if not isinstance(immediate, bool):
        raise _bad("immediate 必须是 true 或 false")
    _must_exist(conn, aid)
    with db.tx(conn):
        lease_ids = [r[0] for r in conn.execute(
            "SELECT id FROM leases WHERE account_id=? AND revoked_at IS NULL", (aid,))]
        scheduler.revoke_by_account(conn, aid, now=req.now, reason="revoked" if immediate else "account_removed")
        for lid in lease_ids:
            audit.write(conn, actor, "lease_revoke", str(lid), now=req.now)
        device_login.cancel_for_account(conn, aid, req.now, actor)       # 这个号上进行中的设备登录作废
        before = _status(conn, aid)
        db.wipe_account_token(conn, aid, now=req.now)       # 移出即删令牌：库里不再留这个号的令牌
        alerts.close_account_alerts(conn, aid, req.now, actor)   # 它的未处理告警静默收尾，不发恢复卡
        audit.write(conn, actor, "account_remove", aid, before={"status": before},
                    after={"status": "disabled", "revoked_leases": len(lease_ids), "token_wiped": True},
                    now=req.now)
    return {"account_id": aid, "revoked_leases": len(lease_ids)}


_STATUS_OUT = {"relogin": "needs_relogin"}   # 和 routes_web_a 同一个对外叫法


def pause(req):
    """暂停借出：状态改成停用，令牌不删。正在用它的设备下一次续租就换号（和无缝移出同一套）。
    暂停期间号池照常刷新令牌、读额度（jobs_token_refresh / jobs_quota），只是不借出。已经暂停的再点一次不改什么。"""
    conn, aid, actor = req.conn, req.params["account_id"], req.identity.person_id
    _must_exist(conn, aid)
    with db.tx(conn):
        if db.account_removed(conn, aid):
            raise ApiError(409, "account_removed", "这个号已移出号池，要先恢复")
        if db.account_paused(conn, aid):
            return {"account_id": aid, "paused": True, "revoked_leases": 0}
        lease_ids = [r[0] for r in conn.execute(
            "SELECT id FROM leases WHERE account_id=? AND revoked_at IS NULL", (aid,))]
        scheduler.revoke_by_account(conn, aid, now=req.now, reason="account_paused")
        for lid in lease_ids:
            audit.write(conn, actor, "lease_revoke", str(lid), now=req.now)
        before = _status(conn, aid)
        conn.execute("UPDATE accounts SET status='disabled', updated_at=? WHERE id=?", (req.now, aid))
        alerts.close_account_alerts(conn, aid, req.now, actor)   # 它的未处理告警静默收尾，不发恢复卡
        audit.write(conn, actor, "account_pause", aid, before={"status": before},
                    after={"status": "disabled", "revoked_leases": len(lease_ids)}, now=req.now)
    return {"account_id": aid, "paused": True, "revoked_leases": len(lease_ids)}


def resume(req):
    """恢复借出：先强制刷新一次长期令牌验证（联网不在事务里）。ok 回到可借；令牌作废标需重新登录；
    验证不了（连不上、AWS 5xx）先保持暂停，回 503 让管理员稍后再点。"""
    conn, aid, actor = req.conn, req.params["account_id"], req.identity.person_id
    _must_exist(conn, aid)
    if not db.account_paused(conn, aid):
        raise ApiError(409, "not_paused", "这个号没有暂停")
    if token_mode.is_device(conn, req.app.cfg, aid):    # 设备令牌模式：号池不用它的长期令牌联网，直接恢复
        verdict, why = "ok", "设备令牌模式，未联网验证"
    else:
        verdict, why = relogin_guard.verify_account(req.app, conn, aid, req.now, require_refresh=True)
    if verdict not in ("ok", "dead"):
        raise ApiError(503, "verify_unavailable", "现在验证不了这个号（%s），先保持暂停，稍后再试" % why)
    new = "available" if verdict == "ok" else "relogin"
    with db.tx(conn):
        sql = "UPDATE accounts SET status=?, updated_at=?" + (", " + db.RECOVER_FAIL_CLEAR if new == "available" else "")
        if conn.execute(sql + " WHERE id=? AND status='disabled' AND length(token_cipher) > 0",
                        (new, req.now, aid)).rowcount:
            audit.write(conn, actor, "account_resume", aid, before={"status": "disabled"},
                        after={"status": new, "why": why}, now=req.now)
    return {"account_id": aid, "status": _STATUS_OUT.get(new, new)}


def delete(req):
    """彻底删除：只收已移出的号（停用且令牌已删），body 要带账号名确认；审计保留，另写 account_delete。"""
    conn, aid = req.conn, req.params["account_id"]
    _must_exist(conn, aid)
    alias = conn.execute("SELECT alias FROM accounts WHERE id=?", (aid,)).fetchone()[0]
    if req.json().get("alias") != alias:
        raise _bad("请输入账号名确认")
    with db.tx(conn):
        if not db.account_removed(conn, aid):
            raise ApiError(409, "not_removed", "只有已移出的号能彻底删除，先移出")
        device_login.cancel_for_account(conn, aid, req.now, req.identity.person_id)
        db.delete_account(conn, aid)
        alerts.close_account_alerts(conn, aid, req.now, req.identity.person_id)
        audit.write(conn, req.identity.person_id, "account_delete", aid, before={"alias": alias}, now=req.now)
    return {"account_id": aid}


def labels(req):
    conn, aid = req.conn, req.params["account_id"]
    new = _check_labels(req.json().get("labels"))
    _must_exist(conn, aid)
    with db.tx(conn):
        old = json.loads(conn.execute("SELECT tags FROM accounts WHERE id=?", (aid,)).fetchone()[0])
        conn.execute("UPDATE accounts SET tags=?, updated_at=? WHERE id=?",
                     (json.dumps(new, ensure_ascii=False), req.now, aid))
        audit.write(conn, req.identity.person_id, "account_labels_update", aid,
                    before={"labels": old}, after={"labels": new}, now=req.now)
    return {"account_id": aid, "labels": new}


def dedicated(req):
    """专用开关（只管理员）：打开后这个号只借给在人员页指定了它的设备，其他设备挑号时跳过它。"""
    conn, aid = req.conn, req.params["account_id"]
    on = (req.json() if req.body else {}).get("dedicated")
    if not isinstance(on, bool):
        raise _bad("dedicated 必须是 true 或 false")
    _must_exist(conn, aid)
    with db.tx(conn):
        before = db.account_dedicated(conn, aid)
        conn.execute("UPDATE accounts SET dedicated=?, updated_at=? WHERE id=?", (int(on), req.now, aid))
        if before != on:
            audit.write(conn, req.identity.person_id, "account_dedicated", aid,
                        before={"dedicated": before}, after={"dedicated": on}, now=req.now)
    return {"account_id": aid, "dedicated": on}


def overage(req):
    """允许超额开关（单独接口，只管理员）。打开后该号停借线只看 pool_stop_at，会产生真实费用；
    只改号池借出规则，不改 Kiro 侧的超额设置；槽的重置日一过自动关回（jobs_recon.expire_overage）。"""
    conn, aid = req.conn, req.params["account_id"]
    allow = req.json().get("allow")
    if not isinstance(allow, bool):
        raise _bad("allow 必须是 true 或 false")
    _must_exist(conn, aid)
    with db.tx(conn):
        before = bool(conn.execute("SELECT allow_overage FROM accounts WHERE id=?", (aid,)).fetchone()[0])
        conn.execute("UPDATE accounts SET allow_overage=?, overage_set_at=?, updated_at=? WHERE id=?",
                     (int(allow), req.now if allow else None, req.now, aid))
        if before != allow:
            audit.write(conn, req.identity.person_id, "account_overage", aid,
                        before={"allow_overage": before}, after={"allow_overage": allow}, now=req.now)
    return {"account_id": aid, "allow_overage": allow}


def keep(req):
    conn, aid = req.conn, req.params["account_id"]
    _must_exist(conn, aid)
    until = req.now + KEEP_SECS
    with db.tx(conn):
        conn.execute("INSERT INTO config(key, value) VALUES(?,?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     ("review_until:" + aid, json.dumps(until)))
        audit.write(conn, req.identity.person_id, "account_keep", aid,
                    after={"review_until": rfc3339(until)}, now=req.now)
    return {"account_id": aid, "review_until": rfc3339(until)}


def read_quota(req):
    """管理员点「刷新」：马上去 Kiro 读额度（规则见 jobs_quota.read_now）。body 可带 account_id 只读一个。"""
    only = req.json().get("account_id") if req.body else None
    if only is not None and not isinstance(only, str):
        raise _bad("account_id 必须是字符串")
    if only is not None:
        _must_exist(req.conn, only)
    out = jobs_quota.read_now(req.app, req.now, only)
    counts = {k: len(v) for k, v in out.items()}
    audit.write(req.conn, req.identity.person_id, "account_read_quota", only or "", after=counts, now=req.now)
    return {**out, "counts": counts}
