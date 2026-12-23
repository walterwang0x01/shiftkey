"""pool_sync 开启前的守卫（归 T19）。只读，不改任何账号。"""
from __future__ import annotations

import i18n


def check_single_account(store):
    """本机能不能打开号池同步。返回 (可以吗, 不行的原因)。

    本机账号数 = store.names()（只列备份目录名）。0 个、1 个可以；2 个以上拒绝，
    原因里写明先 sk export 备份、再 sk forget 到只剩一个。
    """
    count = len(store.names())
    if count <= 1:
        return True, ""
    return False, i18n.t("pool.guard_many", n=count)
