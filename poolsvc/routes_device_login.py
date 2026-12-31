"""设备上登录（设备令牌模式 R1、R2）：管理员在网页上让一台设备在本机走 Kiro 设备码登录，号池只记待办和状态。

管理接口：可选设备、发起、列表、单条、取消。网址和码只给发起这次登录的网页会话看（_view）。
设备接口：查自己的待办、报进度（waiting 带网址和码 / authorized 带账号编号 / 终态带原因）、报结果（完整令牌包入池）。
设备只能碰自己的待办（别人的一律 404）。结果接口的拒绝在事务里写终态和审计、正常提交、提交后才抛错。
令牌包只在结果请求体里，不进日志、审计、错误文字；结果响应不带令牌包。
"""
from __future__ import annotations

import json
import re
import secrets
import sqlite3

from . import (audit, auth, crypto, db, device_login, device_tokens, jobs_quota, kiro_login, routes_kiro_login,
               routes_lease, scheduler, servers_db, short_token, skex, token_mode)
from .auth import ApiError
from .http_app import log, rfc3339

PROGRESS = ("waiting", "authorized", "denied", "expired", "failed")
_ACCOUNT_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_CODE_RE = re.compile(r"^[A-Z0-9-]{4,16}$")
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_DATA = 200000
CLOCK_TEXT = "上报的令牌包过期时刻超前太多：目标机器的时钟可能不准（偏差超过约 1 小时），请校准时间后重试"
LIST_SECS, LIST_MAX = 86400, 50


def register(app):
    base = "/api/v1/admin/device-logins"
    app.route("GET", base + "/targets", targets, auth.VIEWER)
    app.route("POST", base, start, auth.ADMIN, max_body=2048)
    app.route("GET", base, list_logins, auth.VIEWER)
    app.route("GET", base + "/{login_id}", get_login, auth.VIEWER)
    app.route("POST", base + "/{login_id}/cancel", cancel, auth.ADMIN, max_body=256)
    dev = "/api/v1/device/logins/{login_id}"
    app.route("GET", dev, device_get, auth.DEVICE)
    app.route("POST", dev + "/progress", progress, auth.DEVICE, max_body=4096)
    app.route("POST", dev + "/result", result, auth.DEVICE, max_body=262144)


# ---------- 视图 ----------

def _ts(v):
    return rfc3339(v) if v is not None else None


def _mine(identity, row) -> bool:
    tok = getattr(identity, "session_token", None)
    return identity.kind == "web" and bool(tok) and crypto.hash_token(tok) == row["session_hash"]


def _view(conn, row: dict, identity, now: float) -> dict:
    """待办视图：状态一律经 device_login.effective。网址和码只给发起会话、只在 waiting/authorized 时给。"""
    status, reason, deadline = device_login.effective(row, now)
    aid = row["account_id"] or row["result_account_id"]
    dev = conn.execute("SELECT name FROM devices WHERE id=?", (row["device_id"],)).fetchone()
    acct = conn.execute("SELECT alias FROM accounts WHERE id=?", (aid,)).fetchone() if aid else None
    who = conn.execute("SELECT name FROM people WHERE id=?", (row["created_by"],)).fetchone()
    mine = _mine(identity, row)
    out = {"login_id": row["id"], "device_id": row["device_id"], "device_name": dev[0] if dev else "",
           "account_id": aid, "alias": acct[0] if acct else None, "status": status, "reason": reason,
           "created_by_name": who[0] if who else "", "created_at": _ts(row["created_at"]),
           "code_expires_at": _ts(row["code_expires_at"]), "deadline": _ts(deadline), "mine": mine}
    if mine and status in ("waiting", "authorized") and row["url"]:
        out["url"], out["code"] = row["url"], row["code"]
    return out


def _own_row(req) -> dict:
    """设备端：只认自己的待办，别人的和不存在的一样回 404。"""
    row = device_login.get(req.conn, req.params["login_id"])
    if row is None or row["device_id"] != req.identity.device_id:
        raise ApiError(404, "login_not_found", "没有这条登录待办")
    return row


def _admin_row(req) -> dict:
    row = device_login.get(req.conn, req.params["login_id"])
    if row is None:
        raise ApiError(404, "login_not_found", "没有这条登录待办")
    return row


