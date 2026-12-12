"""Windows 的系统模块：路径、kiro-cli 位置、进程、浏览器、文件和权限。

这个模块只在 Windows 上被选中，别的系统上只有测试会调它。
"""
from __future__ import annotations

import json
import ntpath
import os
import shutil
import subprocess
import time

PLATFORM = "win32"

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

# 后台没有控制台时起 PowerShell 不闪窗口。Mac 上的 subprocess 没有这个属性，
# 所以不能写 subprocess.CREATE_NO_WINDOW。没在真机核实。
_CREATE_NO_WINDOW = 0x08000000

# 换文件最多试几次、每次之间睡多久（Windows 上文件常被别的进程占着）。
_REPLACE_TRIES = 5
_REPLACE_NAP = 0.05

# 加账号时要把这几个环境变量指到单独目录；Windows 的环境变量名不分大小写。
_STAGED_ENV_KEYS = ("HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA")


def _run(args, runner, timeout):
    """等进程结束。runner 给了就只调它，不起真进程。"""
    if runner is not None:
        return runner(args, timeout)
    return subprocess.run(args, capture_output=True, timeout=timeout,
                          stdin=subprocess.DEVNULL, creationflags=_CREATE_NO_WINDOW)


def _spawn(args, runner):
    """起进程但不等它结束（开浏览器用）。runner 给了就只调它。"""
    if runner is not None:
        return runner(args, 0)
    return subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)


def _env(env):
    """env 是 None 就用 os.environ，不拷贝也不改。"""
    return os.environ if env is None else env


def _getenv(source, name):
    """读一个环境变量，名字不分大小写。

    Windows 上 dict(os.environ) 的键全是大写（PROGRAMFILES），只精确取会找不到
    ProgramFiles；这里先精确取，取不到再按大写比一遍。
    """
    value = source.get(name)
    if value is not None:
        return value
    upper = name.upper()
    for key in source:
        if key.upper() == upper:
            return source[key]
    return None


def _home(home):
    """home 是 None 就用当前用户的主目录。"""
    return os.path.expanduser("~") if home is None else home


def _is_file(path):
    """Windows 上只检查是文件，不检查能不能执行。"""
    return os.path.isfile(path)


def kiro_data_dir(env=None, home=None):
    """kiro-cli 的数据目录：%LOCALAPPDATA%\\kiro-cli，没设时在用户目录下。"""
    base = _getenv(_env(env), "LOCALAPPDATA")
    if base:
        return ntpath.join(base, "kiro-cli")
    return ntpath.join(_home(home), "AppData", "Local", "kiro-cli")


def kiro_db_path(env=None, home=None):
    """kiro-cli 的库文件路径：数据目录下的 data.sqlite3。"""
    return ntpath.join(kiro_data_dir(env=env, home=home), "data.sqlite3")


def find_kiro_cli(env=None, home=None, which=None, isfile=None):
    """先问 which，再按固定顺序看候选位置；哪里都没有返回 None。

    home 这个参数用不到，留着是为了和别的系统签名一样。
    """
    find = shutil.which if which is None else which
    exists = _is_file if isfile is None else isfile
    found = find("kiro-cli")
    if found:
        return found
    base = _getenv(_env(env), "LOCALAPPDATA")
    if base:
        candidate = ntpath.join(base, "Kiro-Cli", "kiro-cli.exe")
        if exists(candidate):
            return candidate
    candidate = r"C:\Program Files\Kiro-Cli\kiro-cli.exe"
    if exists(candidate):
        return candidate
    return None


def staged_env(staging_home, env=None):
    """给 kiro-cli login 用的环境：复制一份，把四个键指到单独目录。"""
    out = dict(_env(env))
    for key in [k for k in out if k.upper() in _STAGED_ENV_KEYS]:
        del out[key]
    out["HOME"] = staging_home
    out["USERPROFILE"] = staging_home
    out["LOCALAPPDATA"] = ntpath.join(staging_home, "AppData", "Local")
    out["APPDATA"] = ntpath.join(staging_home, "AppData", "Roaming")
    return out


