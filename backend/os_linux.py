"""Linux 上的系统模块：路径、kiro-cli 位置、备份钥匙、通知、进程、文件。

这个模块只在 Linux 上被选中，别的系统上只有测试会调它。
"""
from __future__ import annotations

import os
import posixpath
import secrets
import shutil
import stat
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


def _secret_service(op, value=None):
    """碰 secretstorage 的唯一入口：op 是 "get" 就读，是 "set" 就写。

    读的时候不建钥匙环：用 Collection(conn) 拿默认钥匙环，没有就返回 None
    （backup_key_read 因此是 NOT_FOUND）。写的时候才建钥匙环：用
    get_default_collection(conn)，它没有默认钥匙环时会新建一个。
    没有 secretstorage 抛 ImportError；连不上桌面会话的 D-Bus 抛
    ConnectionError；钥匙环锁着、解不开抛 RuntimeError。
    """
    import secretstorage

    attrs = {"service": "shiftkey-backup-key", "account": "shiftkey"}
    not_available = secretstorage.exceptions.SecretServiceNotAvailableException
    missing = secretstorage.exceptions.ItemNotFoundException
    try:
        conn = secretstorage.dbus_init()
    except not_available:
        raise ConnectionError("secret service not available")
    try:
        try:
            if op == "get":
                # 读不建：Collection() 没有默认集合时抛 ItemNotFoundException，
                # get_default_collection() 会新建一个并弹框。
                try:
                    collection = secretstorage.Collection(conn)
                except missing:
                    return None
            else:
                # 写才建：没有默认钥匙环就建一个，这是要的。
                collection = secretstorage.get_default_collection(conn)
        except not_available:
            raise ConnectionError("secret service not available")
        if collection.is_locked():
            # Kiro 已定：解锁一次。桌面上会弹解锁框，用户一直不点就一直等。
            collection.unlock()
            if collection.is_locked():
                raise RuntimeError("keyring locked")
        if op == "get":
            items = list(collection.search_items(attrs))
            if not items:
                return None
            return items[0].get_secret().decode("ascii")
        if op == "set":
            collection.create_item("ShiftKey backup key", attrs,
                                   value.encode("ascii"), replace=False)
            return None
        raise ValueError("bad op")
    finally:
        conn.close()


def key_file_path(home=None):
    """本机密钥文件的路径：<home>/.shiftkey/backup-key.hex（默认不存在）。"""
    return posixpath.join(_home(home), ".shiftkey", "backup-key.hex")


def _file_key_read(home):
    """读本机密钥文件。文件不存在返回 None；存在但权限宽了、不是普通文件、内容坏返回 UNAVAILABLE。"""
    path = key_file_path(home)
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    except Exception:
        return (None, UNAVAILABLE, None)
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
        return (None, UNAVAILABLE, None)
    try:
        with open(path, "rb") as f:
            text = f.read(256).decode("ascii").strip()
    except Exception:
        return (None, UNAVAILABLE, None)
    if len(text) != 64 or any(char not in "0123456789abcdef" for char in text):
        return (None, UNAVAILABLE, None)
    return (text, OK, None)


def file_key_create(home=None):
    """建本机密钥文件（O_EXCL、0600、随机 32 字节），已经有就不覆盖。返回 (状态, 路径)。"""
    path = key_file_path(home)
    try:
        os.makedirs(posixpath.dirname(path), mode=0o700, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return (EXISTS, path)
    except Exception:
        return (UNAVAILABLE, path)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(32) + "\n")
    except Exception:
        try:
            os.remove(path)
        except Exception:
            pass
        return (UNAVAILABLE, path)
    return (OK, path)


def key_status(home=None):
    """备份钥匙现在放哪：("keyring" 钥匙环 | "file" 本机文件 | "none" 都没有, 文件权限或 "")。"""
    try:
        _secret_service("get")
        return ("keyring", "")
    except (ImportError, ConnectionError):
        pass
    except Exception:
        return ("keyring", "")
    try:
        mode = oct(stat.S_IMODE(os.lstat(key_file_path(home)).st_mode))[2:]
    except Exception:
        return ("none", "")
    return ("file", mode)


def backup_key_read(runner=None, env=None, home=None):
    """读备份钥匙的十六进制文字。

    没有可用的钥匙环是 NO_KEYRING，钥匙环在但读不出来是 UNAVAILABLE。
    没有钥匙环时，如果用户用 cli.py file-key enable 建过本机密钥文件，就读它。
    """
    # runner、env 在 Linux 上用不到，留着是为了和别的系统签名一样
    try:
        key = _secret_service("get")
    except (ImportError, ConnectionError):
        return _file_key_read(home) or (None, NO_KEYRING, None)
    except Exception:
        return (None, UNAVAILABLE, None)
    if key is None:
        return (None, NOT_FOUND, None)
    if not isinstance(key, str) or not key:
        return (None, UNAVAILABLE, None)
    return (key, OK, None)


