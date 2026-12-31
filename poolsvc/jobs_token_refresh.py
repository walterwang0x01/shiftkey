"""号池代管长期令牌（J）：每 5 分钟看一遍，访问令牌剩余不到 35 分钟的号，用长期令牌刷新，新令牌存回库。

设备续租时拿到的是 short_token.short_of() 去掉长期令牌后的包，所以长期令牌只在号池里用。
刷新失败：
  永久（AWS 说长期令牌不能用了、令牌包里没有长期令牌）：号标「需重新登录」，不再借出，写审计，记 token_invalid 告警（和设备报登录失效同一条告警线）。
  暂时（连不上、AWS 5xx、限流）：只写一行日志，下一轮再试；访问令牌过期前设备手里的还能用，过期后借号和换号报 503 token_refreshing。
另有 relogin_recover：定时看「需重新登录」的号，号池自己能刷新、Kiro 接口也能调通就恢复成可借（被设备误报标掉的号），写审计 account_recovered；
真的失效的号保持原样，隔 1 小时再验。
设备令牌模式（token_mode）的号号池不刷新、不验证：选号时过滤掉，联网前再判一次（防选完号后模式被切）。恢复后「令牌失效」告警条件消失，由告警任务发恢复卡片。
刷新在事务外联网：写回时比对读的时候的密文，期间被换过（管理员重新入池同一个号）就放弃这一轮，不盖掉新令牌。
"""
from __future__ import annotations

import json
import logging

from . import account_lock, audit, db, kiro_login, relogin_guard, routes_lease, short_token, token_mode

log = logging.getLogger("poolsvc")
ACTOR = "system:token-refresh"
ACTOR_RECOVER = "system:relogin-recover"


def register(runner):
    runner.add("token_refresh", refresh_due, every_secs=300)
    runner.add("relogin_recover", recover_relogin, every_secs=relogin_guard.RECOVER_EVERY_SECS)


def refresh_due(ctx) -> dict:
    conn, now = ctx.conn, ctx.now
    post = ctx.app.services.get("oidc_post") or kiro_login.http_post
    out = {"refreshed": [], "relogin": [], "retry": [], "conflict": []}
    central, args = token_mode.central_sql(conn, ctx.app.cfg)
    rows = conn.execute("SELECT id FROM accounts WHERE " + db.LIVE_TOKEN_SQL + " AND " + central + " ORDER BY id",
                        args).fetchall()   # 暂停的号也刷，恢复时马上能用
    for (aid,) in rows:
        try:
            with account_lock.of(ctx.app.cfg.data_dir, aid):      # 同机多进程下也只允许一边刷新
                _refresh_one(ctx, conn, post, aid, now, out)
        except account_lock.LockTimeout:
            out["retry"].append(aid)
    return out


def _refresh_one(ctx, conn, post, aid, now, out) -> None:
    if token_mode.is_device(conn, ctx.app.cfg, aid):     # 已在账号锁里：选号之后被切成设备令牌模式，不刷新
        return
    try:
        text, cipher = db.read_account_token_with_cipher(conn, ctx.app.key, aid)
        stored = json.loads(text)
    except Exception as e:
        log.warning("token_refresh: cannot read account=%s type=%s", aid, type(e).__name__)
        return
    exp = short_token.access_expiry(stored)
    conn.execute("UPDATE accounts SET token_expires_at=? WHERE id=? AND token_expires_at IS NOT ?", (exp, aid, exp))   # 老库补列、保持一致
    if exp is None or exp - now > short_token.REFRESH_BEFORE_SECS:
        return                        # 认不出的令牌包（不是 kiro-cli 令牌）不碰；还有余量的下一轮再看
    try:
        new = short_token.refresh(stored, post, now)
    except short_token.RefreshError as e:
        if e.permanent:
            _needs_relogin(conn, aid, now, str(e))
            out["relogin"].append(aid)
        else:
            log.warning("token_refresh: retry later account=%s", aid)
            out["retry"].append(aid)
        return
    with db.tx(conn):
        written = db.write_account_token(conn, ctx.app.key, aid, json.dumps(new), now=now, expect_cipher=cipher)
    if written:
        out["refreshed"].append(aid)
    else:       # 联网期间令牌被换过（管理员重新入池）：放弃这一轮，下一轮按新令牌再看
        log.warning("token_refresh: token changed while refreshing, dropped account=%s", aid)
        out["conflict"].append(aid)


