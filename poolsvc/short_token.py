"""短期令牌（J）：号池只给设备发访问令牌和过期时间，长期刷新令牌只留在号池，由号池自己去刷新。

库里存的令牌包 {"kind","data_b64","version"} 不变（长期令牌在里面）。发给设备的是 short_of() 的结果：
令牌 JSON 里没有 refresh_token，登录表 auth_kv 里的令牌行和 token.hex 同步改掉，其余文件原样；
version 取访问令牌的过期时刻（整数秒），每刷新一次变大，设备据此知道有新令牌。
刷新用 AWS SSO OIDC 的 refresh_token 授权，网络调用走可替换的 post(url, headers, body)，测试不联网。

令牌包认不出来（缺 token.hex 或 auth_kv.tsv、令牌行不是 kiro-cli 的 JSON 令牌、别的登录行里带着刷新令牌）一律不发、不收：
short_of 抛 Unsupported，借号接口回 503 credential_unsupported，入池时拒收。
"""
from __future__ import annotations

import base64
import json
import re
from datetime import datetime, timezone

from . import kiro_login

TOKEN_ROW = "kirocli:odic:token"
DEVREG_ROW = "kirocli:odic:device-registration"
REFRESH_BEFORE_SECS = 35 * 60       # 访问令牌剩余不到这么久就刷新：设备续发 10 分钟一次，新令牌到设备时旧的还剩 25 分钟以上
MAX_LIFE_SECS = 3600                # 库里记的访问令牌有效期上限；设备手里令牌的真实失效时间以 AWS 为准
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


class Unsupported(ValueError):
    """令牌包的格式认不出来，不能保证去得掉长期令牌。reason 只写哪里不对，不带令牌内容。"""


def _unb64(s):
    return base64.b64decode(s, validate=True)


def _b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode("ascii")


def _json_obj(text: str):
    obj = json.loads(text)
    if not isinstance(obj, dict):
        raise ValueError("not an object")
    return obj


def _parse(stored: dict):
    """令牌包 -> (外层 data, 账号名, files, token.hex 里的令牌 JSON, auth_kv 里令牌行的 JSON)。
    要求 token.hex 和 auth_kv.tsv 都在、都是明文，令牌行（kirocli:odic:token）是 JSON；
    别的登录行（设备注册之外）里出现 refresh 字样就当认不出，免得长期令牌从那一行漏出去。认不出抛 Unsupported。"""
    try:
        data = json.loads(_unb64(stored["data_b64"]))
        accounts = data["accounts"]
        if not isinstance(accounts, dict) or len(accounts) != 1:
            raise Unsupported("accounts")
        name, files = next(iter(accounts.items()))
        if not isinstance(files, dict):
            raise Unsupported("files")
        if "token.hex" not in files or "auth_kv.tsv" not in files:
            raise Unsupported("missing token.hex or auth_kv.tsv")
        tok = _json_obj(bytes.fromhex(_unb64(files["token.hex"]).decode()).decode())
        row = None
        for line in _unb64(files["auth_kv.tsv"]).decode().splitlines():
            key, _, val = line.partition("\t")
            text = bytes.fromhex(val.strip()).decode() if val.strip() else ""
            if key == TOKEN_ROW:
                row = _json_obj(text)
            elif key != DEVREG_ROW and "refresh" in text.lower():
                raise Unsupported("another login row carries a refresh token")
        if row is None:
            raise Unsupported("no token row")
        return data, name, files, tok, row
    except Unsupported:
        raise
    except (KeyError, ValueError, TypeError, StopIteration):
        raise Unsupported("bundle not recognised") from None


def _compact(obj: dict) -> str:
    return json.dumps(obj, separators=(",", ":"))


def _kv_with(files: dict, row_json: str) -> str:
    """auth_kv.tsv 里令牌那一行换成新的，别的行原样。"""
    out = []
    for line in _unb64(files["auth_kv.tsv"]).decode().splitlines():
        if line.split("\t", 1)[0] == TOKEN_ROW:
            line = "%s\t%s" % (TOKEN_ROW, row_json.encode().hex().upper())
        out.append(line)
    return "\n".join(out) + "\n"


def _repack(stored: dict, data: dict, name: str, files: dict, tok: dict, row: dict, **extra) -> dict:
    """token.hex 和令牌行各自写成新的令牌 JSON（两处内容本来就该一样，这里不假设它们相同）。"""
    files = dict(files, **{"token.hex": _b64(_compact(tok).encode().hex()),
                           "auth_kv.tsv": _b64(_kv_with(files, _compact(row)))})
    raw = json.dumps(dict(data, accounts={name: files}), ensure_ascii=False, sort_keys=True).encode("utf-8")
    return dict(stored, data_b64=base64.b64encode(raw).decode("ascii"), **extra)


