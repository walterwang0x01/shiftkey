"""Export a kiro-cli login as a ShiftKey export file (.skex).

Run this on a computer that has kiro-cli but no Kiro Crew and no ShiftKey (macOS,
Linux or Windows), then copy the .skex file to the Mac that runs ShiftKey and
use Import there.

The script does not change kiro-cli's data itself, but "kiro-cli whoami" may
refresh the login.

这个脚本自己不改 kiro-cli 的数据，但 kiro-cli whoami 可能刷新登录。

This file is meant to be copied on its own: it imports nothing from ShiftKey's
backend, only the standard library and (inside functions) cryptography.
"""
from __future__ import annotations

import argparse
import base64
import getpass
import json
import ntpath
import os
import posixpath
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import time
from urllib.parse import quote

# 依赖只有 cryptography，版本写死。测试守着它和 ShiftKey 后台的格式一致。
# shortcut: 留在 48.0.1，因为 Intel Mac 需要 universal2 轮子，更新的 49/50/51 在
# macOS 上只有 arm64 轮子；有了带 universal2 轮子的修复版本，或者不再支持 Intel
# Mac 时再升。48.0.1 的三个已知漏洞（GHSA-m2h6 / GHSA-jwv3 / GHSA-g6cj）都在
# X.509、PKCS7 上，这个脚本只用 Scrypt 和 AESGCM，碰不到。
PINNED_CRYPTOGRAPHY = "48.0.1"

# 和 ShiftKey 后台（backend/export_import.py、backend/account_store.py）一样的格式。
MAGIC = b"SHIFTKEY1\n"
KDF_N = 2 ** 15
KDF_R = 8
KDF_P = 1
KEY_BYTES = 32
SALT_BYTES = 16
NONCE_BYTES = 12
EXPORT_SUFFIX = ".skex"
HEADER_CIPHER = "AES-256-GCM"
HEADER_KDF = "scrypt"

PROFILE_KEY = "api.codewhisperer.profile"
STATE_KEYS = [
    "auth.idc.region",
    "auth.idc.start-url",
    PROFILE_KEY,
    "desktop.auth-watcher.logged-in",
]

SERVICE_TOKEN = "kirocli:odic:token"
SERVICE_DEVREG = "kirocli:odic:device-registration"

FILES = ("token.hex", "devreg.hex", "auth_kv.tsv", "state.tsv", "whoami.json")

NAME_RE = re.compile(r"^(?!\.{1,2}$)[A-Za-z0-9._-]{1,40}$")
_KEY_RE = re.compile(r"^[A-Za-z0-9._:-]{1,120}$")
_HEX_RE = re.compile(r"^[0-9a-fA-F]*$")
_UIN_RE = re.compile(r"arn:aws:[a-z-]+:[a-z0-9-]+:(\d{12}):")
_ARN_REGION_RE = re.compile(r"^arn:aws:codewhisperer:([a-z0-9-]+):\d{12}:profile/[A-Za-z0-9]+$")
_EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")

# kiro-cli 可能装在这些系统目录里（~/.local/bin 另外单独试）。
SYSTEM_CLI_DIRS = ("/usr/local/bin", "/opt/homebrew/bin")
# Linux 上除 ~/.local/bin 之外再试这一个（Windows 用 %LOCALAPPDATA% 和 Program Files）。
LINUX_CLI_DIRS = ("/usr/local/bin",)
# kiro-cli whoami 最长等多久（秒）。
WHOAMI_TIMEOUT = 60

OK = 0
# 名字是历史原因：1.6.0 只认 Mac，这个退出码和消息键现在表示「系统不支持」。
NOT_MACOS = 2
NO_PYTHON = 3
NO_CLI = 4
NOT_LOGGED_IN = 5
NO_TOKEN = 6
NO_REGION = 7
LOGIN_MOVING = 8
BAD_NAME = 9
OUTPUT_FAILED = 10
DB_UNREADABLE = 11
BAD_PASSWORD = 12
BAD_ARGS = 13

