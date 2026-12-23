"""令牌加密：AES-256-GCM。密钥是服务器上一个 0600 文件。

密文格式：1 字节版本(=1) + 12 字节随机数 + 密文含 16 字节认证标签。
aad（附加认证数据）把密文绑到所属对象（如账号 id），换到别的行解不开。
"""
from __future__ import annotations

import hashlib
import os
import secrets
import stat

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

KEY_LEN = 32
NONCE_LEN = 12
VERSION = 1


class KeyFileError(Exception):
    """密钥文件缺失、权限不是 0600、长度不对。服务不得启动。"""


class DecryptError(Exception):
    """密文被改动、密钥不对或 aad 不符。"""


def generate_key_file(path: str) -> None:
    """只给 init 用：生成 32 字节随机密钥，权限 0600。已存在则拒绝，不覆盖。"""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, secrets.token_bytes(KEY_LEN))
    finally:
        os.close(fd)
    os.chmod(path, 0o600)


def load_key(path: str) -> bytes:
    """读密钥。文件不存在、不是普通文件、权限不是 0600 或长度不对都抛 KeyFileError。"""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        raise KeyFileError("key file missing: %s" % path)
    if not stat.S_ISREG(st.st_mode):
        raise KeyFileError("key file is not a regular file: %s" % path)
    if stat.S_IMODE(st.st_mode) != 0o600:
        raise KeyFileError("key file mode must be 0600: %s" % path)
    with open(path, "rb") as f:
        key = f.read()
    if len(key) != KEY_LEN:
        raise KeyFileError("key file must hold exactly %d bytes" % KEY_LEN)
    return key


def encrypt(key: bytes, plaintext, aad: bytes = b"") -> bytes:
    if isinstance(plaintext, str):
        plaintext = plaintext.encode("utf-8")
    nonce = os.urandom(NONCE_LEN)
    return bytes([VERSION]) + nonce + AESGCM(key).encrypt(nonce, plaintext, aad)


def decrypt(key: bytes, blob: bytes, aad: bytes = b"") -> bytes:
    if not blob or blob[0] != VERSION or len(blob) < 1 + NONCE_LEN + 16:
        raise DecryptError("bad ciphertext")
    nonce = blob[1:1 + NONCE_LEN]
    try:
        return AESGCM(key).decrypt(nonce, blob[1 + NONCE_LEN:], aad)
    except InvalidTag:
        raise DecryptError("authentication failed")


def new_token() -> str:
    """生成设备令牌或会话令牌（高熵随机串）。"""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """设备令牌只存这个哈希（sha256 十六进制）。令牌本身是高熵随机串，不需要慢哈希。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