# ---------- 管理接口 ----------

def _device_kind(person_id) -> str:
    return "server" if person_id == servers_db.POOL_PERSON else "person"


def targets(req):
    """可以选来「在这台机器上登录」的设备，不可选的带原因代号。"""
    conn, now = req.conn, req.now
    rows = conn.execute("SELECT d.id, d.name, d.person_id, COALESCE(p.name, '') FROM devices d "
                        "LEFT JOIN people p ON p.id = d.person_id WHERE d.deleted_at IS NULL AND d.revoked = 0 "
                        "ORDER BY p.name, d.name, d.id").fetchall()
    items = []
    for did, name, pid, pname in rows:
        ok, why = device_login.ready(conn, did, now)
        items.append({"device_id": did, "name": name, "kind": _device_kind(pid), "person_name": pname,
                      "ready": ok, "why": why})
    return {"items": items, "global_mode": token_mode.global_mode(conn, req.app.cfg)}


_READY_ERR = {"old_client": (409, "device_unsupported", "这台设备的客户端版本太旧，不支持在本机登录"),
              "offline": (409, "device_offline", "这台设备 2 小时内没有联系号池"),
              "busy": (409, "device_login_busy", "这台设备上已有一个登录在进行")}


def start(req):
    who = req.identity
    if who.kind != "web" or not who.session_token:
        raise ApiError(403, "web_session_required", "只能在号池网页上发起")
    body = req.json() if req.body else {}
    device_id, account_id = body.get("device_id"), body.get("account_id")
    if not isinstance(device_id, str) or not 1 <= len(device_id) <= 128:
        raise ApiError(400, "invalid_request", "device_id 必须是字符串")
    if account_id is not None and (not isinstance(account_id, str) or not _ACCOUNT_RE.fullmatch(account_id)):
        raise ApiError(400, "invalid_request", "account_id 必须是账号编号或 null")
    url, region = body.get("start_url"), body.get("region")
    conn, cfg, now = req.conn, req.app.cfg, req.now
    with db.tx(conn):
        device_login.expire(conn, now)
        dev = conn.execute("SELECT revoked, deleted_at FROM devices WHERE id=?", (device_id,)).fetchone()
        if dev is None or dev[1] is not None:
            raise ApiError(404, "not_found", "没有这台设备")
        if dev[0]:
            raise ApiError(409, "device_revoked", "这台设备已被吊销")
        ok, why = device_login.ready(conn, device_id, now)
        if not ok:
            raise ApiError(*_READY_ERR.get(why, (409, "device_revoked", "这台设备已被吊销")))
        login_of = None
        if account_id is not None:
            if not conn.execute("SELECT 1 FROM accounts WHERE id=?", (account_id,)).fetchone():
                raise ApiError(404, "not_found", "没有这个账号")
            if db.account_removed(conn, account_id):
                raise ApiError(409, "account_removed", "这个号已移出号池，请在账号页先恢复")
            try:
                login_of = routes_kiro_login._login_of(json.loads(db.read_account_token(conn, req.app.key, account_id)))
            except (ValueError, crypto.DecryptError):
                login_of = None
        if not device_login.mode_ok(conn, cfg, account_id):
            raise ApiError(409, "device_mode_off", "先在账号页把这个号设成设备令牌模式，或把全局默认设为 device")
        if account_id is not None and device_login.account_busy(conn, account_id, now):
            raise ApiError(409, "account_login_busy", "这个号正在另一台机器上登录")
        url = url or (login_of[0] if login_of else kiro_login.DEFAULT_START_URL)
        region = region or (login_of[1] if login_of else kiro_login.DEFAULT_REGION)
        try:
            kiro_login.check_params(url, region)
        except kiro_login.LoginError as e:
            raise ApiError(400, "invalid_request", e.text) from None
        login_id = "dl_" + secrets.token_hex(12)
        try:
            conn.execute("INSERT INTO device_logins(id, device_id, account_id, start_url, region, created_by, "
                         "session_hash, status, created_at) VALUES (?,?,?,?,?,?,?,'queued',?)",
                         (login_id, device_id, account_id, url, region, who.person_id,
                          crypto.hash_token(who.session_token), now))
        except sqlite3.IntegrityError:      # 并发发起撞了部分唯一索引
            raise ApiError(409, "device_login_busy", "这台设备或这个号上已有一个登录在进行") from None
        audit.write(conn, who.person_id, "device_login_start", login_id, None,
                    {"device": device_id, "account": account_id, "start_url": url, "region": region}, now=now)
        return _view(conn, device_login.get(conn, login_id), who, now)