def check(stored: dict) -> None:
    """入池前用：这个令牌包能不能被去掉长期令牌。不行抛 Unsupported。"""
    _parse(stored)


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
        _d, _n, _f, tok, row = _parse(stored)
    except Unsupported:
        return None
    return expires_epoch(row) or expires_epoch(tok)


def client_id_of(stored: dict):
    """令牌包里设备注册（OIDC 客户端）的 client_id；认不出返回 None。"""
    try:
        _d, _n, files, _tok, _row = _parse(stored)
        reg = json.loads(bytes.fromhex(_unb64(files["devreg.hex"]).decode()))
        cid = reg.get("client_id")
        return cid if isinstance(cid, str) and cid else None
    except (Unsupported, KeyError, ValueError, TypeError, AttributeError):
        return None


def has_refresh_token(stored: dict) -> bool:
    try:
        _d, _n, _f, tok, row = _parse(stored)
    except Unsupported:
        return False
    return bool(tok.get("refresh_token") or row.get("refresh_token"))


def _state_fixed(files: dict, tok: dict):
    """号池页面登录入池的老令牌包，state.tsv 里配置存的是裸 ARN、缺 auth.idc.region / auth.idc.start-url
    （kiro_login.build_files 以前的写法）。返回补齐后的 state.tsv 文本（base64），不用改返回 None。
    补法同 kiro_login.state_tsv：值是 JSON。区域、登录地址取令牌 JSON 里的 region、start_url；配置名取 whoami.json。"""
    try:
        rows = {}
        for line in _unb64(files["state.tsv"]).decode().splitlines():
            key, _, val = line.partition("\t")
            rows[key] = bytes.fromhex(val[4:]).decode() if val.startswith("hex:") else val
        prof = rows["api.codewhisperer.profile"]
        try:
            obj = json.loads(prof)
        except ValueError:
            obj = None
        want = dict(rows)
        if not isinstance(obj, dict):
            name = ""
            who = _unb64(files["whoami.json"]).decode().splitlines() if "whoami.json" in files else []
            if "Profile:" in who and who.index("Profile:") + 1 < len(who):
                name = who[who.index("Profile:") + 1].strip()
            want["api.codewhisperer.profile"] = json.dumps({"arn": prof.strip(), "profile_name": name or "KiroProfile"},
                                                           separators=(",", ":"))
        if isinstance(tok.get("region"), str) and tok["region"]:
            want.setdefault("auth.idc.region", json.dumps(tok["region"]))
        if isinstance(tok.get("start_url"), str) and tok["start_url"]:
            want.setdefault("auth.idc.start-url", json.dumps(tok["start_url"]))
    except (KeyError, ValueError, TypeError):
        return None
    if want == rows:
        return None
    return _b64("".join("%s\thex:%s\n" % (k, v.encode().hex().upper()) for k, v in sorted(want.items())))


def _with_profile(files: dict, arn: str, name: str):
    """把 state.tsv 的 api.codewhisperer.profile 和 whoami.json 的 Profile 两行换成这个区域的配置，
    返回新的 files；包里已经是这个 ARN、或哪个文件认不出来，返回 None（调用方原样不动）。
    设备端 _match_region 看到包里的配置区域等于租约区域就不再选配置（选配置会让 kiro-cli 删掉没有长期令牌的令牌行）。"""
    if not isinstance(arn, str) or not kiro_login._ARN_RE.match(arn):
        return None
    try:
        rows = {}
        for line in _unb64(files["state.tsv"]).decode().splitlines():
            key, _, val = line.partition("\t")
            rows[key] = bytes.fromhex(val[4:]).decode() if val.startswith("hex:") else val
        cur = json.loads(rows["api.codewhisperer.profile"])
        if cur.get("arn") == arn:
            return None
        name = name or "KiroProfile"
        rows["api.codewhisperer.profile"] = json.dumps({"arn": arn, "profile_name": name, "device_code_disabled": False},
                                                       separators=(",", ":"))
        out = dict(files, **{"state.tsv": _b64("".join("%s\thex:%s\n" % (k, v.encode().hex().upper())
                                                      for k, v in sorted(rows.items())))})
        if "whoami.json" in files:
            who = _unb64(files["whoami.json"]).decode().splitlines()
            i = who.index("Profile:")
            out["whoami.json"] = _b64("\n".join(who[:i + 1] + [name, arn] + who[i + 3:]) + "\n")
        return out
    except (KeyError, ValueError, TypeError, AttributeError):
        return None


