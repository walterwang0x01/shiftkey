"""号池设备端客户端（T15）：令牌文件 0600、令牌只在请求头、HTTPS 证书照常校验、四类结果分得清、每个接口一个调用函数。

用本机假服务（自签证书）。证书只加进客户端的信任设置，不关校验。
"""
from __future__ import annotations

import http.server
import json
import os
import shutil
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

import _support

import pool_client
import settings

TOKEN = "dtok_Zk3Qx9aB7mN2pLw8"
CERT_DIR = None


def setUpModule():
    """生成一张给 127.0.0.1 的自签证书（只在测试用）。"""
    global CERT_DIR
    CERT_DIR = tempfile.mkdtemp(prefix="shiftkey-pool-cert-")
    key, crt = os.path.join(CERT_DIR, "k.pem"), os.path.join(CERT_DIR, "c.pem")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", crt,
                    "-days", "2", "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1"],
                   check=True, capture_output=True)


def tearDownModule():
    shutil.rmtree(CERT_DIR, True)


def trusting_context():
    ctx = ssl.create_default_context()
    ctx.load_verify_locations(os.path.join(CERT_DIR, "c.pem"))
    return ctx


class FakePool:
    """本机假池服务：记下每个请求，按 (方法, 路径) 回预设的响应。"""

    def __init__(self):
        self.requests = []
        self.responses = {}
        self.delay = {}
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _serve(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                path = self.path.split("?")[0]
                outer.requests.append({"method": self.command, "target": self.path, "path": path,
                                       "headers": dict(self.headers), "body": body})
                time.sleep(outer.delay.get((self.command, path), 0))
                status, payload, extra = outer.responses.get((self.command, path), (200, {}, {}))
                raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("X-Request-Id", "r_test")
                for k, v in extra.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = do_PUT = _serve

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(os.path.join(CERT_DIR, "c.pem"), os.path.join(CERT_DIR, "k.pem"))
        self.server.socket = ctx.wrap_socket(self.server.socket, server_side=True)
        self.url = f"https://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class PoolClientCase(_support.TempCase):
    def setUp(self):
        super().setUp()
        self.pool = FakePool()
        self.addCleanup(self.pool.close)
        self.ctx = trusting_context()
        with open(settings._path(), "w", encoding="utf-8") as f:
            json.dump({"pool_url": self.pool.url}, f)
        pool_client.save_token(TOKEN)

    def call(self, fn, *args, **kw):
        return fn(*args, context=self.ctx, **kw)

    def last(self):
        return self.pool.requests[-1]


class TokenFileTests(_support.TempCase):
    def test_token_file_is_0600_in_data_dir_and_round_trips(self):
        path = pool_client.save_token(TOKEN)
        self.assertEqual(path, os.path.join(self.tmp, "pool-device-token"))
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.assertEqual(pool_client.load_token(), TOKEN)

    def test_overwrite_keeps_0600_and_leaves_no_temp_file(self):
        pool_client.save_token(TOKEN)
        pool_client.save_token("other_token_1")
        self.assertEqual(os.stat(pool_client.token_path()).st_mode & 0o777, 0o600)
        self.assertEqual(pool_client.load_token(), "other_token_1")
        self.assertEqual(os.listdir(self.tmp).count("pool-device-token"), 1)
        self.assertEqual([n for n in os.listdir(self.tmp) if n.endswith(".tmp")], [])

    def test_wide_permissions_symlink_or_garbage_read_as_no_token(self):
        path = pool_client.save_token(TOKEN)
        os.chmod(path, 0o644)
        self.assertIsNone(pool_client.load_token())
        os.chmod(path, 0o600)
        with open(path, "w") as f:
            f.write("bad token with spaces\n")
        self.assertIsNone(pool_client.load_token())
        os.remove(path)
        real = os.path.join(self.tmp, "real")
        with open(real, "w") as f:
            f.write(TOKEN)
        os.chmod(real, 0o600)
        os.symlink(real, path)
        self.assertIsNone(pool_client.load_token())

    def test_bad_token_text_is_refused_and_missing_file_is_none(self):
        for bad in ("", "has space", "line\nbreak", "x" * 600, None, "中文"):
            with self.assertRaises(pool_client.PoolClientError):
                pool_client.save_token(bad)
        self.assertIsNone(pool_client.load_token())
        self.assertFalse(pool_client.has_token())

    def test_delete_token(self):
        pool_client.save_token(TOKEN)
        self.assertTrue(pool_client.delete_token())
        self.assertFalse(pool_client.delete_token())
        self.assertIsNone(pool_client.load_token())

    def test_token_is_not_in_settings(self):
        pool_client.save_token(TOKEN)
        self.assertNotIn(TOKEN, json.dumps(settings.pool_load()))
        self.assertNotIn(TOKEN, json.dumps(settings.load()))


class UrlRuleTests(_support.TempCase):
    def test_empty_url_refused(self):
        pool_client.save_token(TOKEN)
        with self.assertRaises(pool_client.PoolClientError) as cm:
            pool_client.me()
        self.assertEqual(cm.exception.key, "pool.client_url_empty")

    def test_non_https_url_refused_before_any_connection(self):
        pool_client.save_token(TOKEN)
        for url in ("http://127.0.0.1:1", "ftp://x", "127.0.0.1:1"):
            with mock.patch.object(settings, "pool_load", return_value={"pool_url": url, "pool_sync": True}), \
                    mock.patch("http.client.HTTPSConnection") as conn:
                with self.assertRaises(pool_client.PoolClientError) as cm:
                    pool_client.me()
                self.assertEqual(cm.exception.key, "pool.client_url_not_https")
                conn.assert_not_called()
            self.assertNotIn(TOKEN, str(cm.exception))

    def test_no_token_file_refused_without_a_request(self):
        pool = FakePool()
        self.addCleanup(pool.close)
        with open(settings._path(), "w", encoding="utf-8") as f:
            json.dump({"pool_url": pool.url}, f)
        with self.assertRaises(pool_client.PoolClientError) as cm:
            pool_client.me(context=trusting_context())
        self.assertEqual(cm.exception.key, "pool.client_no_token")
        self.assertEqual(pool.requests, [])

    def test_bad_ids_refused(self):
        pool_client.save_token(TOKEN)
        with mock.patch.object(settings, "pool_load", return_value={"pool_url": "https://x", "pool_sync": True}):
            for bad in ("../x", "a/b", "", "a b", "a?b", None):
                with self.assertRaises(pool_client.PoolClientError):
                    pool_client.lease_release(bad)


class TokenPlacementTests(PoolClientCase):
    def test_token_only_in_authorization_header(self):
        self.call(pool_client.lease_renew, "L1", {"used": 1}, usage_report={"report_id": "r"})
        req = self.last()
        self.assertEqual(req["headers"]["Authorization"], "Bearer " + TOKEN)
        self.assertNotIn(TOKEN, req["target"])
        self.assertNotIn(TOKEN.encode(), req["body"])
        for name, value in req["headers"].items():
            if name != "Authorization":
                self.assertNotIn(TOKEN, value)

    def test_authenticated_calls_send_the_hostname_percent_encoded_and_login_calls_do_not(self):
        with mock.patch("pool_client.hostname", return_value="张三 的/电脑"):
            self.call(pool_client.me)
            self.call(pool_client.health)
        self.assertEqual(self.pool.requests[0]["headers"]["X-Device-Hostname"], "%E5%BC%A0%E4%B8%89%20%E7%9A%84%2F%E7%94%B5%E8%84%91")
        self.assertNotIn("X-Device-Hostname", self.pool.requests[1]["headers"])

    def test_no_hostname_means_no_header(self):
        with mock.patch("pool_client.hostname", return_value=""):
            self.call(pool_client.me)
        self.assertNotIn("X-Device-Hostname", self.last()["headers"])

    def test_every_authenticated_call_keeps_token_out_of_the_address(self):
        calls = [
            lambda: pool_client.me(context=self.ctx),
            lambda: pool_client.lease_acquire(context=self.ctx),
            lambda: pool_client.admin_devices(person_id="p1", context=self.ctx),
            lambda: pool_client.admin_audit(actor="p1", action="account_push", context=self.ctx),
        ]
        for fn in calls:
            fn()
            self.assertNotIn(TOKEN, self.last()["target"])
            self.assertEqual(self.last()["headers"]["Authorization"], "Bearer " + TOKEN)

    def test_login_calls_send_no_token(self):
        self.call(pool_client.health)
        self.call(pool_client.device_start, "mac", "darwin")
        self.call(pool_client.device_poll, "pc1")
        for req in self.pool.requests:
            self.assertNotIn("Authorization", req["headers"])

    def test_token_not_in_failure_results_or_their_text(self):
        self.pool.responses[("GET", "/api/v1/me")] = (401, {"code": "device_revoked", "message": "吊销"}, {})
        results = [self.call(pool_client.me)]
        self.pool.responses[("GET", "/api/v1/me")] = (503, b"<html>down</html>", {})
        results.append(self.call(pool_client.me))
        results.append(pool_client.me(context=ssl.create_default_context()))      # 证书不被信任
        for res in results:
            blob = repr(res) + pool_client.describe(res) + str(res.message) + str(res.code) + str(res.data)
            self.assertNotIn(TOKEN, blob)

    def test_token_not_in_logs_or_output(self):
        with mock.patch("builtins.print") as printed:
            self.call(pool_client.me)
            self.call(pool_client.me, timeout=0.01)
        self.assertEqual(printed.call_args_list, [])


class TlsTests(PoolClientCase):
    def test_default_context_rejects_self_signed_cert_as_unreachable(self):
        res = pool_client.me()
        self.assertEqual(res.kind, pool_client.UNREACHABLE)
        self.assertEqual(self.pool.requests, [])

    def test_certificate_check_is_never_turned_off(self):
        seen = {}
        real = ssl.create_default_context

        def spy(*a, **k):
            ctx = real(*a, **k)
            seen["ctx"] = ctx
            return ctx
        with mock.patch("ssl.create_default_context", spy):
            pool_client.me()
        self.assertEqual(seen["ctx"].verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(seen["ctx"].check_hostname)

    def test_trusted_cert_works(self):
        self.assertEqual(self.call(pool_client.me).kind, pool_client.OK)


class ClassifyTests(PoolClientCase):
    def kind(self, status, code=None, raw=None):
        payload = raw if raw is not None else ({"code": code, "message": "m", "request_id": "r"} if code else {})
        self.pool.responses[("GET", "/api/v1/me")] = (status, payload, {})
        return self.call(pool_client.me)

    def test_success(self):
        self.pool.responses[("GET", "/api/v1/me")] = (200, {"person": {"person_id": "p1"}}, {})
        res = self.call(pool_client.me)
        self.assertEqual((res.kind, res.status, res.data["person"]["person_id"], res.request_id),
                         ("ok", 200, "p1", "r_test"))

    def test_5xx_is_unreachable_whatever_the_code(self):
        for status, code in ((500, "internal_error"), (503, "service_unavailable"), (502, "feishu_unavailable"),
                             (500, "person_disabled"), (504, None)):
            res = self.kind(status, code)
            self.assertEqual(res.kind, "unreachable", (status, code))

    def test_the_four_not_yours(self):
        for status, code in ((409, "lease_mismatch"), (409, "lease_revoked"),
                             (403, "person_disabled"), (401, "device_revoked")):
            res = self.kind(status, code)
            self.assertEqual((res.kind, res.code), ("not_yours", code))

    def test_other_4xx_are_rejected_with_their_code(self):
        for status, code in ((401, "token_invalid"), (401, "token_missing"), (403, "forbidden"),
                             (409, "no_available_account"), (404, "not_found"), (400, "invalid_request"),
                             (413, "payload_too_large"), (422, "invalid_config"), (403, "account_not_leased")):
            res = self.kind(status, code)
            self.assertEqual((res.kind, res.code), ("rejected", code), (status, code))

    def test_status_and_code_must_both_match_not_yours(self):
        for status, code in ((403, "lease_mismatch"), (409, "device_revoked"), (401, "person_disabled"),
                             (400, "lease_revoked")):
            self.assertEqual(self.kind(status, code).kind, "rejected", (status, code))

    def test_4xx_without_a_usable_code_is_rejected_not_unreachable(self):
        res = self.kind(409, raw=b"not json")
        self.assertEqual((res.kind, res.code), ("rejected", "http_409"))
        res = self.kind(401, raw={"message": "no code"})
        self.assertEqual((res.kind, res.code), ("rejected", "http_401"))
        res = self.kind(403, raw=[1, 2])
        self.assertEqual(res.kind, "rejected")

    def test_redirect_is_not_followed(self):
        self.pool.responses[("GET", "/api/v1/me")] = (302, b"", {"Location": "https://evil.example/x"})
        res = self.call(pool_client.me)
        self.assertEqual((res.kind, res.status), ("rejected", 302))
        self.assertEqual(len(self.pool.requests), 1)

    def test_2xx_that_is_not_json_counts_as_unreachable(self):
        res = self.kind(200, raw=b"<html>captive portal</html>")
        self.assertEqual(res.kind, "unreachable")

    def test_empty_2xx_is_ok(self):
        res = self.kind(204, raw=b"")
        self.assertEqual((res.kind, res.data), ("ok", None))

    def test_refused_connection_is_unreachable(self):
        self.pool.close()
        res = pool_client.me(context=self.ctx, timeout=2)
        self.assertEqual(res.kind, "unreachable")
        self.assertEqual(res.code, "network_error")

    def test_timeout_is_unreachable(self):
        self.pool.delay[("GET", "/api/v1/me")] = 1.5
        res = self.call(pool_client.me, timeout=0.3)
        self.assertEqual(res.kind, "unreachable")

    def test_describe_has_one_line_per_kind(self):
        for kind, code in (("unreachable", "x"), ("not_yours", "lease_mismatch"), ("rejected", "forbidden")):
            text = pool_client.describe(pool_client.Result(kind, code=code))
            self.assertIn(code, text)
        self.assertEqual(pool_client.describe(pool_client.Result("ok")), "")


class EndpointTests(PoolClientCase):
    """每个接口一个调用函数：方法、路径、请求体都对。"""

    def check(self, fn, args, kwargs, method, path, body=None, query=None):
        self.call(fn, *args, **kwargs)
        req = self.last()
        self.assertEqual((req["method"], req["path"]), (method, path))
        if body is None:
            self.assertEqual(req["body"], b"")
        else:
            self.assertEqual(json.loads(req["body"]), body)
        if query is not None:
            from urllib.parse import parse_qs, urlsplit
            got = {k: v[0] for k, v in parse_qs(urlsplit(req["target"]).query).items()}
            self.assertEqual(got, query)
        elif "?" in req["target"]:
            self.fail("不该有查询参数：" + req["target"])

    def test_section_3(self):
        c = pool_client
        self.check(c.health, (), {}, "GET", "/health")
        self.check(c.device_start, ("mac", "darwin"), {}, "POST", "/auth/device/start",
                   {"device_name": "mac", "os": "darwin"})
        self.check(c.device_poll, ("pc1",), {}, "POST", "/auth/device/poll", {"poll_code": "pc1"})
        self.check(c.me, (), {}, "GET", "/api/v1/me")

    def test_section_4(self):
        c = pool_client
        rep = {"report_id": "r1", "period_start": "a", "period_end": "b", "items": []}
        self.check(c.lease_acquire, (), {}, "POST", "/api/v1/leases/acquire", {"usage_report": None})
        self.check(c.lease_acquire, (rep,), {}, "POST", "/api/v1/leases/acquire", {"usage_report": rep})
        q = {"used": 5, "limit": 10, "overage": 0, "reset_at": "x", "read_at": "y"}
        self.check(c.lease_renew, ("L1", q), {}, "POST", "/api/v1/leases/L1/renew", {"quota": q})
        self.check(c.lease_renew, ("L1", None), {"usage_report": rep, "login_error": {"kind": "login_failed"},
                                                 "credential_version": 3}, "POST", "/api/v1/leases/L1/renew",
                   {"quota": None, "usage_report": rep, "login_error": {"kind": "login_failed"},
                    "credential_version": 3})
        self.check(c.lease_switch, ("L1", "quota_line"), {}, "POST", "/api/v1/leases/L1/switch",
                   {"reason": "quota_line"})
        self.check(c.lease_switch, ("L1", "manual"), {"quota": q, "usage_report": rep}, "POST",
                   "/api/v1/leases/L1/switch", {"reason": "manual", "quota": q, "usage_report": rep})
        self.check(c.lease_release, ("L1",), {}, "POST", "/api/v1/leases/L1/release")
        self.check(c.lease_release, ("L1",), {"usage_report": rep}, "POST", "/api/v1/leases/L1/release",
                   {"usage_report": rep})
        self.check(c.usage_report, (rep,), {}, "POST", "/api/v1/usage/report", rep)

    def test_section_5(self):
        c = pool_client
        cred = {"kind": "full", "version": 1, "data_b64": "AAAA"}
        self.check(c.account_push, ("acc1", "alias", cred), {}, "POST", "/api/v1/admin/accounts/push",
                   {"account_id": "acc1", "alias": "alias", "credential": cred})
        self.check(c.account_push, ("acc1", "alias", cred), {"labels": ["a"], "quota": {"used": 1}}, "POST",
                   "/api/v1/admin/accounts/push",
                   {"account_id": "acc1", "alias": "alias", "credential": cred, "labels": ["a"],
                    "quota": {"used": 1}})
        item = {"account_id": "acc1", "alias": "a", "credential": cred}
        self.check(c.accounts_import, ([item],), {}, "POST", "/api/v1/admin/accounts/import", {"items": [item]})
        self.check(c.account_remove, ("acc1",), {}, "POST", "/api/v1/admin/accounts/acc1/remove")
        self.check(c.account_labels, ("acc1", ["x", "y"]), {}, "PUT", "/api/v1/admin/accounts/acc1/labels",
                   {"labels": ["x", "y"]})
        self.check(c.account_keep, ("acc1",), {}, "POST", "/api/v1/admin/accounts/acc1/keep")

    def test_section_6(self):
        c = pool_client
        self.check(c.admin_devices, (), {}, "GET", "/api/v1/admin/devices")
        self.check(c.admin_devices, (), {"person_id": "p1", "include_revoked": True, "limit": 50, "cursor": "c"},
                   "GET", "/api/v1/admin/devices",
                   query={"person_id": "p1", "include_revoked": "true", "limit": "50", "cursor": "c"})
        self.check(c.admin_people, (), {"limit": 10}, "GET", "/api/v1/admin/people", query={"limit": "10"})
        self.check(c.device_revoke, ("dev1",), {}, "POST", "/api/v1/admin/devices/dev1/revoke")
        self.check(c.admin_audit, (), {"actor": "p1", "action": "account_push", "time_from": "2026-12-01T00:00:00Z",
                                       "time_to": "2026-12-02T00:00:00Z"},
                   "GET", "/api/v1/admin/audit",
                   query={"actor": "p1", "action": "account_push", "from": "2026-12-01T00:00:00Z",
                          "to": "2026-12-02T00:00:00Z"})
        self.check(c.config_get, (), {}, "GET", "/api/v1/admin/config")
        self.check(c.config_set, ({"pool_switch_at": 9400},), {}, "PUT", "/api/v1/admin/config",
                   {"changes": {"pool_switch_at": 9400}})
        self.check(c.role_check, (), {}, "GET", "/api/v1/admin/role-check")

    def test_path_prefix_in_pool_url_is_kept(self):
        with open(settings._path(), "w", encoding="utf-8") as f:
            json.dump({"pool_url": self.pool.url + "/pool/"}, f)
        self.call(pool_client.me)
        self.assertEqual(self.last()["path"], "/pool/api/v1/me")

    def test_non_ascii_body_is_sent_as_utf8(self):
        self.call(pool_client.account_labels, "acc1", ["团队"])
        self.assertEqual(json.loads(self.last()["body"].decode("utf-8")), {"labels": ["团队"]})


class DeviceModeEndpointTests(PoolClientCase):
    """设备令牌模式的四个接口和能力头。"""
    check = EndpointTests.check

    def test_device_mode_endpoints(self):
        c = pool_client
        lid = "dl_0123456789abcdef01234567"
        self.check(c.lease_credential, ("L1", {"kind": "full", "data_b64": "eA=="}), {}, "POST",
                   "/api/v1/leases/L1/credential", {"credential": {"kind": "full", "data_b64": "eA=="}})
        self.check(c.device_login_get, (lid,), {}, "GET", "/api/v1/device/logins/" + lid)
        self.check(c.device_login_progress, (lid, {"status": "failed"}), {}, "POST",
                   "/api/v1/device/logins/%s/progress" % lid, {"status": "failed"})
        self.check(c.device_login_result, (lid, {"alias": "a"}), {}, "POST",
                   "/api/v1/device/logins/%s/result" % lid, {"alias": "a"})
        with self.assertRaises(c.PoolClientError):
            c.device_login_get("dl/../x")

    def test_caps_header_only_when_given(self):
        self.call(pool_client.device_status, None)
        self.assertNotIn("X-Client-Caps", self.last()["headers"])
        self.call(pool_client.device_status, None, caps=pool_client.CAP_DEVICE_LOGIN)
        self.assertEqual(self.last()["headers"]["X-Client-Caps"], "device-login")


if __name__ == "__main__":
    unittest.main()