MESSAGES = {
    "en": {
        "not_macos": "This script supports macOS, Linux and Windows. Run it on the "
                     "computer that has kiro-cli.",
        "python_too_old": "This needs Python 3.9 or newer. Install it from python.org, or run "
                          "\"brew install python\", then run this script again.",
        "python_too_old_linux": "This needs Python 3.9 or newer. Install it with your system's "
                                "package manager (for example \"sudo apt install python3 "
                                "python3-venv\"), then run this script again.",
        "python_too_old_win32": "This needs Python 3.9 or newer. Install it from python.org "
                                "(tick \"Add python.exe to PATH\"), then run this script again.",
        "need_cryptography": "The \"cryptography\" package ({version}) is not installed. In the "
                             "folder that holds shiftkey_export_login.py, run one of these:",
        "venv_command": "/usr/bin/python3 -m venv ~/shiftkey-export-venv && "
                        "~/shiftkey-export-venv/bin/pip install --only-binary=:all: "
                        "cryptography=={version} && "
                        "~/shiftkey-export-venv/bin/python shiftkey_export_login.py",
        "venv_command_linux": "python3 -m venv ~/shiftkey-export-venv && "
                              "~/shiftkey-export-venv/bin/pip install --only-binary=:all: "
                              "cryptography=={version} && "
                              "~/shiftkey-export-venv/bin/python shiftkey_export_login.py",
        "venv_command_win32": r'python -m venv "%USERPROFILE%\shiftkey-export-venv" && '
                              r'"%USERPROFILE%\shiftkey-export-venv\Scripts\pip" install '
                              r"--only-binary=:all: cryptography=={version} && "
                              r'"%USERPROFILE%\shiftkey-export-venv\Scripts\python" '
                              r"shiftkey_export_login.py",
        "uv_command": "uv run --with cryptography=={version} shiftkey_export_login.py",
        "command_hint": "Run the command in the folder that holds shiftkey_export_login.py. "
                        "--only-binary=:all: makes pip stop with an error instead of compiling "
                        "when there is no ready wheel.",
        "command_hint_linux": "Run the command in the folder that holds shiftkey_export_login.py. "
                              "--only-binary=:all: makes pip stop with an error instead of "
                              "compiling when there is no ready wheel. On Debian and Ubuntu, "
                              "install python3-venv first (sudo apt install python3-venv).",
        "cli_not_found": "Could not find kiro-cli. Looked in: {places}",
        "no_login": "This Mac has no kiro-cli login: {path} does not exist. This needs a kiro-cli "
                    "version that keeps the login in that database; it was not checked which "
                    "version that started.",
        "no_login_other": "This computer has no kiro-cli login: {path} does not exist. This needs "
                          "a kiro-cli version that keeps the login in that database; it was not "
                          "checked which version that started.",
        "no_login_rows": "The kiro-cli database holds no saved login. Sign in with kiro-cli on "
                         "this Mac first.",
        "no_login_rows_other": "The kiro-cli database holds no saved login. Sign in with "
                               "kiro-cli on this computer first.",
        "whoami_failed": "Could not read the login: \"kiro-cli whoami\" failed or printed nothing "
                         "this script could read.",
        "no_token": "This login has no token. Sign in with kiro-cli on that Mac first.",
        "no_token_other": "This login has no token. Sign in with kiro-cli on that computer "
                          "first.",
        "bad_token": "The token in this login has a broken format.",
        "no_region": "Pick a Kiro region on that Mac first: run \"kiro-cli profile\", choose a "
                     "region with the arrow keys and press return, then run this script again.",
        "no_region_other": "Pick a Kiro region on that computer first: run \"kiro-cli profile\", "
                           "choose a region with the arrow keys and press return, then run this "
                           "script again.",
        "login_moving": "The login keeps changing. Quit the programs that use kiro-cli, then run "
                        "this script again.",
        "bad_name": "The account name must be 1 to 40 characters out of A-Z a-z 0-9 . _ - and "
                    "must not start with a dot.",
        "output_failed": "Could not create the export file here: {path}",
        "db_unreadable": "Could not read the kiro-cli database: {path}",
        "password_mismatch": "The two passwords are different. Nothing was written.",
        "password_empty": "The password is empty. Nothing was written.",
        "password_cancelled": "No password entered. Nothing was written.",
        "args_error": "Wrong arguments. {message}",
        "written": "Export file: {path}",
        "account_name": "Account name: {name}",
        "ask_password": "Password for the export file: ",
        "ask_again": "Same password again: ",
    },
    "zh": {
        "not_macos": "这个脚本支持 macOS、Linux 和 Windows，请在装了 kiro-cli 的那台电脑上运行。",
        "python_too_old": "请先装 3.9 以上的 Python（python.org 下载，或者 brew install "
                          "python），再重新运行这个脚本。",
        "python_too_old_linux": "请先装 3.9 以上的 Python（用系统的包管理器，例如 sudo apt "
                                "install python3 python3-venv），再重新运行这个脚本。",
        "python_too_old_win32": "请先装 3.9 以上的 Python（python.org 下载，安装时勾上 Add "
                                "python.exe to PATH），再重新运行这个脚本。",
        "need_cryptography": "没有装 cryptography（{version}）。请在放着 shiftkey_export_login.py "
                             "的文件夹里运行下面两条里的一条：",
        "venv_command": "/usr/bin/python3 -m venv ~/shiftkey-export-venv && "
                        "~/shiftkey-export-venv/bin/pip install --only-binary=:all: "
                        "cryptography=={version} && "
                        "~/shiftkey-export-venv/bin/python shiftkey_export_login.py",
        "venv_command_linux": "python3 -m venv ~/shiftkey-export-venv && "
                              "~/shiftkey-export-venv/bin/pip install --only-binary=:all: "
                              "cryptography=={version} && "
                              "~/shiftkey-export-venv/bin/python shiftkey_export_login.py",
        "venv_command_win32": r'python -m venv "%USERPROFILE%\shiftkey-export-venv" && '
                              r'"%USERPROFILE%\shiftkey-export-venv\Scripts\pip" install '
                              r"--only-binary=:all: cryptography=={version} && "
                              r'"%USERPROFILE%\shiftkey-export-venv\Scripts\python" '
                              r"shiftkey_export_login.py",
        "uv_command": "uv run --with cryptography=={version} shiftkey_export_login.py",
        "command_hint": "在放着 shiftkey_export_login.py 的文件夹里运行。--only-binary=:all: "
                        "的作用是找不到现成的轮子就直接报错，不会退回去编译。",
        "command_hint_linux": "在放着 shiftkey_export_login.py 的文件夹里运行。"
                              "--only-binary=:all: 的作用是找不到现成的轮子就直接报错，"
                              "不会退回去编译。Debian、Ubuntu 要先装 python3-venv"
                              "（sudo apt install python3-venv）。",
        "cli_not_found": "找不到 kiro-cli。找过这些位置：{places}",
        "no_login": "这台 Mac 上没有 kiro-cli 的登录：{path} 不存在。需要 kiro-cli 把登录存在"
                    "数据库里的版本（没有核实从哪个版本起）。",
        "no_login_other": "这台电脑上没有 kiro-cli 的登录：{path} 不存在。需要 kiro-cli 把登录"
                          "存在数据库里的版本（没有核实从哪个版本起）。",
        "no_login_rows": "kiro-cli 的数据库里没有存下来的登录。请先在那台 kiro-cli 里登录。",
        "no_login_rows_other": "kiro-cli 的数据库里没有存下来的登录。请先在那台 kiro-cli 里登录。",
        "whoami_failed": "读不到登录：kiro-cli whoami 失败了，或者输出里没有这个脚本认得的东西。",
        "no_token": "这台登录里没有令牌，请先在那台 kiro-cli 里登录。",
        "no_token_other": "这台登录里没有令牌，请先在那台 kiro-cli 里登录。",
        "bad_token": "这台登录里的令牌格式不对。",
        "no_region": "要先在那台 Mac 上用 kiro-cli 选好 Kiro 区域：运行 kiro-cli profile，"
                     "用方向键选一个区域回车，再运行这个脚本。",
        "no_region_other": "要先在那台电脑上用 kiro-cli 选好 Kiro 区域：运行 kiro-cli profile，"
                           "用方向键选一个区域回车，再运行这个脚本。",
        "login_moving": "登录一直在变。请关掉正在用 kiro-cli 的程序，再运行这个脚本。",
        "bad_name": "账号名要 1 到 40 个字符，只能用 A-Z a-z 0-9 . _ -，而且不能以点开头。",
        "output_failed": "在这个位置建不了导出文件：{path}",
        "db_unreadable": "读不了 kiro-cli 的数据库：{path}",
        "password_mismatch": "两次输入的密码不一样，什么都没有写。",
        "password_empty": "密码是空的，什么都没有写。",
        "password_cancelled": "没有输入密码，什么都没有写。",
        "args_error": "参数不对。{message}",
        "written": "导出文件：{path}",
        "account_name": "账号名：{name}",
        "ask_password": "给导出文件设的密码：",
        "ask_again": "再输一次同样的密码：",
    },
}

