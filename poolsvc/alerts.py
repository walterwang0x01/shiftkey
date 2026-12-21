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

from . import config, db, notify, scheduler

POOL_LOW, ACCOUNT_STOP, DEVICE_OFFLINE, TOKEN_INVALID, RECON_DIFF = (
    "pool_low", "account_stopped", "device_offline", "token_invalid", "recon_diff_high")
FEISHU_SYNC_FAILED, ADMIN_GROUP_SMALL = "feishu_sync_failed", "admin_group_small"
TYPES = (POOL_LOW, ACCOUNT_STOP, DEVICE_OFFLINE, TOKEN_INVALID, RECON_DIFF, FEISHU_SYNC_FAILED, ADMIN_GROUP_SMALL)
EXTERNAL_TEXT = {   # 由别的任务记进表的类型 -> 告警文字（不含人名、邮箱、令牌）
    FEISHU_SYNC_FAILED: "飞书同步出错：有人员或群查询失败，已跳过，下次同步重试",
    ADMIN_GROUP_SMALL: "管理员群人数不足：同步后管理员会少于 2 人，角色没有改",
}
RECON_WINDOW_DAYS = 7
OPEN_ONCE = (POOL_LOW, DEVICE_OFFLINE)   # 这两类：同一对象只要还有一条未处理就不再新记、不再重发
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
            out[(ACCOUNT_STOP, aid)] = "号 %s（%s）已用 %g，到停借线 %g，已停借" % (alias, where, used, stop_at)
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


def check_alerts(conn, app, now: float) -> dict:
    """跑一轮：记新告警、恢复已消失的、发出未发的。返回 {"new": n, "sent": n, "resolved": n}。"""
    collapse_open_duplicates(conn)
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
    for aid, typ, target in conn.execute(
            "SELECT id, type, target FROM alerts WHERE handled=0").fetchall():
        if (typ, target) not in cond:
            conn.execute("UPDATE alerts SET handled=1 WHERE id=?", (aid,))
            resolved += 1
    sent = 0
    for aid, typ, target in conn.execute(
            "SELECT id, type, target FROM alerts WHERE sent=0 AND handled=0 ORDER BY id").fetchall():
        if notify.send(app, "[号池告警] " + texts[(typ, target)]):
            conn.execute("UPDATE alerts SET sent=1 WHERE id=?", (aid,))
            sent += 1
    return {"new": new, "sent": sent, "resolved": resolved}


def open_alerts(conn) -> list[dict]:
    """未恢复的告警（T13 总览页用）。"""
    return [{"type": t, "target": g, "triggered_at": c} for t, g, c in conn.execute(
        "SELECT type, target, created_at FROM alerts WHERE handled=0 ORDER BY id")]
