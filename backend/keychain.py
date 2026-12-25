"""系统钥匙串读写 —— 一律按原始字节处理。

macOS 上 `security find-generic-password -w` 把凭证原样写到 stdout，末尾带一个换行。
凭证本身可能以空白字节结尾，所以这里**不对凭证字节做 strip**：读出来多少字节
就存多少字节，写回时用同一份十六进制交给 `-X`。只有调用方解析十六进制文本
文件时才允许 strip（那是文件格式，不是凭证）。

macOS 写回必须带 `-a`：不带只会报用法错误，什么都不写。Linux / Windows 从库里的
auth_kv 行读，Windows 不需要写回旧钥匙串副本。

起进程的部分搬到了系统模块（os_mac / os_linux / os_windows），这里只留名字和签名，
调用方不用改。
"""
from __future__ import annotations

import os_select

SERVICE_TOKEN = "kirocli:odic:token"
SERVICE_DEVREG = "kirocli:odic:device-registration"
# 钥匙串记录的账户标签，沿用旧值 kiro-switch。钥匙串按「服务名 + 账户标签」区分记录，改了标签，写回时会多出一条同服务名的记录。
KEYCHAIN_ACCOUNT = "kiro-switch"

SECURITY = "/usr/bin/security"


def read_secret(service, runner=None, timeout=20, kv_rows=None):
    """返回登录令牌的原始字节；失败返回 b""。

    给了 kv_rows（库里 auth_kv 的 (键, hex) 行）三个系统都先按它读；
    Mac 只在 kv_rows 没给或为空时才回退用 `security -w` 读钥匙串旧副本。"""
    # shortcut: timeout 参数只为签名不变，超时固定 20 秒，等有调用方真要改时再接上
    return os_select.current().login_secret_read(service, kv_rows=kv_rows, runner=runner)[0]


def write_secret(service, raw, runner=None, timeout=20):
    """把原始字节写回钥匙串（覆盖式）。raw 为空则不写，返回 False。"""
    # shortcut: timeout 参数只为签名不变，超时固定 20 秒，等有调用方真要改时再接上
    OS = os_select.current()
    return OS.legacy_copy_write(service, raw, runner=runner) == OS.OK
