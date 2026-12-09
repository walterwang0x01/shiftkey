"""运行检查：全闲放行，任何读不到都算忙。"""
from __future__ import annotations

import hashlib
import hmac
import json
import unittest
import urllib.error
import urllib.request

import _support  # noqa: F401  把 backend 放进 sys.path

import running_check

ORIGIN = "http://127.0.0.1:9999"
SECRET = "test-secret"


def env(**over):
    base = {
        "KIROCREW_GATEWAY_ORIGIN": ORIGIN,
        "KIROCREW_PROXY_SECRET": SECRET,
        "KIROCREW_GATEWAY_ORIGIN_PROOF": hmac.new(
            SECRET.encode(), ORIGIN.encode(), hashlib.sha256).hexdigest(),
        "KIROCREW_APP_NAME": "shiftkey",
    }
    base.update(over)
    return {k: v for k, v in base.items() if v is not None}


def row(**over):
    base = {
        "key": "slot-1",
        "title": "写报告",
        "running": False,
        "queue_depth": 0,
        "admission_queued": False,
        "compacting": False,
        "wake_starting": False,
        "preparing": False,
        "stopping": False,
        "subagents_running": False,
        "subagents_queued": 0,
    }
    base.update(over)
    return base


class Resp:
    def __init__(self, status, payload):
        self.status = status
        self._body = b"" if payload is None else json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeGateway:
    """按 URL 分派的假网关。counts 记录每类调用次数。"""

    def __init__(self, slots=None, status=None, token="tok",
                 token_codes=None, slots_codes=None, status_code=200):
        self.slots = slots if slots is not None else []
        self.status = status if status is not None else {"subagents": 0}
        self.token = token
        self.token_codes = list(token_codes or [])
        self.slots_codes = list(slots_codes or [])
        self.status_code = status_code
        self.calls = {"token": 0, "slots": 0, "status": 0}
        self.seen = []

    def __call__(self, request, timeout=10):
        if isinstance(request, urllib.request.Request):
            self.calls["token"] += 1
            self.seen.append(("token", request.full_url, request.get_header("X-app-secret")))
            code = self.token_codes.pop(0) if self.token_codes else 200
            if code != 200:
                raise urllib.error.HTTPError(request.full_url, code, "err", None, None)
            return Resp(200, {"token": self.token})
        self.seen.append(("get", request, None))
        if "/api/chat/slots" in request:
            self.calls["slots"] += 1
            code = self.slots_codes.pop(0) if self.slots_codes else 200
            if code != 200:
                raise urllib.error.HTTPError(request, code, "err", None, None)
            return Resp(200, {"slots": self.slots})
        if "/api/status" in request:
            self.calls["status"] += 1
            if self.status_code != 200:
                raise urllib.error.HTTPError(request, self.status_code, "err", None, None)
            return Resp(200, self.status)
        raise AssertionError(f"unexpected url {request}")


class IdleTests(unittest.TestCase):
    def test_all_idle(self):
        gw = FakeGateway(slots=[row(), row(key="slot-2", title="别的会话")])
        result = running_check.check_running(env=env(), opener=gw)
        self.assertFalse(result["busy"])
        self.assertEqual(result["sessions"], [])

    def test_empty_slots(self):
        # 1.2.2 起 [] 只说明看不到（可能没批准），算忙，kind 是 unseen
        result = running_check.check_running(env=env(), opener=FakeGateway())
        self.assertTrue(result["busy"])
        self.assertEqual(result["kind"], "unseen")
        self.assertEqual(result["chats"], 0)

    def test_requests_all_sessions(self):
        gw = FakeGateway()
        running_check.check_running(env=env(), opener=gw)
        slots_url = [u for kind, u, _ in gw.seen if kind == "get" and "/api/chat/slots" in u][0]
        self.assertIn("crew=all", slots_url)

    def test_secret_goes_in_header_not_url(self):
        gw = FakeGateway()
        running_check.check_running(env=env(), opener=gw)
        token_calls = [c for c in gw.seen if c[0] == "token"]
        self.assertEqual(token_calls[0][2], SECRET)
        self.assertNotIn(SECRET, token_calls[0][1])


