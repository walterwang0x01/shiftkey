"""池服务 HTTP 骨架。T05 到 T14 的路由和定时任务都照下面的约定写，不改本文件。

== 路由文件 poolsvc/routes_*.py ==
每个文件定义 register(app)，启动时自动调用一次：

    from . import auth
    from .http_app import json_response

    def register(app):
        app.route("POST", "/api/v1/leases/{lease_id}/renew", renew, auth.DEVICE)
        app.route("POST", "/api/v1/admin/accounts/import", imp, auth.ADMIN, max_body=1 << 20)
        app.route("GET", "/web/{rest:path}", static, auth.PUBLIC)    # {x} 一段，{x:path} 剩余全部

    def renew(req):
        body = req.json()                       # 非 JSON 对象 -> 400 invalid_request
        who = req.identity                      # Identity: person_id name role device_id kind
        conn = req.conn                         # 本请求的 sqlite 连接（懒打开，请求结束自动关）
        lease_id = req.params["lease_id"]       # 路径里的 {lease_id}
        now = req.now                           # 本请求开始时刻（epoch 秒，取自 app.now）
        key = req.app.key                       # 账号令牌加密密钥（32 字节）
        cfg_value = config.get(conn, req.app.cfg, "pool_switch_at")   # 可调项读法
        svc = req.app.services.get("feishu")    # 测试替身 / 外部客户端放这里，缺了自己判断
        return {"ok": True}                     # dict -> 200 JSON；(状态码, dict)；或 Response

access 取 auth.PUBLIC / DEVICE / WEB / VIEWER / ADMIN（含义见 auth.py）。校验在进 handler 前完成，
handler 里不用再查令牌。同一个 方法+路径 重复登记会在启动时报错。

== 响应写法 ==
  return {"a": 1}                             # 200 JSON
  return 201, {"a": 1}                        # 指定状态码
  return json_response({"a": 1}, 200, headers={"Set-Cookie": cookie_header(token, 28800)})
  return html_response("<p>ok</p>")           # HTML
  return redirect("/")                        # 302
  return bytes_response(data, "text/css")     # 静态文件
  raise ApiError(409, "lease_mismatch", "租约不是你的")     # 错误体 {"code","message","request_id","details"}
错误码和状态码照 api-contract.md 第 9 节。飞书、库临时错一律抛 5xx（502 feishu_unavailable /
503 service_unavailable），不许写成 4xx。sqlite 忙会被框架转成 503；其余没接住的异常转成 500
internal_error（日志只记异常类名和请求号）。

== 取当前人和角色 ==
  req.identity            None（PUBLIC）或 Identity
  req.identity.person_id / .name / .role / .device_id / .kind("device"|"web")
  req.identity.is_admin / .is_viewer
网页会话的改动请求由框架校验 X-CSRF-Token（auth.csrf_for），handler 不用管。
建/删网页会话用 auth.create_web_session / delete_web_session；Cookie 头用 cookie_header。

== 定时任务文件 poolsvc/jobs_*.py ==
定义 register(runner)，见 jobs_runner.py 顶部说明。

== 日志 ==
框架只记「方法 路径 状态码 请求号 耗时」，路径不含查询串，不记任何请求头和请求体。
自己的日志也不要写令牌、Cookie、邮箱。
"""
from __future__ import annotations

import http.cookies
import json
import logging
import re
import secrets
import sqlite3
import ssl
import time
import urllib.parse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import auth, db
from .auth import ApiError
from .config import POOL_VERSION, Config

log = logging.getLogger("poolsvc")


def rfc3339(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------- 响应 ----------

class Response:
    def __init__(self, status: int = 200, body: bytes = b"", content_type: str = "application/json; charset=utf-8",
                 headers: dict | None = None):
        self.status = status
        self.body = body
        self.content_type = content_type
        self.headers = dict(headers or {})


def json_response(obj, status: int = 200, headers: dict | None = None) -> Response:
    return Response(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), headers=headers)


def html_response(text: str, status: int = 200, headers: dict | None = None) -> Response:
    return Response(status, text.encode("utf-8"), "text/html; charset=utf-8", headers)


def bytes_response(data: bytes, content_type: str, status: int = 200, headers: dict | None = None) -> Response:
    return Response(status, data, content_type, headers)


