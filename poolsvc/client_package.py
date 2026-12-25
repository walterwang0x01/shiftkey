"""号池客户端程序包：由号池服务从自己部署的代码里打出来，客户端自动升级时下载。

程序包的内容、指纹、打包算法都在 backend/pool_build.py（客户端和服务端共用，只用标准库），这里只负责：
  - 找到号池服务自己部署的代码目录（默认是本文件所在仓库的根；测试可用 app.services["client_package_dir"] 换掉）
  - 打包并缓存（同一份代码 60 秒内不重复读盘打包）
号池镜像里要有 backend/ 和 app.json（见 Dockerfile）；没有就不提供升级包，客户端什么都不做。
"""
from __future__ import annotations

import hashlib
import importlib.util
import os
import threading
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_SECS = 60
_lock = threading.Lock()
_cache = {}
_mod = {}


def _build_mod():
    if "m" not in _mod:
        path = os.path.join(REPO_ROOT, "backend", "pool_build.py")
        spec = importlib.util.spec_from_file_location("_poolsvc_pool_build", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _mod["m"] = mod
    return _mod["m"]


def latest(app):
    """号池现在要求的客户端程序包：{fp, build, sha256, size, path, data}；没有可打包的代码返回 None。"""
    base = app.services.get("client_package_dir") or REPO_ROOT
    now = time.monotonic()
    with _lock:
        hit = _cache.get(base)
        if hit and now - hit[0] < CACHE_SECS:
            return hit[1]
        try:
            pb = _build_mod()
            files = pb.collect(base)
            if "backend/cli.py" not in files or "app.json" not in files:
                pkg = None
            else:
                data = pb.pack(files)
                fp = pb.fingerprint(files)
                pkg = {"fp": fp, "build": pb.build_id(files), "sha256": hashlib.sha256(data).hexdigest(),
                       "size": len(data), "path": "/api/v1/client/package/" + fp, "data": data}
                if len(data) > pb.MAX_PACKAGE:
                    pkg = None
        except Exception:
            pkg = None
        _cache[base] = (now, pkg)
        return pkg


def public_view(pkg):
    """给客户端看的升级信息（不含包本身）。"""
    return {k: pkg[k] for k in ("fp", "build", "sha256", "size", "path")}


def restart_pending(pkg, build, pending, revoked=False):
    """磁盘上已换成号池要的版本、进程还是旧的（等重启）。"""
    return client_outdated(pkg, build, revoked) and not client_outdated(pkg, pending, revoked)


def client_outdated(pkg, build, revoked=False):
    """这台设备的客户端是不是旧的：没有可比的程序包、或设备已吊销返回 False；
    老客户端不报版本（build 为空）也算旧；版本号末尾的 12 位指纹和号池要求的不同算旧。"""
    if pkg is None or revoked:
        return False
    return not (isinstance(build, str) and build.endswith("+" + pkg["fp"][:12]))
