"""设备令牌模式的令牌包：完整包持有记录、设备本机刷新后回传（有条件覆盖）、多台设备报登录失效的计数。

号池不能联网验证 device 号（号池不用它的长期令牌），所以：
- 设备报失效时，先看它手里的包是不是比库里旧（旧就让它重装最新的，resend）；
- 不旧才计数，窗口 W 秒内 N 台不同设备都报了才标「需重新登录」（marked），否则只算这台设备的问题（device）。
  多台设备计数标的「需重新登录」，之后有设备回传比标记时更新的包就自动恢复（前提不成立时是别的设备拿旧包报的失效）。
  自动恢复过一次后的冷却期（RECOVER_COOLDOWN_SECS，且不短于 W）内照常计数、标记、告警，但这次标记不再自动恢复，
  只能由管理员重新登录（或切模式）解除，这样不会「标记 → 恢复 → 再标记」地振荡，也不会漏掉告警。
- 回传只收比库里过期时刻更晚的包，比较和写入在同一个 BEGIN IMMEDIATE 事务里（调用方开事务）。
令牌只在函数参数和返回的包里，不进日志、审计、告警。所有函数都不开事务，调用方负责。
"""
from __future__ import annotations

import json
import logging

from . import alerts, audit, config, db, short_token, skex, token_mode

log = logging.getLogger("poolsvc")
MAX_AHEAD_SECS = 7200       # 回传/上报的访问令牌过期时刻最多比号池现在晚这么久（访问令牌寿命 1 小时加 1 小时余量）：
                            # 版本用的是设备时钟，时钟偏快的设备最多把库里版本钉住约 1 小时；偏得更多的包被拒（bad_expiry）
RECOVER_COOLDOWN_SECS = 86400   # 回传自动恢复过一次后这么久（且不短于失效计数窗口）内，再被计数标的「需重新登录」不再自动恢复
RESEND_CAP = 3              # 同一台设备因版本落后连续被重发这么多次后，不再重发，按设备失败处理
RESEND, MARKED, DEVICE = "resend", "marked", "device"


def record_grant(conn, account_id: str, device_id, version: int, *, held: int = 1, now: float,
                 reset_resend: bool = False) -> None:
    """号池给了这台设备这个号的令牌包（held=1 完整包），或收下了它回传的包。"""
    if not device_id:
        return
    row = conn.execute("SELECT version FROM full_grants WHERE account_id=? AND device_id=?",
                       (account_id, device_id)).fetchone()
    if row is None:
        conn.execute("INSERT INTO full_grants(account_id, device_id, first_at, last_at, version, held) "
                     "VALUES (?,?,?,?,?,?)", (account_id, device_id, now, now, int(version), int(held)))
        return
    conn.execute("UPDATE full_grants SET last_at=?, version=?, held=?, resend_n=CASE WHEN ? THEN 0 ELSE resend_n END "
                 "WHERE account_id=? AND device_id=?",
                 (now, int(version), int(held), 1 if reset_resend and int(version) > row[0] else 0, account_id,
                  device_id))


def grant_of(conn, account_id: str, device_id):
    r = conn.execute("SELECT version, held, resend_n FROM full_grants WHERE account_id=? AND device_id=?",
                     (account_id, device_id)).fetchone()
    return None if r is None else {"version": r[0], "held": r[1], "resend_n": r[2]}


def mark_short(conn, account_id: str, device_id, now: float) -> None:
    """号切回 central 后这台设备已换成短期包。"""
    conn.execute("UPDATE full_grants SET held=0, last_at=? WHERE account_id=? AND device_id=?",
                 (now, account_id, device_id))


def accounts_held_by(conn, device_ids) -> list:
    """这些设备拿过完整包（含长期令牌）的号：[{account_id, alias}]，按号排序。不含令牌。吊销设备、吊销人时提示用。"""
    ids = [d for d in device_ids if d]
    if not ids:
        return []
    rows = conn.execute("SELECT DISTINCT g.account_id, COALESCE(a.alias, '') FROM full_grants g "
                        "LEFT JOIN accounts a ON a.id=g.account_id WHERE g.device_id IN (%s) ORDER BY g.account_id"
                        % ",".join("?" * len(ids)), ids).fetchall()
    return [{"account_id": r[0], "alias": r[1]} for r in rows]


def holders(conn, account_id: str, grace_secs: float, now: float) -> list:
    """哪些设备拿过这个号的完整包（按最近下发倒序）。不含令牌。"""
    rows = conn.execute(
        "SELECT g.device_id, COALESCE(d.name, ''), COALESCE(p.name, ''), g.first_at, g.last_at, g.version, g.held, "
        "EXISTS (SELECT 1 FROM leases l WHERE l.account_id=g.account_id AND l.device_id=g.device_id "
        "AND l.revoked_at IS NULL AND l.expires_at + ? > ?) "
        "FROM full_grants g LEFT JOIN devices d ON d.id=g.device_id LEFT JOIN people p ON p.id=d.person_id "
        "WHERE g.account_id=? ORDER BY g.last_at DESC, g.device_id", (grace_secs, now, account_id)).fetchall()
    return [{"device_id": r[0], "device_name": r[1], "person_name": r[2], "first_at": r[3], "last_at": r[4],
             "version": r[5], "held": bool(r[6]), "has_lease": bool(r[7])} for r in rows]


