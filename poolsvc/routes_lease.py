"""租约路由：借号、续租、换号、释放（接口 8、9、10、11，见 api-contract 第 4 节）。

挑号、占名额、换号线、宽限期的规则全在 scheduler.py，这里只做：身份和人员状态核对、
读请求、写额度读数、调 scheduler、把结果拼成接口约定的响应。
每个请求的写操作在一个事务里：中途报错（含用量上报被拒）整个回滚。

用量上报包：交给 usage_handler（默认接 T09 的 accept_usage_report 记账）；包被拒时抛 ApiError，本请求整个回滚。

令牌（账号令牌包 credential）只出现在借号、换号和续租的响应体里，不进日志、不进审计。
设备令牌模式（token_mode.py）的号发完整包（含长期令牌），号池不联网验证它，设备报失效按多台设备计数（device_tokens）。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from . import (alerts, audit, auth, config, db, device_login, device_settings, device_tokens, relogin_guard,
               routes_device_self, scheduler, short_token, token_mode, usage_probe)
from .auth import ApiError
from .http_app import log, rfc3339

SWITCH_REASONS = ("quota_line", "login_failed", "manual")
DEFAULT_RENEW_INTERVAL_SECS = 600
FUTURE_READ_SLACK_SECS = 60   # read_at 晚于服务器现在超过这么多秒，改用服务器现在


def usage_handler(conn, identity, report, *, now) -> None:
    """用量上报包交给 T09 记账（accept_usage_report）。包不合格时它抛 ApiError，本请求整个回滚。"""
    from . import routes_usage
    routes_usage.accept_usage_report(conn, identity.person_id, identity.device_id, report)


def register(app):
    app.route("POST", "/api/v1/leases/acquire", acquire, auth.DEVICE)
    app.route("POST", "/api/v1/leases/{lease_id}/renew", renew, auth.DEVICE)
    app.route("POST", "/api/v1/leases/{lease_id}/switch", switch, auth.DEVICE)
    app.route("POST", "/api/v1/leases/{lease_id}/release", release, auth.DEVICE)
    app.route("GET", "/api/v1/device/status", device_status, auth.DEVICE)


def _revoke_details(reason):
    """号被移出或暂停：都按「无缝换号」告诉设备（reason=account_removed，老客户端也认）；暂停另带 cause。"""
    if reason == "account_removed":
        return {"reason": "account_removed"}
    if reason == "account_paused":
        return {"reason": "account_removed", "cause": "account_paused"}
    return None


def _mapped(fn):
    """scheduler 的「租约不是你的」两种异常转成接口错误体（409）。事务在 handler 里，抛出即回滚。"""
    def wrapper(req):
        try:
            return fn(req)
        except scheduler.LeaseMismatch:
            raise ApiError(409, "lease_mismatch", "租约不是你的")
        except scheduler.LeaseRevoked as e:
            raise ApiError(409, "lease_revoked", "租约已被撤销", _revoke_details(e.reason))
    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


# ---------- 小工具 ----------

def _body(req) -> dict:
    """请求体可以为空（当作 {}）；有内容就必须是 JSON 对象。"""
    if not req.body:
        return {}
    return req.json()


def _cfg(req) -> dict:
    """把配置里的值交给 scheduler（调度规则不在这里另写）。"""
    conn, cfg = req.conn, req.app.cfg
    return {
        "pool_switch_at": config.get(conn, cfg, "pool_switch_at"),
        "pool_stop_at": config.get(conn, cfg, "pool_stop_at"),
        "pool_max_users": config.get(conn, cfg, "pool_max_users"),
        "pool_spread": config.get(conn, cfg, "pool_spread"),
        "pool_rebalance": config.get(conn, cfg, "pool_rebalance"),
        "pool_cross_region": config.get(conn, cfg, "pool_cross_region"),
        "lease_ttl_secs": config.get(conn, cfg, "lease_ttl_secs"),
        "lease_grace_secs": config.get(conn, cfg, "grace_secs"),
        "renew_interval_secs": DEFAULT_RENEW_INTERVAL_SECS,
        "token_mode": config.get(conn, cfg, "token_mode"),
    }


def _lease_cfg(req) -> dict:
    """借号、续租、换号用的调度配置：另记本次请求的客户端能不能处理完整包（只有带 device-login 能力头的 sk watch 能），
    不能的不借 device 号。网页、列表照 _cfg（不看请求头）。"""
    return dict(_cfg(req), full_ok=_can_login(req))


def _lease_id(req) -> int:
    """路径里的 lease_id 不是整数，等同不存在：lease_mismatch。"""
    raw = req.params["lease_id"]
    try:
        return int(raw)
    except ValueError:
        raise ApiError(409, "lease_mismatch", "租约不是你的")


def _parse_time(value, field: str) -> float:
    if not isinstance(value, str):
        raise ApiError(400, "invalid_request", "%s 必须是时间字符串" % field)
    try:
        d = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ApiError(400, "invalid_request", "%s 不是有效时间" % field)
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp()


def _num(value, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise ApiError(400, "invalid_request", "%s 必须是不小于 0 的数字" % field)
    return float(value)


def _region(value, field: str) -> str:
    """设备当前区域：空或不给 = 区域未读到。"""
    if value is None or value == "":
        return ""
    if not isinstance(value, str) or len(value) > 64 or not all(c.isalnum() or c == "-" for c in value):
        raise ApiError(400, "invalid_request", "%s 必须是区域名（如 us-east-1）" % field)
    return value


def _optional_object(body: dict, name: str):
    v = body.get(name)
    if v is not None and not isinstance(v, dict):
        raise ApiError(400, "invalid_request", "%s 必须是对象或 null" % name)
    return v


def _require_active(conn, identity) -> None:
    """核对人员和设备状态（租约接口每次都查，不只靠进门时的校验）。
    停用 -> 403 person_disabled；设备被吊销 -> 401 device_revoked。"""
    row = conn.execute("SELECT status FROM people WHERE id=?", (identity.person_id,)).fetchone()
    if row is None or row[0] != "active":
        raise ApiError(403, "person_disabled", "这个人已停用")
    dev = conn.execute("SELECT revoked FROM devices WHERE id=?", (identity.device_id,)).fetchone()
    if dev is None or dev[0]:
        raise ApiError(401, "device_revoked", "这台设备已被吊销")


def _all_tags(conn) -> list:
    """shortcut: v8 人员表没有「组」字段，第一版标签只存不过滤（api-contract 第 11 节）。
    scheduler 按标签过滤，这里把全部账号标签当作这个人的组传入，等于不过滤；人员有组后改成真实的组。"""
    tags = set()
    for (raw,) in conn.execute("SELECT tags FROM accounts").fetchall():
        try:
            tags.update(json.loads(raw or "[]"))
        except ValueError:
            pass
    return sorted(tags)


def _alert(conn, kind: str, target: str, now: float) -> None:
    """记一条租约路径的告警，保留原来的「未处理且一小时内」去重规则。"""
    alerts.open_alert(conn, kind, target, now, dedup="hour")


def _apply_quota(req, identity, lease: dict, quota, cfg: dict) -> None:
    """把设备读到的额度写进「账号 + 设备区域」的槽。读数比库里旧的不覆盖。到停借线时写审计和告警。
    quota.region 和租约记的区域不同：以设备报的为准，改租约区域（之后的停借、换号按新区域的槽算）。"""
    if quota is None:
        return
    conn, now, account_id = req.conn, req.now, lease["account_id"]
    region = _region(quota.get("region"), "quota.region") or lease.get("region") or ""
    used = _num(quota.get("used"), "quota.used")
    limit = _num(quota.get("limit", 0), "quota.limit")
    overage = _num(quota.get("overage", 0), "quota.overage")
    read_at = _parse_time(quota["read_at"], "quota.read_at") if quota.get("read_at") is not None else now
    reset = quota.get("reset_at")
    if reset is not None and not isinstance(reset, str):
        raise ApiError(400, "invalid_request", "quota.reset_at 必须是字符串")
    if read_at > now + FUTURE_READ_SLACK_SECS:      # 设备时钟快或有人填未来时间：改用服务器现在，不让读数被钉住
        read_at = now
    if conn.execute("SELECT 1 FROM accounts WHERE id=?", (account_id,)).fetchone() is None:
        return
    if region and region != lease["region"]:
        conn.execute("UPDATE leases SET region=? WHERE id=?", (region, lease["id"]))
        lease["region"] = region
    row = conn.execute("SELECT used, read_at, reset_day FROM account_slots WHERE account_id=? AND region=?",
                       (account_id, region)).fetchone()
    from_unknown = None
    if row is None and region:      # 这个区域第一次读数，号上还有「区域未读到」那份：不知道它来自哪个区域，不拿来比
        from_unknown = conn.execute("SELECT reset_day FROM account_slots WHERE account_id=? AND region=''",
                                    (account_id,)).fetchone()
    prev_used, prev_read, prev_reset = row or (0.0, None, from_unknown[0] if from_unknown else None)
    if prev_read is not None and read_at < prev_read:
        return
    if used < (prev_used or 0):
        # 已用变小要同时满足：库里的重置日已过（设备自己填的新重置日不算），且库里上次读数早于该重置日
        # （与 scheduler.effective_reading 同口径）。否则忽略（不报错，不影响续租）
        rt = scheduler._reset_ts(prev_reset)
        if not (rt is not None and rt <= now and (prev_read is None or prev_read < rt)):
            log.warning("ignored lower reading account=%s", account_id)
            return
    db.update_account_usage(conn, account_id, used=used, quota_limit=limit, overage=overage,
                            reset_day=reset if reset is not None else prev_reset, read_at=read_at, region=region)
    if from_unknown is None:        # 换成区域槽那一次没有同区域的上一次读数，不记增量（免得把整月已用算成一天）
        db.add_used_delta(conn, account_id, prev_used or 0, used, now, region=region)
    stop_at = scheduler.lend_line(scheduler._account(conn, account_id), {"limit": limit}, cfg)
    if used >= stop_at and (prev_used or 0) < stop_at:
        audit.write(conn, identity.person_id, "account_stop", account_id,
                    before={"used": prev_used}, after={"used": used}, now=now)
        _alert(conn, "account_stopped", account_id, now)


def _no_account_text(e) -> str:
    """调度给了具体原因（如「这个号已有 3 台设备在用」）就带给设备，否则用通用文字。"""
    msg = str(e)
    return msg if msg.startswith(("这个号", "这台设备")) else "没有可借的账号"


def _lease_json(conn, lease: dict) -> dict:
    row = conn.execute("SELECT alias FROM accounts WHERE id=?", (lease["account_id"],)).fetchone()
    out = {"lease_id": str(lease["lease_id"]), "account_id": lease["account_id"],
           "alias": row[0] if row else "", "region": lease.get("region", ""),
           "expires_at": rfc3339(lease["expires_at"]), "grace_until": rfc3339(lease["grace_until"]),
           "renew_interval_secs": int(lease["renew_interval_secs"]),
           "switch_at": lease["switch_at"], "stop_at": lease["stop_at"]}
    if lease.get("created_at") is not None:      # 借号时间：设备没有换号记录时用它补记，已发生的用量才能归到号
        out["started_at"] = rfc3339(lease["created_at"])
    return out


def _credential(req, account_id: str, strict: bool = True, region: str = "", min_left: bool = True):
    """发给设备的令牌包（短期令牌，见 short_token.py）：只有访问令牌和过期时间，长期令牌不出号池。
    令牌只放进响应体，别处不留。库里存的还是入池时的完整令牌包。
    region = 租约区域：槽里记着这个区域的配置就换进包里，设备不用再选配置；没记就原样发。
    访问令牌快过期（号池还没刷新到）：借号、换号（strict）报 503 让设备下一轮再来；续租不带令牌，设备手里的先用着。
    min_left=False：不看剩余时间也发（号切回 central 后把设备手里的完整包换下来，不能等）。
    设备令牌模式的号：发完整包（含长期令牌，设备本机刷新），不看剩余时间，记一条完整包持有记录。
    本次请求没带 device-login 能力头（老客户端，收回时不会清本机的长期令牌）：不发完整包。"""
    stored = json.loads(db.read_account_token(req.conn, req.app.key, account_id))
    if token_mode.is_device(req.conn, req.app.cfg, account_id):
        if not _can_login(req):
            if not strict:
                return None
            raise ApiError(409, "client_upgrade_required", scheduler.CLIENT_UPGRADE_TEXT)
        try:
            cred = short_token.full_of(stored, db.slot_profile(req.conn, account_id, region))
        except short_token.Unsupported:
            log.warning("credential unsupported account=%s", account_id)
            if not strict:
                return None
            raise ApiError(503, "credential_unsupported", "这个号的令牌包格式号池不支持，请管理员重新入池") from None
        out = {"kind": "full", "data_b64": cred["data_b64"], "version": int(cred["version"])}
        if "expires_at" in cred:
            out["expires_at"] = cred["expires_at"]
        device_tokens.record_grant(req.conn, account_id, req.identity.device_id, out["version"], held=1, now=req.now)
        return out
    try:
        cred = short_token.short_of(stored, db.slot_profile(req.conn, account_id, region))
    except short_token.Unsupported:      # 认不出就不发：不能保证去得掉长期令牌。日志只记号的编号
        log.warning("credential unsupported account=%s", account_id)
        if not strict:
            return None
        raise ApiError(503, "credential_unsupported", "这个号的令牌包格式号池不支持，请管理员重新入池") from None
    exp = short_token.access_expiry(stored)
    if min_left and exp is not None and exp - req.now < short_token.MIN_LEFT_SECS:
        if not strict:
            return None
        raise ApiError(503, "token_refreshing", "号池正在刷新这个号的令牌，请稍后重试")
    out = {"kind": cred["kind"], "data_b64": cred["data_b64"], "version": int(cred.get("version", 1))}
    if "expires_at" in cred:
        out["expires_at"] = cred["expires_at"]
    return out


def _refuse_if_blocked(conn, identity, now: float) -> None:
    """这台设备连续装号失败：暂停借新号（relogin_guard）。事务里抛出即回滚。"""
    if relogin_guard.blocked(conn, identity.device_id, now):
        raise ApiError(409, "device_install_blocked", "这台设备连续装号失败，暂时不借新号，请先在本机查原因")


def _verify_before_marking(req, lease_id: int, identity):
    """设备报登录失效：事务外先让号池自己验一次这个号。返回 (verdict, why) 或 None（租约不是这个人的、号已是需重新登录）。"""
    row = req.conn.execute("SELECT l.account_id, a.status FROM leases l JOIN accounts a ON a.id=l.account_id "
                           "WHERE l.id=? AND l.person_id=?", (lease_id, identity.person_id)).fetchone()
    if row is None or row[1] == "relogin" or token_mode.is_device(req.conn, req.app.cfg, row[0]):
        return None     # 设备令牌模式：号池不联网验证，续租里按多台设备计数
    return relogin_guard.verify_account(req.app, req.conn, row[0], req.now)


def _status(conn, account_id: str):
    r = conn.execute("SELECT status FROM accounts WHERE id=?", (account_id,)).fetchone()
    return r[0] if r else None


DEVICE_MODE_WHY = "本机读不到登录信息；设备令牌模式，号池不联网验证"


def _renew_credential(req, out: dict, account_id: str, cred_version, region: str, resend: bool, revoked: bool,
                      kind=None) -> None:
    """续租要不要带令牌包。central 号照原规则（设备报的版本比库里旧才带短期包）；
    device 号：本请求没收回租约、号不是需重新登录时，设备手里不是最新完整包（或要求重发、设备报本机装的是短期包）就带完整包；
    号切回 central 后设备报本机装的还是完整包：每次续租都带短期包，直到设备报 short 才记它换下来了。
    kind = 设备报的本机实际装着的包（credential_kind：full / short）；老客户端不带（None），按号池的持有记录判断。"""
    conn = req.conn
    g = device_tokens.grant_of(conn, account_id, req.identity.device_id)
    if token_mode.is_device(conn, req.app.cfg, account_id):
        if revoked or _status(conn, account_id) == "relogin":
            return
        stored_ver = short_token.package_version(json.loads(db.read_account_token(conn, req.app.key, account_id)))
        behind = g is None or not g["held"] or g["version"] < stored_ver or \
            (cred_version is not None and cred_version < stored_ver)
        if resend or kind == "short" or behind:
            cred = _credential(req, account_id, strict=False, region=region)
            if cred is not None:
                out["credential"] = cred
    elif kind == "full" or (kind is None and g is not None and g["held"]):
        if revoked:
            return
        # 切回 central 后要把完整包换下来：令牌快过期也发短期包（之后按版本补发新的）
        cred = _credential(req, account_id, strict=False, region=region, min_left=False)
        if cred is not None:
            out["credential"] = cred
            if kind is None:        # 不报装了什么的客户端：只能按发出算
                device_tokens.mark_short(conn, account_id, req.identity.device_id, req.now)
        else:       # 包认不出、换不成短期包：收回租约，设备下次续租收到 not_yours 删掉本机的完整包
            db.revoke_lease(conn, int(out["lease"]["lease_id"]), now=req.now, reason="credential_unsupported")
    else:
        if kind == "short" and g is not None and g["held"]:     # 设备确认本机已换成短期包
            device_tokens.mark_short(conn, account_id, req.identity.device_id, req.now)
        if cred_version is not None:
            cred = _credential(req, account_id, strict=False, region=region)
            if cred is not None and cred_version < cred["version"]:
                out["credential"] = cred


class _Blocked(Exception):
    """switch 里这台设备刚好到了连续装号失败的次数：不换号，事务正常提交后回 409。"""


def _touch_device(conn, lease_id: int, identity, now: float) -> None:
    db.link_lease_device(conn, lease_id, identity.device_id)
    conn.execute("UPDATE devices SET last_renew_at=? WHERE id=?", (now, identity.device_id))


def _lease_audit(conn, who, action: str, before, after, now: float) -> None:
    """借出、换号、释放各记一条审计（续租不记）。对象是设备编号，设备名放进内容，审计页按设备能查到借过什么号。
    令牌不进审计；audit.write 还会再清洗一遍。"""
    row = conn.execute("SELECT name FROM devices WHERE id=?", (who.device_id,)).fetchone()
    name = row[0] if row else ""
    audit.write(conn, who.person_id, action, who.device_id,
                dict(before, device=name) if before else None, dict(after, device=name) if after else None, now=now)


def _lease_info(conn, lease_id, account_id: str, region: str = "") -> dict:
    row = conn.execute("SELECT alias FROM accounts WHERE id=?", (account_id,)).fetchone()
    return {"lease_id": int(lease_id), "account_id": account_id, "alias": row[0] if row else "", "region": region}


def _hand_usage(req, identity, report) -> None:
    if report is not None:
        usage_handler(req.conn, identity, report, now=req.now)


# ---------- 接口 8：借号 ----------

def acquire(req):
    body = _body(req)
    report = _optional_object(body, "usage_report")
    region = _region(body.get("region"), "region")
    who, conn = req.identity, req.conn
    cfg = _lease_cfg(req)
    failed = ""
    with db.tx(conn):
        _require_active(conn, who)
        routes_device_self.sync_hostname(req)
        _refuse_if_blocked(conn, who, req.now)
        _hand_usage(req, who, report)
        try:
            grant = scheduler.acquire(conn, who.person_id, cfg, now=req.now, person_groups=_all_tags(conn),
                                      region=region, device_id=who.device_id)
        except scheduler.NoAvailableAccount as e:
            _alert(conn, "pool_low", "", req.now)
            failed = _no_account_text(e)
        else:
            lid = grant.lease["lease_id"]
            _touch_device(conn, lid, who, req.now)
            out = {"lease": _lease_json(conn, grant.lease), "credential": _credential(req, grant.account_id, region=grant.lease.get("region", "")),
                   "reading_stale": grant.reading_stale}
            if not grant.reused:        # 沿用旧租约只是续租，不记审计
                _lease_audit(conn, who, "lease_acquire", None,
                             _lease_info(conn, lid, grant.account_id, grant.lease.get("region", "")), req.now)
    if failed:
        raise ApiError(409, "no_available_account", failed, _login_hint(req))
    return out


def _can_login(req) -> bool:
    caps = req.header(routes_device_self.CAPS_HEADER) or ""
    return device_login.CAP in caps.split(",")


def _login_hint(req):
    """没号可借时：号池开了设备令牌模式、设备能在本机登录，就告诉它每分钟来查一次登录待办（有待办直接带上）。
    全 central 时返回 None，响应和以前一样。"""
    if not _can_login(req) or not token_mode.any_device(req.conn, req.app.cfg):
        return None
    out = {"login_poll": True}
    task = device_login.active_for_device(req.conn, req.app.cfg, req.identity.device_id, req.now)
    if task is not None:
        out["login_task"] = device_login.task_of(req.conn, task)
    return out


def _add_login_task(req, out: dict) -> dict:
    """这台设备有可下发的登录待办就带上 login_task（只在设备令牌模式下才会有）。"""
    task = device_login.active_for_device(req.conn, req.app.cfg, req.identity.device_id, req.now)
    if task is not None:
        out["login_task"] = device_login.task_of(req.conn, task)
    return out


# ---------- 接口 9：续租 ----------

@_mapped
def renew(req):
    lease_id = _lease_id(req)
    body = _body(req)
    if "quota" not in body:
        raise ApiError(400, "invalid_request", "缺少 quota（读不到传 null）")
    quota = _optional_object(body, "quota")
    report = _optional_object(body, "usage_report")
    login_error = _optional_object(body, "login_error")
    cred_version = body.get("credential_version")
    if cred_version is not None and (isinstance(cred_version, bool) or not isinstance(cred_version, int)):
        raise ApiError(400, "invalid_request", "credential_version 必须是整数")
    cred_kind = body.get("credential_kind") if body.get("credential_kind") in ("full", "short") else None   # 别的值当没带
    who, conn = req.identity, req.conn
    cfg = _lease_cfg(req)
    login_dead = login_error is not None and login_error.get("kind") == "login_failed"
    verdict = _verify_before_marking(req, lease_id, who) if login_dead else None     # 联网，在事务外
    with db.tx(conn):
        _require_active(conn, who)
        routes_device_self.sync_hostname(req)
        row = scheduler.check_lease(conn, lease_id, who.person_id, cfg, now=req.now, device_id=who.device_id)
        account_id = row["account_id"]
        _apply_quota(req, who, row, quota, cfg)
        _hand_usage(req, who, report)
        usage_probe.store(conn, who.device_id, body.get("usage_probe"), req.now)      # 老客户端不带；带了也不合格就忽略，不让续租失败
        device_failed, give_up, resend = False, False, False
        if login_dead:
            acct = conn.execute("SELECT status FROM accounts WHERE id=?", (account_id,)).fetchone()
            if acct is not None and acct[0] != "relogin" and token_mode.is_device(conn, req.app.cfg, account_id):
                dev = device_tokens.on_login_failed(conn, req.app, account_id, who.device_id, req.now, who.person_id,
                                                    kind=cred_kind)
                resend = dev == device_tokens.RESEND        # 手里的包比库里旧：先发最新的让它重装，不计设备失败
                if dev == device_tokens.DEVICE:             # 没凑够多台：只算这台设备的问题
                    device_failed = True
                    n = relogin_guard.record_device_failure(conn, who.device_id, who.person_id, account_id, req.now,
                                                            DEVICE_MODE_WHY)
                    give_up = n >= relogin_guard.MAX_FAILS
            elif acct is not None and acct[0] != "relogin":
                if verdict is not None and verdict[0] == "dead":     # 号池自己也刷新不了：号才算失效
                    db.set_account_status(conn, account_id, "relogin", now=req.now)
                    audit.write(conn, who.person_id, "account_relogin", account_id,
                                before={"status": acct[0]}, after={"status": "relogin", "why": verdict[1]}, now=req.now)
                    _alert(conn, "token_invalid", account_id, req.now)
                else:       # 号没问题（或证明不了有问题）：号保持可借，只记这台设备装号失败
                    device_failed = True
                    why = verdict[1] if verdict else "号池没有验证"
                    n = relogin_guard.record_device_failure(conn, who.device_id, who.person_id, account_id, req.now,
                                                            "本机读不到登录信息；号池验证：" + why)
                    give_up = n >= relogin_guard.MAX_FAILS
        elif who.device_id:
            relogin_guard.clear_device_failure(conn, who.device_id)
            device_tokens.clear_failures(conn, account_id, who.device_id)
        res = scheduler.renew(conn, lease_id, who.person_id, cfg, now=req.now, device_id=who.device_id,
                              person_groups=_all_tags(conn))
        _touch_device(conn, lease_id, who, req.now)
        out = {"action": res.action, "reason": res.reason, "lease": _lease_json(conn, res.lease),
               "server_time": rfc3339(req.now)}
        if device_failed:       # 本机装不上：叫它换号（旧客户端照 switch 去换，新客户端看 reason）
            out["action"], out["reason"] = "switch", "device_install_failed"
            if give_up:         # 连续失败：收回这条租约把名额放回池里，这台设备暂停借新号
                db.revoke_lease(conn, lease_id, now=req.now, reason="install_failed")
        _renew_credential(req, out, account_id, cred_version, res.lease.get("region", ""), resend, give_up, cred_kind)
        if who.device_id:       # 设备自动切换设置：记设备自报的，有新版本就带下去（没设过就不带，旧客户端不受影响）
            new_settings = device_settings.on_renew(conn, who.device_id, body, now=req.now)
            if new_settings is not None:
                out["settings"] = new_settings
        _add_login_task(req, out)
    return out


# ---------- 接口 10：换号 ----------

NO_REGION_PROFILE = "no_region_profile"       # 客户端：列表读到了，但没有租约区域的配置


def _install_kind(install_error):
    """install_error 的种类：None（老客户端：没有 install_error 或不带 kind，走原逻辑）、
    install_failed、no_region_profile；写了别的 kind 一律当 install_failed。"""
    if install_error is None or install_error.get("kind") is None:
        return None
    return NO_REGION_PROFILE if install_error.get("kind") == NO_REGION_PROFILE else "install_failed"


@_mapped
def switch(req):
    lease_id = _lease_id(req)
    body = _body(req)
    reason = body.get("reason")
    if reason not in SWITCH_REASONS:
        raise ApiError(400, "invalid_request", "reason 必须是 %s 之一" % "、".join(SWITCH_REASONS))
    quota = _optional_object(body, "quota")
    report = _optional_object(body, "usage_report")
    who, conn = req.identity, req.conn
    cfg = _lease_cfg(req)
    failed = ""
    install_error = _optional_object(body, "install_error")
    blocked_now, resend = False, False
    with db.tx(conn):
        _require_active(conn, who)
        routes_device_self.sync_hostname(req)
        old = scheduler.check_lease(conn, lease_id, who.person_id, cfg, now=req.now, device_id=who.device_id)
        _refuse_if_blocked(conn, who, req.now)
        kind = _install_kind(install_error)
        # 号在这个区域没有配置且确实没有这个区域的格子：封（号, 区域），不是设备的错，不记失败次数、不暂停设备。
        # 区域取租约自己记的，不信客户端。号在该区域有格子（读数在、配置装不上）时不封，按普通 install_failed 处理。
        region_blocked = kind == NO_REGION_PROFILE and db.block_region(conn, old["account_id"], old["region"], req.now)
        if region_blocked:
            audit.write(conn, who.person_id, "account_region_blocked", old["account_id"],
                        None, {"account_id": old["account_id"], "region": old["region"]}, now=req.now)
        elif kind is not None:
            dev = None      # None = central 号或不是 login_failed：原规则
            if reason == "login_failed" and token_mode.is_device(conn, req.app.cfg, old["account_id"]) \
                    and _status(conn, old["account_id"]) != "relogin":
                dev = device_tokens.on_login_failed(conn, req.app, old["account_id"], who.device_id, req.now,
                                                    who.person_id)
            if dev in (None, device_tokens.DEVICE):
                why = "本机装号失败（写文件、令牌包格式或切换命令）" if dev is None else DEVICE_MODE_WHY
                n = relogin_guard.record_device_failure(conn, who.device_id, who.person_id, old["account_id"], req.now,
                                                        why)
                if n >= relogin_guard.MAX_FAILS:        # 连续失败：收回这条租约，这台设备暂停借新号
                    db.revoke_lease(conn, lease_id, now=req.now, reason="install_failed")
                    blocked_now = True
            # 设备手里的包比库里旧：不换号，续上旧租约发最新完整包（老客户端拿不了完整包，照常换号）
            resend = dev == device_tokens.RESEND and _can_login(req)
        _apply_quota(req, who, old, quota, cfg)
        _hand_usage(req, who, report)      # 旧号尾段用量要在这里报，换号后归不到旧号
        try:
            if blocked_now:
                raise _Blocked()
            if resend:
                if not scheduler._extend(conn, lease_id, cfg, now=req.now):
                    raise RuntimeError("lease could not be extended")       # check_lease 刚放行过，走不到；回滚
                _touch_device(conn, lease_id, who, req.now)
                kept = scheduler._view(conn, lease_id, cfg)
                return {"lease": _lease_json(conn, kept),
                        "credential": _credential(req, old["account_id"], region=old["region"]),
                        "reading_stale": False, "previous_lease_id": str(lease_id)}
            grant = scheduler.switch(conn, lease_id, who.person_id, cfg, now=req.now,
                                     person_groups=_all_tags(conn), device_id=who.device_id)
        except _Blocked:
            pass        # 记录和收回租约照常提交，事务后回 409
        except scheduler.NoAvailableAccount as e:
            _alert(conn, "pool_low", "", req.now)
            failed = _no_account_text(e)      # 其他换号原因旧租约不动；用量和告警照常提交
            if kind is not None:              # 装号失败：旧租约收回，不占名额（客户端下个周期按 lease_revoked 清理）
                db.revoke_lease(conn, lease_id, now=req.now, reason="install_failed")
        else:
            if region_blocked:                # 换号成功后旧租约已记 switched，这里改记 install_failed（只改这一条）
                conn.execute("UPDATE leases SET end_reason='install_failed' WHERE id=?", (lease_id,))
            _touch_device(conn, grant.lease["lease_id"], who, req.now)
            out = {"lease": _lease_json(conn, grant.lease), "credential": _credential(req, grant.account_id, region=grant.lease.get("region", "")),
                   "reading_stale": grant.reading_stale, "previous_lease_id": str(grant.previous_lease_id)}
            _lease_audit(conn, who, "lease_switch", _lease_info(conn, lease_id, old["account_id"], old["region"]),
                         dict(_lease_info(conn, grant.lease["lease_id"], grant.account_id, grant.lease.get("region", "")),
                              why=reason), req.now)
    if blocked_now:
        raise ApiError(409, "device_install_blocked", "这台设备连续装号失败，暂时不借新号，请先在本机查原因")
    if failed:
        raise ApiError(409, "no_available_account", failed)
    return out


# ---------- 接口 11：释放 ----------

@_mapped
def release(req):
    lease_id = _lease_id(req)
    body = _body(req)
    report = _optional_object(body, "usage_report")
    who, conn = req.identity, req.conn
    cfg = _cfg(req)
    with db.tx(conn):
        _require_active(conn, who)
        row = scheduler._lease_row(conn, lease_id)
        released = scheduler.release(conn, lease_id, who.person_id, cfg, now=req.now, device_id=who.device_id)
        if released:
            _lease_audit(conn, who, "lease_release", _lease_info(conn, lease_id, row["account_id"], row["region"]),
                         None, req.now)
        _hand_usage(req, who, report)
    return {"released": bool(released)}


def device_status(req):
    """设备每分钟的轻量检查：只读，不发令牌、不算告警、不写库。
    设备被吊销、人被停用由进门校验回 401/403；租约被收回、不是这台设备的或过了宽限期回 lease_revoked。"""
    _require_active(req.conn, req.identity)
    raw = req.query.get("lease_id")
    out = {"status": "ok"}
    if raw:
        try:
            scheduler.check_lease(req.conn, int(raw), req.identity.person_id, _cfg(req),
                                  now=req.now, device_id=req.identity.device_id)
        except scheduler.LeaseRevoked as e:
            out = dict({"status": "lease_revoked"}, **(_revoke_details(e.reason) or {}))
        except (ValueError, scheduler.LeaseMismatch):
            out = {"status": "lease_revoked"}
    return _add_login_task(req, out)
