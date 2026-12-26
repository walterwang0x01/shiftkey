"""Windows 的系统模块：路径、kiro-cli 位置、进程、浏览器、文件和权限。

这个模块只在 Windows 上被选中，别的系统上只有测试会调它。
"""
from __future__ import annotations

import base64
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

# CRYPTPROTECT_UI_FORBIDDEN：加密解密时不许弹界面。
_DPAPI_UI_FORBIDDEN = 0x1

# 取进程表的 PowerShell 命令：只取程序名以 kiro-cli 开头的进程，结果自己装进数组，
# 没有结果时自己输出 []。整段不含双引号，也不含任何调用方给的东西。
_PS_LIST = (
    "$ErrorActionPreference='Stop'; "
    "[Console]::OutputEncoding=New-Object System.Text.UTF8Encoding($false); "
    "$p=@(Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'kiro-cli*' "
    "-and $_.ProcessId -ne $PID } | Select-Object ProcessId,Name,CommandLine); "
    "if ($p.Count -eq 0) { '[]' } else { ConvertTo-Json -InputObject $p -Compress }"
)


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


# 关无痕窗口只结束记下的那一个进程号，不按进程名杀整个浏览器。
_CLOSE_TIMEOUT = 15
_PS_STOP = "$ErrorActionPreference='Stop'; Stop-Process -Id %d -Force"


def _spawn_handle(proc):
    """从起出来的进程对象取进程号，返回十进制文字；拿不到就是空串。"""
    pid = proc if isinstance(proc, int) else getattr(proc, "pid", None)
    if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0:
        return str(pid)
    return ""


def close_private_window(handle, runner=None):
    """结束记下的那个浏览器进程号：只动这一个 PID，不按进程名匹配。"""
    if isinstance(handle, bool):
        return FAILED
    if isinstance(handle, int):
        text = str(handle)
    elif isinstance(handle, str):
        text = handle
    else:
        return FAILED
    if not text or not text.isascii() or not text.isdigit():
        return FAILED
    pid = int(text)
    if pid <= 0:
        return FAILED
    args = ["powershell", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
            _PS_STOP % pid]
    try:
        proc = _run(args, runner, _CLOSE_TIMEOUT)
    except Exception:
        return FAILED
    code = getattr(proc, "returncode", None)
    return OK if isinstance(code, int) and not isinstance(code, bool) and code == 0 else FAILED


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
            proc = _spawn([path, flag, url], runner)
        except FileNotFoundError:
            continue
        except Exception:
            return FAILED, ""
        return OK, _spawn_handle(proc)
    return NO_TOOL, ""


def _stdout_text(stdout):
    """stdout 可能是 bytes、str 或 None：bytes 用 utf-8 宽松解码，去掉开头的 BOM。"""
    if stdout is None:
        return ""
    if isinstance(stdout, bytes):
        text = stdout.decode("utf-8", "replace")
    else:
        text = str(stdout)
    if text.startswith("\ufeff"):
        text = text[1:]
    return text


