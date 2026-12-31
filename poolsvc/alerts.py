"""五类告警（v8 第 8.2 节）。

判断全部从库里读；同一对象同一类型一天（UTC）只记一条、只发一次（pool_low、device_offline 例外：
还有未处理的一条就不再记、不再发，条件消失标已处理后再出现才算新的一次）；条件消失后把该对象的
未处理告警标成已处理（恢复）。发送失败的告警保持「未发」，下一轮重发，不会多记一条。

类型（名字和 api-contract 第 7 节一致）：pool_low 池快空 / account_stopped 号到线停借 / device_offline 设备掉线 /
      token_invalid 令牌失效 / recon_diff_high 对账差额过大。
另有两类由飞书同步任务（jobs_feishu_sync）记进告警表：feishu_sync_failed、admin_group_small。
它们的恢复由同步任务做（下次同步正常就标已处理），这里只负责发出和不误判恢复。
阈值键（api-contract 6.5）：alert_pool_low_threshold、alert_recon_ratio、alert_offline_secs。
读取顺序：config 表 -> 启动配置 -> 默认值（config.get，T12 的配置接口可改）。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from . import audit, config, db, notify, relogin_guard, report_trend, scheduler

POOL_LOW, ACCOUNT_STOP, DEVICE_OFFLINE, TOKEN_INVALID, RECON_DIFF = (
    "pool_low", "account_stopped", "device_offline", "token_invalid", "recon_diff_high")
FEISHU_SYNC_FAILED, ADMIN_GROUP_SMALL = "feishu_sync_failed", "admin_group_small"
CLIENT_UPGRADE_FAILED = "client_upgrade_failed"   # 设备上的号池客户端自动升级失败，还在用旧程序（设备自己报上来）
QUOTA_FORECAST = "quota_forecast"   # 按本月日均速度，号池额度月底前会用完（橙色，同一天只报一次）
DEVICE_INSTALL_FAILED = "device_install_failed"   # 设备连续装号失败，已暂停借新号（relogin_guard）；号本身没问题
KEY_LOW, KEY_STOP, KEY_SPIKE, KEY_STALE, KEY_OVERAGE = (
    "key_low", "key_stop", "key_spike", "key_stale", "key_overage")
KEY_IP_ANOMALY, KEY_TIME_ANOMALY = "key_ip_anomaly", "key_time_anomaly"
KEY_ALERT_TYPES = (KEY_LOW, KEY_STOP, KEY_SPIKE, KEY_STALE, KEY_OVERAGE, KEY_IP_ANOMALY, KEY_TIME_ANOMALY)
TYPES = (POOL_LOW, ACCOUNT_STOP, DEVICE_OFFLINE, TOKEN_INVALID, RECON_DIFF, FEISHU_SYNC_FAILED, ADMIN_GROUP_SMALL,
         DEVICE_INSTALL_FAILED, QUOTA_FORECAST, CLIENT_UPGRADE_FAILED) + KEY_ALERT_TYPES
EXTERNAL_TEXT = {   # 由别的任务记进表的类型 -> 告警文字（不含人名、邮箱、令牌）
    FEISHU_SYNC_FAILED: "飞书同步出错：有人员或群查询失败，已跳过，下次同步重试",
    ADMIN_GROUP_SMALL: "管理员群人数不足：同步后管理员会少于 2 人，角色没有改",
}
RECON_WINDOW_DAYS = 7
# 类型 -> (卡片标题, 颜色, 怎么处理, 按钮去的页面)。红：马上影响借号或登录；橙：先留意。
CARD_META = {
    ACCOUNT_STOP: ("号到线停借", notify.RED, "等额度重置，或到账号页加入新号", "accounts"),
    TOKEN_INVALID: ("号令牌失效", notify.RED, "到账号页重新登录这个号", "accounts"),
    DEVICE_OFFLINE: ("设备掉线", notify.RED, "到人员和设备页看这台设备，确认机器在线、网络通", "people"),
    FEISHU_SYNC_FAILED: ("飞书同步出错", notify.RED, "到敏感参数页检查飞书应用 ID 和密钥", "sensitive"),
    DEVICE_INSTALL_FAILED: ("设备装号失败", notify.RED, "到人员和设备页看这台设备的原因，到本机排查 kiro-cli 登录", "people"),
    CLIENT_UPGRADE_FAILED: ("客户端升级失败", notify.ORANGE, "到人员和设备页看这台设备的原因；旧程序还能用，修好后重新运行接入命令也行", "people"),
    POOL_LOW: ("池快空", notify.ORANGE, "到账号页加入新号", "accounts"),
    RECON_DIFF: ("对账差额过大", notify.ORANGE, "到报告页看这个号每天的差额", "reports"),
    QUOTA_FORECAST: ("月底前额度会用完", notify.ORANGE, "到报告页看每日用量和预测，必要时到账号页加入新号", "reports"),
    ADMIN_GROUP_SMALL: ("管理员太少", notify.ORANGE, "到敏感参数页检查管理员飞书群 ID，保证至少 2 人", "sensitive"),
    KEY_LOW: ("可借 Key 不足", notify.ORANGE, "到 Key 账号页补充 Key 或等冷却/额度恢复", "keys"),
    KEY_STOP: ("Key 到线停借", notify.RED, "等订阅额度重置，或在 Key 账号页校准/补充 Key", "keys"),
    KEY_SPIKE: ("Key 小时用量突增", notify.ORANGE, "到 Key 账号页检查是否死循环任务，必要时调阈值或暂停", "keys"),
    KEY_STALE: ("Key 额度待校准", notify.ORANGE, "到 Kiro 网页核对真实用量，在 Key 账号页点校准填入", "keys"),
    KEY_OVERAGE: ("Key 疑似进入超额", notify.RED, "立即检查 Kiro 侧超额开关是否关闭，并在 Key 账号页暂停该 Key", "keys"),
    KEY_IP_ANOMALY: ("Key 出口 IP 异常", notify.ORANGE, "到 Key 账号页检查这把 Key 是否在多台机器/多个出口共用，必要时暂停", "keys"),
    KEY_TIME_ANOMALY: ("Key 调用时段异常", notify.ORANGE, "到 Key 账号页检查是否有异常时段的批量任务，必要时调整调度或暂停", "keys"),
}
OPEN_ONCE = (POOL_LOW, DEVICE_OFFLINE, CLIENT_UPGRADE_FAILED, ACCOUNT_STOP, RECON_DIFF) + KEY_ALERT_TYPES
ALERT_COOLDOWN_SECS = 6 * 3600   # token_invalid 恢复后短时间内再失效，不再额外发卡
BEIJING = timezone(timedelta(hours=8))


class Cond(str):
    """一条告警的文字（纯文本版），.item 带卡片要用的字段（号名、区域、数字），卡片从这里排版。"""
    item: dict = None


def _c(text: str, **item) -> Cond:
    c = Cond(text)
    c.item = item
    return c


def _day_start(now: float) -> float:
    d = datetime.fromtimestamp(now, timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return d.timestamp()


def open_alert(conn, kind: str, target: str, now: float, *, dedup: str, after_recovery: bool = False) -> bool:
    """按已有规则原子地开一条告警。

    dedup 为 open/hour/day，分别保持原来 OPEN_ONCE、租约路由和批处理的语义。
    token_invalid 另加恢复后的短冷却，防止同一号在恢复和失效之间抖动时反复发卡。
    after_recovery=True：调用方保证这次失效不会再自动恢复（设备令牌模式冷却期内的标记），不受这个短冷却限制。
    """
    if dedup not in {"open", "hour", "day"}:
        raise ValueError("unknown alert dedup: %s" % dedup)
    if kind == TOKEN_INVALID and not after_recovery:
        row = conn.execute("SELECT 1 FROM alerts WHERE type=? AND target=? AND handled_at IS NOT NULL "
                           "AND handled_at > ? LIMIT 1", (kind, target, now - ALERT_COOLDOWN_SECS)).fetchone()
        if row is not None:
            return False
    if dedup == "open":
        seen = conn.execute("SELECT 1 FROM alerts WHERE type=? AND target=? AND handled=0", (kind, target)).fetchone()
    elif dedup == "hour":
        seen = conn.execute("SELECT 1 FROM alerts WHERE type=? AND target=? AND handled=0 AND created_at>?",
                            (kind, target, now - 3600)).fetchone()
    else:
        day0 = _day_start(now)
        seen = conn.execute("SELECT 1 FROM alerts WHERE type=? AND target=? AND created_at>=? AND created_at<?",
                            (kind, target, day0, day0 + 86400)).fetchone()
    if seen is not None:
        return False
    conn.execute("INSERT INTO alerts(type, target, created_at) VALUES (?,?,?)", (kind, target, now))
    return True


def sched_cfg(conn, cfg) -> dict:
    """调度规则要的几个值（和租约路由给 scheduler 的同名同义）。"""
    return {"pool_stop_at": config.get(conn, cfg, "pool_stop_at"),
            "pool_switch_at": config.get(conn, cfg, "pool_switch_at"),
            "pool_max_users": config.get(conn, cfg, "pool_max_users"),
            "lease_grace_secs": config.get(conn, cfg, "grace_secs"),
            "token_mode": config.get(conn, cfg, "token_mode")}


def _lend_any_region(conn, a: dict, sc: dict, now: float) -> tuple:
    """账号名下只要有一个区域的槽现在能借就算能借，不看空区域查到的最差那一槽。
    都不能借：返回第一个槽的原因。没有槽：按空区域查一次（和原来一样）。"""
    first = None
    for sl in db.slots_of(conn, a["id"]) or [{"region": ""}]:
        res = scheduler.lend_state(conn, a, sl["region"], sc, now=now)       # 和借号同一份规则
        if res[0]:
            return res
        first = first or res
    return first


def pool_counts(conn, cfg, now: float) -> dict:
    """按调度的口径数号：读数用 scheduler.effective_reading（重置日已过按 0），名额用 holder_count（含宽限期）。
    返回 {"available": 可借, "stopped": 到停借线, "relogin": 需重新登录}。"""
    sc = sched_cfg(conn, cfg)
    out = {"available": 0, "stopped": 0, "relogin": 0}
    for r in conn.execute("SELECT %s FROM accounts" % scheduler.ACCOUNT_COLS).fetchall():
        a = scheduler._acct_row(r)
        if a["status"] == "relogin":
            out["relogin"] += 1
        elif a["status"] == "available":
            ok, why = _lend_any_region(conn, a, sc, now)
            if ok:
                out["available"] += 1
            elif why == scheduler.WHY_STOP:
                out["stopped"] += 1
    return out


def borrowable_count(conn, cfg, now: float) -> int:
    """可借号：可用状态、没到停借线、名额没满。"""
    return pool_counts(conn, cfg, now)["available"]


def alert_pool_counts(conn, cfg, now: float) -> tuple:
    """告警专用：(可借且有读数的号数, 读数未知的可借号数)。只给池快空告警用，调度和总览不用它。
    读数未知 = 这个号所有区域格都没有读数（没有格，或每格 read_at 都为空），不算可借。"""
    sc = sched_cfg(conn, cfg)
    known = unknown = 0
    for r in conn.execute("SELECT %s FROM accounts WHERE status='available'" % scheduler.ACCOUNT_COLS).fetchall():
        a = scheduler._acct_row(r)
        if not _lend_any_region(conn, a, sc, now)[0]:
            continue
        if all(sl["read_at"] is None for sl in db.slots_of(conn, a["id"])):
            unknown += 1
        else:
            known += 1
    return known, unknown


def collapse_open_duplicates(conn, now: float | None = None) -> int:
    """一次性清理：OPEN_ONCE 里同一 (类型, 对象) 有多条未处理时只留最新一条，其余标已处理（不删行）。返回标掉几条。"""
    n = 0
    for typ in OPEN_ONCE:
        cur = conn.execute(
            "UPDATE alerts SET handled=1, handled_at=COALESCE(handled_at, ?) WHERE type=? AND handled=0 AND id NOT IN "
            "(SELECT MAX(id) FROM alerts WHERE type=? AND handled=0 GROUP BY target)", (now, typ, typ))
        n += cur.rowcount
    return n


def _stop_target(aid: str, region: str) -> str:
    """号到线停借的对象：有区域写「号|区域」，一个号两个区域各记各的；区域未读到的槽沿用老写法（只有号 id）。"""
    return "%s|%s" % (aid, region) if region else aid


def _migrate_stop_keys(conn, cond: dict, now: float) -> set:
    """停借告警改键（号 id -> 号|区域）后的一次性接续：号上有老写法的未处理行，就把它改成新键接着用。
    号的其余停借区域补一行已发出的记录。返回这一轮不该再记新行、不该再发卡的新键。"""
    done = set()
    by_acct = {}
    for typ, target in cond:
        if typ == ACCOUNT_STOP and "|" in target:
            by_acct.setdefault(target.partition("|")[0], []).append(target)
    for aid, targets in by_acct.items():
        old = conn.execute("SELECT MAX(id) FROM alerts WHERE type=? AND target=? AND handled=0",
                           (ACCOUNT_STOP, aid)).fetchone()[0]
        if old is None:
            continue
        for tg in sorted(targets):
            if conn.execute("SELECT 1 FROM alerts WHERE type=? AND target=? AND handled=0", (ACCOUNT_STOP, tg)).fetchone():
                continue        # 新键已有未处理行：不动
            if old is not None:
                conn.execute("UPDATE alerts SET target=? WHERE id=?", (tg, old))
                old = None
            else:
                conn.execute("INSERT INTO alerts(type, target, created_at, sent) VALUES (?,?,?,1)", (ACCOUNT_STOP, tg, now))
            done.add((ACCOUNT_STOP, tg))
    return done


def close_account_alerts(conn, aid: str, now: float, actor: str = "system") -> int:
    """号被移出或删除：它的未处理告警直接标已处理，不发恢复卡（号已经不在了，说「已恢复」是错的）。审计记一条。"""
    ids = [r[0] for r in conn.execute(
        "SELECT id FROM alerts WHERE handled=0 AND type IN (?,?,?) AND (target=? OR target LIKE ?)",
        (ACCOUNT_STOP, TOKEN_INVALID, RECON_DIFF, aid, aid + "|%"))]
    for i in ids:
        conn.execute("UPDATE alerts SET handled=1, handled_at=COALESCE(handled_at, ?) WHERE id=?", (now, i))
    if ids:
        audit.write(conn, actor, "alerts_close", aid, after={"closed": len(ids), "reason": "account_removed"}, now=now)
    return len(ids)


def close_device_alerts(conn, did: str, now: float, actor: str = "system", *, types=None,
                        reason: str = "device_revoked") -> int:
    """设备被吊销或删除记录：它的未处理告警（设备掉线、连续装号失败、升级失败）直接标已处理，不发恢复卡。审计记一条。
    types 只关这几类（管理员解除暂停只关装号失败那条）；reason 写进审计。"""
    types = tuple(types or (DEVICE_OFFLINE, DEVICE_INSTALL_FAILED, CLIENT_UPGRADE_FAILED))
    ids = [r[0] for r in conn.execute("SELECT id FROM alerts WHERE handled=0 AND type IN (%s) AND target=?"
                                      % ",".join("?" * len(types)), types + (did,))]
    for i in ids:
        conn.execute("UPDATE alerts SET handled=1, handled_at=COALESCE(handled_at, ?) WHERE id=?", (now, i))
    if ids:
        audit.write(conn, actor, "alerts_close", did, after={"closed": len(ids), "reason": reason}, now=now)
    return len(ids)


def _close_gone_device_alerts(conn, now: float) -> None:
    """有未处理告警、但设备已吊销、已删或不存在：静默收尾（不论是哪条路径吊销的）。"""
    for (did,) in conn.execute(
            "SELECT DISTINCT a.target FROM alerts a LEFT JOIN devices d ON d.id = a.target "
            "WHERE a.handled=0 AND a.type IN (?,?,?) AND (d.id IS NULL OR d.revoked=1 OR d.deleted_at IS NOT NULL)",
            (DEVICE_OFFLINE, DEVICE_INSTALL_FAILED, CLIENT_UPGRADE_FAILED)).fetchall():
        close_device_alerts(conn, did, now)


def _conditions(conn, cfg, now: float) -> dict:
    """现在成立的条件：{(类型, 对象): 消息}。消息只含别名和数字，不含令牌、邮箱。"""
    out = {}
    low = config.get(conn, cfg, "alert_pool_low_threshold")
    n, unknown = alert_pool_counts(conn, cfg, now)
    if n < low:
        out[(POOL_LOW, "pool")] = _c("池快空：可借的号只剩 %d 个（阈值 %d）%s" % (
            n, int(low), "，另有 %d 个号读数未知" % unknown if unknown else ""), n=n, low=int(low), unknown=unknown)
    sc = sched_cfg(conn, cfg)
    for r in conn.execute("SELECT %s FROM accounts WHERE status='available'" % scheduler.ACCOUNT_COLS).fetchall():
        a = scheduler._acct_row(r)
        aid, alias = a["id"], a["alias"]
        for sl in db.slots_of(conn, aid):
            used = scheduler.effective_reading(sl, now)[0]
            stop_at = scheduler.lend_line(a, sl, sc)
            if used < stop_at:
                continue
            where = sl["region"] or "区域未读到"
            out[(ACCOUNT_STOP, _stop_target(aid, sl["region"]))] = _c("号 %s（%s）已用 %g，到停借线 %g，已停借" % (
                alias, where, used, stop_at), alias=alias, region=sl["region"], used=used, stop_at=stop_at)
    fc = report_trend.forecast(conn, now)
    if fc["will_run_out"] and fc["enough_data"]:
        out[(QUOTA_FORECAST, "pool")] = _c(
            "月底前额度会用完：本月已用 %g，日均 %g，按日均直线估月底会用 %g，号池总额度 %g，约 %s（北京时间）用完"
            % (fc["used_so_far"], fc["daily_avg"], fc["predicted_month_total"], fc["quota_total"], fc["exhaust_date"]),
            used=fc["used_so_far"], avg=fc["daily_avg"], predicted=fc["predicted_month_total"], total=fc["quota_total"],
            date=fc["exhaust_date"])
    offline = config.get(conn, cfg, "alert_offline_secs")
    # 「持有租约」= 租约没被撤销。不看 expires_at：默认租约 2 小时、掉线线也是 2 小时，续不上租约就先到期，
    # 加上到期条件会让默认配置下永远不告警（v8 第 8.2 节：持有租约的设备超过 2 小时没续租）。
    grace = config.get(conn, cfg, "grace_secs")
    for did, name, last, exp in conn.execute(
            "SELECT d.id, d.name, COALESCE(d.last_renew_at, MIN(l.created_at)), MAX(l.expires_at) FROM devices d "
            "JOIN leases l ON l.device_id=d.id AND l.revoked_at IS NULL "
            "WHERE d.revoked=0 GROUP BY d.id"):
        if last is not None and now - last > offline:
            until = datetime.fromtimestamp(exp, BEIJING).strftime("%H:%M") if now < exp + grace else ""
            tail = "持有的租约 %s（北京时间）到期" % until if until else "租约已过期，名额已放回"
            out[(DEVICE_OFFLINE, did)] = _c("设备 %s 已 %d 分钟没续租，%s" % (name or did, (now - last) // 60, tail),
                                            name=name or did, minutes=int((now - last) // 60), until=until)
    for did, name, n, reason in conn.execute(
            "SELECT id, name, install_fail_count, install_fail_reason FROM devices WHERE revoked=0 "
            "AND install_fail_count >= ? AND install_fail_at > ?",
            (relogin_guard.MAX_FAILS, now - relogin_guard.BLOCK_SECS)):
        out[(DEVICE_INSTALL_FAILED, did)] = _c("设备 %s 连续 %d 次装不上借来的号，已暂停给它借新号：%s" % (name or did, n, reason),
                                               name=name or did, n=n, reason=reason or "")
    for did, name, reason in conn.execute(
            "SELECT id, name, upgrade_fail_reason FROM devices WHERE revoked=0 AND deleted_at IS NULL "
            "AND upgrade_fail_at IS NOT NULL"):
        out[(CLIENT_UPGRADE_FAILED, did)] = _c("设备 %s 的号池客户端自动升级失败，还在用旧程序：%s" % (name or did, reason or "原因未报"),
                                               name=name or did, reason=reason or "")
    for aid, alias in conn.execute("SELECT id, alias FROM accounts WHERE status='relogin'"):
        out[(TOKEN_INVALID, aid)] = _c("号 %s 令牌失效，需要重新登录" % alias, alias=alias)
    for typ, target in conn.execute("SELECT type, target FROM alerts WHERE handled=0 AND type IN (?,?)",
                                    (FEISHU_SYNC_FAILED, ADMIN_GROUP_SMALL)):
        out[(typ, target)] = EXTERNAL_TEXT[typ]
    ratio = config.get(conn, cfg, "alert_recon_ratio")
    since = (datetime.fromtimestamp(now, timezone.utc) - timedelta(days=RECON_WINDOW_DAYS)).strftime("%Y-%m-%d")
    reported = _reported_in_window(conn, now)
    for aid, alias, delta, diff in conn.execute(
            "SELECT r.account_id, COALESCE(a.alias, r.account_id), SUM(r.account_delta), SUM(r.diff) "
            "FROM recon r LEFT JOIN accounts a ON a.id=r.account_id WHERE r.day >= ? "
            "AND NOT COALESCE(" + db.REMOVED_SQL + ", 0) "
            "GROUP BY r.account_id", (since,)) if reported > 0 else ():
        if delta > 0 and abs(diff) / delta > ratio:
            out[(RECON_DIFF, aid)] = _c("号 %s 近 %d 天对账差额 %g，占已用增量 %d%%（阈值 %d%%）" % (
                alias, RECON_WINDOW_DAYS, diff, round(abs(diff) / delta * 100), round(ratio * 100)),
                alias=alias, days=RECON_WINDOW_DAYS, diff=diff, pct=round(abs(diff) / delta * 100), ratio=round(ratio * 100))
    from . import key_lease
    for (typ, target), text in key_lease.alert_conditions(conn, cfg, now).items():
        out[(typ, target)] = text
    return out


def _reported_in_window(conn, now: float) -> float:
    """近 RECON_WINDOW_DAYS 天全池收到的上报用量合计；为 0 时差额告警不查（机器没上报，差额只会是 100%）。"""
    return conn.execute("SELECT COALESCE(SUM(credit), 0) FROM usage WHERE period_end >= ?",
                        (now - RECON_WINDOW_DAYS * 86400,)).fetchone()[0]


def _button_url(app, page: str) -> str:
    base = (app.cfg.public_url or "").rstrip("/")
    return "%s/#/%s" % (base, page) if base else ""


PAGE_NAME = {"accounts": ("账号页", "Accounts"), "people": ("人员和设备页", "People and devices"), "reports": ("报告页", "Reports"),
             "audit": ("审计页", "Audit log"), "sensitive": ("敏感参数页", "Secrets"), "overview": ("总览页", "Overview"),
             "keys": ("Key 账号页", "Keys")}
FIX_EN = {
    ACCOUNT_STOP: "Wait for the quota reset, or add a new account on the Accounts page",
    TOKEN_INVALID: "Re-login this account on the Accounts page",
    DEVICE_OFFLINE: "Check the device on the People and devices page; make sure the machine is online",
    FEISHU_SYNC_FAILED: "Check the Feishu app ID and secret on the Secrets page",
    DEVICE_INSTALL_FAILED: "Check the device and the reason on the People and devices page, then check the kiro-cli login on that machine",
    CLIENT_UPGRADE_FAILED: "Check the reason on the People and devices page; the old client still works, or re-run the install command after fixing it",
    POOL_LOW: "Add accounts on the Accounts page",
    RECON_DIFF: "See the daily gap of this account on the Reports page",
    QUOTA_FORECAST: "See daily usage and the forecast on the Reports page; add accounts if needed",
    ADMIN_GROUP_SMALL: "Check the admin Feishu group ID on the Secrets page; keep at least 2 admins",
    KEY_LOW: "Add keys on the Keys page, or wait for cooldown/quota recovery",
    KEY_STOP: "Wait for quota reset, or calibrate / add a key on the Keys page",
    KEY_SPIKE: "Check for a runaway loop task on the Keys page; tune the threshold or pause if needed",
    KEY_STALE: "Check real usage on Kiro Web and enter it with Calibrate on the Keys page",
    KEY_OVERAGE: "Check that overage is off in Kiro, then pause this key on the Keys page",
    KEY_IP_ANOMALY: "Check whether this key is used from too many egress IPs; pause it on the Keys page if unexpected",
    KEY_TIME_ANOMALY: "Check for batch tasks running in quiet hours; adjust scheduling or pause the key on the Keys page",
}
TYPE_EN = {
    ACCOUNT_STOP: "Account stopped", TOKEN_INVALID: "Token invalid", DEVICE_OFFLINE: "Device offline",
    FEISHU_SYNC_FAILED: "Feishu sync failed", DEVICE_INSTALL_FAILED: "Device install failed", POOL_LOW: "Pool nearly empty",
    RECON_DIFF: "Reconciliation gap", QUOTA_FORECAST: "Quota runs out", ADMIN_GROUP_SMALL: "Too few admins",
    CLIENT_UPGRADE_FAILED: "Client upgrade failed",
    KEY_LOW: "Few lendable keys", KEY_STOP: "Key at stop line", KEY_SPIKE: "Key hourly usage spike",
    KEY_STALE: "Key quota needs calibration", KEY_OVERAGE: "Key overage suspected",
    KEY_IP_ANOMALY: "Key egress IP anomaly", KEY_TIME_ANOMALY: "Key usage time anomaly",
}
REGION_NAME = {"us-east-1": ("美国", "US"), "eu-central-1": ("欧洲", "Europe")}


def _num(x, nd: int = 1) -> str:
    """千分位，最多 nd 位小数，末尾的 0 去掉：15110.85 -> 15,110.9；10000.0 -> 10,000。"""
    s = "{:,.{}f}".format(float(x), nd)
    return s.rstrip("0").rstrip(".") if "." in s else s


def _region(r: str) -> tuple:
    return REGION_NAME.get(r, (r, r)) if r else ("区域未读到", "Region unknown")


def _hue(pair: tuple, color: str) -> tuple:
    return tuple("<font color='%s'>%s</font>" % (color, x) for x in pair)


def _stamp(now: float) -> str:
    return datetime.fromtimestamp(now, BEIJING).strftime("%m-%d %H:%M")


def _footer(app, page: str, now: float, fix: tuple = None, note: tuple = ("", "")) -> list:
    """卡片底部：怎么处理（一次）、灰色备注（发出时间，北京时间）、直达页面的按钮。"""
    out = []
    if fix:
        out.append(notify.md(("**怎么处理**：" + fix[0], "**What to do**: " + fix[1])))
    zh, en = note
    out.append(notify.md((zh + "发出时间 " + _stamp(now) + "（北京时间）", en + "Sent " + _stamp(now) + " (Beijing time)"), "notation"))
    url = _button_url(app, page)
    if url:
        name = PAGE_NAME.get(page, PAGE_NAME["overview"])
        out.append(notify.button(("去" + name[0], "Go to " + name[1]), url))
    return out


def _item(text) -> dict:
    return getattr(text, "item", None) or {}


def _alert_row(typ: str, text) -> list:
    """一条告警一行：对象（号名 + 区域中文名）、数字、状态。月底预测是三栏数字加一句话。"""
    it = _item(text)
    if typ == ACCOUNT_STOP:
        rg = _region(it["region"])
        over = it["used"] > it["stop_at"] and it["stop_at"] > 0
        num = "%s / %s" % (_num(it["used"]), _num(it["stop_at"]))
        pct = round((it["used"] - it["stop_at"]) / it["stop_at"] * 100) if over else 0
        return [notify.row([("**%s** · %s" % (it["alias"], rg[0]), "**%s** · %s" % (it["alias"], rg[1])),
                            (num + ("　超 %d%%" % pct if over else ""), num + ("  over %d%%" % pct if over else "")),
                            _hue(("已停借", "Stopped"), "red")])]
    if typ == TOKEN_INVALID:
        return [notify.row([("**%s**" % it["alias"],) * 2, ("令牌失效", "Token invalid"), _hue(("要重新登录", "Re-login needed"), "red")])]
    if typ == RECON_DIFF:
        return [notify.row([("**%s**" % it["alias"],) * 2,
                            ("近 %d 天差额 %s" % (it["days"], _num(it["diff"])), "%d-day gap %s" % (it["days"], _num(it["diff"]))),
                            _hue(("占增量 %d%%，阈值 %d%%" % (it["pct"], it["ratio"]), "%d%% of growth, limit %d%%" % (it["pct"], it["ratio"])), "orange")])]
    if typ == POOL_LOW:
        extra = (("，另有 %d 个读数未知" % it["unknown"], ", %d unread" % it["unknown"]) if it["unknown"] else ("", ""))
        return [notify.row([("**号池**", "**Pool**"),
                            ("可借 %d 个 / 阈值 %d%s" % (it["n"], it["low"], extra[0]), "%d lendable / limit %d%s" % (it["n"], it["low"], extra[1])),
                            _hue(("偏少", "Low"), "orange")])]
    if typ == DEVICE_OFFLINE:
        st = (("租约 %s 到期" % it["until"], "Lease ends %s" % it["until"]) if it["until"] else ("租约已过期，名额已放回", "Lease expired, slot released"))
        return [notify.row([("**设备 %s**" % it["name"], "**Device %s**" % it["name"]),
                            ("%d 分钟没续租" % it["minutes"], "No renewal for %d min" % it["minutes"]), _hue(st, "red")])]
    if typ == DEVICE_INSTALL_FAILED:
        return [notify.row([("**设备 %s**" % it["name"], "**Device %s**" % it["name"]),
                            ("连续 %d 次装不上借来的号" % it["n"], "%d install failures in a row" % it["n"]),
                            _hue(("已暂停借号：%s" % it["reason"], "Lending paused: %s" % it["reason"]), "red")])]
    if typ == CLIENT_UPGRADE_FAILED:
        return [notify.row([("**设备 %s**" % it["name"], "**Device %s**" % it["name"]), ("号池客户端自动升级失败", "Client auto-upgrade failed"),
                            _hue(("还在用旧程序：%s" % (it["reason"] or "原因未报"), "Still on the old client: %s" % (it["reason"] or "no reason reported")), "orange")])]
    if typ == QUOTA_FORECAST:
        day = (it["date"] or "")[5:]
        return [notify.row([("本月已用\n**%s**" % _num(it["used"], 0), "Used this month\n**%s**" % _num(it["used"], 0)),
                            ("日均\n**%s**" % _num(it["avg"], 0), "Daily average\n**%s**" % _num(it["avg"], 0)),
                            ("预计月底 / 总额\n**%s / %s**" % (_num(it["predicted"], 0), _num(it["total"], 0)),
                             "Month-end estimate / total\n**%s / %s**" % (_num(it["predicted"], 0), _num(it["total"], 0)))], (2, 2, 3)),
                notify.md(("按现在速度约 **%s** 用完" % day, "At this pace it runs out around **%s**" % day))]
    return [notify.md((str(text), str(text)))]       # 飞书同步、管理员群：只有一句话


def _headlines(items: list) -> list:
    """每条告警说的事；同一个号的几个区一起停借，合成一句。"""
    stops = {}
    for typ, text in items:
        if typ == ACCOUNT_STOP:
            stops.setdefault(_item(text)["alias"], []).append(_item(text)["region"])
    out, done = [], set()
    for typ, text in items:
        it = _item(text)
        if typ == ACCOUNT_STOP:
            a = it["alias"]
            if a in done:
                continue
            done.add(a)
            n = len(stops[a])
            rg = _region(stops[a][0])
            out.append(("%s 两个区都停借了" % a, "%s: both regions stopped" % a) if n == 2 else
                       ("%s 有 %d 个区停借了" % (a, n), "%s: %d regions stopped" % (a, n)) if n > 2 else
                       ("%s（%s）停借了" % (a, rg[0]), "%s (%s) stopped" % (a, rg[1])))
        elif typ == TOKEN_INVALID:
            out.append(("%s 要重新登录" % it["alias"], "%s needs re-login" % it["alias"]))
        elif typ == RECON_DIFF:
            out.append(("%s 对账差额过大" % it["alias"], "%s: reconciliation gap too high" % it["alias"]))
        elif typ == POOL_LOW:
            out.append(("号池可借的号只剩 %d 个" % it["n"], "Only %d lendable accounts left" % it["n"]))
        elif typ == DEVICE_OFFLINE:
            out.append(("设备 %s 掉线了" % it["name"], "Device %s is offline" % it["name"]))
        elif typ == DEVICE_INSTALL_FAILED:
            out.append(("设备 %s 装号失败，已暂停借号" % it["name"], "Device %s failed to install, lending paused" % it["name"]))
        elif typ == CLIENT_UPGRADE_FAILED:
            out.append(("设备 %s 升级失败，还在用旧程序" % it["name"], "Device %s failed to upgrade, still on the old client" % it["name"]))
        elif typ == QUOTA_FORECAST:
            day = (it["date"] or "")[5:]
            out.append(("号池预计 %s 用完" % day, "Pool quota runs out around %s" % day))
        else:
            out.append((CARD_META[typ][0], TYPE_EN[typ]))
    return out


def _alert_card(app, color: str, items: list, now: float) -> dict:
    """告警卡：标题说事，每条一行，怎么处理放底部一次（相同的办法合并），灰色备注发出时间，按钮直达页面。"""
    heads = _headlines(items)
    title = heads[0] if len(heads) == 1 else ("号池 %d 项要处理" % len(items), "%d items need attention in the pool" % len(items))
    body = [e for typ, text in items for e in _alert_row(typ, text)]
    fixes = []
    for typ, _ in items:
        f = (CARD_META[typ][2], FIX_EN[typ])
        if f not in fixes:
            fixes.append(f)
    fix = ("；".join(f[0] for f in fixes), "; ".join(f[1] for f in fixes))
    note = ("按日均直线估算 · ", "Straight-line estimate from the daily average · ") if any(t == QUOTA_FORECAST for t, _ in items) else ("", "")
    return notify.card_v2(title, color, body + _footer(app, _merged_page(items), now, fix, note))


def _merged_page(items) -> str:
    """卡片按钮的页面：条目都去同一页就去那页，否则去总览。"""
    pages = {CARD_META[typ][3] for typ, _ in items}
    return pages.pop() if len(pages) == 1 else "overview"


def _target_label(conn, typ: str, target: str) -> str:
    """恢复卡片里的对象名：号用别名，设备用名字，其余用类型名。不含令牌、邮箱。"""
    if typ in (ACCOUNT_STOP, TOKEN_INVALID, RECON_DIFF):
        aid, _, region = target.partition("|")
        row = conn.execute("SELECT alias FROM accounts WHERE id=?", (aid,)).fetchone()
        return "号 %s（%s）" % (row[0] if row else aid, region) if region else "号 %s" % (row[0] if row else aid)
    if typ in KEY_ALERT_TYPES and target != "keypool":
        row = conn.execute("SELECT alias FROM key_accounts WHERE id=?", (target,)).fetchone()
        return "Key %s" % (row[0] if row else target)
    if typ in (DEVICE_OFFLINE, DEVICE_INSTALL_FAILED, CLIENT_UPGRADE_FAILED):
        row = conn.execute("SELECT name FROM devices WHERE id=?", (target,)).fetchone()
        name = row[0] if row and row[0] else target
        if row and row[0] and conn.execute("SELECT COUNT(*) FROM devices WHERE name=?", (row[0],)).fetchone()[0] > 1:
            name += "（编号 %s）" % target[-4:]        # 同名设备（如吊销的旧记录和新记录）在卡片里要分得开
        return "设备 %s" % name
    return CARD_META[typ][0]


def _target_pair(conn, typ: str, target: str) -> tuple:
    """恢复卡里的对象名（中文, 英文）：号写「号名 · 区域中文名」，设备写设备名。"""
    if typ in (ACCOUNT_STOP, TOKEN_INVALID, RECON_DIFF):
        aid, _, region = target.partition("|")
        row = conn.execute("SELECT alias FROM accounts WHERE id=?", (aid,)).fetchone()
        alias = row[0] if row else aid
        rg = _region(region) if region else None
        return ("**%s**%s" % (alias, " · " + rg[0] if rg else ""), "**%s**%s" % (alias, " · " + rg[1] if rg else ""))
    label = _target_label(conn, typ, target)
    return ("**%s**" % label, "**%s**" % label)


PAUSED = ("暂停检查：机器没上报用量", "Check paused: devices reported no usage")


def _send_recovery(conn, app, items: list, now: float, paused=()) -> None:
    """恢复卡片：同一轮恢复的合成一张卡。只发一次，失败不重试、不影响主流程。
    paused 里的对象不是真的恢复，是检查被暂停了（机器没上报用量，不再查差额）：写「暂停检查」，不写「已恢复」。"""
    try:
        stopped = [(typ, target) in paused for typ, target in items]
        word = lambda i: PAUSED[0] if stopped[i] else "已恢复"      # noqa: E731
        texts = ["%s：%s %s" % (CARD_META[typ][0], _target_label(conn, typ, target), word(i))
                 for i, (typ, target) in enumerate(items)]
        pairs = [(typ, t) for (typ, _), t in zip(items, texts)]
        objs = [_target_pair(conn, typ, target) for typ, target in items]
        if len(items) == 1:
            heads = ("%s %s" % (objs[0][0].replace("**", ""), PAUSED[0] if stopped[0] else "已恢复"),
                     "%s %s" % (objs[0][1].replace("**", ""), PAUSED[1].lower() if stopped[0] else "recovered"))
        elif all(stopped):
            heads = ("号池 %d 项%s" % (len(items), PAUSED[0]), "%d items: %s" % (len(items), PAUSED[1].lower()))
        elif any(stopped):
            heads = ("号池 %d 项已恢复或暂停检查" % len(items), "%d items recovered or paused in the pool" % len(items))
        else:
            heads = ("号池 %d 项已恢复" % len(items), "%d items recovered in the pool" % len(items))
        body = [notify.row([o, (CARD_META[typ][0], TYPE_EN[typ]),
                            _hue(PAUSED, "orange") if stopped[i] else _hue(("已恢复", "Recovered"), "green")])
                for i, (o, (typ, _)) in enumerate(zip(objs, items))]
        card = notify.card_v2(heads, notify.ORANGE if all(stopped) else notify.GREEN,
                              body + _footer(app, _merged_page(pairs), now))
        notify.send_card(app, "[号池告警] " + "；".join(texts), card)
    except Exception:
        pass


def check_alerts(conn, app, now: float) -> dict:
    """跑一轮：记新告警、恢复已消失的、发出未发的。返回 {"new": n, "sent": n, "resolved": n}。"""
    collapse_open_duplicates(conn, now)
    _close_gone_device_alerts(conn, now)
    cond = _conditions(conn, app.cfg, now)
    new = resolved = 0
    texts = {}
    migrated = _migrate_stop_keys(conn, cond, now)
    for (typ, target), text in cond.items():
        texts[(typ, target)] = text
        if typ in EXTERNAL_TEXT or (typ, target) in migrated:
            continue        # 外部行已由同步任务记好；改键接上的行不重复记
        dedup = "open" if typ in OPEN_ONCE else "day"
        if open_alert(conn, typ, target, now, dedup=dedup):
            new += 1
    recovered, paused = [], []
    silent = _reported_in_window(conn, now) <= 0       # 全池没上报：差额告警是被暂停检查关掉的，不是差额恢复了
    gone = {r[0] for r in conn.execute("SELECT id FROM accounts WHERE status='disabled' OR token_cipher = x''")}
    for aid, typ, target, was_sent in conn.execute(
            "SELECT id, type, target, sent FROM alerts WHERE handled=0").fetchall():
        if typ == ACCOUNT_STOP:
            owner = target.partition("|")[0]
            state = conn.execute("SELECT status FROM accounts WHERE id=?", (owner,)).fetchone()
            if state is not None and state[0] == "relogin":
                continue  # 额度没有恢复，只是账号暂时不可借；保持原停借告警，不能发假恢复。
        if (typ, target) not in cond:
            conn.execute("UPDATE alerts SET handled=1, handled_at=COALESCE(handled_at, ?) WHERE id=?", (now, aid))
            resolved += 1
            owner = target.partition("|")[0]
            if typ in (ACCOUNT_STOP, TOKEN_INVALID, RECON_DIFF) and (
                    owner in gone or conn.execute("SELECT 1 FROM accounts WHERE id=?", (owner,)).fetchone() is None):
                continue        # 号已移出或已删：静默收尾，不发恢复卡
            if typ == ACCOUNT_STOP and "|" not in target and any(
                    k[0] == ACCOUNT_STOP and k[1].startswith(target + "|") for k in cond):
                continue        # 老写法的行（只有号 id）被带区域的新行接替，不算恢复
            if was_sent == 1 and typ in CARD_META and (typ, target) not in recovered:
                recovered.append((typ, target))
                if typ == RECON_DIFF and silent:
                    paused.append((typ, target))
    sent = 0
    groups = {}         # 颜色 -> [(行 id, 类型, 文字)]：同一轮同一颜色合成一张卡
    for aid, typ, target in conn.execute(
            "SELECT id, type, target FROM alerts WHERE sent=0 AND handled=0 ORDER BY id").fetchall():
        body = texts.get((typ, target))
        if body is None:        # 别处（如 login_locked）刚插入、这一轮没算过文字：留给下一轮
            continue
        groups.setdefault(CARD_META[typ][1], []).append((aid, typ, body))
    for color, rows in groups.items():
        items = [(typ, body) for _, typ, body in rows]
        card = _alert_card(app, color, items, now)
        text = "[号池告警] " + "\n".join(body for _, body in items)
        if notify.send_card(app, text, card):       # 失败：这几行都保持未发，下一轮一起补发
            for aid, _, _ in rows:
                conn.execute("UPDATE alerts SET sent=1 WHERE id=?", (aid,))
            sent += len(rows)
    if recovered:
        _send_recovery(conn, app, recovered, now, paused)
    return {"new": new, "sent": sent, "resolved": resolved}


def open_alerts(conn) -> list[dict]:
    """未恢复的告警（T13 总览页用）。"""
    return [{"type": t, "target": g, "triggered_at": c} for t, g, c in conn.execute(
        "SELECT type, target, created_at FROM alerts WHERE handled=0 ORDER BY id")]