LANG_VARS = ("LC_ALL", "LANG")


class _Fail(Exception):
    """要退出并给用户看一句话的失败：带退出码和消息键。"""

    def __init__(self, code, key, **fields):
        Exception.__init__(self, key)
        self.code = code
        self.key = key
        self.fields = fields


class _Usage(Exception):
    """参数不对（不用 argparse 默认的退出码 2，会和「不是 macOS」撞）。"""


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """参数不对就抛出自己的异常，由 main 打印用法、返回 13。"""
        raise _Usage(message)


def language(environ=None):
    """按 LC_ALL、LANG 第一个非空的值选语言：zh 开头用中文，其余用英文。"""
    environ = os.environ if environ is None else environ
    for name in LANG_VARS:
        value = environ.get(name) or ""
        if value:
            return "zh" if value.lower().startswith("zh") else "en"
    return "en"


def text(key, lang=None, **fields):
    """取一条给人看的话，填好占位符。"""
    table = MESSAGES[lang or language()]
    return table[key].format(**fields)


def _say(message, stream=None):
    """打印一行（默认 stdout）。"""
    (stream or sys.stdout).write(message + "\n")
    (stream or sys.stdout).flush()


def _getenv(source, name):
    """按名字取环境变量：先精确取，取不到再不分大小写找（Windows 的名字不分大小写）。"""
    if name in source:
        return source[name]
    wanted = name.upper()
    for key, value in source.items():
        if str(key).upper() == wanted:
            return value
    return None


