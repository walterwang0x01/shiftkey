"""看这台机器上正在跑什么：按系统模块的办法列进程，不依赖那个带特权的进程表命令。

macOS 上 Kiro Crew 给 App 的后台套了沙箱，带 setuid 的进程表命令会报 Operation not
permitted，/usr/bin/pgrep 能跑；Windows 上用 PowerShell 查 Win32_Process。所以看得到、
看不见都如实说，不拿「看不见」当成「终端里有人在用」。

起进程的事在系统模块里（os_mac / os_linux / os_windows 的 list_processes）；
测试一律传 runner，不会真起进程。
"""
from __future__ import annotations

import i18n
import os_select

# 终端里的 kiro-cli 聊天（Kiro Crew 自己起的 kiro-cli acp 不算）
CHAT_NAMES = ("kiro-cli", "kiro-cli-chat")

# pgrep 的结果种类：ok = 看得到（退出码 0 有、1 一个都没有）
KIND_OK = "ok"
KIND_EXIT_CODE = "exit_code"
KIND_TIMEOUT = "timeout"
KIND_FAILED = "failed"


class Scan:
    """一次 pgrep 的结果：看得到时带 (进程号, 程序, 参数)，看不到时带原因种类和退出码。"""

    def __init__(self, kind, procs=None, code=None):
        self.kind = kind
        self.procs = list(procs or [])
        self.code = code

    @property
    def seen(self):
        """看得到进程表就是 True（退出码 0 或 1）。"""
        return self.kind == KIND_OK


def scan(runner=None):
    """跑一次 pgrep -lf kiro-cli：退出码 0 有、1 一个都没有、别的都算看不到。"""
    status, procs, code = os_select.current().list_processes(runner=runner)
    return Scan(status, procs, code)


def _windows():
    """现在选中的系统模块是不是 Windows。"""
    return getattr(os_select.current(), "PLATFORM", "") == "win32"


def why(result):
    """看不到时的原因，按后台语言出；看得到就是空串。"""
    suffix = "_windows" if _windows() else ""
    if result.kind == KIND_EXIT_CODE:
        return i18n.t("process_check.exit_code" + suffix, code=result.code)
    if result.kind == KIND_TIMEOUT:
        return i18n.t("process_check.timeout" + suffix)
    if result.kind == KIND_FAILED:
        return i18n.t("process_check.failed" + suffix)
    return ""


def _is_chat_program(program):
    """行首那一段是不是终端里用的 kiro-cli 聊天程序。

    要么就是 kiro-cli / kiro-cli-chat，要么是以 / 开头、以 /kiro-cli（或
    /kiro-cli-chat）结尾的路径；路径里的空格不影响判断。Windows 的程序名
    不分大小写，也接受 .exe 和反斜杠路径。
    """
    if _windows():
        text = str(program or "").lower().replace("\\", "/")
        base = text.rsplit("/", 1)[-1]
        if base.endswith(".exe"):
            base = base[:-4]
        return base in CHAT_NAMES
    if program in CHAT_NAMES:
        return True
    if not program.startswith("/"):
        return False
    return any(program.endswith("/" + name) for name in CHAT_NAMES)


def _is_chat(name, args):
    """算不算「终端里开着 kiro-cli 聊天」：规则和 1.2.0 一样。

    kiro-cli、kiro-cli chat、kiro-cli --tui 这类算；kiro-cli acp、kiro-cli whoami、
    grep kiro-cli 这类不算。路径里带空格的（/Applications/Kiro CLI.app/...）也认。
    """
    if not _is_chat_program(name):
        return False
    return not args or args[0] == "chat" or args[0].startswith("-")


def chat_running(result):
    """终端里有没有 kiro-cli 聊天：True 有、False 没有、None 看不到。"""
    if not result.seen:
        return None
    for _pid, name, args in result.procs:
        if _is_chat(name, args):
            return True
    return False


def counts(result):
    """数 (kiro-cli acp 几个, 终端里的 kiro-cli 聊天几个)；看不到返回 None。"""
    if not result.seen:
        return None
    acp = terminal = 0
    for _pid, name, args in result.procs:
        if not _is_chat_program(name):
            continue
        if args and args[0] == "acp":
            acp += 1
        elif _is_chat(name, args):
            terminal += 1
    return acp, terminal
