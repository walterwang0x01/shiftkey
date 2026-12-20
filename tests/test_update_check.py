"""新版本检查：版本比较、GitHub 请求、落盘、开关。全部用假请求，不连 GitHub。"""
import json
import os
import shutil
import tempfile
import unittest
import urllib.request
from unittest import mock

import _support  # noqa: F401  把 backend 加进 sys.path

import settings
import update_check


class TagTests(unittest.TestCase):
    def test_v1100_is_newer_than_v190(self):
        self.assertTrue(update_check.is_newer("v1.10.0", "v1.9.0"))
        self.assertFalse(update_check.is_newer("v1.9.0", "v1.10.0"))

    def test_component_wise_comparison(self):
        self.assertTrue(update_check.is_newer("v2.0.0", "v1.99.99"))
        self.assertTrue(update_check.is_newer("v1.9.1", "v1.9.0"))
        self.assertFalse(update_check.is_newer("v1.0.0", "v1.0.0"))

    def test_non_version_tags_are_ignored(self):
        for bad in ("v1.2", "1.2.3", "v1.2.3-beta", "v01.02.03", "release-1", "vX.Y.Z", ""):
            self.assertIsNone(update_check.parse_tag(bad), bad)

    def test_newer_with_invalid_inputs(self):
        self.assertFalse(update_check.is_newer("", "v1.0.0"))
        self.assertFalse(update_check.is_newer("v1.2.3-beta", "v1.0.0"))
        self.assertFalse(update_check.is_newer(None, "v1.0.0"))


