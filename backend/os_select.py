"""按系统挑模块：darwin / linux / win32 各一个，别的系统算不支持。

只负责挑，不做事：模块文件还不存在时返回 (None, "unsupported")；模块文件在、
但 import 的时候出了问题，照常抛出去，让错误看得见。
"""
from __future__ import annotations

import importlib
import sys

MODULES = {"darwin": "os_mac", "linux": "os_linux", "win32": "os_windows"}


def _platform_key(platform):
    """把 sys.platform 归到三个键之一；不认识的系统返回 None。"""
    if platform in MODULES:
        return platform
    if platform.startswith("linux"):
        return "linux"
    return None


def load(platform=None):
    """返回 (模块或 None, 状态)。platform 不给就用 sys.platform。

    系统不认识，或者对应的模块文件还不存在：返回 (None, "unsupported")，不抛异常。
    模块文件存在但 import 出错：照常抛，让错误看得见。"""
    key = _platform_key(sys.platform if platform is None else platform)
    if key is None:
        return None, "unsupported"
    name = MODULES[key]
    try:
        module = importlib.import_module(name)
    except ModuleNotFoundError as exc:
        if getattr(exc, "name", None) == name:
            return None, "unsupported"
        raise
    return module, "ok"


def current():
    """后台用的系统模块：选得到就用它，选不到暂时用 Mac 的（和第一段的行为一样）。"""
    return load()[0] or importlib.import_module("os_mac")