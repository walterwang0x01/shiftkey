"""导出 / 导入：整包 AES-256-GCM 加密。

文件格式（二进制）：

    b"SHIFTKEY1\\n" | 4 字节大端头长度 | 头部 JSON | 密文

头部 JSON 记录 KDF 参数、随机 salt 和 nonce，作为 AAD 一起参与认证 —— 改一个
字节就解不开。密码不写进文件，只用来派生密钥。

KDF 有 cryptography 就用它的 Scrypt，没有退回标准库 hashlib.scrypt（两者的输出一样）；
加密用后台解释器自带的 cryptography，不自己写算法。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import struct
import time

try:
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
except ImportError:      # 极简的 Python 里可能没有这个模块
    Scrypt = None

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import i18n
import notes

MAGIC = b"SHIFTKEY1\n"
FILES = ("token.hex", "devreg.hex", "auth_kv.tsv", "state.tsv", "whoami.json", "note.txt")
# 落盘时会加密的三个文件：导出前先解密（.skex 里存明文，另用导出密码加密），
# 导入写进去以后再按当前钥匙加密。键令牌类的定义见 account_store.ENCRYPTED_FILES。
ENCRYPTED_FILES = ("token.hex", "devreg.hex", "auth_kv.tsv")

KDF_N = 2 ** 15
KDF_R = 8
KDF_P = 1
KDF_MAXMEM = 128 * 1024 * 1024
SALT_BYTES = 16
NONCE_BYTES = 12
KEY_BYTES = 32

EXPORT_SUFFIX = ".skex"


class ExportError(Exception):
    """导出/导入失败，message 直接给用户看。"""


def _scrypt_cryptography(password, salt):
    """用 cryptography 的 Scrypt 派生导出钥匙。"""
    return Scrypt(salt=salt, length=KEY_BYTES, n=KDF_N, r=KDF_R, p=KDF_P).derive(
        password.encode("utf-8"))


def _scrypt_hashlib(password, salt):
    """用标准库 hashlib.scrypt 派生导出钥匙（没有 cryptography 时用，输出一样）。"""
    return hashlib.scrypt(password.encode("utf-8"), salt=salt,
                          n=KDF_N, r=KDF_R, p=KDF_P,
                          dklen=KEY_BYTES, maxmem=KDF_MAXMEM)


# shortcut: 只在 import 时挑一次；cryptography 的 Scrypt 在运行时报错
# （比如系统 OpenSSL 不支持）不会自动退回 hashlib，遇到再加。
def _derive_key(password, salt):
    """导出钥匙：有 cryptography 的 Scrypt 就用它，没有就走 hashlib。"""
    if Scrypt is not None:
        return _scrypt_cryptography(password, salt)
    return _scrypt_hashlib(password, salt)


def encrypt(payload, password):
    if not password:
        raise ExportError(i18n.t("export_import.empty_password"))
    salt = os.urandom(SALT_BYTES)
    nonce = os.urandom(NONCE_BYTES)
    header = {
        "v": 1,
        "cipher": "AES-256-GCM",
        "kdf": "scrypt",
        "n": KDF_N,
        "r": KDF_R,
        "p": KDF_P,
        "salt": salt.hex(),
        "nonce": nonce.hex(),
    }
    header_bytes = json.dumps(header, sort_keys=True, separators=(",", ":")).encode("utf-8")
    key = _derive_key(password, salt)
    ciphertext = AESGCM(key).encrypt(nonce, payload, header_bytes)
    return MAGIC + struct.pack(">I", len(header_bytes)) + header_bytes + ciphertext


def decrypt(blob, password):
    if not password:
        raise ExportError(i18n.t("export_import.empty_password"))
    if not blob or not blob.startswith(MAGIC):
        raise ExportError(i18n.t("export_import.not_ours"))
    rest = blob[len(MAGIC):]
    if len(rest) < 4:
        raise ExportError(i18n.t("export_import.damaged"))
    (header_len,) = struct.unpack(">I", rest[:4])
    header_bytes = rest[4:4 + header_len]
    ciphertext = rest[4 + header_len:]
    if not header_bytes or not ciphertext:
        raise ExportError(i18n.t("export_import.damaged"))
    try:
        header = json.loads(header_bytes)
        salt = bytes.fromhex(header["salt"])
        nonce = bytes.fromhex(header["nonce"])
    except Exception:
        raise ExportError(i18n.t("export_import.damaged")) from None
    if header.get("kdf") != "scrypt" or header.get("cipher") != "AES-256-GCM":
        raise ExportError(i18n.t("export_import.unknown_format"))
    key = _derive_key(password, salt)
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, header_bytes)
    except Exception:
        raise ExportError(i18n.t("export_import.wrong_password")) from None


class ExportImport:
    def __init__(self, store, clock=time.time):
        self.store = store
        self.clock = clock

    # ---------- 导出 ----------
    def build_payload(self):
        accounts = {}
        for name in self.store.names():
            files = {}
            for filename in FILES:
                try:
                    if filename in ENCRYPTED_FILES:
                        raw = self.store.read_backup_raw(name, filename)
                    else:
                        path = os.path.join(self.store.acct_dir(name), filename)
                        with open(path, "rb") as f:
                            raw = f.read()
                except FileNotFoundError:
                    continue
                except OSError:
                    continue
                if raw is None:
                    # 解不开（钥匙没了）：这份文件不进导出包，导出照常进行
                    continue
                files[filename] = base64.b64encode(raw).decode("ascii")
            if files:
                accounts[name] = files
        return {"v": 1, "exported_at": int(self.clock()), "accounts": accounts}

    def export_bytes(self, password):
        payload = json.dumps(self.build_payload(), ensure_ascii=False,
                             sort_keys=True).encode("utf-8")
        return encrypt(payload, password)

    def export_to_file(self, password, directory=None):
        blob = self.export_bytes(password)
        directory = directory or default_export_dir()
        os.makedirs(directory, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(self.clock()))
        base = os.path.join(directory, f"shiftkey-{stamp}")
        path = base + EXPORT_SUFFIX
        n = 2
        while os.path.exists(path):     # 绝不覆盖已有文件
            path = f"{base}-{n}{EXPORT_SUFFIX}"
            n += 1
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(blob)
        return path, len(blob)

    # ---------- 导入 ----------
    def import_bytes(self, blob, password):
        payload = decrypt(blob, password)
        try:
            data = json.loads(payload)
        except Exception:
            raise ExportError(i18n.t("export_import.bad_json")) from None
        accounts = data.get("accounts")
        if not isinstance(accounts, dict):
            raise ExportError(i18n.t("export_import.no_accounts"))

        imported, skipped = [], []
        for name, files in accounts.items():
            if not isinstance(name, str) or not self.store.valid_user_name(name):
                continue
            if self.store.exists(name):
                skipped.append(name)
                continue
            if not isinstance(files, dict):
                continue
            target = self.store.acct_dir(name)
            os.makedirs(target, exist_ok=True)
            try:
                os.chmod(target, 0o700)
            except Exception:
                pass
            ok_account = True
            for filename in FILES:
                if filename not in files:
                    continue
                try:
                    raw = base64.b64decode(files[filename], validate=True)
                except Exception:
                    continue
                if filename in ENCRYPTED_FILES:
                    # 写进去以后按当前钥匙加密；目标是加密文件、钥匙又拿不到时
                    # store 会拒绝写（返回 False），这个账号不算导入成功
                    try:
                        written = self.store.write_backup_raw(name, filename, raw)
                    except Exception:
                        continue
                    if not written:
                        ok_account = False
                    continue
                if filename == notes.FILE:
                    # 备注不合格只跳过这一个文件，账号照常导入
                    text, why = notes.check(raw.decode("utf-8", "replace"))
                    if why:
                        continue
                    raw = text.encode("utf-8")
                path = os.path.join(target, filename)
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(raw)
                os.chmod(path, 0o600)
            if ok_account:
                imported.append(name)
        return {"imported": sorted(imported), "skipped": sorted(skipped)}


def default_export_dir():
    home = os.path.expanduser("~")
    downloads = os.path.join(home, "Downloads")
    return downloads if os.path.isdir(downloads) else home
