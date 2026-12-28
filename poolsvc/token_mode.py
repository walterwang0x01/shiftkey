"""令牌模式：central（号池集中刷新，下发短期令牌包，默认）/ device（设备令牌模式：号在目标机器上登录和刷新，
号池只保存、分配，借出时下发含长期令牌的完整包）。

全局默认是可调配置项 token_mode（config 表，没有就用启动配置）；每个号可在 accounts.token_mode 覆盖（NULL = 跟随全局）。
生效模式每次用的时候现算，切换本身只写审计、清这个号的失效报告、取消进行中的设备登录待办（切到 central 时）。
"""
from __future__ import annotations

from . import audit, config

CENTRAL, DEVICE = "central", "device"
MODES = (CENTRAL, DEVICE)
CHOICES = {"follow": None, CENTRAL: CENTRAL, DEVICE: DEVICE}     # 账号页可选的值 -> 库里存的覆盖值


def global_mode(conn, cfg) -> str:
    mode = config.get(conn, cfg, "token_mode")
    return mode if mode in MODES else CENTRAL


def override(conn, account_id: str):
    r = conn.execute("SELECT token_mode FROM accounts WHERE id=?", (account_id,)).fetchone()
    return r[0] if r is not None and r[0] in MODES else None


def effective(conn, cfg, account_id: str) -> str:
    """覆盖值，没有就全局值；号不存在返回 central。"""
    r = conn.execute("SELECT token_mode FROM accounts WHERE id=?", (account_id,)).fetchone()
    if r is None:
        return CENTRAL
    return r[0] if r[0] in MODES else global_mode(conn, cfg)


def is_device(conn, cfg, account_id: str) -> bool:
    return effective(conn, cfg, account_id) == DEVICE


def central_sql(conn, cfg) -> tuple:
    """选号 SQL 片段：生效模式是 central 的号（accounts 表不带别名）。全 central 时恒真。"""
    return "COALESCE(token_mode, ?) = 'central'", (global_mode(conn, cfg),)


def any_device(conn, cfg) -> bool:
    """全局或任一未移出的号生效模式为 device。"""
    if global_mode(conn, cfg) == DEVICE:
        return True
    return conn.execute("SELECT 1 FROM accounts WHERE token_mode='device' AND NOT (status='disabled' AND "
                        "length(token_cipher)=0) LIMIT 1").fetchone() is not None


def in_use(conn, cfg) -> bool:
    """有人用过令牌模式设置：全局是 device，或有号单独设过覆盖值。都没有时账号列表不多带令牌模式字段（和以前一样）。"""
    return global_mode(conn, cfg) == DEVICE or conn.execute(
        "SELECT 1 FROM accounts WHERE token_mode IS NOT NULL LIMIT 1").fetchone() is not None


def _left_device(conn, account_id: str, actor: str, now: float, reason: str) -> None:
    """号的生效模式离开 device：失效报告作废，进行中的设备登录待办取消。"""
    from . import device_login, device_tokens      # 放在函数里：它们反过来 import 本模块
    device_tokens.clear_failures(conn, account_id)
    conn.execute("DELETE FROM device_relogin_marks WHERE account_id=?", (account_id,))
    conn.execute("DELETE FROM device_recoveries WHERE account_id=?", (account_id,))
    device_login.cancel_for_account(conn, account_id, now, actor, reason=reason)


def set_override(conn, cfg, account_id: str, value, actor: str, now: float) -> dict:
    """写覆盖值（None = 跟随全局）。生效模式变了写审计 account_token_mode。调用方负责事务和查号存在。"""
    before_o, before_e = override(conn, account_id), effective(conn, cfg, account_id)
    conn.execute("UPDATE accounts SET token_mode=? WHERE id=?", (value, account_id))
    after_e = effective(conn, cfg, account_id)
    if after_e != before_e:
        audit.write(conn, actor, "account_token_mode", account_id, {"override": before_o, "effective": before_e},
                    {"override": value, "effective": after_e, "via": "account"}, now=now)
        if before_e == DEVICE:
            _left_device(conn, account_id, actor, now, "令牌模式已切回 central")
        else:
            from . import device_tokens
            device_tokens.clear_failures(conn, account_id)
    return {"account_id": account_id, "token_mode": value, "effective": after_e}


def on_global_change(conn, cfg, before: str, after: str, actor: str, now: float) -> int:
    """全局默认改了：逐个跟随全局（覆盖值为空）、未移出的号写审计。返回写了几条。调用方负责事务。"""
    if before == after:
        return 0
    rows = [r[0] for r in conn.execute("SELECT id FROM accounts WHERE token_mode IS NULL AND NOT (status='disabled' "
                                       "AND length(token_cipher)=0) ORDER BY id")]
    for aid in rows:
        audit.write(conn, actor, "account_token_mode", aid, {"override": None, "effective": before},
                    {"override": None, "effective": after, "via": "global"}, now=now)
        if before == DEVICE:
            _left_device(conn, aid, actor, now, "令牌模式已切回 central")
        else:
            from . import device_tokens
            device_tokens.clear_failures(conn, aid)
    if after == CENTRAL:        # 「新号」待办只在全局 device 时才能进行
        from . import device_login
        device_login.cancel_new_account(conn, now, actor, reason="令牌模式已切回 central")
    return len(rows)
