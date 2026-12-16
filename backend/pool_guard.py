"""pool_sync 开启前的守卫（空壳，归 T19）。"""
from __future__ import annotations


def check_single_account(store):
    """本机能不能打开号池同步。返回 (可以吗, 不行的原因)；空壳一律可以，T19 在这里填。"""
    return True, ""
