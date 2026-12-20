"""用你自己的 Chrome 开一个无痕窗口打开登录链接，登录结束后把这个窗口关掉。

为什么要无痕：平时的浏览器里一般还登着你现在的公司账号，直接打开验证链接，批准的就是现在
这个号，加不了别的号。无痕窗口不带平时的登录记录，可以换另一个账号登录。

为什么不用 `open -na ... --args --incognito`：ShiftKey 的后台跑在 Kiro Crew 的沙箱里，
macOS 会把沙箱里 `open --args` 带的参数整个丢掉（实测：沙箱里用 open 起计算器带的参数，
进程里看不到）。Chrome 收不到 --incognito 和网址，只是把已经开着的 Chrome 叫到前面。
所以改用 Chrome 自带的 AppleScript：make new window with properties {mode:"incognito"}。
第一次用时 macOS 会问「KiroCrew 想控制 Google Chrome」，要点「好」。
Windows 上直接起 Chrome `--incognito`，找不到 Chrome 就试 Edge `--inprivate`，
登录结束按记下的进程号关闭。

只打开 kiro-cli 给出的 AWS 登录页（*.awsapps.com 或 device.sso.<区域>.amazonaws.com），
别的链接一律不开。网址作为参数交给系统模块，不拼进脚本文字里。

两段脚本和起 osascript 的事搬到了系统模块（os_mac 等），这里只管查网址、出话。
"""
from __future__ import annotations

import os
import re
from urllib.parse import urlsplit

import i18n
import login_settings
import os_select

HOME = os.path.expanduser("~")
CHROME_APP = "Google Chrome.app"
APP_DIRS = ["/Applications", os.path.join(HOME, "Applications")]

# 设备码验证页只认 Sign-In 文档 IPv4 放行清单写明的 *.sso.<区域>.amazonaws.com
# （抓出区域，GovCloud / 中国区 / ISO 用不了 Kiro，一律拒收）；访问门户主机用
# login_settings 的同一份规则
_DEVICE_SSO_RE = re.compile(r"^device\.sso\.(?P<region>[a-z0-9-]+)\.amazonaws\.com$")


def _is_windows():
    """当前选中的系统模块是不是 Windows。"""
    return getattr(os_select.current(), "PLATFORM", "") == "win32"


def copy_hint():
    """复制链接的提示，按后台语言出。"""
    key = "private_browser.copy_hint_windows" if _is_windows() else "private_browser.copy_hint"
    return i18n.t(key)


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


def open_private(url, runner=None, exists=os.path.isdir, app_dirs=None):
    """返回 (ok, 说明, 窗口号)。窗口号用来在登录结束时关掉这个窗口，拿不到时是 None。"""
    windows = _is_windows()
    hint = copy_hint()
    if not allowed_url(url):
        return False, i18n.t("private_browser.not_listed", hint=hint), None
    if not windows and not chrome_installed(exists, app_dirs):
        return False, i18n.t("private_browser.no_chrome", hint=hint), None
    OS = os_select.current()
    said = []

    def rec(args, timeout):
        """把调用方那个只收 args 的 runner 包成两个参数，顺手记下原始输出。"""
        if runner is not None:
            p = runner(args)
        elif timeout == 0:
            p = OS._spawn(args, None)
        else:
            p = OS._run(args, None, timeout)
        text = (getattr(p, "stderr", "") or "") + (getattr(p, "stdout", "") or "")
        if isinstance(text, (bytes, bytearray)):
            text = bytes(text).decode("utf-8", "replace")
        said.append(str(text))
        return p

    status, handle = OS.open_private_window(url, runner=rec)
    if status == OS.OK:
        key = "private_browser.opened_windows" if windows else "private_browser.opened"
        return True, i18n.t(key), int(handle) if handle else None
    if status == OS.NO_TOOL and windows:
        return False, i18n.t("private_browser.no_browser_windows", hint=hint), None
    if status == OS.TIMEOUT:
        key = "private_browser.slow_chrome_windows" if windows else "private_browser.slow_chrome"
        return False, i18n.t(key, hint=hint), None
    if status == OS.FAILED:
        if windows:
            return False, i18n.t("private_browser.cannot_open_windows", hint=hint), None
        text = said[0] if said else ""
        if "-1743" in text:
            return False, (i18n.t("private_browser.automation_1")
                           + i18n.t("private_browser.automation_2", hint=hint)), None
        if "not incognito" in text:
            return False, i18n.t("private_browser.blocked", hint=hint), None
    key = "private_browser.cannot_open_windows" if windows else "private_browser.cannot_open"
    return False, i18n.t(key, hint=hint), None


def close_private(window, runner=None):
    """关掉 open_private 开的那个无痕窗口。没有窗口号或关不掉都只返回 False，不报错。"""
    if not isinstance(window, int) or isinstance(window, bool) or window <= 0:
        return False
    OS = os_select.current()
    return OS.close_private_window(
        str(window), runner=(lambda a, t: runner(a)) if runner is not None else None) == OS.OK
