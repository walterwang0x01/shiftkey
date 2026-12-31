"""号池设备端客户端（T15）：设备令牌文件、HTTPS 请求、结果分类。

接口约定见 api-contract.md 第 1.3、1.5、9 节。每个请求返回 Result，kind 只有四种：
  ok          2xx
  unreachable 没有 HTTP 响应（超时、拒连、DNS、TLS），或状态码 >= 500；调用方不许删号
  not_yours   服务明确说「不是你的」，只有 4 组（状态码加 code 都要对）；调用方删借来的号
  rejected    其余 4xx（含无法识别的 3xx）；不删号，也不当成连不上，按 code 提示或写日志
令牌只放在请求头 Authorization，不进地址、日志、异常文字、命令行；证书校验不关。
"""
from __future__ import annotations

import http.client
import json
import os
import re
import socket
import ssl
import urllib.parse

import i18n
import os_select
import pool_build
import pool_state
import settings

OK = "ok"
UNREACHABLE = "unreachable"
NOT_YOURS = "not_yours"
REJECTED = "rejected"

# 4 种「不是你的」：(状态码, code)
NOT_YOURS_PAIRS = frozenset({
    (409, "lease_mismatch"), (409, "lease_revoked"),
    (403, "person_disabled"), (401, "device_revoked"),
})

TOKEN_FILE = "pool-device-token"
DPAPI_MAGIC = b"SKDPAPI1\n"
MAX_TOKEN_LEN = 512
MAX_BODY = 2 * 1024 * 1024
DEFAULT_TIMEOUT = 15
_TOKEN_RE = re.compile(r"^[A-Za-z0-9._~+/=-]+$")
_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
CAP_DEVICE_LOGIN = "device-login"      # X-Client-Caps：这个进程能在本机执行号池下发的设备登录（只有 sk watch 带）


class Result:
    """一次请求的结果。令牌从不放进来；repr 只含 kind、状态码、code。"""
    __slots__ = ("kind", "status", "code", "data", "request_id", "message")

    def __init__(self, kind, status=None, code=None, data=None, request_id=None, message=""):
        self.kind = kind
        self.status = status
        self.code = code
        self.data = data
        self.request_id = request_id
        self.message = message

    @property
    def ok(self):
        return self.kind == OK

    def __repr__(self):
        return f"Result({self.kind}, status={self.status}, code={self.code})"


class PoolClientError(Exception):
    """调用前就不合格（地址不是 https、没有令牌文件、参数不合法）。文字里不带令牌。"""

    def __init__(self, key, **params):
        super().__init__(i18n.t(key, **params))
        self.key = key


# —— 令牌文件 ——

def token_path(root=None):
    """设备令牌文件：数据目录里（同 file-key 所在的 ~/.shiftkey），不进设置。"""
    return os.path.join(root or pool_state.ROOT, TOKEN_FILE)


def _valid_token(token):
    return isinstance(token, str) and 0 < len(token) <= MAX_TOKEN_LEN and bool(_TOKEN_RE.match(token))


