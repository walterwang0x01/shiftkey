"""查 GitHub 上有没有新版本。启动 60 秒后查一次，之后每 24 小时一次，可以关掉。

只连 api.github.com 的公开 tags 接口，不带任何令牌。结果（查到的最新版本、
出错原因）存在 ~/.shiftkey/update.json（0600）。
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

import account_store
import feishu
import i18n
import settings

ROOT = os.path.expanduser("~/.shiftkey")
INTERVAL = 24 * 3600
FIRST_DELAY = 60
MIN_GAP = 60          # 手动检查的间隔：一分钟内最多查一次
TIMEOUT = 10
RELEASE_URL = "https://github.com/walterwang0x01/shiftkey/releases/tag/"
URL = "https://api.github.com/repos/walterwang0x01/shiftkey/tags?per_page=100"
TAG_RE = re.compile(r"^v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
MAX_BODY = 1_000_000  # 回包上限：超过就当出错，不给解析


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """不跟随重定向：302 可能跳到 http 或别的网站。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _open(request, timeout):
    """默认 opener：不跟随重定向，超时按关键字传（urlopen 的第二个位置参数是 data）。

    测试替换这个模块属性就不用联网。"""
    return urllib.request.build_opener(_NoRedirect()).open(request, timeout=timeout)


def _path(root=None):
    return os.path.join(root or ROOT, "update.json")


def load(root=None):
    """读上次检查的结果。文件不在、坏了、字段不对，都当没查过。"""
    out = {"checked_at": 0, "latest": "", "error": "", "notified": ""}
    try:
        with open(_path(root), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return out
    if not isinstance(data, dict):
        return out
    if isinstance(data.get("checked_at"), (int, float)) and data["checked_at"] > 0:
        out["checked_at"] = data["checked_at"]
    if isinstance(data.get("latest"), str):
        out["latest"] = data["latest"]
    if isinstance(data.get("error"), str):
        out["error"] = data["error"]
    if isinstance(data.get("notified"), str):
        out["notified"] = data["notified"]
    return out


def save(data, root=None):
    """把检查结果写回 update.json（0600）。"""
    account_store.ensure_private_dir(root or ROOT)
    account_store._replace_file(_path(root), json.dumps(data, ensure_ascii=False))


def current_version():
    """读 app.json 的版本号（仓库根目录）。读不到就空串。"""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "app.json")
    try:
        with open(path, encoding="utf-8") as f:
            return str(json.load(f).get("version") or "").strip()
    except (OSError, ValueError):
        return ""


def parse_tag(tag):
    """vX.Y.Z -> (X, Y, Z) 整数元组；不像版本号的标签返回 None（GitHub 标签必须带 v）。"""
    match = TAG_RE.match(str(tag or "").strip())
    if not match:
        return None
    return tuple(int(x) for x in match.groups())


def is_newer(latest, current):
    """latest（vX.Y.Z）比 current 新就返回 True。任何一个不像版本号都不算。

    GitHub 标签必须带 v；app.json 的版本号不带，比较时补上。"""
    left = parse_tag(latest)
    right = parse_tag(current)
    if right is None and current:
        right = parse_tag("v" + str(current).strip())
    if not left or not right:
        return False
    return left > right


def fetch(version, opener=None, timeout=TIMEOUT):
    """请求 GitHub 的 tags，返回 (最大的 vX.Y.Z 标签 or "", 错误说明)。"""
    request = urllib.request.Request(
        URL, headers={"User-Agent": f"ShiftKey/{version}",
                      "Accept": "application/vnd.github+json"})
    opener = opener or _open
    try:
        with opener(request, timeout=timeout) as resp:
            status = getattr(resp, "status", None) or getattr(resp, "code", 0)
            body = resp.read(MAX_BODY + 1) or b""
    except urllib.error.HTTPError as exc:
        return "", i18n.t("update_check.http_error", code=exc.code)
    except Exception:
        return "", i18n.t("update_check.unreachable")
    if status != 200:
        return "", i18n.t("update_check.http_error", code=status)
    if len(body) > MAX_BODY:
        return "", i18n.t("update_check.too_big")
    try:
        tags = json.loads(body or b"null")
    except ValueError:
        return "", i18n.t("update_check.unreadable")
    if not isinstance(tags, list):
        return "", i18n.t("update_check.unreadable")
    found = [parse_tag(item.get("name")) for item in tags if isinstance(item, dict)]
    found = [f for f in found if f]
    if not found:
        return "", i18n.t("update_check.no_release")
    biggest = max(found)
    return f"v{biggest[0]}.{biggest[1]}.{biggest[2]}", ""


def check(root=None, version=None, opener=None, clock=time.time, min_gap=MIN_GAP):
    """查一次并落盘。update_check 关着时一次请求都不发。

    min_gap 是两次请求之间的最小间隔（手动检查 60 秒；定时路径传 0）。
    间隔没到就不发请求，只返回缓存。"""
    current = version if version is not None else current_version()
    if not settings.load(root)["update_check"]:
        return view(root, current)
    data = load(root)
    now = int(clock())
    # checked_at 在未来说明系统时间被往回调过：当作已经过期，照常检查
    if data["checked_at"] and 0 < data["checked_at"] <= now \
            and now - data["checked_at"] < min_gap:
        return view(root, current)
    latest, error = fetch(current, opener)
    notified = data["notified"]
    data = {"checked_at": now, "latest": latest, "error": error, "notified": notified}
    if latest and not error and is_newer(latest, current) and latest != notified:
        if _notify(root, latest):
            data["notified"] = latest
    try:
        save(data, root)
    except OSError:
        pass
    return view(root, current)


def _notify(root, latest):
    """有新版本时发一条飞书消息（复用提醒区的机器人地址）。发出去了返回 True。

    没填地址就不发；发送失败只返回 False（不记 notified，下次查到再试），
    任何错都不往外抛，版本检查本身不受影响。
    只在比当前安装版本新、且和上次已通知的版本不同时才会走到这里：
    装机时已经是最新版不会推。"""
    try:
        cfg = settings.load(root).get("feishu") or {}
        webhook = cfg.get("webhook") or ""
        if not webhook:
            return False
        text = i18n.t("update_check.feishu_text", version=latest,
                      url=RELEASE_URL + latest)
        ok, _why = feishu.send(text, webhook, cfg.get("secret") or None)
        return bool(ok)
    except Exception:
        return False


def view(root=None, version=None):
    """给页面看：当前版本、缓存的最新版本、有没有新的。不发请求。

    latest 先过 parse_tag：不像 vX.Y.Z 的值不给页面（页面会把它拼进要复制的命令）。"""
    data = load(root)
    current = version if version is not None else current_version()
    latest = data["latest"]
    if parse_tag(latest) is None:
        latest = ""
    return {"current": current, "latest": latest,
            "newer": bool(latest) and not data["error"] and is_newer(latest, current),
            "checked_at": data["checked_at"], "error": data["error"]}


def start(interval=INTERVAL, first_delay=FIRST_DELAY, root=None, version=None):
    """后台定时检查：60 秒后一次，之后每 24 小时一次。关着时 check 不发请求。"""
    def loop():
        time.sleep(first_delay)
        while True:
            try:
                check(root, version, min_gap=0)
            except Exception:
                pass
            time.sleep(interval)
    threading.Thread(target=loop, daemon=True).start()
