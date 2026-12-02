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


def personal_msg():
    """个人号登录链接的提示，按后台语言出。"""
    return i18n.t("login_settings.personal_msg")


def bad_msg():
    """公司登录链接不合格的提示，按后台语言出。"""
    return i18n.t("login_settings.bad_msg")


# 一段字母数字和短横线，再接 .awsapps.com
HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.awsapps\.com$")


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