def _needs_relogin(conn, aid: str, now: float, why: str) -> None:
    with db.tx(conn):
        if conn.execute("UPDATE accounts SET status='relogin', updated_at=? WHERE id=? AND status='available'",
                        (now, aid)).rowcount:
            audit.write(conn, ACTOR, "account_relogin", aid, before={"status": "available"},
                        after={"status": "relogin", "why": why}, now=now)
            routes_lease._alert(conn, "token_invalid", aid, now)


def _recover_retry_secs(fail_n: int) -> int:
    """确认失效后的持久化复验间隔：1h、2h、4h…，上限 24h。"""
    return min(24 * 3600, 3600 * (2 ** max(0, int(fail_n) - 1)))


def _refresh_error_code(why: str) -> str:
    """只留 AWS 的短错误码，绝不把回包或令牌写进库。"""
    import re
    m = re.search(r"[:：]\s*([A-Za-z0-9_.-]{1,40})$", why or "")
    return m.group(1) if m else ""


def recover_relogin(ctx) -> dict:
    """自动恢复被误标成「需重新登录」的号。

    恢复路径强制用长期令牌刷新；dead 的指数退避同时落库并同内存时间取较晚值，unknown 仍按 10 分钟复验。
    """
    conn, now = ctx.conn, ctx.now
    nxt = ctx.app.services.setdefault("relogin_recover_next_at", {})
    out = {"recovered": [], "still_bad": [], "unknown": []}
    central, args = token_mode.central_sql(conn, ctx.app.cfg)
    rows = conn.execute("SELECT id, recover_fail_n, recover_fail_at FROM accounts WHERE status='relogin' "
                        "AND length(token_cipher)>0 AND " + central + " ORDER BY id", args).fetchall()
    todo = []
    for aid, fail_n, fail_at in rows:
        persisted = (fail_at or 0) + _recover_retry_secs(fail_n or 0) if fail_n else 0
        if max(nxt.get(aid, 0), persisted) <= now:
            todo.append(aid)
    for aid in todo[:relogin_guard.RECOVER_MAX_PER_RUN]:
        if token_mode.is_device(conn, ctx.app.cfg, aid):     # 设备令牌模式的「需重新登录」只经人工恢复
            continue
        verdict, why = relogin_guard.verify_account(ctx.app, conn, aid, now, require_refresh=True)
        if verdict == "dead":
            with db.tx(conn):
                old = conn.execute("SELECT recover_fail_n FROM accounts WHERE id=?", (aid,)).fetchone()
                fail_n = (old[0] if old else 0) + 1
                code = _refresh_error_code(why)
                conn.execute("UPDATE accounts SET recover_fail_n=?, recover_fail_why=?, recover_fail_at=? WHERE id=?",
                             (fail_n, code[:200], now, aid))
                audit.write(conn, ACTOR_RECOVER, "account_recover_failed", aid,       # 审计写完整原因句，库列只存短码
                            after={"verdict": verdict, "why": why}, now=now)
            nxt[aid] = now + _recover_retry_secs(fail_n)
            out["still_bad"].append(aid)
            log.warning("relogin_recover: not recovered account=%s verdict=%s why=%s", aid, verdict, why)
            continue
        if verdict != "ok":
            nxt[aid] = now + relogin_guard.RECOVER_RETRY_UNKNOWN_SECS
            out["unknown"].append(aid)
            log.warning("relogin_recover: not recovered account=%s verdict=%s why=%s", aid, verdict, why)
            with db.tx(conn):
                audit.write(conn, ACTOR_RECOVER, "account_recover_failed", aid,
                            after={"verdict": verdict, "why": why}, now=now)
            continue
        with db.tx(conn):
            if conn.execute("UPDATE accounts SET status='available', updated_at=?, " + db.RECOVER_FAIL_CLEAR
                            + " WHERE id=? AND status='relogin'", (now, aid)).rowcount:
                audit.write(conn, ACTOR_RECOVER, "account_recovered", aid, before={"status": "relogin"},
                            after={"status": "available", "why": why}, now=now)
                out["recovered"].append(aid)
        nxt.pop(aid, None)
    return out
