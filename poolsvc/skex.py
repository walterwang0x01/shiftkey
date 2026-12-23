"""读 .skex 导出文件（H）：服务端自己解开，不依赖 backend/（镜像里只有 poolsvc）。

格式和 backend/export_import.py 一致（测试里用它的 encrypt 造文件，格式漂移会立刻红）：
    b"SHIFTKEY1\\n" | 4 字节大端头长度 | 头部 JSON | 密文   （AES-256-GCM，scrypt 派生钥匙，头部做 AAD）
解开后是 {"v":1,"accounts":{名字: {文件名: base64}}}。服务端不信里面的账号编号：
用 whoami.json 里的邮箱和登录地址自己算指纹（算法同 backend/pool_cmd_admin.account_id_of）。
口令只在调用参数里，不存、不写日志；所有失败都只抛 SkexError，文字固定，不区分口令错和文件坏。
"""
from __future__ import annotations

import base64
import hashlib
import json
import struct

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"SHIFTKEY1\n"
MAX_ACCOUNTS = 20
MAX_FILE_B64 = 256 * 1024
FILES = ("token.hex", "devreg.hex", "auth_kv.tsv", "state.tsv", "whoami.json", "note.txt")
_MAX_KDF_N = 2 ** 16          # 头部里的 KDF 参数不可信：封顶，防被拿来耗内存
MESSAGE = "文件打不开：口令不对或文件损坏"


UNSUPPORTED_MESSAGE = ("令牌包格式认不出：要有 token.hex 和 auth_kv.tsv，令牌行（kirocli:odic:token）是 kiro-cli 的 JSON，"
                       "别的登录行里不能带刷新令牌。请在已登录的电脑上重新导出")


class SkexUnsupported(Exception):
    """文件能解开，但某个账号的令牌包号池不能代管（去不掉长期令牌）。文字固定，不带令牌内容。"""

    def __init__(self):
        super().__init__(UNSUPPORTED_MESSAGE)


class SkexError(Exception):
    """任何解不开或内容不合格的情况。文字固定。"""

    def __init__(self):
        super().__init__(MESSAGE)


def decrypt(blob: bytes, password: str) -> dict:
    if not password or not blob.startswith(MAGIC) or len(blob) < len(MAGIC) + 4:
        raise SkexError()
    rest = blob[len(MAGIC):]
    (hlen,) = struct.unpack(">I", rest[:4])
    header_bytes, ciphertext = rest[4:4 + hlen], rest[4 + hlen:]
    try:
        header = json.loads(header_bytes)
        salt, nonce = bytes.fromhex(header["salt"]), bytes.fromhex(header["nonce"])
        n, r, p = int(header["n"]), int(header["r"]), int(header["p"])
        if header.get("kdf") != "scrypt" or header.get("cipher") != "AES-256-GCM" or len(nonce) != 12 \
                or not (2 <= n <= _MAX_KDF_N) or n & (n - 1) or not (1 <= r <= 16) or not (1 <= p <= 4):
            raise ValueError
        key = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=32, maxmem=256 * 1024 * 1024)
        data = json.loads(AESGCM(key).decrypt(nonce, ciphertext, header_bytes))
    except Exception:
        raise SkexError() from None
    if not isinstance(data, dict) or not isinstance(data.get("accounts"), dict):
        raise SkexError()
    return data


def account_id_of(email: str, start_url: str) -> str:
    return "acc_" + hashlib.sha256(("%s\n%s" % (email.strip().lower(), start_url.strip().rstrip("/").lower()))
                                   .encode("utf-8")).hexdigest()[:16]


def _whoami(files: dict):
    """(邮箱, 登录地址)；认不出抛 SkexError。"""
    try:
        head = json.loads(base64.b64decode(files["whoami.json"], validate=True).decode("utf-8").splitlines()[0])
        email, start = head.get("email") or "", head.get("startUrl") or head.get("start_url") or ""
        if not isinstance(email, str) or not email.strip() or not isinstance(start, str):
            raise ValueError
        return email, start
    except Exception:
        raise SkexError() from None


def accounts_of(data: dict) -> list[dict]:
    """解开的内容 -> 入池条目 [{account_id, alias, credential}]。条数、文件大小超限或缺身份都当文件坏。"""
    accounts = data["accounts"]
    if not accounts or len(accounts) > MAX_ACCOUNTS:
        raise SkexError()
    out, seen = [], set()
    for name, files in accounts.items():
        if not isinstance(name, str) or not isinstance(files, dict):
            raise SkexError()
        clean = {}
        for fn, v in files.items():
            if fn in FILES:
                if not isinstance(v, str) or len(v) > MAX_FILE_B64:
                    raise SkexError()
                clean[fn] = v
        if "whoami.json" not in clean or "auth_kv.tsv" not in clean and "token.hex" not in clean:
            raise SkexError()
        aid = account_id_of(*_whoami(clean))
        from . import short_token       # 放在函数里：short_token 经 kiro_login 反过来引用本模块
        raw = json.dumps({"v": 1, "accounts": {name: clean}}, ensure_ascii=False, sort_keys=True).encode("utf-8")
        try:
            short_token.check({"data_b64": base64.b64encode(raw).decode("ascii")})
        except short_token.Unsupported:
            raise SkexUnsupported() from None
        if aid in seen:
            raise SkexError()
        seen.add(aid)
        alias = name.strip() if name.strip() and len(name) <= 64 and "@" not in name else aid
        raw = json.dumps({"v": 1, "accounts": {alias: clean}}, ensure_ascii=False, sort_keys=True).encode("utf-8")
        out.append({"account_id": aid, "alias": alias,
                    "credential": {"kind": "full", "data_b64": base64.b64encode(raw).decode("ascii")}})
    return out
