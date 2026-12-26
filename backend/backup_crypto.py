"""备份加密：AES-256-GCM，钥匙存登录钥匙串。

备份文件（token.hex、devreg.hex、auth_kv.tsv）原来是明文，只靠 0600 权限保护；
改成加密存。文件内容 = b"SKENC1\\n" + 12 字节随机 nonce + 密文。附加数据（AAD）
用 b"shiftkey-backup-v1/" + 文件名——备份目录会整个挪动（改名、重新登录、收拾
残留），所以 AAD 绝不能带账号名。

钥匙是 32 个随机字节，写成 64 位小写十六进制，存进登录钥匙串的一条通用密码
（服务名 shiftkey-backup-key，账户名 shiftkey）。只在钥匙串里确实没有这条记录
（退出码 44）而且没有任何已加密的备份文件时才生成新钥匙；别的退出码一律当
「钥匙串暂时读不到」，绝不生成。读成功把钥匙留在内存里，读失败不记住。
钥匙绝不写进文件、日志、接口回包和报错文字。
"""
from __future__ import annotations

import os
import secrets
import threading

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import i18n
import os_select

MAGIC = b"SKENC1\n"
NONCE_BYTES = 12
KEY_BYTES = 32
KEY_SERVICE = "shiftkey-backup-key"
KEY_ACCOUNT = "shiftkey"
AAD_PREFIX = b"shiftkey-backup-v1/"
NOT_FOUND = 44            # security find-generic-password：没有这条记录
ALREADY_EXISTS = 45       # security add-generic-password：已经有这条记录

# 状态：ok = 拿到钥匙；missing = 钥匙没了（44 且有已加密文件）；unavailable = 钥匙串暂时读不到
OK = "ok"
MISSING = "missing"
UNAVAILABLE = "unavailable"

_lock = threading.Lock()
_cached_key = None        # 只缓存读成功的钥匙；读失败不缓存，下次再试


class DecryptError(Exception):
    """备份解不开（不是加密格式、被截断、钥匙不对或文件被改过）。"""


def _aad(filename):
    """附加数据：前缀 + 备份里的文件名，不带账号名。"""
    return AAD_PREFIX + str(filename).encode("utf-8")


def read_key_hex(runner=None):
    """读备份钥匙。返回 (64 位小写十六进制或 None, 退出码)。

    Mac 的退出码照旧透传；Windows 用 DPAPI 钥匙文件，按状态映射成同一套
    退出码：有钥匙 0、没有 44、读不了 1。
    """
    OS = os_select.current()
    text, state, code = OS.backup_key_read(runner=runner)
    if getattr(OS, "PLATFORM", "") == "win32":
        if state == OS.OK:
            return text, 0
        if state == OS.NOT_FOUND:
            return None, NOT_FOUND
        return None, 1
    return text, 1 if code is None else code


def write_key_hex(hex_text, runner=None):
    """写备份钥匙。不带覆盖：已经有了就不覆盖。返回 (成功, 退出码)。

    Windows 照样把 OK / EXISTS 映射成 0 / 45，别的算 1。
    """
    OS = os_select.current()
    status, code = OS.backup_key_write(hex_text, runner=runner)
    if getattr(OS, "PLATFORM", "") == "win32":
        if status == OS.OK:
            return True, 0
        if status == OS.EXISTS:
            return False, ALREADY_EXISTS
        return False, 1
    return status == OS.OK, 1 if code is None else code


def has_encrypted_files(accounts_dir):
    """accounts 目录下有没有任何内容以 SKENC1 开头的文件。

    返回 True = 有；False = 确实没有；None = 说不准（有读不了的文件，可能
    是加密的）。绝不能把「读不了」当成「没有」：钥匙串这时又正好回 44 的
    话，get_key 会生成一把新钥匙，原来的加密文件就永远解不开了。
    """
    if not accounts_dir or not os.path.isdir(accounts_dir):
        return False
    uncertain = False

    def _scandir_error(_err):
        nonlocal uncertain
        uncertain = True

    for base, _dirs, names in os.walk(accounts_dir, onerror=_scandir_error):
        for name in names:
            path = os.path.join(base, name)
            try:
                with open(path, "rb") as f:
                    if f.read(len(MAGIC)) == MAGIC:
                        return True
            except OSError:
                uncertain = True
    return None if uncertain else False