def clear_failures(conn, account_id: str, device_id=None) -> None:
    """删失效报告：给了设备只删这一台的，否则删这个号的全部。同一台设备不带失效的续租也清它的重发计数。"""
    if device_id is None:
        conn.execute("DELETE FROM device_fail_reports WHERE account_id=?", (account_id,))
        return
    conn.execute("DELETE FROM device_fail_reports WHERE account_id=? AND device_id=?", (account_id, device_id))
    conn.execute("UPDATE full_grants SET resend_n=0 WHERE account_id=? AND device_id=? AND resend_n>0",
                 (account_id, device_id))


def _stored(conn, key: bytes, account_id: str) -> dict:
    return json.loads(db.read_account_token(conn, key, account_id))


def on_login_failed(conn, app, account_id: str, device_id, now: float, actor: str, kind=None) -> str:
    """device 号的一台设备报登录失效。返回 resend / marked / device（见模块说明）。
    kind = 设备报的本机装着的包（short：完整包还没装上，算落后）。
    marked 时这里把号标成 relogin、写审计、发告警、清报告。"""
    g = grant_of(conn, account_id, device_id)
    try:
        stored_ver = short_token.package_version(_stored(conn, app.key, account_id))
    except Exception:
        stored_ver = None
    behind = stored_ver is not None and (g is None or not g["held"] or g["version"] < stored_ver or kind == "short")
    if behind:
        if g is None or g["resend_n"] < RESEND_CAP:
            if g is not None:
                conn.execute("UPDATE full_grants SET resend_n=resend_n+1 WHERE account_id=? AND device_id=?",
                             (account_id, device_id))
            return RESEND
        log.warning("device_mode: resend cap account=%s device=%s", account_id, device_id)
        return DEVICE       # 手里的包本来就落后：只算这台设备的问题，不进 N 台计数（不能凭旧包把号标失效）
    n_need = int(config.get(conn, app.cfg, "device_fail_devices"))
    window = float(config.get(conn, app.cfg, "device_fail_window_secs"))
    rec = conn.execute("SELECT at FROM device_recoveries WHERE account_id=?", (account_id,)).fetchone()
    in_cooldown = rec is not None and now < rec[0] + max(RECOVER_COOLDOWN_SECS, window)
    conn.execute("INSERT INTO device_fail_reports(account_id, device_id, at) VALUES (?,?,?) "
                 "ON CONFLICT(account_id, device_id) DO UPDATE SET at=excluded.at", (account_id, device_id or "", now))
    n = conn.execute("SELECT COUNT(DISTINCT device_id) FROM device_fail_reports WHERE account_id=? AND at >= ?",
                     (account_id, now - window)).fetchone()[0]
    if n < n_need:
        return DEVICE
    status = conn.execute("SELECT status FROM accounts WHERE id=?", (account_id,)).fetchone()
    db.set_account_status(conn, account_id, "relogin", now=now)       # 顺带清掉旧的自动恢复标记
    why = "%d 台设备在 %d 秒内都报登录失效（设备令牌模式）" % (n, int(window))
    if in_cooldown:
        # 刚被回传自动恢复过又凑满 N 台：前提（刷新后旧长期令牌不作废）多半不成立，再自动恢复会「标记→恢复→再标记」地振荡。
        # 不写自动恢复标记：号停在「需重新登录」，只能管理员重新登录或切模式解除；告警照发
        why += "；自动恢复后 %d 小时内再次失效，不再自动恢复" % (max(RECOVER_COOLDOWN_SECS, window) // 3600)
        log.warning("device_mode: marked relogin during recovery cooldown account=%s devices=%d, no auto recovery; "
                    "refresh may invalidate old refresh tokens", account_id, n)
    else:
        # 记下这是设备计数标的、当时库里的版本：之后有设备回传更新的包就自动恢复（见 accept_update）
        conn.execute("INSERT INTO device_relogin_marks(account_id, version, at) VALUES (?,?,?) ON CONFLICT(account_id) "
                     "DO UPDATE SET version=excluded.version, at=excluded.at", (account_id, int(stored_ver or 0), now))
        log.warning("device_mode: marked relogin account=%s devices=%d", account_id, n)
    audit.write(conn, actor, "account_relogin", account_id, before={"status": status[0] if status else None},
                after={"status": "relogin", "why": why}, now=now)
    # 冷却期内的这次标记不会自动恢复，不存在抖动，不受 token_invalid 恢复后 6 小时不再发卡的限制
    alerts.open_alert(conn, "token_invalid", account_id, now, dedup="hour", after_recovery=in_cooldown)
    clear_failures(conn, account_id)
    return MARKED


def _bundle_account(stored: dict):
    """令牌包里 whoami.json 算出的 (账号编号, 登录地址)；认不出返回 None。"""
    try:
        data = json.loads(short_token._unb64(stored["data_b64"]))
        files = next(iter(data["accounts"].values()))
        email, start = skex._whoami(files)
        return skex.account_id_of(email, start), start
    except Exception:
        return None


def check_credential(credential, account_id: str, now: float):
    """回传/上报的令牌包要合格：认得出、有长期令牌、过期时刻可读且不超前、是这个号自己的。
    返回 (stored, reason)：合格时 reason 为 None。"""
    stored = {"kind": "full", "data_b64": credential.get("data_b64")}
    try:
        short_token.check(stored)
    except short_token.Unsupported:
        return None, "unsupported"
    if not short_token.has_refresh_token(stored):
        return None, "no_refresh"
    exp = short_token.access_expiry(stored)
    if exp is None or exp > now + MAX_AHEAD_SECS:
        return None, "bad_expiry"
    who = _bundle_account(stored)
    if who is None or who[0] != account_id:
        return None, "account_mismatch"
    stored["version"] = int(exp)
    return stored, None


def accept_update(conn, app, account_id: str, device_id, credential: dict, now: float, actor: str) -> dict:
    """设备本机刷新后回传的完整包：只在过期时刻比库里晚时才覆盖。调用方在一个 db.tx 里调。
    返回 {"accepted", "reason", "version"}（version 是库里现在的版本）。"""
    text, cipher = db.read_account_token_with_cipher(conn, app.key, account_id)
    cur_ver = short_token.package_version(json.loads(text))
    out = lambda ok, why: {"accepted": ok, "reason": why, "version": cur_ver if not ok else new_ver}   # noqa: E731
    new_ver = cur_ver
    if not token_mode.is_device(conn, app.cfg, account_id):
        return out(False, "central_mode")
    stored, why = check_credential(credential, account_id, now)
    if why is not None:
        if why == "account_mismatch":
            log.warning("credential update rejected account=%s device=%s reason=%s", account_id, device_id, why)
            audit.write(conn, actor, "account_token_update_rejected", account_id, None,
                        {"device": device_id, "reason": why}, now=now)
        else:
            log.info("credential update rejected account=%s device=%s reason=%s", account_id, device_id, why)
        return out(False, why)
    new_ver = stored["version"]
    cur_cid = short_token.client_id_of(json.loads(text))
    if cur_cid is not None and short_token.client_id_of(stored) != cur_cid:
        # 包用的是另一个设备注册（号重新登录换了注册，这台设备还拿着旧的）：不管过期时刻多晚都不收，日志只记版本
        log.warning("credential update rejected account=%s device=%s reason=registration_mismatch version=%s stored=%s",
                    account_id, device_id, new_ver, cur_ver)
        new_ver = cur_ver
        return out(False, "registration_mismatch")
    if new_ver <= cur_ver:
        new_ver = cur_ver
        return out(False, "not_newer")
    if not db.write_account_token(conn, app.key, account_id, json.dumps(stored), now=now, expect_cipher=cipher):
        log.warning("credential update lost race account=%s", account_id)
        new_ver = cur_ver
        return out(False, "not_newer")
    record_grant(conn, account_id, device_id, new_ver, held=1, now=now, reset_resend=True)
    audit.write(conn, actor, "account_token_update", account_id, {"version": cur_ver},
                {"version": new_ver, "expires": _iso(new_ver), "device": device_id}, now=now)
    clear_failures(conn, account_id)
    _recover_marked(conn, account_id, new_ver, now, actor)
    return out(True, "ok")


def clear_recovery(conn, account_id: str) -> None:
    """管理员重新登录（或重新入池）了这个号：自动恢复的冷却期作废，之后再被计数标失效时照常可以自动恢复一次。"""
    conn.execute("DELETE FROM device_recoveries WHERE account_id=?", (account_id,))


def _recover_marked(conn, account_id: str, new_ver: int, now: float, actor: str) -> bool:
    """号是被多台设备失效计数标成「需重新登录」的，现在号池收下了比标记时更新的包：前提（旧长期令牌刷新后不作废）
    不成立时，是别的设备拿着旧包报的失效，号本身是好的，恢复可借。别的原因标的 relogin（没有标记）不动。"""
    mark = conn.execute("SELECT version FROM device_relogin_marks WHERE account_id=?", (account_id,)).fetchone()
    status = conn.execute("SELECT status FROM accounts WHERE id=?", (account_id,)).fetchone()
    if mark is None or status is None or status[0] != "relogin" or new_ver <= mark[0]:
        return False
    db.set_account_status(conn, account_id, "available", now=now)      # 顺带清掉标记
    conn.execute("INSERT INTO device_recoveries(account_id, at) VALUES (?,?) "
                 "ON CONFLICT(account_id) DO UPDATE SET at=excluded.at", (account_id, now))     # 冷却期从这里算（见 on_login_failed）
    audit.write(conn, actor, "account_recovered", account_id, before={"status": "relogin", "version": mark[0]},
                after={"status": "available", "why": "device_token_update", "version": new_ver}, now=now)
    log.warning("device_mode: recovered account=%s after newer package", account_id)
    return True


def _iso(ts) -> str:
    from .http_app import rfc3339
    return rfc3339(ts)