def _path_module(platform):
    """拼路径用哪个模块：Windows 用 ntpath，Mac 和 Linux 用 posixpath。"""
    return ntpath if platform == "win32" else posixpath


def _message_key(key, platform):
    """按系统选消息键：先试 <键>_<系统>，再试 <键>_other，都没有就用原键。"""
    if platform == "darwin":
        return key
    for candidate in (key + "_" + platform, key + "_other"):
        if candidate in MESSAGES["en"]:
            return candidate
    return key


def check_environment(platform, version_info, has_cryptography, lang=None):
    """先确认系统、Python 版本和依赖，返回 0 表示可以继续，否则返回退出码。"""
    if platform not in ("darwin", "linux", "win32"):
        _say(text("not_macos", lang), sys.stderr)
        return NOT_MACOS
    if tuple(version_info)[:2] < (3, 9):
        _say(text(_message_key("python_too_old", platform), lang), sys.stderr)
        return NO_PYTHON
    if not has_cryptography:
        _say(text("need_cryptography", lang, version=PINNED_CRYPTOGRAPHY), sys.stderr)
        _say(text(_message_key("venv_command", platform), lang,
                  version=PINNED_CRYPTOGRAPHY), sys.stderr)
        _say(text("uv_command", lang, version=PINNED_CRYPTOGRAPHY), sys.stderr)
        _say(text(_message_key("command_hint", platform), lang), sys.stderr)
        return NO_PYTHON
    return OK