def list_logins(req):
    conn, now, q = req.conn, req.now, req.query
    where, args = ["created_at >= ?"], [now - LIST_SECS]
    if q.get("device_id"):
        where.append("device_id = ?"); args.append(q["device_id"])
    if q.get("account_id"):
        where.append("(account_id = ? OR result_account_id = ?)"); args += [q["account_id"]] * 2
    rows = [device_login.row_of(r) for r in conn.execute(
        device_login.SELECT + " WHERE " + " AND ".join(where) + " ORDER BY created_at DESC LIMIT ?",
        args + [LIST_MAX])]
    items = [_view(conn, r, req.identity, now) for r in rows]
    if q.get("active") == "1":
        items = [v for v in items if v["status"] in device_login.ACTIVE]
    return {"items": items}


def get_login(req):
    return _view(req.conn, _admin_row(req), req.identity, req.now)


def cancel(req):
    conn, now = req.conn, req.now
    with db.tx(conn):
        device_login.expire(conn, now)
        row = _admin_row(req)
        if row["status"] in device_login.ACTIVE:
            device_login.cancel(conn, row, now, req.identity.person_id, "管理员取消")
        return _view(conn, device_login.get(conn, row["id"]), req.identity, now)


# ---------- 设备接口 ----------

def _lease_of(req, lease_id):
    """对账：结果接管的那条租约，仍有效且是本设备的才给。"""
    if lease_id is None:
        return None
    cfg = routes_lease._cfg(req)
    r = scheduler._lease_row(req.conn, lease_id)
    if r is None or r["revoked_at"] is not None or r["device_id"] != req.identity.device_id \
            or r["expires_at"] + cfg["lease_grace_secs"] <= req.now:
        return None
    return routes_lease._lease_json(req.conn, scheduler._view(req.conn, lease_id, cfg))


def device_get(req):
    row = _own_row(req)
    status, reason, _deadline = device_login.effective(row, req.now)
    out = {"status": status}
    if status == "success":
        out["account_id"] = row["result_account_id"]
        out["lease"] = _lease_of(req, row["result_lease_id"])
        out["took_over"] = row["result_lease_id"] is not None     # False：号池没接管，设备原来的租约不动
    elif reason and status in device_login.FINAL:
        out["reason"] = reason
    return out


def _host(url: str) -> str:
    return url.split("://", 1)[-1].split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].lower()


def _check_url(url, start_url, region) -> str:
    """设备报的登录网址只认两种主机（精确相等，不做后缀匹配）：这条待办区域的 device.sso.<区域>.amazonaws.com，
    或这条待办 start_url 的主机。别的 *.amazonaws.com / *.awsapps.com 谁都能申请，不能推给管理员。"""
    if not isinstance(url, str) or len(url) > 512 or not url.startswith("https://") \
            or any(c.isspace() or c in "\"'<>" for c in url):
        raise ApiError(400, "invalid_request", "登录网址的主机不在允许范围")
    host = _host(url)
    if not host or host not in (_host(start_url), "device.sso.%s.amazonaws.com" % str(region).lower()):
        raise ApiError(400, "invalid_request", "登录网址的主机不在允许范围")
    return url


