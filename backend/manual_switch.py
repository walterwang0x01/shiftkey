"""手动切换的那一层：切完马上核对，没生效就照留底换回（B1a 从 server.py 搬出来）。

只有路由用得到。store 由调用方传进来，这里不 import server，免得绕成环。
"""
from __future__ import annotations

import account_store
import auto_switch
import i18n
import pool_state
import profile_picker
import regions
import switch_check
import time

# 切完 whoami 读不到邮箱可能是网络抖动或 kiro-cli 正在续期：先重试再回滚，避免误撤掉已写好的登录
WHOAMI_TRIES = 3
WHOAMI_RETRY_SLEEP = 0.5


def gate_msg(read_current, cfg):
    """手动切换的门禁：读一次现在这格的用量，低于切换线就返回挡下的说明。

    read_current 是 pool_credits 里那个读当前格额度的函数（server 传进来）；读数
    解析复用 auto_switch 的 _percentage / _fmt_pct。读不到用量（或读数里没有百分比）
    不拦，返回空串。开关关着时调用方根本不该调这里。
    """
    ok, _why, reading = read_current()
    if not ok or pool_state.reached(reading, cfg) is not False:
        return ""
    if cfg.get("threshold_amount"):
        return i18n.t("route.manual_switch_gate_amount",
                      used=pool_state._fmt(pool_state.used_amount(reading)),
                      line=cfg["threshold_amount"])
    return i18n.t("route.manual_switch_gate", pct=auto_switch._fmt_pct(auto_switch._percentage(reading)),
                  line=cfg["threshold"])


def login_taken(store, name):
    """手动切完马上核对：现在的登录就是这份备份吗。是返回空串，不是返回原因。

    现跑 whoami（不用缓存）；读不到邮箱先重试（网络抖动/续期不算没生效），
    重试后仍读不到邮箱、或者明确查到登录的是别的账号，才算没生效。
    """
    last_err = i18n.t("switch_check.why_no_whoami")
    for attempt in range(max(1, WHOAMI_TRIES)):
        now = store.current()
        if now.get("email"):
            if account_store.login_key(now) != account_store.login_key(store.backup_whoami(name)):
                return i18n.t("switch_check.why_other_login")
            return ""
        if attempt + 1 < max(1, WHOAMI_TRIES):
            time.sleep(WHOAMI_RETRY_SLEEP)
    return last_err


def use_account_checked(store, name):
    """手动切到这份备份，切完马上核对；没生效就照留底换回。

    返回 (ok, 说明, 换回了没有)：说明在换回时是带 kind 的 Outcome。
    """
    snap = switch_check.take(store)
    ok, msg = store.use_account(name)
    if ok:
        why = login_taken(store, name)
        if not why:
            return True, msg, False
    else:
        why = msg
        if snap is not None and not switch_check.changed(store, snap):
            return False, msg, False     # 什么都没写进去，不用换回
    if snap is None:
        return False, why, False
    reverted, _why = switch_check.restore(store, snap)
    if not reverted:
        kind = switch_check.REVERT_FAILED
    elif switch_check.was_logged_out(snap):
        kind = switch_check.REVERTED_FROM_LOGGED_OUT
    else:
        kind = switch_check.REVERTED
    prof = store.backup_profile(name)
    where = i18n.t("pool_state.where", name=name,
                   region=regions.kiro_label(profile_picker.region_of(prof["arn"])))
    return False, switch_check.outcome(kind, where, why), reverted