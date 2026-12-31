"""号池服务端自己走 Kiro 设备码登录（G）：直接调 AWS SSO OIDC，不装 kiro-cli。

实现在 backend/kiro_oidc.py（客户端设备令牌模式在目标机器上登录也用它），这里按文件加载同一份并重新导出原有名字。
号池端的 User-Agent（ShiftKey-pool/1.0）和 clientName（ShiftKey pool）是那边的默认值，和以前逐字节相同。
流程：注册客户端 -> 发起设备授权（得到登录网址和代码）-> 轮询取令牌 -> 查 Kiro 配置、邮箱、各区域额度
-> 拼成客户端装得上的令牌包（和 .skex 里一个账号同形）。格式依据见 records/t47-g-spike.md。
网络调用都走可替换的 post(url, headers, body) -> (状态码, 文字)，测试不联网。令牌只在返回值里，不写日志。
"""
from __future__ import annotations

import importlib.util
import os
import sys

_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend", "kiro_oidc.py")


def _load():
    name = "poolsvc._kiro_oidc"
    if name in sys.modules:
        return sys.modules[name]
    try:
        spec = importlib.util.spec_from_file_location(name, _PATH)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    except Exception:
        raise ImportError("号池服务需要 backend/kiro_oidc.py，请部署完整代码目录") from None
    sys.modules[name] = mod
    return mod


_m = _load()

SCOPES, DEFAULT_START_URL, DEFAULT_REGION, REGIONS = _m.SCOPES, _m.DEFAULT_START_URL, _m.DEFAULT_REGION, _m.REGIONS
_HOSTS, _SVC, _REGION_RE, _ARN_RE, _URL_RE = _m._HOSTS, _m._SVC, _m._REGION_RE, _m._ARN_RE, _m._URL_RE
GRANT, MAX_EXPIRES, POOL_UA, CLIENT_UA = _m.GRANT, _m.MAX_EXPIRES, _m.POOL_UA, _m.CLIENT_UA
_UA = POOL_UA
LoginError, _NoRedirect, http_post, _json, _oidc = _m.LoginError, _m._NoRedirect, _m.http_post, _m._json, _m._oidc
check_params, start, poll, _num, _kiro = _m.check_params, _m.start, _m.poll, _m._num, _m._kiro
_MODELS_SVC, _MODEL_RE, MODELS_PAGES = _m._MODELS_SVC, _m._MODEL_RE, _m.MODELS_PAGES
_kiro_raw, list_models = _m._kiro_raw, _m.list_models
_SECRET_RE, _why, profiles_and_usage, _fill, _b64 = _m._SECRET_RE, _m._why, _m.profiles_and_usage, _m._fill, _m._b64
_time, _state_row, state_tsv, build_files = _m._time, _m._state_row, _m.state_tsv, _m.build_files
credential_of, account_id, account_id_of, alias_of = _m.credential_of, _m.account_id, _m.account_id_of, _m.alias_of