class BusySessionTests(unittest.TestCase):
    def assert_busy(self, slots, status=None):
        gw = FakeGateway(slots=slots, status=status)
        result = running_check.check_running(env=env(), opener=gw)
        self.assertTrue(result["busy"], result)
        return result

    def test_running(self):
        r = self.assert_busy([row(running=True)])
        self.assertEqual(r["sessions"], [{"key": "slot-1", "title": "写报告"}])

    def test_queue_depth(self):
        self.assert_busy([row(queue_depth=2)])

    def test_admission_queued(self):
        self.assert_busy([row(admission_queued=True)])

    def test_compacting(self):
        self.assert_busy([row(compacting=True)])

    def test_wake_starting(self):
        self.assert_busy([row(wake_starting=True)])

    def test_preparing(self):
        self.assert_busy([row(preparing=True)])

    def test_stopping(self):
        self.assert_busy([row(stopping=True)])

    def test_subagents_running(self):
        self.assert_busy([row(subagents_running=True)])

    def test_subagents_queued(self):
        self.assert_busy([row(subagents_queued=1)])

    def test_global_subagents(self):
        r = self.assert_busy([row()], status={"subagents": 3})
        self.assertIn("子代理", r["reason"])

    def test_only_busy_rows_are_listed(self):
        r = self.assert_busy([row(), row(key="slot-2", title="跑着的", running=True), row(key="slot-3")])
        self.assertEqual(r["sessions"], [{"key": "slot-2", "title": "跑着的"}])
        self.assertIn("1 个任务在运行", r["reason"])

    def test_content_fields_never_returned(self):
        r = self.assert_busy([row(running=True, last_message="秘密内容", prompt_preview="也秘密")])
        self.assertEqual(set(r["sessions"][0]), {"key", "title"})
        self.assertNotIn("秘密", json.dumps(r, ensure_ascii=False))


class UnreadableTests(unittest.TestCase):
    """读不到一律 busy=True。"""

    def assert_busy(self, **kw):
        result = running_check.check_running(**kw)
        self.assertTrue(result["busy"], result)
        self.assertTrue(result["reason"])
        return result

    def test_no_origin(self):
        self.assert_busy(env=env(KIROCREW_GATEWAY_ORIGIN=None), opener=FakeGateway())

    def test_no_secret(self):
        self.assert_busy(env=env(KIROCREW_PROXY_SECRET=None), opener=FakeGateway())

    def test_proof_missing(self):
        self.assert_busy(env=env(KIROCREW_GATEWAY_ORIGIN_PROOF=None), opener=FakeGateway())

    def test_proof_mismatch(self):
        r = self.assert_busy(env=env(KIROCREW_GATEWAY_ORIGIN_PROOF="0" * 64), opener=FakeGateway())
        self.assertIn("校验不通过", r["reason"])

    def test_token_exchange_fails(self):
        gw = FakeGateway(token_codes=[500])
        self.assert_busy(env=env(), opener=gw)

    def test_token_missing_in_response(self):
        gw = FakeGateway(token="")
        self.assert_busy(env=env(), opener=gw)

    def test_slots_403(self):
        gw = FakeGateway(slots_codes=[403])
        r = self.assert_busy(env=env(), opener=gw)
        self.assertIn("403", r["reason"])

    def test_missing_field(self):
        broken = row()
        broken.pop("compacting")
        gw = FakeGateway(slots=[broken])
        r = self.assert_busy(env=env(), opener=gw)
        self.assertIn("缺字段", r["reason"])

    def test_unknown_structure(self):
        gw = FakeGateway()
        gw.slots = "not-a-list"
        self.assert_busy(env=env(), opener=gw)

    def test_status_not_200(self):
        self.assert_busy(env=env(), opener=FakeGateway(status_code=500))

    def test_status_missing_subagents(self):
        self.assert_busy(env=env(), opener=FakeGateway(status={"sessions": 0}))

    def test_network_error(self):
        def boom(request, timeout=10):
            raise OSError("connection refused")

        self.assert_busy(env=env(), opener=boom)


class TokenRefreshTests(unittest.TestCase):
    def test_401_refreshes_once_then_succeeds(self):
        gw = FakeGateway(slots=[row()], slots_codes=[401, 200])
        result = running_check.check_running(env=env(), opener=gw)
        self.assertFalse(result["busy"])
        self.assertEqual(gw.calls["token"], 2)

    def test_401_twice_is_busy(self):
        gw = FakeGateway(slots=[row()], slots_codes=[401, 401])
        result = running_check.check_running(env=env(), opener=gw)
        self.assertTrue(result["busy"])
        self.assertEqual(gw.calls["token"], 2)
        self.assertEqual(gw.calls["slots"], 2)


if __name__ == "__main__":
    unittest.main()
