"""看这台机器上正在跑什么：只用 /usr/bin/pgrep，不依赖那个带特权的进程表命令。

Kiro Crew 给 App 的后台套了沙箱。带 setuid 的进程表命令在沙箱里会报 Operation not
permitted；/usr/bin/pgrep 能跑，看得到 Kiro Crew 起的 kiro-cli acp。所以这里只看
pgrep：看得见、看不见都如实说，不拿「看不见」当成「终端里有人在用」。

真正起 subprocess 的只有 _run 一个函数；测试一律传 runner，不会走到它。
"""
from __future__ import annotations

import subprocess

import i18n

PGREP = "/usr/bin/pgrep"
PATTERN = "kiro-cli"
TIMEOUT = 5.0
# 终端里的 kiro-cli 聊天（Kiro Crew 自己起的 kiro-cli acp 不算）
CHAT_NAMES = ("kiro-cli", "kiro-cli-chat")

# pgrep 的结果种类：ok = 看得到（退出码 0 有、1 一个都没有）
KIND_OK = "ok"
KIND_EXIT_CODE = "exit_code"
KIND_TIMEOUT = "timeout"
KIND_FAILED = "failed"


class Scan:
    """一次 pgrep 的结果：看得到时带命令行，看不到时带原因种类和退出码。"""

    def __init__(self, kind, lines=None, code=None):
        self.kind = kind
        self.lines = list(lines or [])
        self.code = code

    @property
    def seen(self):
        """看得到进程表就是 True（退出码 0 或 1）。"""
        return self.kind == KIND_OK


def _run(args, timeout=TIMEOUT):
    """真正起 pgrep 的唯一一处；测试一律传 runner，不会走到这里。"""
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def scan(runner=None):
    """跑一次 pgrep -lf kiro-cli：退出码 0 有、1 一个都没有、别的都算看不到。"""
    run = runner or _run
    try:
        proc = run([PGREP, "-lf", PATTERN], TIMEOUT)
    except subprocess.TimeoutExpired:
        return Scan(KIND_TIMEOUT)
    except Exception:
        return Scan(KIND_FAILED)
    code = getattr(proc, "returncode", None)
    if code == 0:
        text = getattr(proc, "stdout", "") or ""
        return Scan(KIND_OK, [line for line in str(text).splitlines() if line.strip()])
    if code == 1:
        return Scan(KIND_OK)
    return Scan(KIND_EXIT_CODE, code=code)


def why(result):
    """看不到时的原因，按后台语言出；看得到就是空串。"""
    if result.kind == KIND_EXIT_CODE:
        return i18n.t("process_check.exit_code", code=result.code)
    if result.kind == KIND_TIMEOUT:
        return i18n.t("process_check.timeout")
    if result.kind == KIND_FAILED:
        return i18n.t("process_check.failed")
    return ""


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
    for line in result.lines:
        name, args = _split(line)
        if _is_chat(name, args):
            return True
    return False


def counts(result):
    """数 (kiro-cli acp 几个, 终端里的 kiro-cli 聊天几个)；看不到返回 None。"""
    if not result.seen:
        return None
    acp = terminal = 0
    for line in result.lines:
        name, args = _split(line)
        if not _is_chat_program(name):
            continue
        if args and args[0] == "acp":
            acp += 1
        elif _is_chat(name, args):
            terminal += 1
    return acp, terminal