def short_of(stored: dict, region_arn=None) -> dict:
    """发给设备的令牌包：去掉长期令牌，version 换成过期时刻。认不出来抛 Unsupported，不放行。
    老入池的包顺带把 state.tsv 补成 kiro-cli 自己的写法（_state_fixed）。
    region_arn=(ARN, 名字)：租约区域的配置，给了就换进包里（_with_profile）；不给原样。"""
    data, name, files, tok, row = _parse(stored)
    fixed = _state_fixed(files, tok)
    if fixed is not None:
        files = dict(files, **{"state.tsv": fixed})
    swapped = _with_profile(files, *region_arn) if region_arn else None
    if swapped is not None:
        files = swapped
    if fixed is not None or swapped is not None:
        data = dict(data, accounts={name: files})
        stored = dict(stored, data_b64=base64.b64encode(
            json.dumps(data, ensure_ascii=False, sort_keys=True).encode("utf-8")).decode("ascii"))
    exp = expires_epoch(row) or expires_epoch(tok)
    strip = lambda t: {k: v for k, v in t.items() if k != "refresh_token"}          # noqa: E731
    if "refresh_token" in tok or "refresh_token" in row:
        out = _repack(stored, data, name, files, strip(tok), strip(row), kind="short")
    else:
        out = dict(stored, kind="short")        # 没有长期令牌可去：令牌行原样不动（不改写格式）
    if exp is not None:
        out["version"] = int(exp)
        out["expires_at"] = datetime.fromtimestamp(exp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return out


def package_version(stored: dict) -> int:
    """库里这个号当前包的版本：访问令牌过期时刻（整数秒）；读不出用包里原有的 version（整数），再没有就是 1。
    和 short_of 在读不出过期时刻时保留原 version 同口径。设备令牌模式里比新旧都用它。"""
    exp = access_expiry(stored)
    if exp is not None:
        return int(exp)
    v = stored.get("version") if isinstance(stored, dict) else None
    return v if isinstance(v, int) and not isinstance(v, bool) else 1


def full_of(stored: dict, region_arn=None) -> dict:
    """设备令牌模式发给设备的完整令牌包：和 short_of 一样补 state.tsv、按租约区域换配置，但保留长期令牌。
    kind="full"，version=package_version。认不出来抛 Unsupported。"""
    data, name, files, tok, row = _parse(stored)
    fixed = _state_fixed(files, tok)
    if fixed is not None:
        files = dict(files, **{"state.tsv": fixed})
    swapped = _with_profile(files, *region_arn) if region_arn else None
    if swapped is not None:
        files = swapped
    out = dict(stored, kind="full", version=package_version(stored))
    if fixed is not None or swapped is not None:
        data = dict(data, accounts={name: files})
        out["data_b64"] = base64.b64encode(json.dumps(data, ensure_ascii=False, sort_keys=True).encode("utf-8")).decode("ascii")
    exp = expires_epoch(row) or expires_epoch(tok)
    if exp is not None:
        out["expires_at"] = datetime.fromtimestamp(exp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return out


def refresh(stored: dict, post=kiro_login.http_post, now: float = 0.0) -> dict:
    """用长期令牌换一个新的访问令牌，返回新的令牌包（要存回库）。失败抛 RefreshError。"""
    try:
        data, name, files, tok, row = _parse(stored)
        reg = json.loads(bytes.fromhex(_unb64(files["devreg.hex"]).decode()))
        refresh_token, region = tok["refresh_token"], tok["region"]
        client_id, client_secret = reg["client_id"], reg["client_secret"]
    except (KeyError, ValueError, TypeError):      # Unsupported 是 ValueError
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
        life = max(60, min(int(body.get("expiresIn") or 3600), MAX_LIFE_SECS))   # 库里记的有效期封顶 1 小时
        upd = dict(access_token=body["accessToken"], expires_at=kiro_login._time(now + life))
        if body.get("refreshToken"):
            upd["refresh_token"] = body["refreshToken"]        # AWS 换了新的长期令牌就跟着换
        return _repack(stored, data, name, files, dict(tok, **upd), dict(row, **upd))
    if status in (400, 401, 403) and body.get("error") in _PERMANENT:
        raise RefreshError(True, "AWS 说长期令牌不能用了：%s" % body.get("error"))
    code = body.get("error")
    code = " " + code if isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", code) else ""    # 只收像错误码的短串，不带令牌
    raise RefreshError(False, "刷新暂时没成功（HTTP %s%s）" % (status, code))