def _progress_input(body: dict, row: dict) -> dict:
    status = body.get("status")
    if status not in PROGRESS:
        raise ApiError(400, "invalid_request", "status 必须是 %s 之一" % "、".join(PROGRESS))
    out = {"status": status, "reason": device_login.clean_reason(body.get("reason"))}
    if status == "waiting":
        out["url"] = _check_url(body.get("url"), row["start_url"], row["region"])
        code, exp = body.get("code"), body.get("expires_in")
        if not isinstance(code, str) or not _CODE_RE.fullmatch(code):
            raise ApiError(400, "invalid_request", "code 不合格")
        if isinstance(exp, bool) or not isinstance(exp, int) or not 1 <= exp <= kiro_login.MAX_EXPIRES:
            raise ApiError(400, "invalid_request", "expires_in 必须是 1 到 900 的整数")
        out["code"], out["expires_in"] = code, exp
    elif status == "authorized":
        aid = body.get("account_id")
        if not isinstance(aid, str) or not _ACCOUNT_RE.fullmatch(aid):
            raise ApiError(400, "invalid_request", "account_id 不合格")
        out["account_id"] = aid
    return out


def _fail_progress(conn, row, code: str, why: str, actor: str, now: float) -> dict:
    device_login._finish(conn, row, "failed", why, now)
    audit.write(conn, actor, "device_login_rejected", row["id"], None,
                {"login_id": row["id"], "device": row["device_id"], "code": code}, now=now)
    log.warning("device login rejected login=%s code=%s", row["id"], code)
    return {"status": "failed", "accepted": False, "code": code}


def progress(req):
    row = _own_row(req)
    inp = _progress_input(req.json(), row)
    conn, now, who = req.conn, req.now, req.identity
    with db.tx(conn):
        device_login.expire(conn, now)
        row = device_login.get(conn, row["id"])
        st, new = row["status"], inp["status"]
        if st in device_login.FINAL:
            return {"status": st, "accepted": False}
        if new == "waiting":
            if st != "queued":
                return {"status": st, "accepted": False}
            conn.execute("UPDATE device_logins SET status='waiting', url=?, code=?, code_expires_at=?, claimed_at=? "
                         "WHERE id=?", (inp["url"], inp["code"], now + inp["expires_in"], now, row["id"]))
            return {"status": "waiting", "accepted": True}
        if new == "authorized":
            if st != "waiting":
                return {"status": st, "accepted": False}
            aid = inp["account_id"]
            if row["account_id"] and aid != row["account_id"]:
                return _fail_progress(conn, row, "account_mismatch", "登录的账号与所选号不符", who.person_id, now)
            if not row["account_id"]:
                if db.account_removed(conn, aid):
                    return _fail_progress(conn, row, "account_exists", "这个号已移出号池，请在账号页先恢复",
                                          who.person_id, now)
                if conn.execute("SELECT 1 FROM accounts WHERE id=?", (aid,)).fetchone():
                    return _fail_progress(conn, row, "account_exists", "这个号已在池里，请在账号页对它发起重新登录",
                                          who.person_id, now)
            other = conn.execute("SELECT 1 FROM device_logins WHERE id<>?2 AND (account_id=?3 OR result_account_id=?3) "
                                 "AND (" + device_login.LIVE_SQL + ")", (now, row["id"], aid)).fetchone()
            if other:
                return _fail_progress(conn, row, "account_login_busy", "这个号正在另一台机器上登录", who.person_id, now)
            conn.execute("UPDATE device_logins SET status='authorized', result_account_id=?, authorized_at=? WHERE id=?",
                         (aid, now, row["id"]))
            return {"status": "authorized", "accepted": True}
        why = inp["reason"] or {"denied": "你在登录页拒绝了授权", "expired": "登录码已过期"}.get(new, "设备上的登录没有成功")
        device_login._finish(conn, row, new, why, now)
        return {"status": new, "accepted": True}


def _regions(raw) -> list:
    """结果里各区域的配置和读数：不合格的项丢掉，不报错。"""
    out = []
    for p in (raw if isinstance(raw, list) else [])[:4]:
        if not isinstance(p, dict) or not isinstance(p.get("region"), str) \
                or not kiro_login._REGION_RE.fullmatch(p["region"]):
            continue
        arn = p.get("arn") or ""
        if not isinstance(arn, str) or (arn and not kiro_login._ARN_RE.fullmatch(arn)):
            continue
        name = p.get("name") or ""
        if not isinstance(name, str) or len(name) > 100:
            continue
        nums, bad = {}, False
        for k in ("used", "limit", "overage"):
            v = p.get(k)
            if v is not None and (isinstance(v, bool) or kiro_login._num(v) is None):
                bad = True
            nums[k] = None if v is None else kiro_login._num(v)
        resets = p.get("resets")
        if bad or (resets is not None and (not isinstance(resets, str) or not _DAY_RE.fullmatch(resets))):
            continue
        out.append({"region": p["region"], "arn": arn, "name": name, "resets": resets, **nums})
    return out


