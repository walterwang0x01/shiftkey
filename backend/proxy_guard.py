"""后台请求验签。

网关把 /apps/<app>/api/* 代理到本进程时会带 v2 签名；本机任何别的程序都带不出
这个签名。所以除了网关探活用的 /health，其余请求一律验签，不通过就 401。

签名串（网关侧）::

    X-KiroCrew-Proxy-V2: <ts>:hmac_sha256(secret, "v2:<ts>:<nonce>:<method>:<target>:<sha256(body)>")

`<target>` 是原样的请求行目标，在 http.server 里就是 `self.path`（含查询串）。
同一个 nonce 只接受一次，所以 replay cache 必须是整个进程共用的一个。

导入失败时一律拒绝（fail closed）：宁可全部 401，也不放过未验签的请求。
"""
from __future__ import annotations

try:  # 后台跑在 Kiro Crew 自带解释器上，模块一定在
    from kiro_crew.apps.proxy_auth import (
        ProxyPrincipalReplayCache,
        verify_proxy_request_v2,
    )

    AVAILABLE = True
except Exception:  # pragma: no cover - 只在不完整的解释器里发生
    ProxyPrincipalReplayCache = None  # type: ignore[assignment]
    verify_proxy_request_v2 = None  # type: ignore[assignment]
    AVAILABLE = False

HEADER_SIGNATURE = "X-KiroCrew-Proxy-V2"
HEADER_NONCE = "X-KiroCrew-Proxy-Nonce"

REPLAYS = ProxyPrincipalReplayCache() if AVAILABLE else None


def reset_replays():
    """测试用：换一个干净的 replay cache。"""
    global REPLAYS
    REPLAYS = ProxyPrincipalReplayCache() if AVAILABLE else None
    return REPLAYS


def verify(headers, method, target, body, replays=None, secret=None):
    """验一个请求。headers 需要 .get(name, default)。"""
    if not AVAILABLE:
        return False
    cache = REPLAYS if replays is None else replays
    signature = headers.get(HEADER_SIGNATURE, "") or ""
    nonce = headers.get(HEADER_NONCE, "") or ""
    try:
        return bool(verify_proxy_request_v2(
            signature, nonce,
            method=method,
            target=target,
            body=body or b"",
            replay_cache=cache,
            secret=secret,
        ))
    except Exception:
        return False
