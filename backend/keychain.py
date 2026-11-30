"""系统钥匙串读写 —— 一律按原始字节处理。

`security find-generic-password -w` 把凭证原样写到 stdout，末尾带一个换行。
凭证本身可能以空白字节结尾，所以这里**不对凭证字节做 strip**：读出来多少字节
就存多少字节，写回时用同一份十六进制交给 `-X`。只有调用方解析十六进制文本
文件时才允许 strip（那是文件格式，不是凭证）。

写回必须带 `-a`：不带只会报用法错误，什么都不写。
"""
from __future__ import annotations

import subprocess

SERVICE_TOKEN = "kirocli:odic:token"
SERVICE_DEVREG = "kirocli:odic:device-registration"
# Keep the existing keychain account name for compatibility with kiro-cli credentials.
KEYCHAIN_ACCOUNT = "kiro-switch"

SECURITY = "/usr/bin/security"


def _run(args, runner, timeout):
    if runner is not None:
        return runner(args, timeout)
    return subprocess.run(args, capture_output=True, timeout=timeout)


def read_secret(service, runner=None, timeout=20):
    """返回 `security -w` 的原始 stdout 字节；失败返回 b""。"""
    try:
        p = _run([SECURITY, "find-generic-password", "-s", service, "-w"], runner, timeout)
    except Exception:
        return b""
    if getattr(p, "returncode", 1) != 0:
        return b""
    out = getattr(p, "stdout", b"") or b""
    if isinstance(out, str):
        out = out.encode("utf-8", "surrogateescape")
    return out


def write_secret(service, raw, runner=None, timeout=20):
    """把原始字节写回钥匙串（覆盖式）。raw 为空则不写，返回 False。"""
    if not raw:
        return False
    args = [
        SECURITY, "add-generic-password",
        "-s", service,
        "-a", KEYCHAIN_ACCOUNT,
        "-U",
        "-X", raw.hex(),
    ]
    try:
        p = _run(args, runner, timeout)
    except Exception:
        return False
    return getattr(p, "returncode", 1) == 0