def _split_args(text):
    """按 CommandLineToArgvW 的规则把命令行的后半段拆成参数列表。"""
    args = []
    index = 0
    size = len(text)
    while index < size:
        while index < size and text[index] in (" ", "\t"):
            index += 1
        if index >= size:
            break
        current = []
        quoted = False
        while index < size:
            char = text[index]
            if char == "\\":
                count = 0
                while index < size and text[index] == "\\":
                    count += 1
                    index += 1
                if index < size and text[index] == '"':
                    current.append("\\" * (count // 2))
                    if count % 2:
                        current.append('"')
                    else:
                        quoted = not quoted
                    index += 1
                else:
                    current.append("\\" * count)
                continue
            if char == '"':
                if quoted and index + 1 < size and text[index + 1] == '"':
                    current.append('"')
                    index += 2
                    continue
                quoted = not quoted
                index += 1
                continue
            if char in (" ", "\t") and not quoted:
                break
            current.append(char)
            index += 1
        args.append("".join(current))
    return args


def _split_cmdline(text):
    """把 Windows 命令行拆成 (程序, 参数列表)。程序那一段丢掉不放进参数里。

    程序：开头是双引号就取到下一个双引号（没有结尾引号就取到行尾），否则取到第一个
    空格或制表符；这一段里的反斜杠没有特殊意思。
    """
    rest = text
    if rest.startswith('"'):
        end = rest.find('"', 1)
        if end < 0:
            return rest[1:], []
        program, rest = rest[1:end], rest[end + 1:]
        return program, _split_args(rest)
    cut = len(rest)
    for position, char in enumerate(rest):
        if char in (" ", "\t"):
            cut = position
            break
    return rest[:cut], _split_args(rest[cut:])


def list_processes(runner=None):
    """用 PowerShell 的 Win32_Process 取 kiro-cli 进程表。"""
    args = ["powershell", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _PS_LIST]
    try:
        proc = _run(args, runner, 5)
    except subprocess.TimeoutExpired:
        return TIMEOUT, [], None
    except Exception:
        return FAILED, [], None
    code = getattr(proc, "returncode", None)
    if not isinstance(code, int) or isinstance(code, bool):
        return FAILED, [], None
    if code != 0:
        return EXIT_CODE, [], code
    try:
        data = json.loads(_stdout_text(getattr(proc, "stdout", None)))
    except ValueError:
        return FAILED, [], None
    if isinstance(data, dict):
        if set(data) == {"value", "Count"} and isinstance(data.get("value"), list):
            items = data["value"]
        else:
            items = [data]
    elif isinstance(data, list):
        items = data
    else:
        return FAILED, [], None
    procs = []
    readable = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        pid = item.get("ProcessId")
        name = item.get("Name")
        if not isinstance(pid, int) or isinstance(pid, bool) or not isinstance(name, str):
            continue
        readable += 1
        short = name[:-4] if name.lower().endswith(".exe") else name
        if not short.lower().startswith("kiro-cli"):
            continue
        line = item.get("CommandLine")
        argv = _split_cmdline(line)[1] if isinstance(line, str) else []
        procs.append((pid, short, argv))
    if procs:
        return OK, procs, None
    if items and not readable:
        return FAILED, [], None
    return OK, [], None


def _key_path(home=None):
    """备份钥匙文件的路径：<home>\\.shiftkey\\backup-key.dpapi。"""
    return ntpath.join(_home(home), ".shiftkey", "backup-key.dpapi")


def backup_key_read(runner=None, env=None, home=None):
    """读 DPAPI 保护的备份钥匙，返回 (64 位小写十六进制或 None, 状态, None)。

    runner、env 用不到，留着是为了和别的系统签名一样；这里不起进程、不碰钥匙串。
    """
    path = _key_path(home)
    try:
        with open(path, "rb") as f:
            blob = f.read()
    except FileNotFoundError:
        return None, NOT_FOUND, None
    except Exception:
        return None, UNAVAILABLE, None
    try:
        raw = _dpapi_unprotect(blob)
    except Exception:
        return None, UNAVAILABLE, None
    try:
        text = raw.decode("ascii")
    except Exception:
        return None, UNAVAILABLE, None
    if len(text) != 64 or any(char not in "0123456789abcdef" for char in text):
        return None, UNAVAILABLE, None
    return text, OK, None


def backup_key_write(key_hex, runner=None, env=None, home=None):
    """用 DPAPI 加密后写进 <home>\\.shiftkey\\backup-key.dpapi，已经有就不覆盖。

    runner、env 用不到，留着是为了和别的系统签名一样；这里不起进程、不碰钥匙串。
    先加密再建目录：加密失败时什么都不留下。
    """
    path = _key_path(home)
    try:
        blob = _dpapi_protect(key_hex.encode("ascii"))
    except Exception:
        return UNAVAILABLE, None
    try:
        os.makedirs(ntpath.dirname(path), exist_ok=True)
    except Exception:
        return UNAVAILABLE, None
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                     0o600)
    except FileExistsError:
        return (EXISTS, None) if os.path.isfile(path) else (UNAVAILABLE, None)
    except Exception:
        return UNAVAILABLE, None
    try:
        try:
            if os.write(fd, blob) != len(blob):
                raise OSError("short write")
        finally:
            os.close(fd)
    except Exception:
        try:
            os.remove(path)
        except Exception:
            pass
        return UNAVAILABLE, None
    return OK, None


# 弹 Toast 用 PowerShell 自己的 AppUserModelID（没在真机核实）。
_NOTIFY_AUMID = "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe"

# 脚本的固定部分：不含双引号，标题和正文只以 base64 出现在后面拼的两段里。
_PS_TOAST_HEAD = (
    "$ErrorActionPreference='Stop'; "
    "[void][Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
    "ContentType=WindowsRuntime]; "
    "[void][Windows.UI.Notifications.ToastNotification, Windows.UI.Notifications, "
    "ContentType=WindowsRuntime]; "
    "[void][Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, "
    "ContentType=WindowsRuntime]; "
)
_PS_TOAST_TAIL = (
    "$d=New-Object Windows.Data.Xml.Dom.XmlDocument; "
    "$d.LoadXml('<toast><visual><binding template=''ToastGeneric''><text/><text/></binding>"
    "</visual></toast>'); "
    "$n=$d.GetElementsByTagName('text'); "
    "[void]$n.Item(0).AppendChild($d.CreateTextNode($t)); "
    "[void]$n.Item(1).AppendChild($d.CreateTextNode($x)); "
    "$s=[Windows.UI.Notifications.ToastNotification]::new($d); "
    "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('"
    + _NOTIFY_AUMID + "').Show($s)"
)
_PS_DECODE = "[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('%s'))"


def _b64(text):
    """把文字转成 base64（UTF-8；编不了的字符换成问号）。"""
    return base64.b64encode(text.encode("utf-8", "replace")).decode("ascii")


def _toast_script(title, text):
    """拼出弹 Toast 的 PowerShell 脚本；标题和正文只以 base64 出现。"""
    return (_PS_TOAST_HEAD + "$t=" + _PS_DECODE % _b64(title) + "; $x="
            + _PS_DECODE % _b64(text) + "; " + _PS_TOAST_TAIL)


def notify_send(title, text, runner=None, env=None, which=None):
    """用 PowerShell 弹一条 Toast 通知，返回状态码。

    env 用不到（脚本不读环境变量），留着是为了和别的系统签名一样。失败只返回状态。
    """
    find = shutil.which if which is None else which
    ps = find("powershell") or find("pwsh")
    if not ps:
        return NO_TOOL
    try:
        script = _toast_script(title, text)
        args = [ps, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script]
        res = _run(args, runner, 10)
    except subprocess.TimeoutExpired:
        return TIMEOUT
    except FileNotFoundError:
        return NO_TOOL
    except Exception:
        return FAILED
    code = getattr(res, "returncode", None)
    if isinstance(code, int) and not isinstance(code, bool) and code == 0:
        return OK
    return FAILED


def _dpapi_call(ct, protect, data):
    """调 crypt32 的 CryptProtectData 或 CryptUnprotectData。

    ct 是 ctypes 模块，由调用方在函数里 import 后传进来，这个帮手自己不 import。
    """
    try:
        crypt32 = ct.windll.crypt32
        kernel32 = ct.windll.kernel32
    except AttributeError:
        raise OSError("DPAPI unavailable") from None

    class _Blob(ct.Structure):
        _fields_ = [("cbData", ct.c_ulong), ("pbData", ct.POINTER(ct.c_ubyte))]

    buf = (ct.c_ubyte * len(data)).from_buffer_copy(data)
    src = _Blob(len(data), ct.cast(buf, ct.POINTER(ct.c_ubyte)))
    out = _Blob()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    if not fn(ct.byref(src), None, None, None, None, _DPAPI_UI_FORBIDDEN, ct.byref(out)):
        raise OSError("DPAPI call failed")
    try:
        return ct.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def _dpapi_protect(data):
    """用当前用户的 DPAPI 加密一段字节。失败抛 OSError，异常文字里不带数据。"""
    import ctypes
    return _dpapi_call(ctypes, True, data)


def _dpapi_unprotect(blob):
    """用当前用户的 DPAPI 解密一段字节。失败抛 OSError，异常文字里不带数据。"""
    import ctypes
    return _dpapi_call(ctypes, False, blob)


def protect_secret(raw):
    """用当前用户的 DPAPI 加密一段字节（号池设备令牌等落盘用）。失败抛 OSError。"""
    return _dpapi_protect(raw)


def unprotect_secret(blob):
    """用当前用户的 DPAPI 解密一段字节。失败抛 OSError。"""
    return _dpapi_unprotect(blob)
