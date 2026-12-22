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
TYPES = (POOL_LOW, ACCOUNT_STOP, DEVICE_OFFLINE, TOKEN_INVALID, RECON_DIFF, FEISHU_SYNC_FAILED, ADMIN_GROUP_SMALL,
         DEVICE_INSTALL_FAILED, QUOTA_FORECAST, CLIENT_UPGRADE_FAILED)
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
    FEISHU_SYNC_FAILED: ("飞书同步出错", notify.RED, "到敏感参数页检查飞书应用 ID 和密钥", "people"),
    DEVICE_INSTALL_FAILED: ("设备装号失败", notify.RED, "到人员和设备页看这台设备的原因，到本机排查 kiro-cli 登录", "people"),
    CLIENT_UPGRADE_FAILED: ("客户端升级失败", notify.ORANGE, "到人员和设备页看这台设备的原因；旧程序还能用，修好后重新运行接入命令也行", "people"),
    POOL_LOW: ("池快空", notify.ORANGE, "到账号页加入新号", "accounts"),
    RECON_DIFF: ("对账差额过大", notify.ORANGE, "到报告页看这个号每天的差额", "reports"),
    QUOTA_FORECAST: ("月底前额度会用完", notify.ORANGE, "到报告页看每日用量和预测，必要时到账号页加入新号", "reports"),
    ADMIN_GROUP_SMALL: ("管理员太少", notify.ORANGE, "到敏感参数页检查管理员飞书群 ID，保证至少 2 人", "people"),
}
OPEN_ONCE = (POOL_LOW, DEVICE_OFFLINE, CLIENT_UPGRADE_FAILED)   # 这几类：同一对象只要还有一条未处理就不再新记、不再重发
BEIJING = timezone(timedelta(hours=8))