def backup_key_write(key_hex, runner=None, env=None, home=None):
    """写备份钥匙；已经有了就不覆盖。

    没有钥匙环时绝不返回 OK（约定第 4.3 节）。
    """
    # runner、env、home 在 Linux 上用不到，留着是为了和别的系统签名一样
    try:
        have = _secret_service("get")
    except (ImportError, ConnectionError):
        return (NO_KEYRING, None)
    except Exception:
        return (UNAVAILABLE, None)
    if have is not None:
        return (EXISTS, None)
    try:
        _secret_service("set", key_hex)
    except (ImportError, ConnectionError):
        return (NO_KEYRING, None)
    except Exception:
        return (UNAVAILABLE, None)
    return (OK, None)


def login_secret_read(service, kv_rows=None, runner=None):
    """从库里读出的行里找登录令牌，原样返回字节，不 strip。

    Linux 上登录只存在 data.sqlite3 的 auth_kv 表里，不起进程。
    """
    # runner 在 Linux 上用不到，留着是为了和别的系统签名一样
    if kv_rows is None:
        return (b"", NOT_FOUND)
    for row in kv_rows:
        if len(row) != 2:
            continue
        key, text = row
        if key != service:
            continue
        try:
            raw = bytes.fromhex(text)
        except (ValueError, TypeError):
            return (b"", NOT_FOUND)
        if not raw:
            return (b"", NOT_FOUND)
        return (raw, OK)
    return (b"", NOT_FOUND)


def legacy_copy_write(service, raw, runner=None):
    """Linux 上没有旧副本要写：什么都不做，直接算成功。"""
    # 不起进程，runner 用不到，留着是为了和别的系统签名一样
    return OK


def notify_send(title, text, runner=None, env=None, which=None):
    """弹一条桌面通知：没有 notify-send 就是 NO_TOOL。"""
    # env 用不到，留着是为了和别的系统签名一样
    find = shutil.which if which is None else which
    if not find("notify-send"):
        return NO_TOOL
    # shortcut: 正文以 - 开头时 notify-send 会当成选项；B 线传的标题是固定的，
    # 正文不以 - 开头，所以不加 --；要加就同时改约定第 4.5 节
    try:
        proc = _run(["notify-send", title, text], runner, 10)
    except subprocess.TimeoutExpired:
        return TIMEOUT
    except FileNotFoundError:
        return NO_TOOL
    except Exception:
        return FAILED
    if getattr(proc, "returncode", None) == 0:
        return OK
    return FAILED


def open_private_window(url, runner=None, env=None, which=None, isfile=None):
    """用无痕窗口打开网址；没有桌面、没有浏览器都是 NO_TOOL。"""
    # isfile 用不到，留着是为了和别的系统签名一样
    source = os.environ if env is None else env
    if not source.get("DISPLAY") and not source.get("WAYLAND_DISPLAY"):
        return (NO_TOOL, "")
    find = shutil.which if which is None else which
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        exe = find(name)
        if not exe:
            continue
        try:
            _spawn([exe, "--incognito", url], runner)
        except FileNotFoundError:
            return (NO_TOOL, "")
        except Exception:
            return (FAILED, "")
        return (OK, "")
    return (NO_TOOL, "")


def close_private_window(handle, runner=None):
    """Linux 上开完就不管：没有窗口句柄可关，返回 UNSUPPORTED。"""
    # 不起进程，runner 用不到，留着是为了和别的系统签名一样
    return UNSUPPORTED


def profile_select_mode():
    """Linux 上用写状态文件的办法选账号：TUI 读它。"""
    return PICK_STATE


def list_processes(runner=None):
    """用 pgrep -af 看 kiro-cli 的进程，返回 (kind, 进程表, code)。

    进程表每项是 (pid, 程序名, [参数])；一行拆不出 pid 和程序就跳过，
    全部跳过当作看不到（FAILED）。
    """
    try:
        proc = _run(["pgrep", "-af", "kiro-cli"], runner, 5)
    except subprocess.TimeoutExpired:
        return (TIMEOUT, [], None)
    except Exception:
        return (FAILED, [], None)
    code = getattr(proc, "returncode", None)
    if not isinstance(code, int):
        return (FAILED, [], None)
    if code == 1:
        return (OK, [], None)
    if code != 0:
        return (EXIT_CODE, [], code)
    text = getattr(proc, "stdout", None)
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    elif text is None:
        text = ""
    else:
        text = str(text)
    procs = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        if not (parts[0].isascii() and parts[0].isdigit()):
            continue
        procs.append((int(parts[0]), posixpath.basename(parts[1]), parts[2:]))
    if not procs:
        return (FAILED, [], None)
    return (OK, procs, None)


def replace_file(src, dst, sleep=None):
    """替换文件：只试一次，失败就抛。"""
    # sleep 用不到（Linux 上不需要重试），留着是为了和别的系统签名一样
    os.replace(src, dst)


def chmod_private(path, mode):
    """改权限位；改不了就算了，不抛。"""
    try:
        os.chmod(path, mode)
    except Exception:
        pass


def mode_check_applies():
    """诊断里「检查文件权限位」在 Linux 上有意义。"""
    return True