def _reject(conn, row: dict, err: ApiError, why: str, actor: str, now: float) -> ApiError:
    """结果被拒：待办置 failed（带原因）+ 审计，事务照常提交，调用方提交后再抛 err。不碰账号、令牌、槽。"""
    device_login._finish(conn, row, "failed", why, now)
    audit.write(conn, actor, "device_login_rejected", row["id"], None,
                {"login_id": row["id"], "device": row["device_id"], "code": err.code}, now=now)
    log.warning("device login rejected login=%s code=%s", row["id"], err.code)
    return err


def _norm_url(u) -> str:
    return str(u or "").strip().rstrip("/").lower()


def result(req):
    row = _own_row(req)
    body = req.json()
    region = routes_lease._region(body.get("region"), "region")
    report = routes_lease._optional_object(body, "usage_report")
    cred = body.get("credential")
    conn, cfg, now, who = req.conn, req.app.cfg, req.now, req.identity
    reject = None
    with db.tx(conn):
        device_login.expire(conn, now)
        row = device_login.get(conn, row["id"])
        if row["status"] != "authorized":
            raise ApiError(409, "login_closed", "这条登录已经结束", {"status": row["status"]})
        aid = row["result_account_id"]
        stored = None
        if not device_login.mode_ok(conn, cfg, row["account_id"]):
            reject = _reject(conn, row, ApiError(409, "device_mode_off", "令牌模式已切回 central"),
                             "令牌模式已切回 central", who.person_id, now)
        elif not isinstance(cred, dict) or cred.get("kind") != "full" or not isinstance(cred.get("data_b64"), str) \
                or not 1 <= len(cred["data_b64"]) <= MAX_DATA:
            reject = _reject(conn, row, ApiError(400, "credential_unsupported", "上报的令牌包格式不对"),
                             "上报的令牌包格式不对", who.person_id, now)
        else:
            stored, why = device_tokens.check_credential(cred, aid, now)
            who_start = device_tokens._bundle_account(stored or {"data_b64": cred["data_b64"]})
            if why == "account_mismatch" or (who_start and _norm_url(who_start[1]) != _norm_url(row["start_url"])):
                reject = _reject(conn, row, ApiError(409, "account_mismatch", "上报的令牌包不是这个号的"),
                                 "上报的令牌包不是这个号的", who.person_id, now)
            elif why == "bad_expiry":     # 版本用设备时钟：超前太多多半是目标机器时钟不准
                reject = _reject(conn, row, ApiError(400, "credential_unsupported", CLOCK_TEXT),
                                 CLOCK_TEXT, who.person_id, now)
            elif why is not None:
                reject = _reject(conn, row, ApiError(400, "credential_unsupported", "上报的令牌包格式不对"),
                                 "上报的令牌包格式不对", who.person_id, now)
        if reject is None:
            acct = conn.execute("SELECT status FROM accounts WHERE id=?", (aid,)).fetchone()
            if acct is not None and db.account_removed(conn, aid):
                reject = _reject(conn, row, ApiError(409, "account_removed", "这个号在登录期间被移出了号池，请先恢复"),
                                 "这个号在登录期间被移出了号池", who.person_id, now)
            elif acct is not None and not row["account_id"]:
                reject = _reject(conn, row, ApiError(409, "account_exists", "这个号已在池里，请在账号页对它发起重新登录"),
                                 "这个号已在池里", who.person_id, now)
        if reject is None:
            out = _success(req, row, aid, acct, stored, body, region, report)
    if reject is not None:
        raise reject
    return out


def _alias(body, files_email: str, existing) -> str:
    if existing is not None:
        return existing
    a = body.get("alias")
    if isinstance(a, str) and 1 <= len(a.strip()) <= 64 and "@" not in a:
        return a.strip()
    return kiro_login.alias_of(files_email)


