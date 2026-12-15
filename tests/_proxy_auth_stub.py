"""kiro_crew.apps.proxy_auth 的替身：只在没装 Kiro Crew 的机器上用（比如纯 venv 的 Linux）。

后台的 proxy_guard 要 import kiro_crew.apps.proxy_auth，装不上就一律 401，
所有走 HTTP 的测试都会红。这里按 proxy_guard 文件头写的签名串做同一套检查：
±60 秒、HMAC-SHA256、同一个 nonce 只收一次。真的 kiro_crew 在时不装替身。
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import sys
import threading
import time
import types

_SKEW = 60


class ProxyPrincipalReplayCache:
    def __init__(self, *, max_entries=4096):
        self._max = max_entries
        self._seen = {}
        self._lock = threading.Lock()

    def accept(self, request_id, *, expires_at, now):
        with self._lock:
            for key in [k for k, v in self._seen.items() if v < now]:
                del self._seen[key]
            if request_id in self._seen or len(self._seen) >= self._max:
                return False
            self._seen[request_id] = expires_at
            return True


def verify_proxy_request_v2(header_value, nonce, *, method, target, body,
                            replay_cache, secret=None, now=None):
    key = secret if secret is not None else os.environ.get("KIROCREW_PROXY_SECRET", "")
    if not key or replay_cache is None or not header_value or not re.fullmatch(r"[0-9a-f]{32}", nonce or ""):
        return False
    ts_str, _, signature = header_value.partition(":")
    if not (ts_str.isascii() and ts_str.isdigit()) or not signature:
        return False
    clock = time.time() if now is None else now
    if not clock - _SKEW <= int(ts_str) <= clock + _SKEW:
        return False
    message = f"v2:{ts_str}:{nonce}:{method}:{target}:{hashlib.sha256(body or b'').hexdigest()}"
    expected = hmac.new(key.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected.encode(), signature.encode("utf-8", "surrogatepass")):
        return False
    return replay_cache.accept(nonce, expires_at=int(ts_str) + _SKEW, now=clock)


def install():
    """kiro_crew 导得进就什么都不做；导不进才把替身放进 sys.modules。"""
    try:
        import kiro_crew.apps.proxy_auth  # noqa: F401
        return False
    except Exception:
        pass
    mod = types.ModuleType("kiro_crew.apps.proxy_auth")
    mod.ProxyPrincipalReplayCache = ProxyPrincipalReplayCache
    mod.verify_proxy_request_v2 = verify_proxy_request_v2
    for name in ("kiro_crew", "kiro_crew.apps"):
        sys.modules.setdefault(name, types.ModuleType(name))
    sys.modules["kiro_crew.apps.proxy_auth"] = mod
    return True
