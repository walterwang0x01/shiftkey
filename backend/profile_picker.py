"""在伪终端里驱动 `kiro-cli profile`：读出当前登录能用的 Kiro 区域，或者选中其中一个。

kiro-cli 只在终端里弹出选择列表，后台没有终端，所以这里给它开一个伪终端（pty），
像人一样按方向键和回车。2026-11-07 用 kiro-cli 3.1.0 实测，屏幕上是这样的：

     Select an IAM Identity Center profile
    ❯ KiroProfile-us-east-1 (arn: arn:aws:codewhisperer:us-east-1:123456789012:profile/AAAA) (active)
      KiroProfile-eu-central-1 (arn: arn:aws:codewhisperer:eu-central-1:123456789012:profile/BBBB)

光标「❯」一开始停在正在用的那一项。按 Esc 是不选：它打出
「No selection made, defaulting to active profile: …」然后退出，什么都不改。
选中以后由 kiro-cli 自己写进它的数据库，这里不仿造它的数据格式。
选没选成以调用方回头读数据库为准，这里只负责按键。
"""
from __future__ import annotations

import os
import re
import select
import signal
import struct
import subprocess
import threading
import time

import i18n
import regions

PROMPT = "Select an IAM Identity Center profile"

ARN_RE = re.compile(
    r"^arn:aws:codewhisperer:([a-z]{2}(?:-[a-z]+)+-\d{1,2}):\d{12}:profile/[A-Za-z0-9]{1,64}$")
_ITEM_RE = re.compile(
    r"^\s*(?:(?P<cursor>[❯>›])\s+)?(?P<name>.+?)\s+\(arn:\s*(?P<arn>arn:aws:codewhisperer:[^\s)]+)\)"
    r"(?P<active>\s*\(active\))?\s*$")
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[()][A-Za-z0-9]|\x1b[=>78]")

DOWN = b"\x1b[B"
UP = b"\x1b[A"
ENTER = b"\r"
ESC = b"\x1b"

MENU_TIMEOUT = 45    # 列表要先联网取，慢的时候十几秒
EXIT_TIMEOUT = 15
SETTLE = 0.3         # 屏幕停下来这么久不动，才算这一屏画完了

_LOCK = threading.Lock()     # 同一时间只开一个


def region_of(arn):
    m = ARN_RE.match(arn or "")
    return m.group(1) if m else ""


def screen_text(raw):
    """伪终端读到的字节 -> 去掉颜色和光标控制码的文字，回车也当换行。"""
    text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else (raw or "")
    text = _ANSI_RE.sub("", text)
    return text.replace("\r\n", "\n").replace("\r", "\n")


def parse_menu(text):
    """从屏幕文字里取最后画出的那一屏列表。没有列表返回 []。"""
    at = text.rfind(PROMPT)
    if at < 0:
        return []
    items = []
    for line in text[at + len(PROMPT):].split("\n"):
        m = _ITEM_RE.match(line)
        if not m or not ARN_RE.match(m.group("arn")):
            continue
        arn = m.group("arn")
        items.append({
            "name": m.group("name").strip(),
            "arn": arn,
            "region": region_of(arn),
            "active": bool(m.group("active")),
            "cursor": bool(m.group("cursor")),
        })
    if not items:
        return []
    # 有的版本挪光标时只重画各项、不重画提示：只留最后完整的一屏
    count = len({it["arn"] for it in items})
    items = items[-count:]
    if len({it["arn"] for it in items}) != count:
        return []
    return items


def cursor_index(items):
    marked = [i for i, it in enumerate(items) if it["cursor"]]
    return marked[0] if len(marked) == 1 else None


def public(item):
    return {"name": item["name"], "arn": item["arn"], "region": item["region"],
            "label": regions.kiro_label(item["region"]), "active": item["active"]}


def explain(text):
    """kiro-cli 没给出列表时，它说了什么。"""
    low = (text or "").lower()
    if "no profiles available" in low:
        return i18n.t("profile_picker.no_profiles")
    if "not logged in" in low or "please log in" in low:
        return i18n.t("profile_picker.not_logged_in")
    if "dispatch failure" in low or "error sending request" in low:
        return i18n.t("profile_picker.offline")
    lines = [line.strip() for line in (text or "").split("\n") if line.strip()]
    lines = [line for line in lines if "Fetching profiles" not in line]
    if lines:
        return i18n.t("profile_picker.list_failed_with", last=lines[-1][:200])
    return i18n.t("profile_picker.list_failed")


