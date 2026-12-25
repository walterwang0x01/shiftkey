"""号池客户端程序包：算版本指纹、打包、拆包。只用标准库，客户端和号池服务共用这一份。

程序包 = backend 目录下的 *.py（不含子目录）、poolsvc/install_client.sh、app.json。
指纹 = 按路径排序的「路径 + 文件内容 sha256」再取 sha256；两边算法一样，所以客户端能和服务端比。
拆包只认上面这几种名字的普通文件，别的一律拒绝（不会写到程序目录以外）。
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import re
import tarfile

PKG_RE = re.compile(r"^(backend/[A-Za-z0-9_]{1,60}\.py|poolsvc/install_client\.sh|app\.json)$")
EXTRA_FILES = ("poolsvc/install_client.sh", "app.json")
MAX_FILE = 2 * 1024 * 1024
MAX_FILES = 200
MAX_TAR = 12 * 1024 * 1024
MAX_PACKAGE = 6 * 1024 * 1024       # 压缩后的包大小上限，下载时也用它封顶


def program_dir():
    """本程序所在目录（backend 的上一层）。"""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def collect(base):
    """读 base 下属于程序包的文件 -> {相对路径: 内容}。"""
    out = {}
    folder = os.path.join(base, "backend")
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        names = []
    rels = ["backend/" + n for n in names] + list(EXTRA_FILES)
    for rel in rels:
        path = os.path.join(base, *rel.split("/"))
        if not PKG_RE.match(rel) or os.path.islink(path) or not os.path.isfile(path):
            continue
        try:
            with open(path, "rb") as f:
                out[rel] = f.read(MAX_FILE + 1)
        except OSError:
            continue
        if len(out[rel]) > MAX_FILE:
            del out[rel]
    return out


def fingerprint(files):
    """程序包指纹（完整 64 位十六进制）。"""
    h = hashlib.sha256()
    for rel in sorted(files):
        h.update(rel.encode("utf-8") + b"\0" + hashlib.sha256(files[rel]).hexdigest().encode("ascii") + b"\n")
    return h.hexdigest()


def app_version(files):
    try:
        v = json.loads(files["app.json"].decode("utf-8")).get("version")
        return v if isinstance(v, str) and re.fullmatch(r"[0-9A-Za-z.-]{1,20}", v) else "0"
    except (KeyError, ValueError, UnicodeDecodeError, AttributeError):
        return "0"


def build_id(files):
    """给人看、也放进请求头的版本号：app.json 版本号加指纹前 12 位。"""
    return "%s+%s" % (app_version(files), fingerprint(files)[:12])


def pack(files):
    """打成 tar.gz。同样的内容永远打出同样的字节（时间、属主都固定），sha256 才稳定。"""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for rel in sorted(files):
            info = tarfile.TarInfo(rel)
            info.size, info.mtime, info.mode = len(files[rel]), 0, 0o644
            tar.addfile(info, io.BytesIO(files[rel]))
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode="wb", mtime=0) as gz:
        gz.write(raw.getvalue())
    return out.getvalue()


def unpack(data):
    """拆 tar.gz -> {相对路径: 内容}。名字、类型、大小、个数不合格就抛 ValueError，什么都不返回。"""
    if not isinstance(data, (bytes, bytearray)) or len(data) > MAX_PACKAGE:
        raise ValueError("size")
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(bytes(data)), mode="rb") as gz:
            raw = gz.read(MAX_TAR + 1)
    except (OSError, EOFError) as exc:
        raise ValueError("gzip") from exc
    if len(raw) > MAX_TAR:
        raise ValueError("too_big")
    out = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as tar:
            for m in tar.getmembers():
                if not m.isreg() or not PKG_RE.match(m.name) or m.name in out or m.size > MAX_FILE or len(out) >= MAX_FILES:
                    raise ValueError("member")
                f = tar.extractfile(m)
                out[m.name] = f.read(MAX_FILE + 1) if f else b""
                if len(out[m.name]) != m.size:
                    raise ValueError("member")
    except tarfile.TarError as exc:
        raise ValueError("tar") from exc
    if "backend/cli.py" not in out:
        raise ValueError("no_cli")
    return out


_LOCAL = {}
_PENDING = {"id": ""}


def set_pending(build):
    """磁盘上已换好、这个进程还没重启的版本（pool_upgrade 设）；空串表示没有。请求头 X-Client-Pending-Build 带它。"""
    _PENDING["id"] = build or ""


def pending_build():
    return _PENDING["id"]


def local_build():
    """本机程序的版本号（每个进程只算一次）；读不出返回空串。"""
    if "id" not in _LOCAL:
        try:
            _LOCAL["id"] = build_id(collect(program_dir()))
        except Exception:
            _LOCAL["id"] = ""
    return _LOCAL["id"]
