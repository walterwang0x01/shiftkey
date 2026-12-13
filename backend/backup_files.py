"""备份文件的加解密读写：保存、读取、导入导出、迁移全走这一层。

1.2.0 从 account_store 搬出来（这些函数 1.1.0 里没有），AccountStore 上留同名
的短方法转到这里，调用方和测试不用改；逻辑逐行照搬，不改行为。

文件内容以 SKENC1 开头就是密文，否则当明文；有钥匙就加密，拿不到钥匙时照旧
写明文。钥匙的生成和状态机在 backup_crypto，这里不碰钥匙串细节。
"""
from __future__ import annotations

import os
import tempfile

import backup_crypto
import os_select

# 这三个文件里是登录令牌或等价的登录材料，落盘时加密；
# state.tsv（STATE_KEYS 已确认无令牌）和 whoami.json 不含令牌，保持明文。
ENCRYPTED_FILES = ("token.hex", "devreg.hex", "auth_kv.tsv")


def _backup_key(store):
    """备份加密钥匙。返回 (key bytes 或 None, 状态)。"""
    return backup_crypto.get_key(runner=store.keychain_runner, accounts_dir=store.root)


def _read_backup_file(store, d, filename):
    """读一份备份文件。SKENC1 开头就解密，不是就当明文。

    返回 (text, state)：state "" = 正常；missing / unavailable = 加密文件
    在但钥匙现在拿不到（text 是 None）；"undecryptable" = 解不开（钥匙
    不对或文件被改过，text 是 None）。"""
    try:
        with open(os.path.join(d, filename), "rb") as f:
            blob = f.read()
    except Exception:
        return "", ""
    if not blob:
        return "", ""
    if not blob.startswith(backup_crypto.MAGIC):
        return blob.decode("utf-8", "surrogateescape"), ""
    key, state = _backup_key(store)
    if key is None:
        return None, state
    try:
        raw = backup_crypto.decrypt(blob, filename, key)
    except backup_crypto.DecryptError:
        return None, "undecryptable"
    return raw.decode("utf-8", "surrogateescape"), ""


def _target_is_encrypted(path):
    """目标文件存在且以 SKENC1 开头（是加密的）。

    返回 True 是加密、False 不是（含文件还不在）、None 是「说不准」（读不了）。
    读不了绝不能当成「不是加密的」：钥匙又拿不到时，那会拿明文把密文盖掉。"""
    try:
        with open(path, "rb") as f:
            return f.read(len(backup_crypto.MAGIC)).startswith(backup_crypto.MAGIC)
    except FileNotFoundError:
        return False
    except OSError:
        return None


def has_encrypted_target(store, d):
    """d 这份备份里，要加密落盘的那几个文件有没有任何一个现在就是加密的（或说不准）。"""
    for filename in ENCRYPTED_FILES:
        if _target_is_encrypted(os.path.join(d, filename)) is not False:
            return True
    return False


def can_write(store, d, filename):
    """目标现在写得进去吗：有钥匙就能写；拿不到钥匙时，目标不在或本来是明文才行。

    目标读不了算说不准，和「已经是加密的」一样按不能写处理。"""
    key, _state = _backup_key(store)
    if key is not None:
        return True
    return _target_is_encrypted(os.path.join(d, filename)) is False


def _write_backup_file(store, d, filename, text):
    """写一份备份文件：有钥匙就加密；拿不到钥匙时，目标已经是加密文件就不写
    （把密文换成明文，备份就再也解不开了），目标不在或本来是明文才写明文。

    返回 True = 写成了；False = 没写（目标文件一个字节都没动）。原子替换，0600。
    """
    path = os.path.join(d, filename)
    raw = text.encode("utf-8")
    key, _state = _backup_key(store)
    if key is not None:
        raw = backup_crypto.encrypt(raw, filename, key)
    elif _target_is_encrypted(path) is not False:
        # 已经是加密的，或者读不了说不准：不写，别拿明文盖掉它
        return False
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".bk-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        OS = os_select.current()
        OS.chmod_private(tmp, 0o600)
        OS.replace_file(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return True


def read_backup_raw(store, name, filename):
    """导出用：读一份备份文件的明文内容（原始字节）。解不开返回 None。"""
    text, _state = _read_backup_file(store, store.acct_dir(name), filename)
    if text is None:
        return None
    return text.encode("utf-8", "surrogateescape")


def write_backup_raw(store, name, filename, raw):
    """导入用：把一段明文内容写进备份文件（有钥匙就加密）。

    返回 False = 没写成（目标是加密文件、钥匙又拿不到），调用方要当失败。"""
    return _write_backup_file(store, store.acct_dir(name), filename,
                              raw.decode("utf-8", "surrogateescape"))


def backup_locked(store, name):
    """这份备份的 token.hex 是加密的、而钥匙现在解不开它。

    返回 (锁没锁, 状态)：状态 missing = 钥匙没了；unavailable = 钥匙串暂时读不到。"""
    try:
        with open(os.path.join(store.acct_dir(name), "token.hex"), "rb") as f:
            head = f.read(len(backup_crypto.MAGIC))
    except OSError:
        return False, ""
    if not head.startswith(backup_crypto.MAGIC):
        return False, ""
    _key, state = _backup_key(store)
    if state == backup_crypto.MISSING:
        return True, backup_crypto.MISSING
    if state == backup_crypto.UNAVAILABLE:
        return True, backup_crypto.UNAVAILABLE
    return False, ""


def _is_plaintext_backup(path):
    """文件存在、非空、还不是加密格式。"""
    try:
        with open(path, "rb") as f:
            head = f.read(len(backup_crypto.MAGIC))
    except OSError:
        return False
    return bool(head) and not head.startswith(backup_crypto.MAGIC)


def migrate_backups_to_encrypted(store):
    """把还是明文的备份文件加密迁移。一次一个文件：先写加密的临时文件，
    读回来解密和原文逐字节比，一样才原子替换；不一样或任何一步失败都
    保住原文件，留着明文。返回 [(备份名, 文件名, 换没换成, 原因)]，
    原因是 i18n 键或钥匙状态（missing / unavailable）。"""
    out = []
    if not os.path.isdir(store.root):
        return out
    key, state = _backup_key(store)
    if key is None:
        # 这次不动任何文件：把还没迁移的列出来，交给调用方记最近记录
        for name in store.names():
            for filename in ENCRYPTED_FILES:
                if _is_plaintext_backup(os.path.join(store.acct_dir(name), filename)):
                    out.append((name, filename, False, state))
        return out
    for name in store.names():
        d = store.acct_dir(name)
        for filename in ENCRYPTED_FILES:
            path = os.path.join(d, filename)
            try:
                with open(path, "rb") as f:
                    raw = f.read()
            except FileNotFoundError:
                continue
            except OSError:
                out.append((name, filename, False, "account_store.migrate_failed"))
                continue
            if not raw or not _is_plaintext_backup(path):
                continue
            blob = backup_crypto.encrypt(raw, filename, key)
            tmp = path + ".migrating"
            try:
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(blob)
                OS = os_select.current()
                OS.chmod_private(tmp, 0o600)
                with open(tmp, "rb") as f:
                    check = f.read()
                decrypted = backup_crypto.decrypt(check, filename, key)
                if decrypted != raw:
                    raise backup_crypto.DecryptError("verify")
                OS.replace_file(tmp, path)
                out.append((name, filename, True, ""))
            except Exception:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                out.append((name, filename, False, "account_store.migrate_verify_failed"))
    return out
