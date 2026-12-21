"""号池自己定时读每个号的额度，不再只靠加号时读一次或设备借号后上报。

每 60 秒跑一次，每次最多读 MAX_PER_RUN 个号，一个一个读（一个号失败不影响别的号）：
  到点：号上最新的读数早于 quota_read_secs（默认 3600 秒）；一个读数都没有的号排最前，一分钟内就读。
  读哪些区域：号上已有槽的区域；还没有槽就读 us-east-1 和 eu-central-1（kiro_login.REGIONS）。
  写法和设备上报一致：写「账号 + 区域」的槽，不接受比已有读数低的值（槽的重置日已过且旧读数早于重置日除外），
  读数不比库里旧；槽记下读数时间和来源（read_source = job）。
  令牌：访问令牌还有 MIN_LEFT_SECS 以上就直接用库里的；不够才走 short_token.refresh（和 jobs_token_refresh 同一条路径，
  永久失败同样标「需重新登录」），刷新暂时失败只写日志、下一轮再试。
  不读：停用、已移出（令牌密文为空）、需重新登录的号。
失败的号 RETRY_SECS 内不重试；读成功的号等下一个 quota_read_secs。日志只写号的编号和异常类名，不写令牌、邮箱。
shortcut: 重试时刻只存在内存里，进程重启后失败的号会立刻再试一次；每分钟最多读 MAX_PER_RUN 个号，号很多时靠多轮读完。
"""
from __future__ import annotations

import json
import logging

from . import db, jobs_token_refresh, kiro_login, scheduler, short_token

log = logging.getLogger("poolsvc")
MAX_PER_RUN = 5
RETRY_SECS = 300
SOURCE = "job"


def register(runner):
    runner.add("quota_read", read_due, every_secs=60)


def read_due(ctx) -> dict:
    conn, now = ctx.conn, ctx.now
    every = ctx.app.cfg.quota_read_secs
    nxt = ctx.app.services.setdefault("quota_next_at", {})      # 号 -> 最早下次尝试时刻（内存）
    due = []
    for (aid,) in conn.execute("SELECT id FROM accounts WHERE status='available' AND length(token_cipher) > 0"):
        reads = [s["read_at"] for s in db.slots_of(conn, aid) if s["read_at"] is not None]
        last = max(reads) if reads else None
        if nxt.get(aid, 0) <= now and (last is None or now - last >= every):
            due.append((last is not None, last or 0, aid))
    out = {"read": [], "failed": [], "skipped": []}
    for _, _, aid in sorted(due)[:MAX_PER_RUN]:
        try:
            ok = _read_one(ctx, aid)
        except Exception as e:      # 一个号失败不影响别的号；日志不带令牌和邮箱
            log.warning("quota_read: failed account=%s type=%s", aid, type(e).__name__)
            ok = False
        nxt[aid] = now + (every if ok else RETRY_SECS)
        out["read" if ok else "failed"].append(aid)
    return out


def _access_token(ctx, aid: str):
    """可用的访问令牌；拿不到返回 None（已写日志或标了需重新登录）。"""
    conn, now = ctx.conn, ctx.now
    text, cipher = db.read_account_token_with_cipher(conn, ctx.app.key, aid)
    stored = json.loads(text)
    exp = short_token.access_expiry(stored)
    if exp is None or exp - now < short_token.MIN_LEFT_SECS:
        post = ctx.app.services.get("oidc_post") or kiro_login.http_post
        try:
            new = short_token.refresh(stored, post, now)
        except short_token.RefreshError as e:
            if e.permanent:
                jobs_token_refresh._needs_relogin(conn, aid, now, str(e))
            else:
                log.warning("quota_read: token refresh retry later account=%s", aid)
            return None
        with db.tx(conn):
            written = db.write_account_token(conn, ctx.app.key, aid, json.dumps(new), now=now, expect_cipher=cipher)
        if not written:
            log.warning("quota_read: token changed while refreshing, dropped account=%s", aid)
            return None
        stored = new
    return short_token._parse(stored)[3]["access_token"]


def _read_one(ctx, aid: str) -> bool:
    conn, now = ctx.conn, ctx.now
    regions = [s["region"] for s in db.slots_of(conn, aid) if s["region"]] or list(kiro_login.REGIONS)
    access = _access_token(ctx, aid)
    if access is None:
        return False
    post = ctx.app.services.get("kiro_login_post") or kiro_login.http_post
    items = [p for p in kiro_login.profiles_and_usage(access, post, regions) if p["used"] is not None]
    if not items:
        log.warning("quota_read: no reading account=%s", aid)
        return False
    with db.tx(conn):
        for p in items:
            _write_slot(conn, aid, p, now)
    return True


def _write_slot(conn, aid: str, p: dict, now: float) -> None:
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
            return
    db.update_account_usage(conn, aid, used=used, quota_limit=p["limit"], overage=p["overage"] or 0,
                            reset_day=p["resets"] or prev_reset, read_at=now, region=region, source=SOURCE)
    if row is not None:
        db.add_used_delta(conn, aid, prev_used or 0, used, now, region=region)