def redirect(url: str, headers: dict | None = None) -> Response:
    h = {"Location": url}
    h.update(headers or {})
    return Response(302, b"", "text/plain; charset=utf-8", h)


def cookie_header(token: str, max_age: int) -> str:
    """网页会话 Cookie 的 Set-Cookie 值。max_age=0 用来清除。"""
    return "%s=%s; Path=/; Max-Age=%d; Secure; HttpOnly; SameSite=Strict" % (auth.SESSION_COOKIE, token, max_age)


# ---------- 请求 ----------

class Request:
    def __init__(self, app, method, path, query, headers, body, params, now, request_id, peer=""):
        self.app = app
        self.method = method
        self.path = path
        self.query = query            # {名: 第一个值}
        self.headers = headers
        self.body = body
        self.params = params
        self.now = now
        self.request_id = request_id
        self.peer = peer or ""        # TCP 对端地址（反向代理后是代理地址）
        self.identity = None
        self._conn = None
        self.cookies = {}
        raw = headers.get("Cookie")
        if raw:
            try:
                jar = http.cookies.SimpleCookie()
                jar.load(raw)
                self.cookies = {k: m.value for k, m in jar.items()}
            except http.cookies.CookieError:
                self.cookies = {}

    def header(self, name: str):
        return self.headers.get(name)

    def client_ip(self) -> str:
        """来源 IP：反向代理追加的 X-Forwarded-For 最后一项优先，否则用 TCP 对端地址。"""
        xff = (self.headers.get("X-Forwarded-For") or "").split(",")[-1].strip()
        return (xff or self.peer or "")[:64]

    @property
    def conn(self):
        if self._conn is None:
            self._conn = self.app.open_conn()
        return self._conn

    def close(self):
        if self._conn is not None:
            try:
                self._conn.close()
            finally:
                self._conn = None

    def json(self) -> dict:
        try:
            data = json.loads(self.body.decode("utf-8")) if self.body else None
        except (ValueError, UnicodeDecodeError):
            data = None
        if not isinstance(data, dict):
            raise ApiError(400, "invalid_request", "请求体必须是 JSON 对象")
        return data


# ---------- 路由 ----------

def _compile(pattern: str):
    out = []
    for seg in pattern.strip("/").split("/"):
        m = re.fullmatch(r"\{(\w+)(:path)?\}", seg)
        if m:
            out.append("(?P<%s>%s)" % (m.group(1), ".+" if m.group(2) else "[^/]+"))
        else:
            out.append(re.escape(seg))
    return re.compile("^/" + "/".join(out) + "$")


class Route:
    def __init__(self, method, pattern, handler, access, max_body):
        self.method, self.pattern, self.handler = method, pattern, handler
        self.access, self.max_body = access, max_body
        self.regex = _compile(pattern)
        self.shape = re.sub(r"\{\w+(:path)?\}", lambda m: "{*}" if m.group(1) else "{}", pattern)


