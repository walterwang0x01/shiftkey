"""~/.shiftkey/settings.json：持久设置。

文件不在、坏了、字段不对，都当默认值。目录用 account_store.ensure_private_dir 建，
文件用 account_store._replace_file 写（0600，先写临时文件再改名）。

第 1 步只管 auto_switch（自动切换开关，默认 false）；后面的步骤再加别的字段。
"""
from __future__ import annotations

import json
import os
import threading

import account_store

ROOT = os.path.expanduser("~/.shiftkey")

# 写文件加锁，避免两个线程同时写丢更新
_lock = threading.Lock()


def _path(root=None):
    return os.path.join(root or ROOT, "settings.json")


def defaults():
    """返回所有设置项的默认值。"""
    return {"auto_switch": False}


def load(root=None):
    """读设置。每一项单独校验：哪一项不合格，那一项用默认值，别的照用。"""
    out = defaults()
    try:
        with open(_path(root), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return out
    if not isinstance(data, dict):
        return out
    if isinstance(data.get("auto_switch"), bool):
        out["auto_switch"] = data["auto_switch"]
    return out


def save(updates, root=None):
    """把 updates 并进现有设置再写回。返回写完的设置。"""
    with _lock:
        data = load(root)
        data.update(updates)
        account_store.ensure_private_dir(root or ROOT)
        account_store._replace_file(_path(root), json.dumps(data, ensure_ascii=False))
        return data
