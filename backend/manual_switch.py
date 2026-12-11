"""手动切换的那一层：切完马上核对，没生效就照留底换回（B1a 从 server.py 搬出来）。

只有路由用得到。store 由调用方传进来，这里不 import server，免得绕成环。
"""
from __future__ import annotations

import account_store
import i18n
import profile_picker
import regions
import switch_check


def login_taken(store, name):
    """手动切完马上核对：现在的登录就是这份备份吗。是返回空串，不是返回原因。

    现跑一次 whoami（不用缓存）；读不到邮箱、或者登录的不是这份备份，都算没生效。
    """
    now = store.current()
    if not now.get("email"):
        return i18n.t("switch_check.why_no_whoami")
    if account_store.login_key(now) != account_store.login_key(store.backup_whoami(name)):
        return i18n.t("switch_check.why_other_login")
    return ""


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
    kind = switch_check.REVERTED if reverted else switch_check.REVERT_FAILED
    prof = store.backup_profile(name)
    where = i18n.t("pool_state.where", name=name,
                   region=regions.kiro_label(profile_picker.region_of(prof["arn"])))
    return False, switch_check.outcome(kind, where, why), reverted