class App:
    def __init__(self, cfg: Config, key: bytes, clock=time.time, services: dict | None = None):
        self.cfg = cfg
        self.key = key
        self.clock = clock
        self.services = services if services is not None else {}
        self.routes: list[Route] = []
        self.route("GET", "/health", _health, auth.PUBLIC)

    def now(self) -> float:
        return self.clock()

    def open_conn(self):
        return db.connect(self.cfg.db_path)

    def route(self, method: str, pattern: str, handler, access: str, max_body: int | None = None) -> None:
        method = method.upper()
        if access not in auth.ACCESS_KINDS:
            raise ValueError("未知 access: %r" % (access,))
        shape = re.sub(r"\{\w+(:path)?\}", lambda m: "{*}" if m.group(1) else "{}", pattern)
        for r in self.routes:
            if r.method == method and r.shape == shape:
                raise ValueError("路由重复: %s %s（与 %s 冲突）" % (method, pattern, r.pattern))
        self.routes.append(Route(method, pattern, handler, access, max_body))

    def _match(self, method, path):
        for r in self.routes:
            if r.method != method:
                continue
            m = r.regex.match(path)
            if m:
                return r, {k: urllib.parse.unquote(v) for k, v in m.groupdict().items()}
        return None, {}

    def handle(self, method: str, target: str, headers, content_length: int, rfile, peer: str = "") -> Response:
        """处理一个请求，返回 Response。永不抛异常。"""
        request_id = "r_" + secrets.token_hex(4)
        started = time.monotonic()
        parts = urllib.parse.urlsplit(target)
        path = parts.path
        req = None
        status = 500
        unread = content_length > 0      # 请求体还没读就返回错误时，长连接上遗留的体会被当成下一个请求
        try:
            route, params = self._match(method.upper(), path)
            if route is None:
                raise ApiError(404, "not_found", "没有这个接口")
            limit = route.max_body or self.cfg.max_body_bytes
            if content_length > limit:
                raise ApiError(413, "payload_too_large", "请求体太大")
            body = rfile.read(content_length) if content_length > 0 else b""
            unread = False
            query = {k: v[0] for k, v in urllib.parse.parse_qs(parts.query, keep_blank_values=True).items()}
            req = Request(self, method.upper(), path, query, headers, body, params, self.now(), request_id, peer)
            req.identity = auth.authenticate(req, route.access)
            out = route.handler(req)
            resp = _as_response(out)
        except ApiError as e:
            resp = _error_response(e.status, e.code, e.message, e.details, request_id)
        except sqlite3.Error as e:
            log.error("db error rid=%s type=%s", request_id, type(e).__name__)
            resp = _error_response(503, "service_unavailable", "服务暂时不可用", {}, request_id)
        except Exception as e:  # 兜底：只记类名，不记异常内容（可能带用户数据）
            log.error("unhandled rid=%s type=%s", request_id, type(e).__name__)
            resp = _error_response(500, "internal_error", "服务出错", {}, request_id)
        finally:
            if req is not None:
                req.close()
        status = resp.status
        if unread:
            resp.headers["Connection"] = "close"
        resp.headers["X-Request-Id"] = request_id
        log.info("%s %s %d rid=%s %dms", method, path, status, request_id, int((time.monotonic() - started) * 1000))
        return resp


def _error_response(status, code, message, details, request_id) -> Response:
    return json_response({"code": code, "message": message, "request_id": request_id, "details": details}, status)


def _as_response(out) -> Response:
    if isinstance(out, Response):
        return out
    if isinstance(out, tuple) and len(out) == 2:
        return json_response(out[1], out[0])
    return json_response(out if out is not None else {})


def _health(req) -> dict:
    try:
        req.conn.execute("SELECT 1").fetchone()
    except sqlite3.Error:
        raise ApiError(503, "service_unavailable", "数据库打不开")
    return {"status": "ok", "version": POOL_VERSION, "time": rfc3339(req.now)}


# ---------- 服务器 ----------

def _handler_class(app: App):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 30         # 连上不发数据的连接 30 秒后断开，不一直占线程

        def _serve(self):
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length < 0:
                resp = _error_response(400, "invalid_request", "Content-Length 无效", {}, "r_none")
                resp.headers["Connection"] = "close"
            else:
                resp = app.handle(self.command, self.path, self.headers, length, self.rfile,
                                  peer=(self.client_address[0] if self.client_address else ""))
            self.send_response(resp.status)
            self.send_header("Content-Type", resp.content_type)
            self.send_header("Content-Length", str(len(resp.body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in resp.headers.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(resp.body)

        do_GET = do_POST = do_PUT = do_DELETE = _serve

        def log_message(self, *args):   # 默认日志会带请求行，统一由 App.handle 记
            pass

    return Handler


def make_server(app: App, host: str | None = None, port: int | None = None,
                ssl_context: ssl.SSLContext | None = None) -> ThreadingHTTPServer:
    """建服务器。生产传 ssl_context（serve 强制）；测试可不传，走明文本机端口。"""
    srv = ThreadingHTTPServer((host or app.cfg.host, app.cfg.port if port is None else port), _handler_class(app))
    srv.daemon_threads = True
    if ssl_context is not None:
        srv.socket = ssl_context.wrap_socket(srv.socket, server_side=True)
    return srv


def tls_context(cert_file: str, key_file: str) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert_file, key_file or None)
    return ctx
