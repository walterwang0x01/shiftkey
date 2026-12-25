"""Mac 的系统模块（os-contract 阶段 A）：kiro-cli 的数据目录、库文件、程序位置。

这里只有约定 4.1 的三个函数和常量；备份钥匙、通知、看进程、开浏览器、选区域、
文件替换这些留给 B1b。模块里没有给人看的字，函数只返回路径或 None。
"""
from __future__ import annotations

import os
import posixpath
import shutil
import subprocess

PLATFORM = "darwin"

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
    """起一个程序并等它结束：runner 给了就交给它，没给就真起。（B1b 才会用到）"""
    if runner is not None:
        return runner(args, timeout)
    return subprocess.run(args, capture_output=True, timeout=timeout)


def kiro_data_dir(env=None, home=None):
    """kiro-cli 在这个系统上的数据目录。env 用不上，留着是为了和别的系统一个样。"""
    home = home if home is not None else os.path.expanduser("~")
    return posixpath.join(home, "Library", "Application Support", "kiro-cli")


def kiro_db_path(env=None, home=None):
    """kiro-cli 的库文件：数据目录下的 data.sqlite3。"""
    return posixpath.join(kiro_data_dir(env, home), "data.sqlite3")


def _is_exec(path):
    """是不是一个能执行的文件。"""
    return os.path.isfile(path) and os.access(path, os.X_OK)


def find_kiro_cli(env=None, home=None, which=None, isfile=None):
    """找 kiro-cli：先看 PATH，再按固定的候选位置挨个看；哪里都没有返回 None。"""
    home = home if home is not None else os.path.expanduser("~")
    which = which if which is not None else shutil.which
    isfile = isfile if isfile is not None else _is_exec
    found = which("kiro-cli")
    if found:
        return found
    for path in (posixpath.join(home, ".local", "bin", "kiro-cli"),
                 "/usr/local/bin/kiro-cli",
                 "/opt/homebrew/bin/kiro-cli"):
        if isfile(path):
            return path
    return None


def staged_env(staging_home, env=None):
    """给 kiro-cli login 用的环境：复制一份，把 HOME 指到单独目录（不改传进来的）。"""
    out = dict(os.environ if env is None else env)
    out["HOME"] = staging_home
    return out


def staged_db_path(staging_home):
    """单独目录里 kiro-cli 的库文件。"""
    return posixpath.join(staging_home, "Library", "Application Support", "kiro-cli",
                          "data.sqlite3")


SECURITY = "/usr/bin/security"
KEY_SERVICE = "shiftkey-backup-key"
KEY_ACCOUNT = "shiftkey"


def backup_key_read(runner=None, env=None, home=None):
    """读备份加密钥匙：(64 位小写十六进制或 None, 状态, 退出码或 None)。"""
    try:
        p = _run([SECURITY, "find-generic-password", "-s", KEY_SERVICE,
                  "-a", KEY_ACCOUNT, "-w"], runner, 20)
    except Exception:
        return None, UNAVAILABLE, None
    code = getattr(p, "returncode", None)
    if code == 44:                      # 钥匙串里没有这条
        return None, NOT_FOUND, 44
    if code != 0:
        return None, UNAVAILABLE, code
    out = getattr(p, "stdout", b"") or b""
    if isinstance(out, str):
        out = out.encode("utf-8", "surrogateescape")
    text = out.decode("ascii", "ignore").strip()
    if not text:
        return None, UNAVAILABLE, 0
    return text, OK, 0


def backup_key_write(key_hex, runner=None, env=None, home=None):
    """把备份加密钥匙写进钥匙串：(状态, 退出码或 None)。不带 -U：已经有了就不覆盖。"""
    try:
        p = _run([SECURITY, "add-generic-password", "-s", KEY_SERVICE,
                  "-a", KEY_ACCOUNT, "-w", key_hex], runner, 20)
    except Exception:
        return UNAVAILABLE, None
    code = getattr(p, "returncode", None)
    if code == 0:
        return OK, 0
    if code == 45:                      # 已经有了
        return EXISTS, 45
    return UNAVAILABLE, code


