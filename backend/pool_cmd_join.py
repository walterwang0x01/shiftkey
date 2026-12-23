"""sk pool join（T16）：向池服务申请设备授权，打印飞书链接，轮询，拿到设备令牌后经 pool_client 存进令牌文件。

不自动开浏览器；令牌不进设置、不进输出；Ctrl+C 不留半截令牌文件。接口见 api-contract.md 3.2、3.3。
"""
from __future__ import annotations

import glob
import os
import socket
import sys
import time

import i18n
import pool_client
import settings

# 测试替身入口：证书信任、睡眠、单调时钟
CONTEXT = None
SLEEP = time.sleep
CLOCK = time.monotonic

MIN_INTERVAL, MAX_INTERVAL, DEFAULT_INTERVAL = 1, 30, 5
DEFAULT_EXPIRES = 600


def _os_name():
    return {"darwin": "darwin", "win32": "windows"}.get(sys.platform, "linux")


def _device_name():
    try:
        name = socket.gethostname()
    except OSError:
        name = ""
    return (name or "device")[:64]


def _int_in(value, low, high, default):
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return max(low, min(high, value))


def _clean_tmp():
    """Ctrl+C 落在写文件中途时，清掉遗留的临时文件（不动已有的令牌文件）。"""
    for path in glob.glob(pool_client.token_path() + ".*.tmp"):
        try:
            os.remove(path)
        except OSError:
            pass


def _fail(out, result):
    out(i18n.t("cli.failed", why=pool_client.describe(result)))
    return 1


def run(args, out=print):
    """join 的入口，返回退出码（0 成功、1 失败、2 用法不对）。"""
    if args == ["--if-new"]:            # 安装脚本重跑用：这台设备已经有令牌就不再走飞书
        if pool_client.has_token():
            out(i18n.t("pool.join_already"))
            return 0
        args = []
    opts = _parse_args(args)
    if opts is None:
        out(i18n.t("pool.join_usage"))
        return 2
    code = opts.get("--code") or os.environ.get("SHIFTKEY_JOIN_CODE", "")    # 环境变量不进进程参数；--code 保留兼容
    if code and pool_client.has_token():    # 已加入的机器用旧码重跑：码早用过了，不能当成失败
        out(i18n.t("pool.join_already"))
        return 0
    try:
        if opts.get("--url"):
            settings.save({"pool_url": opts["--url"]})
        return _join_code(out, code) if code else _join(out)
    except KeyboardInterrupt:
        _clean_tmp()
        out(i18n.t("pool.join_cancelled"))
        return 1


def _parse_args(args):
    """只认 --code 码 和 --url 地址（各一次，都要带值）；别的返回 None。--url 单独用没意义，必须带 --code。"""
    opts, i = {}, 0
    while i < len(args):
        if args[i] not in ("--code", "--url") or args[i] in opts or i + 1 >= len(args):
            return None
        opts[args[i]] = args[i + 1]
        i += 2
    return opts if ("--url" not in opts or "--code" in opts) else None


def _join_code(out, code):
    """服务器用一次性码加入：登记后等管理员批准，批准后拿设备令牌。"""
    try:
        reg = pool_client.request("POST", "/auth/server/register", {"code": code, "device_name": _device_name(),
                                                                    "os": _os_name()}, auth=False, context=CONTEXT)
    except pool_client.PoolClientError as exc:
        out(i18n.t("cli.failed", why=str(exc)))
        return 1
    data = reg.data if isinstance(reg.data, dict) else {}
    if reg.code == "invalid_code":
        out(i18n.t("pool.join_code_bad"))
        return 1
    if not reg.ok or not isinstance(data.get("poll_code"), str):
        return _fail(out, reg)
    interval = _int_in(data.get("interval"), MIN_INTERVAL, MAX_INTERVAL, DEFAULT_INTERVAL)
    deadline = CLOCK() + _int_in(data.get("expires_in"), 1, 86400, 3600)
    out(i18n.t("pool.join_wait_approval"))
    return _poll_loop(out, data["poll_code"], "/auth/server/poll", interval, deadline)


def _join(out):
    try:
        start = pool_client.device_start(_device_name(), _os_name(), context=CONTEXT)
    except pool_client.PoolClientError as exc:
        out(i18n.t("cli.failed", why=str(exc)))
        return 1
    data = start.data if isinstance(start.data, dict) else {}
    if not start.ok or not isinstance(data.get("auth_url"), str) or not isinstance(data.get("poll_code"), str) \
            or not isinstance(data.get("confirm_code"), str):
        return _fail(out, start)
    interval = _int_in(data.get("interval"), MIN_INTERVAL, MAX_INTERVAL, DEFAULT_INTERVAL)
    expires = _int_in(data.get("expires_in"), 1, 3600, DEFAULT_EXPIRES)
    out(i18n.t("pool.join_open_link", url=data["auth_url"], mins=max(1, expires // 60),
               code=str(data.get("confirm_code") or "")))
    return _poll_loop(out, data["poll_code"], "/auth/device/poll", interval, CLOCK() + expires)


def _poll_loop(out, poll_code, path, interval, deadline):
    while True:
        SLEEP(interval)
        if CLOCK() >= deadline:
            out(i18n.t("pool.join_timeout"))
            return 1
        res = pool_client.request("POST", path, {"poll_code": poll_code}, auth=False, context=CONTEXT)
        if res.ok:
            body = res.data if isinstance(res.data, dict) else {}
            if body.get("status") == "pending":
                continue
            if body.get("status") == "done":
                return _finish(out, body)
            return _fail(out, res)
        # 错误按 code 分（person_disabled 在 client 里归 not_yours，这里先认 code）
        if res.code == "access_denied":
            out(i18n.t("pool.join_denied"))
            return 1
        if res.code == "person_disabled":
            out(i18n.t("pool.join_disabled"))
            return 1
        if res.code == "poll_expired":
            out(i18n.t("pool.join_timeout"))
            return 1
        if res.kind == pool_client.UNREACHABLE:
            continue            # 网络抖一下不放弃，等到期为止
        return _fail(out, res)


def _finish(out, body):
    try:
        pool_client.save_token(body.get("device_token"))
    except pool_client.PoolClientError as exc:
        out(i18n.t("cli.failed", why=str(exc)))
        return 1
    person = body.get("person") if isinstance(body.get("person"), dict) else {}
    out(i18n.t("pool.join_ok", name=str(person.get("name") or "-")))
    return 0