class FetchTests(unittest.TestCase):
    def setUp(self):
        self.requests = []

    def open_with(self, status=200, body=None, error=None):
        class R:
            def __init__(self, status, body):
                self.status = status
                self._body = json.dumps(body).encode("utf-8") if body is not None else b""

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self, size=-1):
                return self._body

        def _open(request, timeout=None):
            self.requests.append({"url": request.full_url,
                                  "ua": request.headers.get("User-agent"),
                                  "accept": request.headers.get("Accept")})
            if error:
                raise error
            return R(status, body)
        return _open

    def test_fetch_picks_the_biggest_tag(self):
        body = [{"name": "v1.9.0"}, {"name": "v1.10.0"}, {"name": "v1.2.3-beta"},
                {"name": "release-1"}, {"name": "v1.10.0-rc1"}]
        latest, error = update_check.fetch("1.0.2", opener=self.open_with(body=body))
        self.assertEqual(error, "")
        self.assertEqual(latest, "v1.10.0")
        req = self.requests[0]
        self.assertIn("api.github.com/repos/walterwang0x01/shiftkey/tags", req["url"])
        self.assertEqual(req["ua"], "ShiftKey/1.0.2")
        self.assertEqual(req["accept"], "application/vnd.github+json")

    def test_403_becomes_an_error(self):
        import urllib.error
        latest, error = update_check.fetch(
            "1.0.2", opener=self.open_with(error=urllib.error.HTTPError(
                update_check.URL, 403, "forbidden", {}, None)))
        self.assertEqual(latest, "")
        self.assertIn("403", error)

    def test_timeout_becomes_an_error(self):
        latest, error = update_check.fetch("1.0.2",
                                           opener=self.open_with(error=TimeoutError("t")))
        self.assertEqual(latest, "")
        self.assertTrue(error)

    def test_bad_reply_becomes_an_error(self):
        latest, error = update_check.fetch("1.0.2", opener=self.open_with(status=200, body={"x": 1}))
        self.assertEqual(latest, "")
        self.assertTrue(error)
        latest, error = update_check.fetch("1.0.2", opener=self.open_with(status=500))
        self.assertEqual(latest, "")
        self.assertIn("500", error)

    def test_default_open_passes_timeout_by_keyword(self):
        # 不传 opener 时走 update_check._open：build_opener(_NoRedirect()).open。
        # 超时必须是关键字参数，GET 不能被 10 顶成 POST（open 的第二个位置参数是 data）。
        calls = []

        def fake_open(opener_self, fullurl, data=None, timeout=None):
            calls.append({"method": fullurl.get_method(),
                          "body": fullurl.data,
                          "data": data, "timeout": timeout})

            class R:
                def __init__(self):
                    self.status = 200
                    self._body = json.dumps([{"name": "v1.1.0"}]).encode("utf-8")

                def __enter__(self):
                    return self

                def __exit__(self, *exc):
                    return False

                def read(self, size=-1):
                    return self._body
            return R()

        with mock.patch.object(urllib.request.OpenerDirector, "open", fake_open):
            latest, error = update_check.fetch("1.1.0")
        self.assertEqual(error, "")
        self.assertEqual(latest, "v1.1.0")
        self.assertEqual(len(calls), 1)
        call = calls[0]
        self.assertIsNone(call["data"])                       # 10 没有被当成 data
        self.assertEqual(call["timeout"], 10)
        self.assertEqual(call["method"], "GET")
        self.assertIsNone(call["body"])                       # GET 没有请求体


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.now = 1000
        self.calls = 0

    def open_with(self, body):
        class R:
            def __init__(self, body):
                self.status = 200
                self._body = json.dumps(body).encode("utf-8")

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self, size=-1):
                return self._body

        def _open(request, timeout=None):
            self.calls += 1
            return R(body)
        return _open

    def test_check_saves_result_with_0600(self):
        result = update_check.check(self.root, "1.0.2", self.open_with([{"name": "v1.1.0"}]),
                                    clock=lambda: self.now, min_gap=0)
        self.assertEqual(result["latest"], "v1.1.0")
        self.assertTrue(result["newer"])
        self.assertEqual(result["error"], "")
        self.assertEqual(result["checked_at"], self.now)
        path = os.path.join(self.root, "update.json")
        if os.name != "nt":
            self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o600")
        with open(path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["latest"], "v1.1.0")

    def test_disabled_makes_no_request(self):
        settings.save({"update_check": False}, self.root)
        result = update_check.check(self.root, "1.0.2", self.open_with([{"name": "v1.1.0"}]),
                                    clock=lambda: self.now, min_gap=0)
        self.assertEqual(self.calls, 0)
        self.assertEqual(result["latest"], "")

    def test_manual_check_respects_the_one_minute_gap(self):
        update_check.check(self.root, "1.0.2", self.open_with([{"name": "v1.1.0"}]),
                           clock=lambda: self.now, min_gap=60)
        self.assertEqual(self.calls, 1)
        result = update_check.check(self.root, "1.0.2", self.open_with([{"name": "v1.1.0"}]),
                                    clock=lambda: self.now + 30, min_gap=60)
        self.assertEqual(self.calls, 1)      # 没到一分钟：不发请求
        self.assertEqual(result["latest"], "v1.1.0")
        update_check.check(self.root, "1.0.2", self.open_with([{"name": "v1.1.0"}]),
                           clock=lambda: self.now + 61, min_gap=60)
        self.assertEqual(self.calls, 2)

    def test_error_is_recorded_not_raised(self):
        result = update_check.check(self.root, "1.0.2", self.open_with([]),
                                    clock=lambda: self.now, min_gap=0)
        self.assertIn("还没有发布过任何版本", result["error"])
        result = update_check.check(self.root, "1.0.2",
                                    self.open_with([{"name": "v1.0.2"}]),
                                    clock=lambda: self.now, min_gap=0)
        self.assertEqual(result["latest"], "v1.0.2")
        self.assertFalse(result["newer"])

    def test_view_reads_the_cache_without_requests(self):
        update_check.check(self.root, "1.0.2", self.open_with([{"name": "v1.1.0"}]),
                           clock=lambda: self.now, min_gap=0)
        result = update_check.view(self.root, "1.0.2")
        self.assertEqual(result, {"current": "1.0.2", "latest": "v1.1.0",
                                  "newer": True, "checked_at": self.now, "error": ""})

    def test_oversized_reply_is_an_error(self):
        class R:
            def __init__(self):
                self.status = 200

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self, size=-1):
                return b"x" * (update_check.MAX_BODY + 1)
        latest, error = update_check.fetch("1.0.2", opener=lambda req, timeout=None: R())
        self.assertEqual(latest, "")
        self.assertIn("太大", error)

    def test_no_redirect_handler_refuses_301_and_302(self):
        handler = update_check._NoRedirect()
        req = urllib.request.Request("https://api.github.com/x")
        for code in (301, 302):
            self.assertIsNone(handler.redirect_request(
                req, None, code, "moved", {}, "https://evil.example.com/next"), code)

    def test_future_checked_at_still_checks(self):
        # 系统时间被往回调过：checked_at 在一小时以后，定时检查照样发请求
        update_check.check(self.root, "1.0.2", self.open_with([{"name": "v1.1.0"}]),
                           clock=lambda: 5_000_000, min_gap=0)
        self.assertEqual(self.calls, 1)
        result = update_check.check(self.root, "1.0.2",
                                    self.open_with([{"name": "v1.1.0"}]),
                                    clock=lambda: 5_000_000 - 3600, min_gap=0)
        self.assertEqual(self.calls, 2)
        self.assertEqual(result["latest"], "v1.1.0")