def _has_cryptography():
    """能不能 import cryptography（只在函数里 import，模块顶部不碰）。"""
    try:
        import cryptography  # noqa: F401
    except ImportError:
        return False
    return True


def _default_isfile(platform):
    """默认的「这个路径算不算 kiro-cli」：Mac、Linux 要能执行，Windows 只看是不是文件。"""
    if platform == "win32":
        return os.path.isfile

    def isfile(path):
        """是文件而且能执行。"""
        return os.path.isfile(path) and os.access(path, os.X_OK)

    return isfile


def find_kiro_cli(platform=None, env=None, home=None, which=None, isfile=None):
    """找 kiro-cli：先看 PATH，找到就原样返回；再按系统试固定位置。"""
    platform = sys.platform if platform is None else platform
    env = os.environ if env is None else env
    home = os.path.expanduser("~") if home is None else home
    which = shutil.which if which is None else which
    isfile = _default_isfile(platform) if isfile is None else isfile
    found = which("kiro-cli")
    if found:
        return found
    path = _path_module(platform)
    if platform == "win32":
        candidates = []
        local = _getenv(env, "LOCALAPPDATA") or ""
        if local:
            candidates.append(path.join(local, "Kiro-Cli", "kiro-cli.exe"))
        candidates.append(r"C:\Program Files\Kiro-Cli\kiro-cli.exe")
    else:
        candidates = [path.join(home, ".local", "bin", "kiro-cli")]
        for directory in (LINUX_CLI_DIRS if platform == "linux" else SYSTEM_CLI_DIRS):
            candidates.append(path.join(directory, "kiro-cli"))
    for candidate in candidates:
        if isfile(candidate):
            return candidate
    raise _Fail(NO_CLI, "cli_not_found", places=", ".join(candidates))


def data_dir(platform=None, env=None, home=None):
    """kiro-cli 存登录的目录（三个系统各一处）。"""
    platform = sys.platform if platform is None else platform
    env = os.environ if env is None else env
    home = os.path.expanduser("~") if home is None else home
    path = _path_module(platform)
    if platform == "win32":
        base = _getenv(env, "LOCALAPPDATA") or ""
        if base:
            return path.join(base, "kiro-cli")
        return path.join(home, "AppData", "Local", "kiro-cli")
    if platform == "linux":
        base = env.get("XDG_DATA_HOME") or ""
        if base and path.isabs(base):
            return path.join(base, "kiro-cli")
        return path.join(home, ".local", "share", "kiro-cli")
    return path.join(home, "Library", "Application Support", "kiro-cli")


def database_path(platform=None, env=None, home=None):
    """kiro-cli 存登录的数据库位置。"""
    platform = sys.platform if platform is None else platform
    return _path_module(platform).join(data_dir(platform, env, home), "data.sqlite3")


def _db_uri(db_path, platform):
    """sqlite 的只读 URI：Windows 的路径要写成 file:///C:/... 的样子。"""
    if platform == "win32":
        return "file:///" + quote(db_path.replace("\\", "/"), safe="/:") + "?mode=ro"
    return "file:" + quote(db_path) + "?mode=ro"