def staged_db_path(staging_home):
    """单独目录里 kiro-cli 的库文件路径。"""
    return ntpath.join(staging_home, "AppData", "Local", "kiro-cli", "data.sqlite3")


def login_secret_read(service, kv_rows=None, runner=None):
    """从库里读出的 auth_kv 行里找登录令牌，不起进程。"""
    if not kv_rows:
        return b"", NOT_FOUND
    for row in kv_rows:
        try:
            key, text = row
        except (TypeError, ValueError):
            continue
        if key != service:
            continue
        try:
            raw = bytes.fromhex(text)
        except (TypeError, ValueError):
            return b"", NOT_FOUND
        if not raw:
            return b"", NOT_FOUND
        return raw, OK
    return b"", NOT_FOUND


def legacy_copy_write(service, raw, runner=None):
    """Windows 上没有旧的钥匙副本要写：什么都不做。"""
    return OK


def replace_file(src, dst, sleep=None):
    """用 os.replace 换文件；被占着时等一会儿再试，最多 5 次。"""
    nap = time.sleep if sleep is None else sleep
    for attempt in range(_REPLACE_TRIES):
        try:
            os.replace(src, dst)
            return None
        except PermissionError:
            if attempt == _REPLACE_TRIES - 1:
                raise
            nap(_REPLACE_NAP)


def chmod_private(path, mode):
    """Windows 上不改权限位：内容靠 DPAPI 保护。"""
    return None


def mode_check_applies():
    """诊断里「检查文件权限位」在 Windows 上没有意义。"""
    return False


def close_private_window(handle, runner=None):
    """Windows 上开出去的浏览器窗口不归我们管，关不了。"""
    return UNSUPPORTED


def profile_select_mode():
    """Windows 上选区域的办法是直接写 state 表。"""
    return PICK_STATE


def open_private_window(url, runner=None, env=None, which=None, isfile=None):
    """按 Chrome、Edge 的顺序找浏览器，开一个无痕窗口。

    which 在 Windows 这里用不到（浏览器按固定路径找），留着是为了和别的系统签名一样。
    """
    exists = _is_file if isfile is None else isfile
    source = _env(env)
    roots = []
    for name in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = _getenv(source, name)
        if base:
            roots.append(base)
    candidates = []
    for base in roots:
        candidates.append((ntpath.join(base, "Google", "Chrome", "Application", "chrome.exe"),
                           "--incognito"))
    for base in roots:
        candidates.append((ntpath.join(base, "Microsoft", "Edge", "Application", "msedge.exe"),
                           "--inprivate"))
    for path, flag in candidates:
        if not exists(path):
            continue
        try:
            _spawn([path, flag, url], runner)
        except FileNotFoundError:
            return NO_TOOL, ""
        except Exception:
            return FAILED, ""
        return OK, ""
    return NO_TOOL, ""


def list_processes(runner=None):
    """看 kiro-cli 进程（D2 之前的占位）。"""
    try:
        _run(["powershell"], runner, 5)
    except subprocess.TimeoutExpired:
        return TIMEOUT, [], None
    except Exception:
        return FAILED, [], None
    return FAILED, [], None


def backup_key_read(runner=None, env=None, home=None):
    """读备份钥匙（D2 之前的占位：Windows 上还没做）。"""
    return None, UNSUPPORTED, None


def backup_key_write(key_hex, runner=None, env=None, home=None):
    """写备份钥匙（D2 之前的占位：Windows 上还没做）。"""
    return UNSUPPORTED, None


def notify_send(title, text, runner=None, env=None, which=None):
    """弹系统通知（D2 之前的占位：Windows 上还没做）。"""
    return NO_TOOL


def _dpapi_protect(data):
    """用 DPAPI 加密（D2 之前的占位）。"""
    raise NotImplementedError("D2")


def _dpapi_unprotect(blob):
    """用 DPAPI 解密（D2 之前的占位）。"""
    raise NotImplementedError("D2")