def unavailable_reason(runner=None):
    """钥匙串暂时读不到时，再读一次拿退出码，给提示里写原因用。不碰任何状态。"""
    _text, code = read_key_hex(runner)
    return code


def reset_cached_key():
    """只给测试用：清掉内存里的钥匙，下一次重新从钥匙串读。"""
    global _cached_key
    with _lock:
        _cached_key = None


def get_key(runner=None, accounts_dir=None):
    """拿备份加密钥匙。返回 (key bytes 或 None, 状态)。

    状态 ok = 拿到钥匙；missing = 钥匙串里没有这条、而且已经有解不开的加密
    备份（此时绝不生成新钥匙）；unavailable = 钥匙串暂时读不到（别的退出码、
    加密文件说不准——有读不了的文件，或写入时出了别的错）。只有 44 且确实
    没有任何加密文件时才生成新钥匙，生成和写入放在一把锁里。
    """
    global _cached_key
    if _cached_key is not None:
        return _cached_key, OK
    hex_text, code = read_key_hex(runner)
    if hex_text:
        try:
            key = bytes.fromhex(hex_text)
        except ValueError:
            key = None
        if key and len(key) == KEY_BYTES:
            _cached_key = key
            return key, OK
        return None, UNAVAILABLE
    if code != NOT_FOUND:
        return None, UNAVAILABLE
    enc = has_encrypted_files(accounts_dir)
    if enc is True:
        return None, MISSING
    if enc is None:
        # 说不准（有读不了的文件，可能是加密的）：绝不生成新钥匙
        return None, UNAVAILABLE
    with _lock:
        # 双重检查：另一个线程可能刚刚把钥匙写进去
        hex_text, code = read_key_hex(runner)
        if hex_text:
            try:
                key = bytes.fromhex(hex_text)
            except ValueError:
                key = None
            if key and len(key) == KEY_BYTES:
                _cached_key = key
                return key, OK
            return None, UNAVAILABLE
        new_hex = secrets.token_bytes(KEY_BYTES).hex()
        ok, add_code = write_key_hex(new_hex, runner)
        if ok:
            key = bytes.fromhex(new_hex)
            _cached_key = key
            return key, OK
        if add_code == ALREADY_EXISTS:
            # 已经有了（多半是并发）：再读一次，用读到的
            hex_text, _code = read_key_hex(runner)
            if hex_text:
                try:
                    key = bytes.fromhex(hex_text)
                except ValueError:
                    key = None
                if key and len(key) == KEY_BYTES:
                    _cached_key = key
                    return key, OK
        return None, UNAVAILABLE


def encrypt(raw, filename, key):
    """把一段备份文件内容加密：MAGIC + nonce + 密文。"""
    nonce = secrets.token_bytes(NONCE_BYTES)
    return MAGIC + nonce + AESGCM(key).encrypt(nonce, raw, _aad(filename))


def decrypt(blob, filename, key):
    """解开一段备份文件内容。不是加密格式或解不开都抛 DecryptError。"""
    if not blob or not blob.startswith(MAGIC):
        raise DecryptError(i18n.t("backup_crypto.not_encrypted"))
    if len(blob) < len(MAGIC) + NONCE_BYTES + 16:
        raise DecryptError(i18n.t("backup_crypto.too_short"))
    nonce = blob[len(MAGIC):len(MAGIC) + NONCE_BYTES]
    ciphertext = blob[len(MAGIC) + NONCE_BYTES:]
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, _aad(filename))
    except Exception:
        raise DecryptError(i18n.t("backup_crypto.decrypt_failed")) from None
