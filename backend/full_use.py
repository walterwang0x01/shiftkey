"""每格可以勾「用到 100%」：勾了的格，切换线从全局线换成 100。

「到 100」就是读数的 percentage >= 100（和 pool_state.is_full 的写法一致），不是比较
used 和 limit；percentage 本来就是 round(used / limit * 100, 2)。
这里不 import pool_state（免得循环引用），格子键自己按同样的写法拼。
"""
from __future__ import annotations

FULL_LINE = 100


def slot_key(email, arn):
    """和 pool_state.slot_key 一样的写法：邮箱转小写，ARN 原样。"""
    return f"{(email or '').lower()}|{arn}"


def keys_of(items):
    """设置里的键列表 -> 和 slot_key 一样写法的键；认不出来的跳过。"""
    out = set()
    for item in items or []:
        email, sep, arn = str(item or "").partition("|")
        if sep and arn:
            out.add(slot_key(email, arn))
    return out


def lines_of(cfg):
    """勾了的格子 -> 100。cfg 是 settings.load() 的结果；没有这一项就是空表。"""
    return {key: FULL_LINE for key in keys_of((cfg or {}).get("full_use") or [])}

