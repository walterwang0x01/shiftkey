"""Linux 上的系统模块：路径、kiro-cli 位置、备份钥匙、通知、进程、文件。

这个模块只在 Linux 上被选中，别的系统上只有测试会调它。
"""
from __future__ import annotations

import os
import posixpath
import shutil
import subprocess

PLATFORM = "linux"

OK = "ok"
NOT_FOUND = "not_found"
UNAVAILABLE = "unavailable"
EXISTS = "exists"
NO_KEYRING = "no_keyring"
NO_TOOL = "no_tool"
FAILED = "failed"
TIMEOUT = "timeout"
EXIT_CODE = "exit_code"
UNSUPPORTED = "unsupported"
PICK_PTY = "pty"
PICK_STATE = "state_write"


def _run(args, runner, timeout):
    """跑一个程序等它结束：给了 runner 就用假的，没给就真起。"""
    if runner is None:
        return subprocess.run(args, capture_output=True, timeout=timeout)
    return runner(args, timeout)


def _spawn(args, runner):
    """起一个不等它结束的程序（开浏览器用）：三个标准流都不接。"""
    if runner is None:
        return subprocess.Popen(args, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return runner(args, 0)


def _env(env):
    """env 是 None 就用 os.environ：不拷贝，也不改。"""
    return os.environ if env is None else env


def _home(home):
    """home 是 None 就用当前用户的主目录。"""
    return os.path.expanduser("~") if home is None else home


def _is_exec(path):
    """是文件而且能执行。"""
    return os.path.isfile(path) and os.access(path, os.X_OK)


def kiro_data_dir(env=None, home=None):
    """kiro-cli 的数据目录。

    认 $XDG_DATA_HOME（要非空、而且是绝对路径），其余情况都用
    <home>/.local/share；相对路径不算，免得把库写进当前目录。
    """
    xdg = _env(env).get("XDG_DATA_HOME")
    if xdg and posixpath.isabs(xdg):
        return posixpath.join(xdg, "kiro-cli")
    return posixpath.join(_home(home), ".local", "share", "kiro-cli")


def kiro_db_path(env=None, home=None):
    """kiro-cli 的库文件路径：数据目录下的 data.sqlite3。"""
    return posixpath.join(kiro_data_dir(env, home), "data.sqlite3")


def find_kiro_cli(env=None, home=None, which=None, isfile=None):
    """找 kiro-cli：先问 PATH，再逐个候选位置看是不是能执行的文件。

    哪里都没找到返回 None，兜底交给调用方。
    """
    # env 在 Linux 上用不到，留着是为了和别的系统签名一样
    find = shutil.which if which is None else which
    cand = find("kiro-cli")
    if cand:
        return cand
    check = _is_exec if isfile is None else isfile
    for path in (posixpath.join(_home(home), ".local", "bin", "kiro-cli"),
                 "/usr/local/bin/kiro-cli"):
        if check(path):
            return path
    return None


def staged_env(staging_home, env=None):
    """给 kiro-cli login 用的环境：复制一份，把 HOME 和 XDG_DATA_HOME 指到单独目录。"""
    out = dict(_env(env))
    out["HOME"] = staging_home
    out["XDG_DATA_HOME"] = posixpath.join(staging_home, ".local", "share")
    return out


def staged_db_path(staging_home):
    """单独目录里 kiro-cli 的库文件路径。"""
    return posixpath.join(staging_home, ".local", "share", "kiro-cli", "data.sqlite3")
