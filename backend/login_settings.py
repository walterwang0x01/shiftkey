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
import pool_state
import regions

MAX_LEN = 200
FILE_NAME = "login.json"
PERSONAL_HOST = "view.awsapps.com"
PERSONAL_MSG = "这是个人号（AWS Builder ID）的登录链接。个人号不用填，留空就行。"
BAD_MSG = "公司登录链接要像 https://你的公司.awsapps.com/start/ 这样"

# 一段字母数字和短横线，再接 .awsapps.com
HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.awsapps\.com$")


def normalize(value):
    """返回 (规范后的链接, 错误提示)。合格时错误提示为空串。"""
    if not isinstance(value, str):
        return "", BAD_MSG
    text = value.strip().split("#", 1)[0].strip()
    if not text or len(text) > MAX_LEN:
        return "", BAD_MSG
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        return "", BAD_MSG
    host = (parts.hostname or "").lower()
    if (parts.scheme.lower() != "https" or parts.username is not None
            or parts.password is not None or port is not None
            or parts.query or "?" in text or "@" in parts.netloc):
        return "", BAD_MSG
    if parts.path not in ("/start", "/start/") or not HOST_RE.match(host):
        return "", BAD_MSG
    if host == PERSONAL_HOST:
        return "", PERSONAL_MSG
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