class _Pty:
    """开一个伪终端跑一条命令，读它画到屏幕上的字。"""

    def __init__(self, argv, env):
        # pty、fcntl、termios 只在 POSIX 上有，放在这里 import，Windows 上 import 本文件才不会失败
        import fcntl
        import pty
        import termios

        self.master, slave = pty.openpty()
        try:
            # 宽一点：一行放得下整条 ARN，不会被折到下一行
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 250, 0, 0))
            self.proc = subprocess.Popen(argv, stdin=slave, stdout=slave, stderr=slave, env=env,
                                         start_new_session=True, close_fds=True)
        except Exception:
            os.close(self.master)
            raise
        finally:
            os.close(slave)
        self.raw = b""
        self.eof = False

    def pump(self, seconds):
        """最多读 seconds 秒，读到新内容返回 True。"""
        got = False
        end = time.monotonic() + seconds
        while not self.eof:
            left = end - time.monotonic()
            if left <= 0:
                break
            ready, _, _ = select.select([self.master], [], [], min(left, 0.1))
            if not ready:
                continue
            try:
                data = os.read(self.master, 65536)
            except OSError:          # 进程退出后再读，macOS 报 EIO
                self.eof = True
                break
            if not data:
                self.eof = True
                break
            self.raw += data
            got = True
        return got

    def text(self):
        return screen_text(self.raw)

    def wait_menu(self, timeout, want=None):
        """等列表画完（屏幕停下来），返回各项；等不到返回 []。want(各项) 给了就要它也满意。"""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.pump(SETTLE):
                continue                  # 还在画
            items = parse_menu(self.text())
            if items and (want is None or want(items)):
                return items
            if self.eof or self.proc.poll() is not None:
                self.pump(0.2)
                items = parse_menu(self.text())
                return items if items and (want is None or want(items)) else []
        return []

    def send(self, data):
        os.write(self.master, data)

    def wait_exit(self, timeout):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.proc.poll() is not None:
                self.pump(0.2)            # 把最后几行读完
                return True
            self.pump(0.1)
        return self.proc.poll() is not None

    def close(self):
        if self.proc.poll() is None:
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(self.proc.pid, sig)
                except Exception:
                    pass
                try:
                    self.proc.wait(3)
                    break
                except Exception:
                    continue
        try:
            os.close(self.master)
        except OSError:
            pass


def _env(home):
    env = dict(os.environ)
    env["TERM"] = "xterm-256color"
    if home:
        env["HOME"] = home
    return env


def _session(argv, home):
    try:
        return _Pty(argv, _env(home))
    except Exception:
        return None


def _quit(session):
    """不选，退出。有正在用的区域时它保持不变。"""
    session.send(ESC)
    session.wait_exit(EXIT_TIMEOUT)


def list_profiles(cli_path, home=None, argv=None, menu_timeout=MENU_TIMEOUT):
    """读出当前登录能用的 Kiro 区域。返回 (ok, 说明, 各项)。按 Esc 退出，不改设置。"""
    with _LOCK:
        session = _session(argv or [cli_path, "profile"], home)
        if session is None:
            return False, i18n.t("profile_picker.cannot_start"), []
        try:
            items = session.wait_menu(menu_timeout)
            if not items:
                return False, explain(session.text()), []
            _quit(session)
            return True, "", [public(it) for it in items]
        finally:
            session.close()


def select_profile(cli_path, arn, home=None, argv=None, menu_timeout=MENU_TIMEOUT):
    """在列表里选中 arn 那一项。返回 (ok, 说明)。"""
    if not ARN_RE.match(arn or ""):
        return False, i18n.t("profile_picker.unknown_region")
    with _LOCK:
        session = _session(argv or [cli_path, "profile"], home)
        if session is None:
            return False, i18n.t("profile_picker.cannot_start")
        try:
            items = session.wait_menu(menu_timeout)
            if not items:
                return False, explain(session.text())
            target = next((i for i, it in enumerate(items) if it["arn"] == arn), None)
            at = cursor_index(items)
            if target is None:
                _quit(session)
                return False, i18n.t("profile_picker.region_missing")
            if at is None:
                _quit(session)
                return False, i18n.t("profile_picker.cannot_see_selection")
            for _ in range(abs(target - at)):
                session.send(DOWN if target > at else UP)
                time.sleep(0.05)
            moved = session.wait_menu(
                5, want=lambda its: cursor_index(its) == target and its[target]["arn"] == arn)
            if not moved:
                _quit(session)
                return False, i18n.t("profile_picker.select_failed")
            session.send(ENTER)
            if not session.wait_exit(EXIT_TIMEOUT):
                return False, i18n.t("profile_picker.cli_no_exit")
            if session.proc.returncode != 0:
                return False, explain(session.text())
            return True, ""
        finally:
            session.close()


def accept_default(cli_path, home=None, argv=None, menu_timeout=MENU_TIMEOUT):
    """直接选列表里默认的那一项（正在用的，没有就是第一项）。返回 (ok, 说明, 选中的 ARN)。

    登录新账号时 kiro-cli 没有终端、选不了区域，就用它来补上这一步。
    """
    with _LOCK:
        session = _session(argv or [cli_path, "profile"], home)
        if session is None:
            return False, i18n.t("profile_picker.cannot_start"), ""
        try:
            items = session.wait_menu(menu_timeout)
            if not items:
                return False, explain(session.text()), ""
            at = cursor_index(items)
            chosen = items[at if at is not None else 0]["arn"]
            if at is None:
                _quit(session)
                return False, i18n.t("profile_picker.cannot_see_selection_short"), ""
            session.send(ENTER)
            if not session.wait_exit(EXIT_TIMEOUT):
                return False, i18n.t("profile_picker.cli_no_exit"), ""
            if session.proc.returncode != 0:
                return False, explain(session.text()), ""
            return True, "", chosen
        finally:
            session.close()