def _day_start(now: float) -> float:
    d = datetime.fromtimestamp(now, timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return d.timestamp()


def sched_cfg(conn, cfg) -> dict:
    """调度规则要的三个值（和租约路由给 scheduler 的同名同义）。"""
    return {"pool_stop_at": config.get(conn, cfg, "pool_stop_at"),
            "pool_switch_at": config.get(conn, cfg, "pool_switch_at"),
            "pool_max_users": config.get(conn, cfg, "pool_max_users"),
            "lease_grace_secs": config.get(conn, cfg, "grace_secs")}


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
            ok, why = scheduler.lend_state(conn, a, "", sc, now=now)       # 和借号同一份规则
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
        if not scheduler.lend_state(conn, a, "", sc, now=now)[0]:
            continue
        if all(sl["read_at"] is None for sl in db.slots_of(conn, a["id"])):
            unknown += 1
        else:
            known += 1
    return known, unknown


def collapse_open_duplicates(conn) -> int:
    """一次性清理：OPEN_ONCE 里同一 (类型, 对象) 有多条未处理时只留最新一条，其余标已处理（不删行）。返回标掉几条。"""
    n = 0
    for typ in OPEN_ONCE:
        cur = conn.execute(
            "UPDATE alerts SET handled=1 WHERE type=? AND handled=0 AND id NOT IN "
            "(SELECT MAX(id) FROM alerts WHERE type=? AND handled=0 GROUP BY target)", (typ, typ))
        n += cur.rowcount
    return n


def _stop_target(aid: str, region: str) -> str:
    """号到线停借的对象：有区域写「号|区域」，一个号两个区域各记各的；区域未读到的槽沿用老写法（只有号 id）。"""
    return "%s|%s" % (aid, region) if region else aid


def close_account_alerts(conn, aid: str, now: float, actor: str = "system") -> int:
    """号被移出或删除：它的未处理告警直接标已处理，不发恢复卡（号已经不在了，说「已恢复」是错的）。审计记一条。"""
    ids = [r[0] for r in conn.execute(
        "SELECT id FROM alerts WHERE handled=0 AND type IN (?,?,?) AND (target=? OR target LIKE ?)",
        (ACCOUNT_STOP, TOKEN_INVALID, RECON_DIFF, aid, aid + "|%"))]
    for i in ids:
        conn.execute("UPDATE alerts SET handled=1 WHERE id=?", (i,))
    if ids:
        audit.write(conn, actor, "alerts_close", aid, after={"closed": len(ids), "reason": "account_removed"}, now=now)
    return len(ids)


def close_device_alerts(conn, did: str, now: float, actor: str = "system") -> int:
    """设备被吊销或删除记录：它的未处理告警（设备掉线、连续装号失败）直接标已处理，不发恢复卡。审计记一条。"""
    ids = [r[0] for r in conn.execute("SELECT id FROM alerts WHERE handled=0 AND type IN (?,?,?) AND target=?",
                                      (DEVICE_OFFLINE, DEVICE_INSTALL_FAILED, CLIENT_UPGRADE_FAILED, did))]
    for i in ids:
        conn.execute("UPDATE alerts SET handled=1 WHERE id=?", (i,))
    if ids:
        audit.write(conn, actor, "alerts_close", did, after={"closed": len(ids), "reason": "device_revoked"}, now=now)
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
        out[(POOL_LOW, "pool")] = "池快空：可借的号只剩 %d 个（阈值 %d）%s" % (
            n, int(low), "，另有 %d 个号读数未知" % unknown if unknown else "")
    sc = sched_cfg(conn, cfg)
    for r in conn.execute("SELECT %s FROM accounts WHERE status='available'" % scheduler.ACCOUNT_COLS).fetchall():
        a = scheduler._acct_row(r)
        aid, alias = a["id"], a["alias"]
        for sl in db.slots_of(conn, aid):
            used = scheduler.effective_reading(sl, now)[0]
            stop_at = scheduler.lines(a, sl, sc)[1]
            if used < stop_at:
                continue
            where = sl["region"] or "区域未读到"
            out[(ACCOUNT_STOP, _stop_target(aid, sl["region"]))] = "号 %s（%s）已用 %g，到停借线 %g，已停借" % (
                alias, where, used, stop_at)
    fc = report_trend.forecast(conn, now)
    if fc["will_run_out"] and fc["enough_data"]:
        out[(QUOTA_FORECAST, "pool")] = (
            "月底前额度会用完：本月已用 %g，日均 %g，按日均直线估月底会用 %g，号池总额度 %g，约 %s（北京时间）用完"
            % (fc["used_so_far"], fc["daily_avg"], fc["predicted_month_total"], fc["quota_total"], fc["exhaust_date"]))
    offline = config.get(conn, cfg, "alert_offline_secs")
    # 「持有租约」= 租约没被撤销。不看 expires_at：默认租约 2 小时、掉线线也是 2 小时，续不上租约就先到期，
    # 加上到期条件会让默认配置下永远不告警（v8 第 8.2 节：持有租约的设备超过 2 小时没续租）。
    grace = config.get(conn, cfg, "grace_secs")
    for did, name, last, exp in conn.execute(
            "SELECT d.id, d.name, COALESCE(d.last_renew_at, MIN(l.created_at)), MAX(l.expires_at) FROM devices d "
            "JOIN leases l ON l.device_id=d.id AND l.revoked_at IS NULL "
            "WHERE d.revoked=0 GROUP BY d.id"):
        if last is not None and now - last > offline:
            tail = ("持有的租约 %s（北京时间）到期" % datetime.fromtimestamp(exp, BEIJING).strftime("%H:%M")
                    if now < exp + grace else "租约已过期，名额已放回")
            out[(DEVICE_OFFLINE, did)] = "设备 %s 已 %d 分钟没续租，%s" % (name or did, (now - last) // 60, tail)
    for did, name, n, reason in conn.execute(
            "SELECT id, name, install_fail_count, install_fail_reason FROM devices WHERE revoked=0 "
            "AND install_fail_count >= ? AND install_fail_at > ?",
            (relogin_guard.MAX_FAILS, now - relogin_guard.BLOCK_SECS)):
        out[(DEVICE_INSTALL_FAILED, did)] = "设备 %s 连续 %d 次装不上借来的号，已暂停给它借新号：%s" % (name or did, n, reason)
    for did, name, reason in conn.execute(
            "SELECT id, name, upgrade_fail_reason FROM devices WHERE revoked=0 AND deleted_at IS NULL "
            "AND upgrade_fail_at IS NOT NULL"):
        out[(CLIENT_UPGRADE_FAILED, did)] = "设备 %s 的号池客户端自动升级失败，还在用旧程序：%s" % (name or did, reason or "原因未报")
    for aid, alias in conn.execute("SELECT id, alias FROM accounts WHERE status='relogin'"):
        out[(TOKEN_INVALID, aid)] = "号 %s 令牌失效，需要重新登录" % alias
    for typ, target in conn.execute("SELECT type, target FROM alerts WHERE handled=0 AND type IN (?,?)",
                                    (FEISHU_SYNC_FAILED, ADMIN_GROUP_SMALL)):
        out[(typ, target)] = EXTERNAL_TEXT[typ]
    ratio = config.get(conn, cfg, "alert_recon_ratio")
    since = (datetime.fromtimestamp(now, timezone.utc) - timedelta(days=RECON_WINDOW_DAYS)).strftime("%Y-%m-%d")
    for aid, alias, delta, diff in conn.execute(
            "SELECT r.account_id, COALESCE(a.alias, r.account_id), SUM(r.account_delta), SUM(r.diff) "
            "FROM recon r LEFT JOIN accounts a ON a.id=r.account_id WHERE r.day >= ? "
            "GROUP BY r.account_id", (since,)):
        if delta > 0 and abs(diff) / delta > ratio:
            out[(RECON_DIFF, aid)] = "号 %s 近 %d 天对账差额 %g，占已用增量 %d%%（阈值 %d%%）" % (
                alias, RECON_WINDOW_DAYS, diff, round(abs(diff) / delta * 100), round(ratio * 100))
    return out


def _button_url(app, page: str) -> str:
    base = (app.cfg.public_url or "").rstrip("/")
    return "%s/#/%s" % (base, page) if base else ""


def _alert_card(app, typ: str, text: str) -> dict:
    title, color, fix, page = CARD_META[typ]
    return notify.build_card("[号池告警] " + title, color, [text, "**怎么处理**：" + fix], _button_url(app, page))


COLOR_NAME = {notify.RED: "红色", notify.ORANGE: "橙色"}


def _merged_page(items) -> str:
    """合并卡片的按钮页面：条目都去同一页就去那页，否则去总览。"""
    pages = {CARD_META[typ][3] for typ, _ in items}
    return pages.pop() if len(pages) == 1 else "overview"


def _merged_alert_card(app, color: str, items: list) -> dict:
    """同一轮、同一颜色的多条告警合成一张卡：一行一个号或设备，写清数字、阈值和处理办法。"""
    lines = ["• %s　**怎么处理**：%s" % (text, CARD_META[typ][2]) for typ, text in items]
    title = "[号池告警] %d 条%s告警" % (len(items), COLOR_NAME[color])
    return notify.build_card(title, color, lines, _button_url(app, _merged_page(items)))


def _target_label(conn, typ: str, target: str) -> str:
    """恢复卡片里的对象名：号用别名，设备用名字，其余用类型名。不含令牌、邮箱。"""
    if typ in (ACCOUNT_STOP, TOKEN_INVALID, RECON_DIFF):
        aid, _, region = target.partition("|")
        row = conn.execute("SELECT alias FROM accounts WHERE id=?", (aid,)).fetchone()
        return "号 %s（%s）" % (row[0] if row else aid, region) if region else "号 %s" % (row[0] if row else aid)
    if typ in (DEVICE_OFFLINE, DEVICE_INSTALL_FAILED, CLIENT_UPGRADE_FAILED):
        row = conn.execute("SELECT name FROM devices WHERE id=?", (target,)).fetchone()
        name = row[0] if row and row[0] else target
        if row and row[0] and conn.execute("SELECT COUNT(*) FROM devices WHERE name=?", (row[0],)).fetchone()[0] > 1:
            name += "（编号 %s）" % target[-4:]        # 同名设备（如吊销的旧记录和新记录）在卡片里要分得开
        return "设备 %s" % name
    return CARD_META[typ][0]


def _send_recovery(conn, app, items: list) -> None:
    """恢复卡片：同一轮恢复的合成一张绿卡。只发一次，失败不重试、不影响主流程。"""
    try:
        texts = ["%s：%s 已恢复" % (CARD_META[typ][0], _target_label(conn, typ, target)) for typ, target in items]
        pairs = [(typ, t) for (typ, _), t in zip(items, texts)]
        if len(texts) == 1:
            title, lines = "[号池告警] 已恢复", texts
        else:
            title, lines = "[号池告警] %d 项已恢复" % len(texts), ["• " + t for t in texts]
        card = notify.build_card(title, notify.GREEN, lines, _button_url(app, _merged_page(pairs)))
        notify.send_card(app, "[号池告警] " + "；".join(texts), card)
    except Exception:
        pass


def check_alerts(conn, app, now: float) -> dict:
    """跑一轮：记新告警、恢复已消失的、发出未发的。返回 {"new": n, "sent": n, "resolved": n}。"""
    collapse_open_duplicates(conn)
    _close_gone_device_alerts(conn, now)
    cond = _conditions(conn, app.cfg, now)
    day0 = _day_start(now)
    new = resolved = 0
    texts = {}
    for (typ, target), text in cond.items():
        texts[(typ, target)] = text
        if typ in EXTERNAL_TEXT:
            continue        # 行已由同步任务记好，不重复记
        if typ in OPEN_ONCE:
            seen = conn.execute("SELECT 1 FROM alerts WHERE type=? AND target=? AND handled=0", (typ, target)).fetchone()
        else:
            seen = conn.execute("SELECT 1 FROM alerts WHERE type=? AND target=? AND created_at >= ? AND created_at < ?",
                                (typ, target, day0, day0 + 86400)).fetchone()
        if seen is None:
            conn.execute("INSERT INTO alerts(type, target, created_at) VALUES (?,?,?)", (typ, target, now))
            new += 1
    recovered = []
    gone = {r[0] for r in conn.execute("SELECT id FROM accounts WHERE status='disabled' OR token_cipher = x''")}
    for aid, typ, target, was_sent in conn.execute(
            "SELECT id, type, target, sent FROM alerts WHERE handled=0").fetchall():
        if (typ, target) not in cond:
            conn.execute("UPDATE alerts SET handled=1 WHERE id=?", (aid,))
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
        card = _alert_card(app, *items[0]) if len(rows) == 1 else _merged_alert_card(app, color, items)
        text = "[号池告警] " + "\n".join(body for _, body in items)
        if notify.send_card(app, text, card):       # 失败：这几行都保持未发，下一轮一起补发
            for aid, _, _ in rows:
                conn.execute("UPDATE alerts SET sent=1 WHERE id=?", (aid,))
            sent += len(rows)
    if recovered:
        _send_recovery(conn, app, recovered)
    return {"new": new, "sent": sent, "resolved": resolved}


def open_alerts(conn) -> list[dict]:
    """未恢复的告警（T13 总览页用）。"""
    return [{"type": t, "target": g, "triggered_at": c} for t, g, c in conn.execute(
        "SELECT type, target, created_at FROM alerts WHERE handled=0 ORDER BY id")]