def _success(req, row, aid, acct, stored, body, region, report) -> dict:
    """结果通过：在调用方的同一个事务里写令牌、状态、额度、模式、持有记录、接管租约、收尾待办、审计。"""
    conn, cfg, now, who, key = req.conn, req.app.cfg, req.now, req.identity, req.app.key
    version = short_token.package_version(stored)
    data = json.loads(short_token._unb64(stored["data_b64"]))
    email = skex._whoami(next(iter(data["accounts"].values())))[0]
    token_json = json.dumps(stored)
    if acct is None:
        alias = _alias(body, email, None)
        db.upsert_account(conn, key, aid, alias, token_json, now=now)
        result_kind, before_status, after_status = "created", None, "available"
    else:
        alias = conn.execute("SELECT alias FROM accounts WHERE id=?", (aid,)).fetchone()[0]
        db.write_account_token(conn, key, aid, token_json, now=now)
        result_kind, before_status = "updated", acct[0]
        after_status = before_status
        if before_status == "relogin":
            db.set_account_status(conn, aid, "available", now=now)
            audit.write(conn, who.person_id, "account_recovered", aid, before={"status": "relogin"},
                        after={"status": "available", "why": "device_login"}, now=now)
            after_status = "available"
    regions = _regions(body.get("regions"))
    for p in regions:
        if p["used"] is not None:
            jobs_quota._write_slot(conn, aid, dict(p, limit=p["limit"] or 0), now, source="device_login")
        elif p["arn"]:
            db.set_slot_profile(conn, aid, p["region"], p["arn"], p["name"])
    before_o, before_e = token_mode.override(conn, aid), token_mode.effective(conn, cfg, aid)
    conn.execute("UPDATE accounts SET token_mode='device', origin_device=?, origin_login=? WHERE id=?",
                 (row["device_id"], row["id"], aid))
    if before_o != token_mode.DEVICE:
        audit.write(conn, who.person_id, "account_token_mode", aid, {"override": before_o, "effective": before_e},
                    {"override": "device", "effective": "device", "via": "device_login"}, now=now)
    device_tokens.record_grant(conn, aid, who.device_id, version, held=1, now=now)
    device_tokens.clear_failures(conn, aid)
    device_tokens.clear_recovery(conn, aid)       # 管理员发起的重新登录：自动恢复的冷却期作废
    lease_id, lease = None, None
    if after_status == "available":
        sc = routes_lease._cfg(req)
        got = scheduler.take_over(conn, aid, who.person_id, who.device_id, sc, now=now, region=region)
        if got is not None:
            lease_id, replaced, fresh = got
            routes_lease._touch_device(conn, lease_id, who, now)
            info = routes_lease._lease_info(conn, lease_id, aid, scheduler._lease_row(conn, lease_id)["region"])
            if replaced:
                old_id, old_aid, old_region = replaced[0]
                routes_lease._lease_audit(conn, who, "lease_switch", routes_lease._lease_info(conn, old_id, old_aid,
                                                                                            old_region),
                                          dict(info, why="device_login"), now)
            elif fresh:     # 续上本来就有的租约不记审计（同 acquire 沿用旧租约）
                routes_lease._lease_audit(conn, who, "lease_acquire", None, info, now)
            lease = routes_lease._lease_json(conn, scheduler._view(conn, lease_id, sc))
    if report is not None:
        routes_lease.usage_handler(conn, who, report, now=now)
    n = conn.execute("UPDATE device_logins SET status='success', finished_at=?, url=NULL, code=NULL, reason='', "
                     "result_lease_id=? WHERE id=? AND status='authorized'", (now, lease_id, row["id"])).rowcount
    if n != 1:
        raise RuntimeError("device login changed while storing the result")
    audit.write(conn, who.person_id, "account_device_login", aid, None,
                {"login_id": row["id"], "device": row["device_id"], "result": result_kind,
                 "status_before": before_status, "status_after": after_status, "lease": lease_id,
                 "version": version, "regions": [p["region"] for p in regions]}, now=now)
    return {"status": "success", "account_id": aid, "alias": alias, "result": result_kind, "lease": lease,
            "took_over": lease_id is not None, "credential_version": version}
