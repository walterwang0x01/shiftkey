"""短期令牌（J）：号池只给设备发访问令牌和过期时间，长期刷新令牌只留在号池，由号池自己去刷新。

库里存的令牌包 {"kind","data_b64","version"} 不变（长期令牌在里面）。发给设备的是 short_of() 的结果：
令牌 JSON 里没有 refresh_token，登录表 auth_kv 里的令牌行和 token.hex 同步改掉，其余文件原样；
version 取访问令牌的过期时刻（整数秒），每刷新一次变大，设备据此知道有新令牌。
刷新用 AWS SSO OIDC 的 refresh_token 授权，网络调用走可替换的 post(url, headers, body)，测试不联网。

shortcut: 令牌包或令牌行认不出来（不是 kiro-cli 的 JSON 令牌）时原样放行并写一行日志，不拦；
正式入池的号都是 kiro-cli 的 JSON 令牌（push 和页面登录都是），要更严就在这里改成拒绝。
"""
from __future__ import annotations

import base64
import json
import re
from datetime import datetime, timezone

from . import kiro_login

TOKEN_ROW = "kirocli:odic:token"
REFRESH_BEFORE_SECS = 35 * 60       # 访问令牌剩余不到这么久就刷新：设备续发 10 分钟一次，新令牌到设备时旧的还剩 25 分钟以上
MIN_LEFT_SECS = 120                 # 剩余不到这么久就不发了（发过去马上过期），让设备下一轮再来
_PERMANENT = {"invalid_grant", "invalid_client", "unauthorized_client", "expired_token", "access_denied",
              "invalid_scope"}
_FRAC = re.compile(r"(\.\d{6})\d+")


class RefreshError(Exception):
    """刷新长期令牌失败。permanent=True：号池拿不到新令牌了（令牌被撤销、过期），号要重新登录；
    False：网络或服务暂时不行，下一轮再试。"""

    def __init__(self, permanent: bool, text: str):
        super().__init__(text)
        self.permanent = permanent


def _unb64(s):
    return base64.b64decode(s, validate=True)


def _parse(stored: dict):
    """令牌包 -> (外层 data, 账号名, files, 令牌 JSON)。认不出来抛 ValueError。"""
    data = json.loads(_unb64(stored["data_b64"]))
    accounts = data["accounts"]
    if not isinstance(accounts, dict) or len(accounts) != 1:
        raise ValueError("accounts")
    name, files = next(iter(accounts.items()))
    tok = json.loads(bytes.fromhex(_unb64(files["token.hex"]).decode()))
    if not isinstance(tok, dict):
        raise ValueError("token")
    return data, name, files, tok


def _b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode("ascii")


def _kv_with(files: dict, tok_json: str) -> str:
    """auth_kv.tsv 里令牌那一行换成新的，别的行原样。"""
    hexed = tok_json.encode().hex().upper()
    out, seen = [], False
    for line in _unb64(files["auth_kv.tsv"]).decode().splitlines():
        if line.split("\t", 1)[0] == TOKEN_ROW:
            line, seen = "%s\t%s" % (TOKEN_ROW, hexed), True
        out.append(line)
    if not seen:
        out.append("%s\t%s" % (TOKEN_ROW, hexed))
    return "\n".join(out) + "\n"


def _repack(stored: dict, data: dict, name: str, files: dict, tok: dict, **extra) -> dict:
    tok_json = json.dumps(tok, separators=(",", ":"))
    files = dict(files, **{"token.hex": _b64(tok_json.encode().hex()),
                           "auth_kv.tsv": _b64(_kv_with(files, tok_json))})
    raw = json.dumps(dict(data, accounts={name: files}), ensure_ascii=False, sort_keys=True).encode("utf-8")
    return dict(stored, data_b64=base64.b64encode(raw).decode("ascii"), **extra)


def expires_epoch(tok: dict):
    """令牌 JSON 里的 expires_at（kiro-cli 写的 RFC 3339，小数位可能很长）-> 秒；读不出返回 None。"""
    v = tok.get("expires_at")
    if not isinstance(v, str):
        return None
    try:
        return datetime.fromisoformat(_FRAC.sub(r"\1", v).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def access_expiry(stored: dict):
    """库里这个号的访问令牌什么时候过期；认不出返回 None。"""
    try:
        return expires_epoch(_parse(stored)[3])
    except (KeyError, ValueError, TypeError):
        return None


def has_refresh_token(stored: dict) -> bool:
    try:
        return bool(_parse(stored)[3].get("refresh_token"))
    except (KeyError, ValueError, TypeError):
        return False


def short_of(stored: dict, log=None) -> dict:
    """发给设备的令牌包：去掉长期令牌，version 换成过期时刻。认不出来原样放行（见模块说明）。"""
    try:
        data, name, files, tok = _parse(stored)
    except (KeyError, ValueError, TypeError):
        if log:
            log.warning("short_token: credential not recognised, passed through")
        return dict(stored)
    exp = expires_epoch(tok)
    if "refresh_token" in tok:
        out = _repack(stored, data, name, files, {k: v for k, v in tok.items() if k != "refresh_token"}, kind="short")
    else:
        out = dict(stored, kind="short")        # 没有长期令牌可去：令牌行原样不动（不改写格式）
    if exp is not None:
        out["version"] = int(exp)
        out["expires_at"] = datetime.fromtimestamp(exp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return out


def refresh(stored: dict, post=kiro_login.http_post, now: float = 0.0) -> dict:
    """用长期令牌换一个新的访问令牌，返回新的令牌包（要存回库）。失败抛 RefreshError。"""
    try:
        data, name, files, tok = _parse(stored)
        reg = json.loads(bytes.fromhex(_unb64(files["devreg.hex"]).decode()))
        refresh_token, region = tok["refresh_token"], tok["region"]
        client_id, client_secret = reg["client_id"], reg["client_secret"]
    except (KeyError, ValueError, TypeError):
        raise RefreshError(True, "令牌包里没有刷新所需的内容") from None
    if not isinstance(region, str) or not kiro_login._REGION_RE.fullmatch(region) or not refresh_token:
        raise RefreshError(True, "令牌包里的区域或刷新令牌不对")
    try:
        status, body = kiro_login._oidc(region, "/token", {"clientId": client_id, "clientSecret": client_secret,
                                                           "grantType": "refresh_token",
                                                           "refreshToken": refresh_token}, post)
    except kiro_login.LoginError:
        raise RefreshError(False, "连不上 AWS") from None
    if status == 200 and body.get("accessToken"):
        life = max(60, min(int(body.get("expiresIn") or 3600), 86400))
        new = dict(tok, access_token=body["accessToken"], expires_at=kiro_login._time(now + life))
        if body.get("refreshToken"):
            new["refresh_token"] = body["refreshToken"]        # AWS 换了新的长期令牌就跟着换
        return _repack(stored, data, name, files, new)
    if status in (400, 401, 403) and body.get("error") in _PERMANENT:
        raise RefreshError(True, "AWS 说长期令牌不能用了：%s" % body.get("error"))
    raise RefreshError(False, "刷新暂时没成功（HTTP %s）" % status)