def save_token(token, root=None):
    """写令牌文件：目录 0700，文件 0600（先写临时文件再换名，不会出现半截文件）。"""
    if not _valid_token(token):
        raise PoolClientError("pool.client_token_bad")
    path = token_path(root)
    folder = os.path.dirname(path)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    OS = os_select.current()
    raw = (token + "\n").encode("ascii")
    if getattr(OS, "PLATFORM", "") == "win32":
        protect = getattr(OS, "protect_secret", None)
        if not callable(protect):
            raise PoolClientError("pool.client_token_write_failed")
        try:
            raw = DPAPI_MAGIC + protect(raw)
        except Exception:
            raise PoolClientError("pool.client_token_write_failed") from None
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        OS.chmod_private(tmp, 0o600)
        OS.replace_file(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise PoolClientError("pool.client_token_write_failed")
    return path


def load_token(root=None):
    """读令牌。文件不在、不是普通文件、权限宽过 0600（POSIX）、内容坏，一律返回 None。

    Windows 不用 st_mode 权限位（那组位在 NTFS 上不能代表真实 ACL），改用目录 ACL / DPAPI 保护。
    """
    path = token_path(root)
    try:
        info = os.lstat(path)
        OS = os_select.current()
        if not os.path.isfile(path) or os.path.islink(path):
            return None
        if OS.mode_check_applies() and info.st_mode & 0o077:
            return None
        with open(path, "rb") as f:
            blob = f.read(MAX_TOKEN_LEN + 1024)
    except (OSError, UnicodeDecodeError):
        return None
    if blob.startswith(DPAPI_MAGIC):
        unprotect = getattr(OS, "unprotect_secret", None)
        if getattr(OS, "PLATFORM", "") != "win32" or not callable(unprotect):
            return None
        try:
            blob = unprotect(blob[len(DPAPI_MAGIC):])
        except Exception:
            return None
    try:
        text = blob.decode("ascii").strip()
    except UnicodeDecodeError:
        return None
    return text if _valid_token(text) else None


def has_token(root=None):
    return load_token(root) is not None


def delete_token(root=None):
    """删令牌文件，返回是否删了。"""
    try:
        os.remove(token_path(root))
        return True
    except OSError:
        return False


# —— 请求 ——

def hostname():
    """本机主机名（最多 64 个字）；读不到返回空串。"""
    try:
        return (socket.gethostname() or "")[:64]
    except OSError:
        return ""


def base_url(root=None):
    """读 pool_url。空或不是 https 开头就拒绝。"""
    url = settings.pool_load(root).get("pool_url", "")
    if not url:
        raise PoolClientError("pool.client_url_empty")
    if not url.startswith("https://"):
        raise PoolClientError("pool.client_url_not_https")
    return url.rstrip("/")


def _seg(value):
    """路径里的一段（lease_id、account_id、device_id）：只许安全字符，不含 /。"""
    if not isinstance(value, str) or not _ID_RE.match(value):
        raise PoolClientError("pool.client_bad_id")
    return urllib.parse.quote(value, safe="")


def _classify(status, code):
    if 200 <= status < 300:
        return OK
    if status >= 500:
        return UNREACHABLE
    if (status, code) in NOT_YOURS_PAIRS:
        return NOT_YOURS
    return REJECTED


def request(method, path, body=None, query=None, auth=True, root=None, context=None, timeout=DEFAULT_TIMEOUT, caps=None):
    """发一个请求，返回 Result。地址或令牌不合格抛 PoolClientError，其余问题都变成 Result。
    caps：客户端能力（逗号分隔），给了才带 X-Client-Caps 头。

    context：ssl.SSLContext；默认用系统信任库并校验证书和主机名。测试把自签证书加进它的信任里。
    """
    url = base_url(root)
    parts = urllib.parse.urlsplit(url)
    if not parts.hostname:
        raise PoolClientError("pool.client_url_not_https")
    headers = {"Accept": "application/json", "X-Client-Version": "pool-client"}
    build = pool_build.local_build()
    if build:
        headers["X-Client-Build"] = build        # 本机程序版本，号池页面按它标出旧客户端
        pending = pool_build.pending_build()
        if pending and pending != build:
            headers["X-Client-Pending-Build"] = pending     # 新程序已换好、等重启：页面标「已更新，待重启」
    if caps:
        headers["X-Client-Caps"] = caps
    if auth:
        token = load_token(root)
        if token is None:
            raise PoolClientError("pool.client_no_token")
        headers["Authorization"] = "Bearer " + token
        host = hostname()
        if host:
            headers["X-Device-Hostname"] = urllib.parse.quote(host, safe="")     # 号池据此更新设备显示名；百分号编码，中文主机名也安全
    payload = None
    if body is not None:
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    target = (parts.path.rstrip("/") + path) or "/"
    if query:
        pairs = [(k, str(v)) for k, v in query.items() if v is not None]
        if pairs:
            target += "?" + urllib.parse.urlencode(pairs)
    conn = None
    try:
        conn = http.client.HTTPSConnection(parts.hostname, parts.port or 443, timeout=timeout,
                                           context=context or ssl.create_default_context())
        conn.request(method, target, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read(MAX_BODY + 1)
        status = resp.status
        request_id = resp.getheader("X-Request-Id")
    except Exception as exc:        # 超时、拒连、DNS、TLS 都归连不上；只记异常类名，不带异常文字
        return Result(UNREACHABLE, code="network_error", message=type(exc).__name__)
    finally:
        if conn is not None:
            conn.close()
    return _parse(status, raw, request_id)


def download(path, max_bytes=pool_build.MAX_PACKAGE, root=None, context=None, timeout=60):
    """GET 一个二进制文件（只用于客户端程序包）。地址只能是已设好的号池地址（必须 https）加一段服务端给的路径，
    不跟随跳转。成功返回 Result(OK, data=bytes)；超过 max_bytes 一律当失败。"""
    url = base_url(root)
    parts = urllib.parse.urlsplit(url)
    token = load_token(root)
    if token is None:
        raise PoolClientError("pool.client_no_token")
    if not parts.hostname or not isinstance(path, str) or not path.startswith("/") or "//" in path or ".." in path:
        raise PoolClientError("pool.client_bad_id")
    headers = {"Authorization": "Bearer " + token, "X-Client-Version": "pool-client"}
    conn = None
    try:
        conn = http.client.HTTPSConnection(parts.hostname, parts.port or 443, timeout=timeout,
                                           context=context or ssl.create_default_context())
        conn.request("GET", (parts.path.rstrip("/") + path), headers=headers)
        resp = conn.getresponse()
        status = resp.status
        declared = resp.getheader("Content-Length")
        if status == 200 and declared is not None and (not declared.isdigit() or int(declared) > max_bytes):
            return Result(REJECTED, status, "too_big")
        raw = resp.read(max_bytes + 1)
    except Exception as exc:
        return Result(UNREACHABLE, code="network_error", message=type(exc).__name__)
    finally:
        if conn is not None:
            conn.close()
    if status != 200:
        return Result(UNREACHABLE if status >= 500 else REJECTED, status, "http_%d" % status)
    if len(raw) > max_bytes:
        return Result(REJECTED, status, "too_big")
    return Result(OK, status, None, raw)


def _parse(status, raw, request_id):
    data = None
    if raw and len(raw) <= MAX_BODY:
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            data = None
    if 200 <= status < 300:
        if raw and data is None:    # 2xx 却不是 JSON：多半是中间设备改写，当连不上
            return Result(UNREACHABLE, status, "bad_response", request_id=request_id)
        return Result(OK, status, None, data, request_id)
    code = data.get("code") if isinstance(data, dict) and isinstance(data.get("code"), str) else None
    message = data.get("message") if isinstance(data, dict) and isinstance(data.get("message"), str) else ""
    kind = _classify(status, code)
    if code is None:
        code = f"http_{status}"
    return Result(kind, status, code, data if isinstance(data, dict) else None, request_id, message)


def describe(result):
    """把 Result 变成一句给人看的话（不含令牌）。"""
    if result.kind == OK:
        return ""
    key = {UNREACHABLE: "pool.client_unreachable", NOT_YOURS: "pool.client_not_yours"}.get(
        result.kind, "pool.client_rejected")
    return i18n.t(key, code=result.code or "-")


# —— 第 3 到 6 节各接口 ——

def health(**kw):
    """3.1 GET /health（不带令牌）。"""
    return request("GET", "/health", auth=False, **kw)


def device_start(device_name, os_name, **kw):
    """3.2 POST /auth/device/start（不带令牌）。成功 data：auth_url、poll_code、confirm_code、expires_in、interval。"""
    return request("POST", "/auth/device/start", {"device_name": device_name, "os": os_name}, auth=False, **kw)


def device_poll(poll_code, **kw):
    """3.3 POST /auth/device/poll（不带令牌）。成功 data.status 是 pending 或 done（done 带 device_token）。"""
    return request("POST", "/auth/device/poll", {"poll_code": poll_code}, auth=False, **kw)


def me(**kw):
    """3.7 GET /api/v1/me。"""
    return request("GET", "/api/v1/me", **kw)


def lease_acquire(usage_report=None, region=None, **kw):
    """4.2 POST /api/v1/leases/acquire。region：本机当前区域（服务端按「账号 + 该区域」挑号），不给则不带。"""
    body = {"usage_report": usage_report}
    if region:
        body["region"] = region
    return request("POST", "/api/v1/leases/acquire", body, **kw)


def device_status(lease_id=None, **kw):
    """GET /api/v1/device/status：每分钟一次的轻量检查（只读）。data.status 是 ok 或 lease_revoked；吊销、停用走 401/403。"""
    return request("GET", "/api/v1/device/status", query={"lease_id": lease_id}, **kw)


def lease_renew(lease_id, quota, usage_report=None, login_error=None, credential_version=None,
                credential_update=None, device_settings=None, settings_version=None, usage_probe=None,
                credential_kind=None, **kw):
    """4.3 POST /api/v1/leases/{lease_id}/renew。quota 读不到传 None；可选字段为 None 就不发。
    credential_kind：本机实际装着的令牌包（full / short），号池据此决定要不要重发转换包。"""
    body = {"quota": quota}
    for key, value in (("usage_report", usage_report), ("login_error", login_error),
                       ("credential_version", credential_version), ("credential_kind", credential_kind),
                       ("credential_update", credential_update),
                       ("device_settings", device_settings), ("settings_version", settings_version),
                       ("usage_probe", usage_probe)):
        if value is not None:
            body[key] = value
    return request("POST", f"/api/v1/leases/{_seg(lease_id)}/renew", body, **kw)


def lease_switch(lease_id, reason, quota=None, usage_report=None, install_error=None, **kw):
    """4.4 POST /api/v1/leases/{lease_id}/switch。reason：quota_line、login_failed、manual。
    install_error：本机装不上上一个号时传 {"kind": "install_failed"}，号池据此数这台设备连续失败几次；
    传 {"kind": "no_region_profile", "region": 区域} 表示借来的号在租约区域没有 Kiro 配置，号池第一次就换号并收回旧租约。"""
    body = {"reason": reason}
    if install_error is not None:
        body["install_error"] = install_error
    if quota is not None:
        body["quota"] = quota
    if usage_report is not None:
        body["usage_report"] = usage_report
    return request("POST", f"/api/v1/leases/{_seg(lease_id)}/switch", body, **kw)


def lease_release(lease_id, usage_report=None, **kw):
    """4.5 POST /api/v1/leases/{lease_id}/release。"""
    body = {"usage_report": usage_report} if usage_report is not None else None
    return request("POST", f"/api/v1/leases/{_seg(lease_id)}/release", body, **kw)


def lease_credential(lease_id, credential, **kw):
    """POST /api/v1/leases/{lease_id}/credential：设备令牌模式下本机刷新后回传完整令牌包。
    data：{accepted, reason, version}。令牌包只在请求体里。"""
    return request("POST", f"/api/v1/leases/{_seg(lease_id)}/credential", {"credential": credential}, **kw)


def device_login_get(login_id, **kw):
    """GET /api/v1/device/logins/{login_id}：号池下发给本机的登录待办现在的状态（成功时带 account_id 和 lease）。"""
    return request("GET", f"/api/v1/device/logins/{_seg(login_id)}", **kw)


def device_login_progress(login_id, body, **kw):
    """POST .../progress：报进度（waiting 带网址和码；authorized 带账号编号；终态带原因）。不含令牌。"""
    return request("POST", f"/api/v1/device/logins/{_seg(login_id)}/progress", body, **kw)


def device_login_result(login_id, body, **kw):
    """POST .../result：登录成功后上报完整令牌包入池。"""
    return request("POST", f"/api/v1/device/logins/{_seg(login_id)}/result", body, **kw)


def device_leave(**kw):
    """POST /api/v1/device/leave：卸载前告诉号池「我走了」，号池吊销这台设备并收回租约。"""
    return request("POST", "/api/v1/device/leave", **kw)


def usage_report(report, **kw):
    """4.8 POST /api/v1/usage/report。report 是 4.7 的上报包（顶层字段）。"""
    return request("POST", "/api/v1/usage/report", report, **kw)


def account_push(account_id, alias, credential, labels=None, quota=None, **kw):
    """5.1 POST /api/v1/admin/accounts/push。"""
    body = {"account_id": account_id, "alias": alias, "credential": credential}
    if labels is not None:
        body["labels"] = labels
    if quota is not None:
        body["quota"] = quota
    return request("POST", "/api/v1/admin/accounts/push", body, **kw)


def accounts_import(items, **kw):
    """5.2 POST /api/v1/admin/accounts/import。items 每项字段同 account_push（最多 50 项）。"""
    return request("POST", "/api/v1/admin/accounts/import", {"items": items}, **kw)


def account_contribute(items, **kw):
    """POST /api/v1/device/accounts/contribute：设备把本机的号放进号池（只新建，最多 50 项）。"""
    return request("POST", "/api/v1/device/accounts/contribute", {"items": items}, **kw)


def account_remove(account_id, **kw):
    """5.3 POST /api/v1/admin/accounts/{account_id}/remove。"""
    return request("POST", f"/api/v1/admin/accounts/{_seg(account_id)}/remove", **kw)


def account_labels(account_id, labels, **kw):
    """5.4 PUT /api/v1/admin/accounts/{account_id}/labels。"""
    return request("PUT", f"/api/v1/admin/accounts/{_seg(account_id)}/labels", {"labels": labels}, **kw)


def account_keep(account_id, **kw):
    """5.5 POST /api/v1/admin/accounts/{account_id}/keep。"""
    return request("POST", f"/api/v1/admin/accounts/{_seg(account_id)}/keep", **kw)


def admin_devices(person_id=None, include_revoked=False, limit=None, cursor=None, **kw):
    """6.1 GET /api/v1/admin/devices。"""
    query = {"person_id": person_id, "include_revoked": "true" if include_revoked else None,
             "limit": limit, "cursor": cursor}
    return request("GET", "/api/v1/admin/devices", query=query, **kw)


def admin_people(limit=None, cursor=None, **kw):
    """6.2 GET /api/v1/admin/people。"""
    return request("GET", "/api/v1/admin/people", query={"limit": limit, "cursor": cursor}, **kw)


def device_revoke(device_id, **kw):
    """6.3 POST /api/v1/admin/devices/{device_id}/revoke。"""
    return request("POST", f"/api/v1/admin/devices/{_seg(device_id)}/revoke", **kw)


def admin_audit(actor=None, action=None, target=None, time_from=None, time_to=None,
                limit=None, cursor=None, **kw):
    """6.4 GET /api/v1/admin/audit。time_from、time_to 对应查询参数 from、to。"""
    query = {"actor": actor, "action": action, "target": target, "from": time_from, "to": time_to,
             "limit": limit, "cursor": cursor}
    return request("GET", "/api/v1/admin/audit", query=query, **kw)


def config_get(**kw):
    """6.5 GET /api/v1/admin/config。"""
    return request("GET", "/api/v1/admin/config", **kw)


def config_set(changes, **kw):
    """6.6 PUT /api/v1/admin/config。changes 如 {"pool_switch_at": 9400}。"""
    return request("PUT", "/api/v1/admin/config", {"changes": changes}, **kw)


def client_latest(**kw):
    """GET /api/v1/client/latest：号池现在要求的客户端版本、程序包路径和 sha256。老服务没有这个接口（404）。"""
    return request("GET", "/api/v1/client/latest", **kw)


def client_upgrade_report(result, from_build, to_build, why="", **kw):
    """POST /api/v1/client/upgrade-report：升级成功或失败都报一声，号池写审计，失败还发告警。"""
    return request("POST", "/api/v1/client/upgrade-report",
                   {"result": result, "from": from_build, "to": to_build, "why": why}, **kw)


def role_check(**kw):
    """6.7 GET /api/v1/admin/role-check。"""
    return request("GET", "/api/v1/admin/role-check", **kw)
