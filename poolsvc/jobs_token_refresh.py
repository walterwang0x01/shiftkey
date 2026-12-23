"""号池代管长期令牌（J）：每 5 分钟看一遍，访问令牌剩余不到 35 分钟的号，用长期令牌刷新，新令牌存回库。

设备续租时拿到的是 short_token.short_of() 去掉长期令牌后的包，所以长期令牌只在号池里用。
刷新失败：
  永久（AWS 说长期令牌不能用了、令牌包里没有长期令牌）：号标「需重新登录」，不再借出，写审计，记 token_invalid 告警（和设备报登录失效同一条告警线）。
  暂时（连不上、AWS 5xx、限流）：只写一行日志，下一轮再试；访问令牌过期前设备手里的还能用，过期后借号和换号报 503 token_refreshing。
另有 relogin_recover：定时看「需重新登录」的号，号池自己能刷新、Kiro 接口也能调通就恢复成可借（被设备误报标掉的号），写审计 account_recovered；
真的失效的号保持原样，隔 1 小时再验。恢复后「令牌失效」告警条件消失，由告警任务发恢复卡片。
刷新在事务外联网：写回时比对读的时候的密文，期间被换过（管理员重新入池同一个号）就放弃这一轮，不盖掉新令牌。
"""
from __future__ import annotations

import json
import logging

from . import account_lock, audit, db, kiro_login, relogin_guard, routes_lease, short_token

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
    rows = conn.execute("SELECT id FROM accounts WHERE status='available' AND length(token_cipher) > 0 ORDER BY id").fetchall()
    for (aid,) in rows:
        with account_lock.of(aid):      # 和号池验号共用：同一个号同一时刻只有一边刷新
            _refresh_one(ctx, conn, post, aid, now, out)
    return out


def _refresh_one(ctx, conn, post, aid, now, out) -> None:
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


def recover_relogin(ctx) -> dict:
    """自动恢复被误标成「需重新登录」的号：验证通过（relogin_guard.verify_account 返回 ok）才恢复，其余不动。
    联网在事务外；一轮最多验 RECOVER_MAX_PER_RUN 个，确认失效（dead）的号 RECOVER_RETRY_SECS 内不再验，没结论（unknown）的号 RECOVER_RETRY_UNKNOWN_SECS 后再验。"""
    conn, now = ctx.conn, ctx.now
    nxt = ctx.app.services.setdefault("relogin_recover_next_at", {})      # 号 -> 最早下次验证时刻（内存）
    out = {"recovered": [], "still_bad": [], "unknown": []}
    ids = [r[0] for r in conn.execute("SELECT id FROM accounts WHERE status='relogin' AND length(token_cipher) > 0 "
                                      "ORDER BY id")]
    for aid in [a for a in ids if nxt.get(a, 0) <= now][:relogin_guard.RECOVER_MAX_PER_RUN]:
        verdict, why = relogin_guard.verify_account(ctx.app, conn, aid, now)
        nxt[aid] = now + (relogin_guard.RECOVER_RETRY_SECS if verdict == "dead"
                          else relogin_guard.RECOVER_RETRY_UNKNOWN_SECS)
        if verdict != "ok":
            out["still_bad" if verdict == "dead" else "unknown"].append(aid)
            log.warning("relogin_recover: not recovered account=%s verdict=%s why=%s", aid, verdict, why)
            with db.tx(conn):       # 留下为什么没恢复；dead 的号 1 小时最多一条，unknown 的号 10 分钟最多一条
                audit.write(conn, ACTOR_RECOVER, "account_recover_failed", aid,
                            after={"verdict": verdict, "why": why}, now=now)
            continue
        with db.tx(conn):
            if conn.execute("UPDATE accounts SET status='available', updated_at=? WHERE id=? AND status='relogin'",
                            (now, aid)).rowcount:
                audit.write(conn, ACTOR_RECOVER, "account_recovered", aid, before={"status": "relogin"},
                            after={"status": "available", "why": why}, now=now)
                out["recovered"].append(aid)
        nxt.pop(aid, None)
    return out