# shortcut: Kiro Crew 的代码说 kiro-cli 的库是 WAL 模式（kiro_crew/identity_stores.py
# 第 206 到 213 行，是 Crew 的说明，没有实测），SQLite 读的时候可能在它旁边留下
# -wal、-shm 两个辅助文件；kiro-cli 的数据本身不改。
def _read_rows(db_path, platform=None):
    """用只读 URI 读 auth_kv 全部行和 state 里的身份键，返回 ([(key, hex)], [(key, hex)])。

    URI 里用 ?mode=ro：不拷数据库、不写临时文件。
    """
    platform = sys.platform if platform is None else platform
    uri = _db_uri(db_path, platform)
    try:
        con = sqlite3.connect(uri, uri=True)
        try:
            kv_rows = con.execute("SELECT key, hex(value) FROM auth_kv;").fetchall()
            script = ("SELECT key, hex(value) FROM state WHERE key IN ("
                      + ",".join("'" + k + "'" for k in STATE_KEYS) + ");")
            st_rows = con.execute(script).fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        raise _Fail(DB_UNREADABLE, "db_unreadable", path=db_path)
    kv, st = [], []
    for rows, target in ((kv_rows, kv), (st_rows, st)):
        for key, value in rows:
            if key is None:
                continue
            if not _KEY_RE.match(key):
                continue
            if not _HEX_RE.match(value or ""):
                continue
            target.append((key, value))
    return kv, st


