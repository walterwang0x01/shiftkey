"""号池自己定时读每个号的额度，不再只靠加号时读一次或设备借号后上报。

每 60 秒跑一次，每次最多读 MAX_PER_RUN 个号，一个一个读（一个号失败不影响别的号）：
  到点：号上最新的读数早于 quota_read_secs（默认 3600 秒）；一个读数都没有的号排最前，一分钟内就读。
  读哪些区域：号上已有槽的区域；还没有槽就读 us-east-1 和 eu-central-1（kiro_login.REGIONS）。
  发现新区域：每号每天一次、管理员点「刷新」时，对两个区域都问一遍，新开的区域建出格子；平时不变。
  写法和设备上报一致：写「账号 + 区域」的槽，不接受比已有读数低的值（槽的重置日已过且旧读数早于重置日除外），
  读数不比库里旧；槽记下读数时间和来源（read_source = job）。
  令牌：访问令牌还有 MIN_LEFT_SECS 以上就直接用库里的；不够就跳过这个号，刷新留给 jobs_token_refresh（只有它写令牌），下一轮再读。
  不读：停用、已移出（令牌密文为空）、需重新登录的号。
失败的号 RETRY_SECS 内不重试；读成功的号等下一个 quota_read_secs。日志只写号的编号和异常类名，不写令牌、邮箱。
shortcut: 重试时刻只存在内存里，进程重启后失败的号会立刻再试一次；每分钟最多读 MAX_PER_RUN 个号，号很多时靠多轮读完。
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import logging
import threading

from . import auto_alias, db, kiro_login, scheduler, short_token, token_mode
from .jobs_runner import JobContext

log = logging.getLogger("poolsvc")
MAX_PER_RUN = 5
RETRY_SECS = 300
SOURCE = "job"
DISCOVER_SECS = 86400    # 每个号每天发现一次新区域配置
COOLDOWN_SECS = 60       # 管理员点「刷新」：同一个号 60 秒内只读一次
MAX_PARALLEL = 3         # 管理员点「刷新」：最多同时读 3 个号
WAIT_SECS = 20           # 管理员点「刷新」：整次最多等 20 秒，没读完的留给后台
_guard = threading.Lock()


def register(runner):
    runner.add("quota_read", read_due, every_secs=60)


def read_due(ctx) -> dict:
    conn, now = ctx.conn, ctx.now
    every = ctx.app.cfg.quota_read_secs
    nxt = ctx.app.services.setdefault("quota_next_at", {})      # 号 -> 最早下次尝试时刻（内存）
    due = []
    central, args = token_mode.central_sql(conn, ctx.app.cfg)       # 设备令牌模式的号只用设备上报的读数
    for (aid,) in conn.execute("SELECT id FROM accounts WHERE " + db.LIVE_TOKEN_SQL + " AND " + central, args):     # 暂停的号也读，页面一直有新额度
        reads = [s["read_at"] for s in db.slots_of(conn, aid) if s["read_at"] is not None]
        last = max(reads) if reads else None
        if nxt.get(aid, 0) <= now and (last is None or now - last >= every):
            due.append((last is not None, last or 0, aid))
    out = {"read": [], "failed": [], "skipped": []}
    for _, _, aid in sorted(due)[:MAX_PER_RUN]:
        if not _claim(ctx.app, aid):      # 管理员正在读这个号
            out["skipped"].append(aid)
            continue
        try:
            ok = _try_read(ctx, aid, every)
        finally:
            _release(ctx.app, aid)
        out["read" if ok else "failed"].append(aid)
    return out


def _claim(app, aid: str) -> bool:
    """同一个号同一时刻只有一边在读（定时任务或管理员刷新）。"""
    with _guard:
        busy = app.services.setdefault("quota_busy", set())
        if aid in busy:
            return False
        busy.add(aid)
        return True


def _release(app, aid: str) -> None:
    with _guard:
        app.services.setdefault("quota_busy", set()).discard(aid)


def _try_read(ctx, aid: str, every: float, force_discover: bool = False) -> bool:
    """读一个号并写「下次可读时刻」（定时任务和管理员刷新共用）。
    发现新区域：管理员刷新（force_discover）或距上次成功发现满 DISCOVER_SECS。
    shortcut: 发现时刻只存内存，重启后重发现一次。"""
    discovered = ctx.app.services.setdefault("quota_discovered_at", {})
    tried = ctx.app.services.setdefault("quota_discover_try_at", {})
    discover = force_discover or (ctx.now - discovered.get(aid, 0) >= DISCOVER_SECS
                                  and ctx.now - tried.get(aid, 0) >= every)       # 发现失败后的 300 秒重试不再发现
    if discover:
        tried[aid] = ctx.now
    try:
        ok = _read_one(ctx, aid, discover)
    except Exception as e:      # 一个号失败不影响别的号；日志不带令牌和邮箱
        log.warning("quota_read: failed account=%s type=%s", aid, type(e).__name__)
        ok = False
    ctx.app.services.setdefault("quota_next_at", {})[aid] = ctx.now + (every if ok else RETRY_SECS)
    return ok


def read_now(app, now: float, only: str | None = None) -> dict:
    """管理员点「刷新」：马上读一批号。规则：只读可借且有令牌的号；每号 COOLDOWN_SECS 内只读一次；
    最多 MAX_PARALLEL 个一起读；整次最多等 WAIT_SECS，没读完的返回 pending（线程继续读完，结果照写）。
    不刷新令牌（_read_one 令牌太短就跳过）。每个线程自己开连接。
    shortcut: 冷却用内存里的尝试时刻，进程重启后清零；号很多时一次只读前 MAX_PARALLEL*N 个靠 20 秒截止。"""
    conn = app.open_conn()
    try:
        central, args = token_mode.central_sql(conn, app.cfg)
        sql = "SELECT id FROM accounts WHERE " + db.LIVE_TOKEN_SQL + " AND " + central
        ids = [r[0] for r in conn.execute(sql + (" AND id=?" if only else "") + " ORDER BY id",
                                          args + ((only,) if only else ()))]
        last = {aid: max([s["read_at"] for s in db.slots_of(conn, aid) if s["read_at"] is not None] or [0]) for aid in ids}
    finally:
        conn.close()
    tried = app.services.setdefault("quota_try_at", {})
    out = {"read": [], "failed": [], "cooling": [], "pending": []}
    todo = []
    for aid in ids:
        if now - max(last[aid], tried.get(aid, 0)) < COOLDOWN_SECS:
            out["cooling"].append(aid)
        elif _claim(app, aid):
            tried[aid] = now
            todo.append(aid)
        else:
            out["pending"].append(aid)      # 定时任务正在读它

    def work(aid):
        c = app.open_conn()
        try:
            return _try_read(JobContext(app, c, now), aid, app.cfg.quota_read_secs, force_discover=True)
        finally:
            c.close()
            _release(app, aid)

    pool = cf.ThreadPoolExecutor(max_workers=MAX_PARALLEL)
    futs = {pool.submit(work, aid): aid for aid in todo}
    done, _ = cf.wait(futs, timeout=WAIT_SECS)
    pool.shutdown(wait=False, cancel_futures=True)
    for f, aid in futs.items():
        if f in done:
            out["read" if f.result() else "failed"].append(aid)
        elif f.cancelled():
            _release(app, aid)
            tried.pop(aid, None)
            out["pending"].append(aid)
        else:
            out["pending"].append(aid)
    return out


def _access_token(ctx, aid: str):
    """库里的访问令牌；剩余不到 MIN_LEFT_SECS 就跳过这个号（返回 None），刷新留给 jobs_token_refresh，下一轮再读。"""
    text, _ = db.read_account_token_with_cipher(ctx.conn, ctx.app.key, aid)
    stored = json.loads(text)
    exp = short_token.access_expiry(stored)
    if exp is None or exp - ctx.now < short_token.MIN_LEFT_SECS:
        log.info("quota_read: access token too short, left to token_refresh account=%s", aid)
        return None
    return short_token._parse(stored)[3]["access_token"]


def _read_one(ctx, aid: str, discover: bool = False) -> bool:
    """读一个号。discover=True：两个区域都问，有读数的配置照常建格子；成功且两个区域的列表接口都答了 200 才记发现时刻。"""
    conn, now = ctx.conn, ctx.now
    if token_mode.is_device(conn, ctx.app.cfg, aid):     # 选号之后被切成设备令牌模式：号池不用它的令牌联网
        return False
    regions = list(kiro_login.REGIONS) if discover else \
        [s["region"] for s in db.slots_of(conn, aid) if s["region"]] or list(kiro_login.REGIONS)
    access = _access_token(ctx, aid)
    if access is None:
        return False
    post = ctx.app.services.get("kiro_login_post") or kiro_login.http_post
    diag = []
    items = [p for p in kiro_login.profiles_and_usage(access, post, regions, diag) if p["used"] is not None]
    if not items:
        log.warning("quota_read: no reading account=%s", aid)
        return False
    models = {}
    for p in items:         # 顺手探测这个区域的模型列表；失败只记日志，不影响额度读数
        if not p.get("arn"):
            continue
        try:
            found = kiro_login.list_models(access, p["arn"], p["region"], post)
        except Exception as e:
            log.warning("quota_models: failed account=%s region=%s type=%s", aid, p["region"], type(e).__name__)
            found = None
        if found is not None:
            models[p["region"]] = found
    with db.tx(conn):
        for p in items:
            _write_slot(conn, aid, p, now)
            if p["region"] in models:
                db.set_slot_models(conn, aid, p["region"], models[p["region"]], now)
        email = next((p["email"] for p in items if p["email"]), None)
        if email:       # 还叫旧自动名的号，拿到邮箱后改成邮箱前缀（人手起的名字不动）
            auto_alias.rename_if_auto(conn, aid, email, now)
    if discover and all(d["ok"] or d["why"].startswith("200") for d in diag if d["step"] == "profiles"):
        ctx.app.services.setdefault("quota_discovered_at", {})[aid] = now      # 有接口出错就不记，下次定时读再发现
    return True


def _write_slot(conn, aid: str, p: dict, now: float, *, source: str = SOURCE) -> None:
    """同 routes_lease._apply_quota：读数变小只在重置日已过且旧读数早于重置日时才收。"""
    region, used = p["region"], p["used"]
    row = conn.execute("SELECT used, read_at, reset_day FROM account_slots WHERE account_id=? AND region=?",
                       (aid, region)).fetchone()
    prev_used, prev_read, prev_reset = row or (0.0, None, None)
    if row is None:      # 区域第一次读数：把「区域未读到」那份的重置日带过来
        old = conn.execute("SELECT reset_day FROM account_slots WHERE account_id=? AND region=''", (aid,)).fetchone()
        prev_reset = old[0] if old else None
    if used < (prev_used or 0):
        rt = scheduler._reset_ts(prev_reset)
        if not (rt is not None and rt <= now and (prev_read is None or prev_read < rt)):
            log.warning("quota_read: ignored lower reading account=%s", aid)
            if p.get("arn"):
                db.set_slot_profile(conn, aid, region, p["arn"], p.get("name") or "")
            return
    db.update_account_usage(conn, aid, used=used, quota_limit=p["limit"], overage=p["overage"] or 0,
                            reset_day=p["resets"] or prev_reset, read_at=now, region=region, source=source)
    if p.get("arn"):        # 出借时按租约区域换令牌包里的配置（short_token.short_of）
        db.set_slot_profile(conn, aid, region, p["arn"], p.get("name") or "")
    db.record_slot_daily(conn, aid, region, used, now)      # 报告页的全池用量、每日曲线、月底预测读这份
    if row is not None:
        db.add_used_delta(conn, aid, prev_used or 0, used, now, region=region)
