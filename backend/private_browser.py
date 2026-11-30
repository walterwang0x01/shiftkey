"""用你自己的 Chrome 开一个无痕窗口打开登录链接，登录结束后把这个窗口关掉。

为什么要无痕：平时的浏览器里一般还登着你现在的公司账号，直接打开验证链接，批准的就是现在
这个号，加不了别的号。无痕窗口不带平时的登录记录，可以换另一个账号登录。

为什么不用 `open -na ... --args --incognito`：KiroFather 的后台跑在 Kiro Crew 的沙箱里，
macOS 会把沙箱里 `open --args` 带的参数整个丢掉（实测：沙箱里用 open 起计算器带的参数，
进程里看不到）。Chrome 收不到 --incognito 和网址，只是把已经开着的 Chrome 叫到前面。
所以改用 Chrome 自带的 AppleScript：make new window with properties {mode:"incognito"}。
第一次用时 macOS 会问「KiroCrew 想控制 Google Chrome」，要点「好」。

只打开 kiro-cli 给出的 AWS 登录页（*.awsapps.com 或 device.sso.<区域>.amazonaws.com），
别的链接一律不开。网址作为参数交给 osascript，不拼进脚本文字里。
"""
from __future__ import annotations

import os
import re
import subprocess
from urllib.parse import urlsplit

HOME = os.path.expanduser("~")
CHROME_APP = "Google Chrome.app"
APP_DIRS = ["/Applications", os.path.join(HOME, "Applications")]
OSASCRIPT = "/usr/bin/osascript"

# 开窗口要等 Chrome 启动，第一次还要等你在 macOS 的提示里点「好」
OPEN_TIMEOUT = 90
CLOSE_TIMEOUT = 15

_DEVICE_SSO_RE = re.compile(r"^device\.sso\.[a-z0-9-]+\.amazonaws\.com$")

# 新开一个无痕窗口打开网址，返回窗口号。开出来的不是无痕窗口就关掉并报错。
OPEN_SCRIPT = """\
on run argv
    set theUrl to item 1 of argv
    tell application "Google Chrome"
        set w to make new window with properties {mode:"incognito"}
        if mode of w is not "incognito" then
            close w
            error "kirofather: not incognito"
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

COPY_HINT = "请点「复制链接」，在 Chrome 里按 Cmd+Shift+N 开无痕窗口，粘贴进去。"


def allowed_url(url):
    """只放行 AWS 的设备码登录页。"""
    try:
        parts = urlsplit(url or "")
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host or parts.username or parts.password:
        return False
    return host.endswith(".awsapps.com") or bool(_DEVICE_SSO_RE.match(host))


def chrome_installed(exists=os.path.isdir, app_dirs=None):
    return any(exists(os.path.join(d, CHROME_APP)) for d in (app_dirs or APP_DIRS))


def _run(args, timeout, runner):
    if runner is not None:
        return runner(args)
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def open_private(url, runner=None, exists=os.path.isdir, app_dirs=None):
    """返回 (ok, 说明, 窗口号)。窗口号用来在登录结束时关掉这个窗口，拿不到时是 None。"""
    if not allowed_url(url):
        return False, "这个链接不像 AWS 的登录页，没有打开", None
    if not chrome_installed(exists, app_dirs):
        return False, "没找到 Chrome。" + COPY_HINT, None
    try:
        p = _run([OSASCRIPT, "-e", OPEN_SCRIPT, url], OPEN_TIMEOUT, runner)
    except subprocess.TimeoutExpired:
        return False, "等 Chrome 太久了。如果 macOS 弹了提示，点「好」后再试一次；或者" + COPY_HINT, None
    except Exception:
        return False, "打不开 Chrome 无痕窗口。" + COPY_HINT, None
    if getattr(p, "returncode", 1) != 0:
        err = (getattr(p, "stderr", "") or "") + (getattr(p, "stdout", "") or "")
        if "-1743" in err:
            return False, ("macOS 没允许控制 Chrome。请到「系统设置 → 隐私与安全性 → 自动化」，"
                           "找到 KiroCrew 那一项，勾上 Google Chrome，再试一次。或者" + COPY_HINT), None
        if "not incognito" in err:
            return False, "Chrome 不让开无痕窗口（可能被公司策略关了）。" + COPY_HINT, None
        return False, "打不开 Chrome 无痕窗口。" + COPY_HINT, None
    out = (getattr(p, "stdout", "") or "").strip()
    window = int(out) if out.isdigit() else None
    return True, "已在 Chrome 里开了一个无痕窗口，请在里面用另一个账号登录", window


def close_private(window, runner=None):
    """关掉 open_private 开的那个无痕窗口。没有窗口号或关不掉都只返回 False，不报错。"""
    if not isinstance(window, int) or isinstance(window, bool) or window <= 0:
        return False
    try:
        p = _run([OSASCRIPT, "-e", CLOSE_SCRIPT, str(window)], CLOSE_TIMEOUT, runner)
    except Exception:
        return False
    return getattr(p, "returncode", 1) == 0
