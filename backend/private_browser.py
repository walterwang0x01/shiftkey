"""用你自己的 Chrome 开一个无痕窗口打开登录链接，登录结束后把这个窗口关掉。

为什么要无痕：平时的浏览器里一般还登着你现在的公司账号，直接打开验证链接，批准的就是现在
这个号，加不了别的号。无痕窗口不带平时的登录记录，可以换另一个账号登录。

为什么不用 `open -na ... --args --incognito`：ShiftKey 的后台跑在 Kiro Crew 的沙箱里，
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

import i18n
import login_settings

HOME = os.path.expanduser("~")
CHROME_APP = "Google Chrome.app"
APP_DIRS = ["/Applications", os.path.join(HOME, "Applications")]
OSASCRIPT = "/usr/bin/osascript"

# 开窗口要等 Chrome 启动，第一次还要等你在 macOS 的提示里点「好」
OPEN_TIMEOUT = 90
CLOSE_TIMEOUT = 15

# 设备码验证页只认 Sign-In 文档 IPv4 放行清单写明的 *.sso.<区域>.amazonaws.com
# （抓出区域，GovCloud / 中国区 / ISO 用不了 Kiro，一律拒收）；访问门户主机用
# login_settings 的同一份规则
_DEVICE_SSO_RE = re.compile(r"^device\.sso\.(?P<region>[a-z0-9-]+)\.amazonaws\.com$")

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

def copy_hint():
    """复制链接的提示，按后台语言出。"""
    return i18n.t("private_browser.copy_hint")


def allowed_url(url):
    """只放行 AWS 的设备码登录页和文档写明的访问门户。"""
    try:
        parts = urlsplit(url or "")
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host or parts.username or parts.password:
        return False
    if host.endswith(".awsapps.com"):
        return True
    m = _DEVICE_SSO_RE.match(host)
    if m:
        # IPv4 清单写了 *.sso.<区域>.amazonaws.com；区域还是得是 Kiro 能用的
        return login_settings.region_ok(m.group("region"))
    region = login_settings.portal_region(host)
    if region is not None:
        # 门户主机和 login_settings.normalize 的规则一致（含区域限制）
        return login_settings.region_ok(region)
    return False


def chrome_installed(exists=os.path.isdir, app_dirs=None):
    return any(exists(os.path.join(d, CHROME_APP)) for d in (app_dirs or APP_DIRS))


def _run(args, timeout, runner):
    if runner is not None:
        return runner(args)
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def open_private(url, runner=None, exists=os.path.isdir, app_dirs=None):
    """返回 (ok, 说明, 窗口号)。窗口号用来在登录结束时关掉这个窗口，拿不到时是 None。"""
    hint = copy_hint()
    if not allowed_url(url):
        return False, i18n.t("private_browser.not_listed", hint=hint), None
    if not chrome_installed(exists, app_dirs):
        return False, i18n.t("private_browser.no_chrome", hint=hint), None
    try:
        p = _run([OSASCRIPT, "-e", OPEN_SCRIPT, url], OPEN_TIMEOUT, runner)
    except subprocess.TimeoutExpired:
        return False, i18n.t("private_browser.slow_chrome", hint=hint), None
    except Exception:
        return False, i18n.t("private_browser.cannot_open", hint=hint), None
    if getattr(p, "returncode", 1) != 0:
        err = (getattr(p, "stderr", "") or "") + (getattr(p, "stdout", "") or "")
        if "-1743" in err:
            return False, (i18n.t("private_browser.automation_1")
                           + i18n.t("private_browser.automation_2", hint=hint)), None
        if "not incognito" in err:
            return False, i18n.t("private_browser.blocked", hint=hint), None
        return False, i18n.t("private_browser.cannot_open", hint=hint), None
    out = (getattr(p, "stdout", "") or "").strip()
    window = int(out) if out.isdigit() else None
    return True, i18n.t("private_browser.opened"), window


def close_private(window, runner=None):
    """关掉 open_private 开的那个无痕窗口。没有窗口号或关不掉都只返回 False，不报错。"""
    if not isinstance(window, int) or isinstance(window, bool) or window <= 0:
        return False
    try:
        p = _run([OSASCRIPT, "-e", CLOSE_SCRIPT, str(window)], CLOSE_TIMEOUT, runner)
    except Exception:
        return False
    return getattr(p, "returncode", 1) == 0