def _fingerprint(kv, st):
    """登录那几行的哈希（和 backend/account_store.py 的 login_fingerprint 一样）。"""
    if not kv:
        return ""
    blob = "\n".join("%s=%s" % (k, v) for k, v in sorted(kv) + sorted(st))
    import hashlib
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _whoami(cli_path):
    """跑一次 kiro-cli whoami -f json，只收 stdout，不看退出码。"""
    try:
        done = subprocess.run([cli_path, "whoami", "-f", "json"],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=WHOAMI_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise _Fail(NOT_LOGGED_IN, "whoami_failed")
    except OSError:
        raise _Fail(NOT_LOGGED_IN, "whoami_failed")
    output = (done.stdout or b"").decode("utf-8", "replace")
    if not output.strip() or not parse_whoami(output)["email"]:
        raise _Fail(NOT_LOGGED_IN, "whoami_failed")
    return output


def parse_profile(value):
    """state 里 api.codewhisperer.profile 的值 -> {"arn", "name", "region"}。

    kiro-cli 3.x 存 JSON 对象，更老的只存 ARN；认不出来返回全空。
    """
    text_value = (value or "").strip()
    arn, name = text_value, ""
    try:
        obj = json.loads(text_value)
    except Exception:
        obj = None
    if isinstance(obj, dict):
        arn, name = str(obj.get("arn") or ""), str(obj.get("profile_name") or "")
    elif isinstance(obj, str):
        arn = obj
    hit = _ARN_REGION_RE.match(arn)
    if not hit:
        return {"arn": "", "name": "", "region": ""}
    return {"arn": arn, "name": name, "region": hit.group(1)}


def parse_whoami(output):
    """从 whoami 输出里取字段（首行是 JSON，后面是 Profile / arn 行）。"""
    result = {"email": "", "region": "", "startUrl": "", "accountType": "",
              "profile": "", "arn": "", "uin": "", "kiro_region": ""}
    lines = (output or "").splitlines()
    if not lines:
        return result
    try:
        head = json.loads(lines[0])
        if isinstance(head, dict):
            for key in ("email", "region", "startUrl", "accountType"):
                value = head.get(key)
                if isinstance(value, str):
                    result[key] = value
    except Exception:
        hit = re.search(r'"email"\s*:\s*"([^"]*)"', output or "")
        if hit:
            result["email"] = hit.group(1)
        hit = re.search(r'"region"\s*:\s*"([^"]*)"', output or "")
        if hit:
            result["region"] = hit.group(1)
    for index, line in enumerate(lines):
        stripped = line.strip()
        low = stripped.lower()
        if stripped.startswith("arn:"):
            result["arn"] = stripped
        elif low.startswith("profile:"):
            rest = stripped.split(":", 1)[1].strip()
            if rest:
                result["profile"] = rest
            elif index + 1 < len(lines):
                result["profile"] = lines[index + 1].strip()
    hit = _UIN_RE.search(result["arn"])
    if hit:
        result["uin"] = hit.group(1)
    result["kiro_region"] = parse_profile(result["arn"])["region"]
    return result


def name_from_email(email):
    """从邮箱本地部分生成账号名（和 backend/account_store.py 一样）。"""
    whole = str(email or "")
    local = whole.split("@", 1)[0] if "@" in whole else "account"
    base = re.sub(r"[^A-Za-z0-9._-]", "", local)[:40]
    return base.lstrip(".") or "account"


def _state_text(st, key):
    """state 里某一行的文字值（行里存的是 hex）。"""
    for name, value in st:
        if name == key:
            try:
                return bytes.fromhex(value).decode("utf-8", "replace")
            except ValueError:
                return ""
    return ""


def has_region(st, whoami_text):
    """state 里的 profile 或者 whoami 里的 arn: 行，有一个就说明选过 Kiro 区域。"""
    if parse_profile(_state_text(st, PROFILE_KEY))["arn"]:
        return True
    for line in (whoami_text or "").splitlines():
        if line.strip().startswith("arn:"):
            return True
    return False


def read_login(cli_path, platform=None):
    """读登录：指纹、whoami、再读一遍，两次指纹要一样。返回 {kv, st, whoami}。"""
    platform = sys.platform if platform is None else platform
    db_path = database_path(platform)
    if not os.path.isfile(db_path):
        raise _Fail(NOT_LOGGED_IN, "no_login", path=db_path)
    for _attempt in (1, 2):
        kv, st = _read_rows(db_path, platform)
        if not kv:
            raise _Fail(NOT_LOGGED_IN, "no_login_rows")
        before = _fingerprint(kv, st)
        whoami_text = _whoami(cli_path)
        kv, st = _read_rows(db_path, platform)
        if _fingerprint(kv, st) == before:
            return {"kv": kv, "st": st, "whoami": whoami_text}
    raise _Fail(LOGIN_MOVING, "login_moving")


def build_payload(kv, st, whoami_text, name, exported_at):
    """拼出导出内容（还没序列化的那个 dict）：一个账号、五个文件，内容 base64。"""
    values = dict(kv)
    token_hex = values.get(SERVICE_TOKEN, "")
    if not token_hex:
        raise _Fail(NO_TOKEN, "no_token")
    try:
        token = bytes.fromhex(token_hex).hex()
        devreg = bytes.fromhex(values.get(SERVICE_DEVREG, "")).hex()
    except ValueError:
        raise _Fail(NO_TOKEN, "bad_token")
    files = {
        "token.hex": token,
        "devreg.hex": devreg,
        "auth_kv.tsv": "".join("%s\t%s\n" % (key, value) for key, value in kv),
        "state.tsv": "".join("%s\thex:%s\n" % (key, value) for key, value in st),
        "whoami.json": (whoami_text or "").strip(),
    }
    encoded = {}
    for filename in FILES:
        raw = files[filename].encode("utf-8")
        encoded[filename] = base64.b64encode(raw).decode("ascii")
    return {"v": 1, "exported_at": int(exported_at), "accounts": {name: encoded}}


def payload_bytes(payload):
    """把导出内容序列化成要加密的那段明文。"""
    return json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")


def _derive_key(password, salt):
    """scrypt 派生钥匙（只有函数里才 import cryptography）。"""
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    return Scrypt(salt=salt, length=KEY_BYTES, n=KDF_N, r=KDF_R,
                  p=KDF_P).derive(password.encode("utf-8"))


def encrypt_payload(payload, password):
    """加密：SHIFTKEY1 头 + 4 字节大端头长度 + 头部 JSON（作 AAD）+ 密文。"""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt = os.urandom(SALT_BYTES)
    nonce = os.urandom(NONCE_BYTES)
    header = {
        "v": 1,
        "cipher": HEADER_CIPHER,
        "kdf": HEADER_KDF,
        "n": KDF_N,
        "r": KDF_R,
        "p": KDF_P,
        "salt": salt.hex(),
        "nonce": nonce.hex(),
    }
    header_bytes = json.dumps(header, sort_keys=True, separators=(",", ":")).encode("utf-8")
    sealed = AESGCM(_derive_key(password, salt)).encrypt(nonce, payload_bytes(payload),
                                                         header_bytes)
    return MAGIC + struct.pack(">I", len(header_bytes)) + header_bytes + sealed


def default_output_dir():
    """输出目录：有 ~/Downloads 就用它，没有就用 ~。"""
    home = os.path.expanduser("~")
    downloads = os.path.join(home, "Downloads")
    return downloads if os.path.isdir(downloads) else home


def write_output(blob, clock):
    """把导出文件写进输出目录，同名就加 -2、-3，绝不覆盖已有文件。"""
    directory = default_output_dir()
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(clock()))
    base = os.path.join(directory, "shiftkey-" + stamp)
    path = base + EXPORT_SUFFIX
    number = 2
    while os.path.exists(path):
        path = "%s-%d%s" % (base, number, EXPORT_SUFFIX)
        number += 1
    try:
        # Windows 上不带 O_BINARY 会把 \n 写成 \r\n，导出文件就坏了；Mac、Linux 没有这个属性。
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        fd = os.open(path, flags, 0o600)
    except OSError:
        raise _Fail(OUTPUT_FAILED, "output_failed", path=path)
    try:
        written = 0
        while written < len(blob):
            written += os.write(fd, blob[written:])
    except OSError:
        raise _Fail(OUTPUT_FAILED, "output_failed", path=path)
    finally:
        os.close(fd)
    return path