class EndpointTests(_support.ServerCase):
    """/api/update 和 /api/update/check：全程假请求。"""

    def setUp(self):
        super().setUp()
        self.calls = 0

        class R:
            def __init__(self):
                self.status = 200
                self._body = json.dumps([{"name": "v1.2.0"}]).encode("utf-8")

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self, size=-1):
                return self._body

        def _open(request, timeout=None):
            self.calls += 1
            return R()
        patcher = mock.patch.object(update_check, "_open", _open)
        patcher2 = mock.patch.object(update_check, "current_version", lambda: "1.1.0")
        patcher2.start()
        self.addCleanup(patcher2.stop)
        patcher.start()
        self.addCleanup(patcher.stop)

    def get(self, path):
        status, raw = self.request("GET", path, headers=self.signed("GET", path))
        return status, json.loads(raw)

    def test_update_view_without_any_check(self):
        status, body = self.get("/api/update")
        self.assertEqual(status, 200)
        self.assertEqual(body["current"], "1.1.0")
        self.assertEqual(body["latest"], "")
        self.assertFalse(body["newer"])
        self.assertEqual(self.calls, 0)      # 读视图不发请求

    def test_manual_check_hits_github_once(self):
        status, body = self.post("/api/update/check", {})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["update"]["latest"], "v1.2.0")
        self.assertTrue(body["update"]["newer"])
        status, body = self.post("/api/update/check", {})
        self.assertEqual(self.calls, 1)      # 一分钟内第二次不发请求
        status, _ = self.get("/api/update")
        # 之后 GET /api/update 只读缓存
        self.assertEqual(self.calls, 1)

    def test_disabled_check_makes_no_request(self):
        self.post("/api/settings", {"update_check": False})
        self.post("/api/update/check", {})
        self.assertEqual(self.calls, 0)
        status, body = self.get("/api/update")
        self.assertEqual(body["latest"], "")

    def test_malformed_latest_is_hidden_from_the_page(self):
        # update.json 里混进了不像版本号的值：不给页面（页面会把它拼进要复制的命令）
        with open(os.path.join(self.tmp, "update.json"), "w", encoding="utf-8") as f:
            json.dump({"checked_at": 1764000300, "latest": "v1.2.3; echo hi",
                       "error": ""}, f)
        status, body = self.get("/api/update")
        self.assertEqual(status, 200)
        self.assertEqual(body["latest"], "")
        self.assertFalse(body["newer"])


if __name__ == "__main__":
    unittest.main()


class NotifyTests(unittest.TestCase):
    """新版本推飞书：send 全部 mock，不连网。"""

    open_with = CheckTests.open_with

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.now = 1000
        self.calls = 0
        settings.save({"feishu": {"webhook": "https://open.feishu.cn/open-apis/bot/v2/hook/abcdef123456", "secret": ""}},
                      self.root)

    def run_check(self, now=None, version="1.0.2", tag="v1.1.0"):
        return update_check.check(self.root, version, self.open_with([{"name": tag}]),
                                  clock=lambda: now or self.now, min_gap=0)

    def test_new_version_is_sent_once(self):
        with mock.patch.object(update_check.feishu, "send", return_value=(True, "")) as send:
            self.run_check()
            self.assertEqual(send.call_count, 1)
            self.assertIn("v1.1.0", send.call_args[0][0])
            self.run_check(now=self.now + 100)
            self.assertEqual(send.call_count, 1)          # 同一版本不重复
        with open(os.path.join(self.root, "update.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["notified"], "v1.1.0")
        with mock.patch.object(update_check.feishu, "send", return_value=(True, "")) as send:
            self.run_check(now=self.now + 200, tag="v1.2.0")
            self.assertEqual(send.call_count, 1)          # 更新的版本再推一次

    def test_failed_send_is_retried_next_time(self):
        with mock.patch.object(update_check.feishu, "send", return_value=(False, "x")) as send:
            self.run_check()
            self.run_check(now=self.now + 100)
            self.assertEqual(send.call_count, 2)
        self.assertEqual(update_check.load(self.root)["notified"], "")
        with mock.patch.object(update_check.feishu, "send", side_effect=OSError("boom")):
            result = self.run_check(now=self.now + 200)   # 抛错也不影响检查
        self.assertEqual(result["latest"], "v1.1.0")

    def test_no_webhook_means_no_send(self):
        settings.save({"feishu": {}}, self.root)
        with mock.patch.object(update_check.feishu, "send") as send:
            result = self.run_check()
        send.assert_not_called()
        self.assertEqual(result["latest"], "v1.1.0")

    def test_disabled_does_not_send(self):
        settings.save({"update_check": False}, self.root)
        with mock.patch.object(update_check.feishu, "send") as send:
            self.run_check()
        send.assert_not_called()

    def test_already_latest_does_not_send(self):
        with mock.patch.object(update_check.feishu, "send") as send:
            self.run_check(version="1.1.0")
        send.assert_not_called()
