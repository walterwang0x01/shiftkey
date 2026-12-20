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
import shutil
import struct
import time

try:
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
except ImportError:      # 极简的 Python 里可能没有这个模块
    Scrypt = None

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import account_store
import i18n
import notes
import os_select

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
    def build_payload(self, names=None):
        accounts = {}
        for name in self.store.names():
            if names is not None and name not in names:
                continue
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

    def export_bytes(self, password, names=None):
        payload = json.dumps(self.build_payload(names), ensure_ascii=False,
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

        known, _unknown = _local_index(self.store)
        # 文件里所有名字（不管合不合规）都算被占了，改名时不取它们
        taken = {name for name in accounts if isinstance(name, str)}
        imported, skipped, renamed = [], [], []
        already, invalid, failed = [], [], []
        for name, files in sorted(accounts.items(),
                                  key=lambda pair: pair[0] if isinstance(pair[0], str)
                                  else repr(pair[0])):
            if not isinstance(name, str) or not self.store.valid_user_name(name) \
                    or not isinstance(files, dict):
                invalid.append(name if isinstance(name, str) else repr(name))
                continue
            key = _identity_of_files(files)
            if key is not None and key in known:
                # 本机已经有这个号，或者这个文件前面刚导进这个号
                already.append([name, known[key]])
                continue
            if self.store.exists(name):
                local_key = _local_key(self.store, name)
                if key is not None and local_key is not None and key != local_key:
                    new_name = _rename_for(self.store, name, taken)
                    if _write_account(self.store, new_name, files):
                        renamed.append([name, new_name])
                        imported.append(new_name)
                        known[key] = new_name
                    else:
                        failed.append(name)
                    continue
                # 有一边认不出：照旧按名字，同名跳过
                skipped.append(name)
                continue
            if _write_account(self.store, name, files):
                imported.append(name)
                if key is not None:
                    known[key] = name
            else:
                failed.append(name)
        result = {"imported": sorted(imported), "skipped": sorted(skipped)}
        if renamed:
            result["renamed"] = renamed
        if already:
            result["already"] = already
        if invalid:
            result["invalid"] = sorted(invalid)
        if failed:
            result["failed"] = sorted(failed)
        return result


def _identity_of_files(files):
    """导出文件里一个账号的 files 认得出的 login_key；认不出返回 None。

    whoami.json 从 base64 解开按 UTF-8 读；没有、解不开、里面没有邮箱都算认不出。"""
    item = files.get("whoami.json") if isinstance(files, dict) else None
    if not isinstance(item, str):
        return None
    try:
        text = base64.b64decode(item, validate=True).decode("utf-8")
    except Exception:
        return None
    return account_store.login_key(account_store.parse_whoami(text))


def _local_key(store, name):
    """本机这份备份的 login_key；没有 whoami.json 或里面没邮箱返回 None。

    只读文件，读法照 usage_curve._email_of；不跑 kiro-cli，不调 list_accounts。"""
    text = store._read_text(os.path.join(store.acct_dir(name), "whoami.json"))
    return account_store.login_key(account_store.parse_whoami(text))


def _local_index(store):
    """本机索引：(认得出的 {login_key: 本机名字}, 认不出的名字集合)。

    只看 store.names()（点开头的内部备份不算），只读 whoami.json。同一个号有几份
    备份时取名字排序最前的那个，所以每次一样。"""
    known, unknown = {}, set()
    for name in store.names():
        key = _local_key(store, name)
        if key is None:
            unknown.add(name)
        elif key not in known:
            known[key] = name
    return known, unknown


def _rename_for(store, name, taken):
    """同名不同号时的新名字：原名-n，n 从 2 起取最小、合规、没被占的。

    taken 是导入文件里的所有名字；本机已有的目录用 os.path.exists 查（前面写完的
    改名账号这时已经在磁盘上，所以两个人不会取到同一个新名字）。原名太长就从后面
    截短到新名字合规为止。"""
    n = 2
    while True:
        suffix = "-" + str(n)
        base = name
        while base and not account_store.user_name_ok(base + suffix):
            base = base[:-1]
        candidate = base + suffix
        if (account_store.user_name_ok(candidate) and candidate not in taken
                and not os.path.exists(store.acct_dir(candidate))):
            return candidate
        n += 1


def _write_account(store, name, files):
    """把一个账号写进本机备份目录，写成返回 True，写失败返回 False。

    失败时只删这次自己新建的那个目录；开始前就存在的路径（包括是个普通文件）不删。
    解不开的 base64、不合格的 note.txt、不认识的文件名只跳过那一个文件，不算失败。"""
    target = store.acct_dir(name)
    created = False
    if not os.path.isdir(target):
        try:
            os.makedirs(target)
            created = True
        except OSError:
            return False
    ok = True
    try:
        OS = os_select.current()
        OS.chmod_private(target, 0o700)
        for filename in FILES:
            if filename not in files:
                continue
            try:
                raw = base64.b64decode(files[filename], validate=True)
            except Exception:
                continue
            if filename in ENCRYPTED_FILES:
                # 目标是加密文件、钥匙又拿不到时 store 返回 False，这个账号算失败
                try:
                    written = store.write_backup_raw(name, filename, raw)
                except Exception:
                    ok = False
                    break
                if not written:
                    ok = False
                    break
                continue
            if filename == notes.FILE:
                text, why = notes.check(raw.decode("utf-8", "replace"))
                if why:
                    continue
                raw = text.encode("utf-8")
            path = os.path.join(target, filename)
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(raw)
                OS.chmod_private(path, 0o600)
            except OSError:
                ok = False
                break
    except OSError:
        ok = False
    if not ok and created:
        shutil.rmtree(target, ignore_errors=True)
    return ok


def default_export_dir():
    home = os.path.expanduser("~")
    downloads = os.path.join(home, "Downloads")
    return downloads if os.path.isdir(downloads) else home


def import_message(result):
    """导入结果的说明文字：网页和命令行共用。"""
    msg = i18n.t("server.imported_count", count=len(result["imported"]))
    if result["skipped"]:
        msg += (i18n.t("server.skipped_same_name", count=len(result["skipped"]))
            + i18n.t("server.name_joiner").join(result["skipped"]))
    joiner = i18n.t("server.name_joiner")
    if result.get("renamed"):
        pairs = [i18n.t("server.import_rename_pair", old=o, new=n)
                 for o, n in result["renamed"]]
        msg += i18n.t("server.import_renamed", count=len(pairs)) + joiner.join(pairs)
    if result.get("already"):
        items = [n if n == here else i18n.t("server.import_already_other",
                                            name=n, local=here)
                 for n, here in result["already"]]
        msg += i18n.t("server.import_already", count=len(items)) + joiner.join(items)
        if any(n == here for n, here in result["already"]):
            msg += i18n.t("server.import_already_hint")
    for key, names in (("server.import_invalid", result.get("invalid")),
                       ("server.import_not_written", result.get("failed"))):
        if names: msg += i18n.t(key, count=len(names)) + joiner.join(names)
    return msg