def _ask_password(ask, lang):
    """问两次密码，要一样、不能空；Ctrl-C 和 EOF 也当作密码不合格。"""
    try:
        first = ask(text("ask_password", lang))
        second = ask(text("ask_again", lang))
    except (KeyboardInterrupt, EOFError):
        raise _Fail(BAD_PASSWORD, "password_cancelled")
    if not first:
        raise _Fail(BAD_PASSWORD, "password_empty")
    if first != second:
        raise _Fail(BAD_PASSWORD, "password_mismatch")
    return first


def _account_name(args, email, lang):
    """账号名：--name 给了就用它（要合格），否则按邮箱生成。"""
    if args.name is None:
        return name_from_email(email)
    name = args.name
    if not NAME_RE.match(name or "") or (name or "").startswith("."):
        raise _Fail(BAD_NAME, "bad_name")
    return name


def main(argv=None, *, ask=getpass.getpass, clock=time.time, platform=None):
    """跑一次导出，返回退出码（不向外抛 SystemExit）。"""
    platform = sys.platform if platform is None else platform
    lang = language()
    parser = _Parser(prog="shiftkey_export_login.py",
                     description="Export a kiro-cli login as a ShiftKey .skex file.")
    parser.add_argument("--name", help="account name to use in the export file")
    try:
        args = parser.parse_args(argv)
    except _Usage as problem:
        sys.stderr.write(parser.format_usage())
        _say(text("args_error", lang, message=str(problem)), sys.stderr)
        return BAD_ARGS
    except SystemExit as stop:
        return int(stop.code or 0)

    code = check_environment(platform, sys.version_info, _has_cryptography(), lang)
    if code:
        return code

    try:
        cli_path = find_kiro_cli(platform)
        login = read_login(cli_path, platform)
        payload = build_payload(login["kv"], login["st"], login["whoami"],
                                _account_name(args, parse_whoami(login["whoami"])["email"], lang),
                                clock())
        if not has_region(login["st"], login["whoami"]):
            raise _Fail(NO_REGION, "no_region")
        password = _ask_password(ask, lang)
        blob = encrypt_payload(payload, password)
        path = write_output(blob, clock)
    except _Fail as failure:
        _say(text(_message_key(failure.key, platform), lang, **failure.fields), sys.stderr)
        return failure.code

    _say(text("written", lang, path=path))
    _say(text("account_name", lang, name=list(payload["accounts"])[0]))
    return OK


if __name__ == "__main__":
    sys.exit(main())
