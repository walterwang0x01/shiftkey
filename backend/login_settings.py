"""「登录新账号」里可选的公司登录链接：校验、规范、在本机记住。

记在数据目录根（~/.shiftkey）的 login.json：{"start_url": ..., "region": ...}。
里面不是密码，只是公司登录页的地址和区域。
"""
from __future__ import annotations

import json
import os
import re
from urllib.parse import urlsplit

import account_store
import i18n
import pool_state
import regions

MAX_LEN = 200
FILE_NAME = "login.json"
PERSONAL_HOST = "view.awsapps.com"


# 公司登录链接的门户主机，全部只认 AWS 官方文档写明了的格式：
# - 经典 IPv4：<目录 ID 或别名>.awsapps.com，路径 /start
# - 双栈：<实例 ID>.portal.<区域>.app.aws；IPv4 备用：<实例 ID>.<区域>.portal.amazonaws.com
#   （这两个按文档没有 /start 路径）
# 出处（2026-12 查证）：
#   https://docs.aws.amazon.com/singlesignon/latest/userguide/multi-region-workforce-access.html
#   https://docs.aws.amazon.com/signin/latest/userguide/iam-id-center-sign-in-tutorial.html
#   https://docs.aws.amazon.com/signin/latest/userguide/allowlist-domains.html
# 中国区（awsapps.cn）、GovCloud 和 ISO 区域用不了 Kiro，不加。
def personal_msg():
    """个人号登录链接的提示，按后台语言出。"""
    return i18n.t("login_settings.personal_msg")


def bad_msg():
    """公司登录链接不合格的提示，按后台语言出。"""
    return i18n.t("login_settings.bad_msg")


def region_ok(region):
    """Kiro 用不了的区域一律拒绝：GovCloud（us-gov-*）、中国区（cn-*）和
    ISO 区域（名字里带 iso，如 us-iso-east-1、us-isob-east-1）。"""
    return not (str(region).startswith("cn-") or str(region).startswith("us-gov-")
                or "iso" in str(region))


# 一段字母数字和短横线，再接 .awsapps.com
HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.awsapps\.com$")
# IAM Identity Center 实例门户（实例 ID 以 ssoins- 开头）：双栈和 IPv4 备用两种，
# 捕获区域，好按 region_ok 拒掉 GovCloud / 中国区 / ISO
PORTAL_RE = re.compile(
    r"^ssoins-[a-z0-9]+\.portal\.(?P<region>[a-z]{2}(?:-[a-z]+)+-\d)\.app\.aws"
    r"$|^ssoins-[a-z0-9]+\.(?P<region2>[a-z]{2}(?:-[a-z]+)+-\d)\.portal\.amazonaws\.com$")


def portal_region(host):
    """门户主机的区域；不是门户主机返回 None。"""
    m = PORTAL_RE.match(host)
    if m:
        return m.group("region") or m.group("region2")
    return None

def normalize(value):
    """返回 (规范后的链接, 错误提示)。合格时错误提示为空串。"""
    if not isinstance(value, str):
        return "", bad_msg()
    text = value.strip().split("#", 1)[0].strip()
    if not text or len(text) > MAX_LEN:
        return "", bad_msg()
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        return "", bad_msg()
    host = (parts.hostname or "").lower()
    if (parts.scheme.lower() != "https" or parts.username is not None
            or parts.password is not None or port is not None
            or parts.query or "?" in text or "@" in parts.netloc):
        return "", bad_msg()
    # 实例门户（双栈 / IPv4 备用）：文档写明没有 /start 路径；GovCloud /
    # 中国区 / ISO 区域用不了 Kiro，拒收
    region = portal_region(host)
    if region is not None:
        if not region_ok(region):
            return "", bad_msg()
        if parts.path not in ("", "/"):
            return "", bad_msg()
        return f"https://{host}", ""
    if parts.path not in ("/start", "/start/") or not HOST_RE.match(host):
        return "", bad_msg()
    if host == PERSONAL_HOST:
        return "", personal_msg()
    return f"https://{host}/start/", ""


def _path():
    return os.path.join(pool_state.ROOT, FILE_NAME)


def load():
    """读记住的链接；文件不在、坏了、内容不合格都当作没记住。"""
    empty = {"start_url": "", "region": ""}
    try:
        with open(_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return empty
    if not isinstance(data, dict):
        return empty
    url, err = normalize(data.get("start_url"))
    if err:
        return empty
    region = data.get("region")
    region = regions.normalize(region) if isinstance(region, str) else ""
    return {"start_url": url, "region": region or ""}


def save(start_url, region):
    account_store.ensure_private_dir(pool_state.ROOT)
    account_store._replace_file(_path(), json.dumps(
        {"start_url": start_url, "region": region or ""}, ensure_ascii=False))


def forget():
    try:
        os.unlink(_path())
    except FileNotFoundError:
        pass