# 钥匙串里旧副本的账户标签，沿用旧值 kiro-switch（改了标签，写回时会多出一条同服务名的记录）
LEGACY_ACCOUNT = "kiro-switch"


def login_secret_read(service, kv_rows=None, runner=None):
    """读一条登录令牌的原始字节：(raw bytes, 状态)。不 strip。

    库里 auth_kv 的行给了（非空）就以库为准：现行 kiro-cli 只把刷新后的令牌写回
    data.sqlite3，钥匙串旧副本（acct=NULL 或 kiro-switch）可能停在几周前、已经过期，
    而且不带 -a 的 find 与带 -a 的写本来就不是同一条记录。只有没给行（None 或空）
    时才回退去读钥匙串旧副本。
    """
    if kv_rows:
        for row in kv_rows:
            if len(row) != 2 or row[0] != service:
                continue
            try:
                raw = bytes.fromhex(row[1])
            except (ValueError, TypeError):
                return b"", NOT_FOUND
            return (raw, OK) if raw else (b"", NOT_FOUND)
        return b"", NOT_FOUND
    try:
        p = _run([SECURITY, "find-generic-password", "-s", service, "-w"], runner, 20)
    except Exception:
        return b"", UNAVAILABLE
    code = getattr(p, "returncode", None)
    if code == 0:
        out = getattr(p, "stdout", b"") or b""
        if isinstance(out, str):
            out = out.encode("utf-8", "surrogateescape")
        return out, OK
    if code == 44:
        return b"", NOT_FOUND
    return b"", UNAVAILABLE


def legacy_copy_write(service, raw, runner=None):
    """把原始字节写回钥匙串里的旧副本：OK 或 FAILED。raw 为空不写。"""
    if not raw:
        return FAILED
    try:
        p = _run([SECURITY, "add-generic-password", "-s", service,
                  "-a", LEGACY_ACCOUNT, "-U", "-X", raw.hex()], runner, 20)
    except Exception:
        return FAILED
    return OK if getattr(p, "returncode", None) == 0 else FAILED


PGREP = "/usr/bin/pgrep"

# shortcut: 这个判断在 os_mac 和 process_check 各有一份，等 Linux、Windows 的口径定了再合并
CHAT_NAMES = ("kiro-cli", "kiro-cli-chat")


def _is_chat_program(program):
    """行首那一段是不是终端里用的 kiro-cli 聊天程序。

    要么就是 kiro-cli / kiro-cli-chat，要么是以 / 开头、以 /kiro-cli（或
    /kiro-cli-chat）结尾的路径；路径里的空格不影响判断。
    """
    if program in CHAT_NAMES:
        return True
    if not program.startswith("/"):
        return False
    return any(program.endswith("/" + name) for name in CHAT_NAMES)


def _split(line):
    """pgrep 的一行「PID 命令行」拆成 (程序, 参数列表)。

    程序是行首那一段：一路吃到第一个「空格后面紧跟 / 或 -」的地方为止，路径里
    可以有别的空格（/Applications/Kiro CLI.app/...）；没有这种空格就吃到行尾。
    程序后面必是空格或行尾，再往后按空白拆成参数。
    """
    text = str(line).strip()
    start = text.find(" ")
    if start < 0:
        return "", []
    rest = text[start + 1:]
    end = len(rest)          # 没有空格：整行都是程序
    for i, char in enumerate(rest):
        if char != " ":
            continue
        if i + 1 < len(rest) and rest[i + 1] in ("/", "-"):
            # 空格后面紧跟 / 或 -：程序到此为止，后面是参数
            end = i
            break
        if _is_chat_program(rest[:i]):
            # 前面这一段已经是认得的聊天程序，空格后面是参数
            end = i
            break
    return rest[:end], rest[end:].split()


