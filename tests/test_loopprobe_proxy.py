"""探测入口 8080：/probe、/health 自己答，其余路径原样转到池服务的 HTTPS。"""
from __future__ import annotations

import http.client
import json
import os
import shutil
import ssl
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import _support  # noqa: F401

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from loopprobe import entry  # noqa: E402


class Upstream(BaseHTTPRequestHandler):
    def _go(self):
        n = int(self.headers.get("Content-Length") or 0)
        got = self.rfile.read(n)
        if self.path.startswith("/redir"):
            self.send_response(302)
            self.send_header("Location", "/login")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = json.dumps({"method": self.command, "path": self.path, "body": got.decode(),
                           "x": self.headers.get("X-Test")}).encode()
        self.send_response(201 if self.command == "POST" else 200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Set-Cookie", "a=1; Secure")
        self.send_header("Set-Cookie", "b=2; HttpOnly")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = do_PUT = _go

    def log_message(self, *a):
        pass


class ProxyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        with mock.patch.object(entry, "CERT", os.path.join(cls.tmp, "c.crt")), \
                mock.patch.object(entry, "KEY", os.path.join(cls.tmp, "c.key")):
            entry.make_selfsigned()
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(os.path.join(cls.tmp, "c.crt"), os.path.join(cls.tmp, "c.key"))
        cls.up = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
        cls.up.socket = ctx.wrap_socket(cls.up.socket, server_side=True)
        cls.edge = ThreadingHTTPServer(("127.0.0.1", 0), entry.H)
        for s in (cls.up, cls.edge):
            threading.Thread(target=s.serve_forever, daemon=True).start()
        cls.patch = mock.patch.object(entry, "POOL_PORT", cls.up.server_address[1])
        cls.patch.start()

    @classmethod
    def tearDownClass(cls):
        cls.patch.stop()
        for s in (cls.up, cls.edge):
            s.shutdown()
            s.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def call(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.edge.server_address[1], timeout=10)
        c.request(method, path, body=body, headers=headers or {})
        r = c.getresponse()
        data = r.read()
        c.close()
        return r, data

    def test_other_paths_are_forwarded_as_is(self):
        r, data = self.call("GET", "/login?next=%2F")
        js = json.loads(data)
        self.assertEqual((r.status, js["method"], js["path"]), (200, "GET", "/login?next=%2F"))
        self.assertEqual(r.getheader("Set-Cookie").split(";")[0] in ("a=1", "b=2"), True)
        self.assertEqual([v for k, v in r.getheaders() if k.lower() == "set-cookie"],
                         ["a=1; Secure", "b=2; HttpOnly"])

    def test_post_body_headers_and_status(self):
        r, data = self.call("POST", "/login", body=b"u=admin&p=x", headers={
            "X-Test": "yes", "Content-Type": "application/x-www-form-urlencoded"})
        js = json.loads(data)
        self.assertEqual((r.status, js["body"], js["x"]), (201, "u=admin&p=x", "yes"))

    def test_redirect_is_not_followed(self):
        r, _ = self.call("GET", "/redir")
        self.assertEqual((r.status, r.getheader("Location")), (302, "/login"))

    def test_probe_and_health_stay_local(self):
        with mock.patch.object(entry, "snapshot", return_value={"ok": 1}):
            r, data = self.call("GET", "/probe")
        self.assertEqual((r.status, json.loads(data)), (200, {"ok": 1}))
        r, data = self.call("GET", "/health")
        self.assertEqual((r.status, data), (200, b"probe-ok"))

    def test_unknown_path_without_pool_is_502_not_crash(self):
        with mock.patch.object(entry, "POOL_PORT", 1):
            r, _ = self.call("GET", "/login")
        self.assertEqual(r.status, 502)


if __name__ == "__main__":
    unittest.main()