def list_processes(runner=None):
    """看进程表：(状态, [(pid, 程序, 参数)], 退出码或 None)。看不到时是空列表。"""
    try:
        p = _run([PGREP, "-lf", "kiro-cli"], runner, 5)
    except subprocess.TimeoutExpired:
        return TIMEOUT, [], None
    except Exception:
        return FAILED, [], None
    code = getattr(p, "returncode", None)
    if code == 1:                       # 一个都没有
        return OK, [], None
    if code != 0:
        return EXIT_CODE, [], code
    out = getattr(p, "stdout", b"") or b""
    if isinstance(out, (bytes, bytearray)):
        out = bytes(out).decode("utf-8", "replace")
    procs = []
    for line in str(out).splitlines():
        line = line.strip()
        if not line:
            continue
        head = line.split(None, 1)[0]
        if not head.isdigit():          # 读不懂的行跳过，不猜
            continue
        name, args = _split(line)
        procs.append((int(head), name, args))
    return OK, procs, None


def notify_send(title, text, runner=None, env=None, which=None):
    """弹一条系统通知：OK、FAILED 或 TIMEOUT。标题和正文都当独立参数传，不拼进脚本。"""
    try:
        p = _run(["osascript", "-e", "on run argv", "-e",
                  "display notification (item 1 of argv) with title (item 2 of argv)",
                  "-e", "end run", text, title], runner, 10)
    except subprocess.TimeoutExpired:
        return TIMEOUT
    except Exception:
        return FAILED
    return OK if getattr(p, "returncode", None) == 0 else FAILED


OSASCRIPT = "/usr/bin/osascript"

# 新开一个无痕窗口打开网址，返回窗口号。开出来的不是无痕窗口就关掉并报错。
OPEN_SCRIPT = """\
on run argv
    set theUrl to item 1 of argv
    tell application "Google Chrome"
        set w to make new window with properties {mode:"incognito"}
        if mode of w is not "incognito" then
            close w
            error "shiftkey: not incognito"
        end if
        set URL of active tab of w to theUrl
        activate
        return id of w
    end tell
end run
"""

# 只关我们开的那个无痕窗口；Chrome 没开着就什么都不做（不会为了关窗口把它启动起来）
CLOSE_SCRIPT = """\
on run argv
    set wid to (item 1 of argv) as integer
    if application "Google Chrome" is running then
        tell application "Google Chrome"
            repeat with w in (every window whose id is wid)
                if mode of w is "incognito" then close w
            end repeat
        end tell
    end if
end run
"""


def open_private_window(url, runner=None, env=None, which=None, isfile=None):
    """开一个无痕窗口打开网址：(状态, 窗口号)。窗口号拿不到时是空串。"""
    try:
        p = _run([OSASCRIPT, "-e", OPEN_SCRIPT, url], runner, 90)
    except subprocess.TimeoutExpired:
        return TIMEOUT, ""
    except Exception:
        return FAILED, ""
    if getattr(p, "returncode", None) != 0:
        return FAILED, ""
    out = getattr(p, "stdout", "") or ""
    if isinstance(out, (bytes, bytearray)):
        out = bytes(out).decode("utf-8", "ignore")
    text = str(out).strip()
    return OK, text if text.isdigit() else ""


def close_private_window(handle, runner=None):
    """关掉开出来的无痕窗口：OK 或 FAILED。handle 不是纯数字就不起进程。"""
    if not str(handle).isdigit():
        return FAILED
    try:
        p = _run([OSASCRIPT, "-e", CLOSE_SCRIPT, handle], runner, 15)
    except Exception:
        return FAILED
    return OK if getattr(p, "returncode", None) == 0 else FAILED


def profile_select_mode():
    """选区域用哪种办法：Mac 在伪终端里接受 kiro-cli 的默认项。"""
    return PICK_PTY


def replace_file(src, dst, sleep=None):
    """把 src 换到 dst：只试一次，失败直接抛（Mac 上没人占着文件，重试没用）。"""
    os.replace(src, dst)


def chmod_private(path, mode):
    """把权限改成 mode；改不了就算了，永不抛。"""
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def mode_check_applies():
    """诊断里「检查文件权限位」这件事在这个系统上有没有意义。"""
    return True
