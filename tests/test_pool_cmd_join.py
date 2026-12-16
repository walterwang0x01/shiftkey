"""sk pool join（T16）：对本机假服务走通；令牌只写进令牌文件；链接打印出来、不开浏览器；Ctrl+C 不留半截文件。"""
from __future__ import annotations

import json
import os
import unittest
from unittest import mock

import _support
import test_pool_client as tpc
from test_pool_client import FakePool, trusting_context, setUpModule, tearDownModule  # noqa: F401

import pool_client
import pool_cmd
import pool_cmd_join
import settings

DEV_TOKEN = "dtok_Zk3Qx9aB7mN2pLw8"
START = ("POST", "/auth/device/start")
POLL = ("POST", "/auth/device/poll")
START_OK = (200, {"auth_url": "https://open.feishu.example/auth?x=1", "poll_code": "pc_1", "confirm_code": "482913",
                  "expires_in": 600, "interval": 5}, {})
DONE = (200, {"status": "done", "device_token": DEV_TOKEN, "device_id": "d1",
              "person": {"person_id": "p1", "name": "张三", "role": "member"}}, {})
PENDING = (200, {"status": "pending"}, {})


def err(status, code):
    return (status, {"code": code, "message": "x", "request_id": "r"}, {})


class JoinCase(_support.TempCase):
    def setUp(self):
        super().setUp()
        self.pool = FakePool()
        self.addCleanup(self.pool.close)
        with open(settings._path(), "w", encoding="utf-8") as f:
            json.dump({"pool_url": self.pool.url}, f)
        self.sleeps = []
        self.now = [0.0]

        def sleep(n):
            self.sleeps.append(n)
            self.now[0] += n

        for name, val in (("CONTEXT", trusting_context()), ("SLEEP", sleep), ("CLOCK", lambda: self.now[0])):
            p = mock.patch.object(pool_cmd_join, name, val)
            p.start()
            self.addCleanup(p.stop)
        self.lines = []

    def out(self, text):
        self.lines.append(text)

    def join(self):
        return pool_cmd_join.run([], self.out)

    def text(self):
        return "\n".join(self.lines)

    def seq_poll(self, *answers):
        """第 n 次轮询回第 n 个答案，最后一个重复。"""
        it = list(answers)
        outer = self.pool

        def pick():
            return it.pop(0) if len(it) > 1 else it[0]
        outer.responses = _Seq(outer.responses, POLL, pick)


class _Seq(dict):
    def __init__(self, base, key, pick):
        super().__init__(base)
        self._key, self._pick = key, pick

    def get(self, k, default=None):
        if k == self._key:
            return self._pick()
        return super().get(k, default)


class JoinFlowTests(JoinCase):
    def test_happy_path_prints_link_polls_and_saves_token_only_in_token_file(self):
        self.pool.responses[START] = START_OK
        self.seq_poll(PENDING, PENDING, DONE)
        with mock.patch("webbrowser.open") as wb:
            self.assertEqual(self.join(), 0)
        wb.assert_not_called()
        self.assertIn("https://open.feishu.example/auth?x=1", self.text())
        self.assertIn("张三", self.text())
        self.assertIn("482913", self.text())                 # M3：确认码打印在设备上
        self.assertEqual(self.sleeps, [5, 5, 5])
        self.assertEqual(pool_client.load_token(), DEV_TOKEN)
        self.assertEqual(os.stat(pool_client.token_path()).st_mode & 0o777, 0o600)
        self.assertNotIn(DEV_TOKEN, self.text())
        self.assertIn("poll_code", json.loads(self.pool.requests[1]["body"]))

    def test_m3_missing_confirm_code_is_a_failure(self):
        self.pool.responses[START] = (200, {k: v for k, v in START_OK[1].items() if k != "confirm_code"}, {})
        self.assertEqual(self.join(), 1)
        self.assertFalse(os.path.exists(pool_client.token_path()))

    def test_token_only_in_token_file(self):
        self.pool.responses[START] = START_OK
        self.pool.responses[POLL] = DONE
        self.assertEqual(self.join(), 0)
        for dirpath, _, names in os.walk(self.tmp):
            for n in names:
                if n == "pool-device-token":
                    continue
                with open(os.path.join(dirpath, n), "rb") as f:
                    self.assertNotIn(DEV_TOKEN.encode(), f.read(), n)
        with open(settings._path(), encoding="utf-8") as f:
            self.assertNotIn(DEV_TOKEN, f.read())

    def test_start_request_has_no_auth_header_and_names_the_device(self):
        self.pool.responses[START] = START_OK
        self.pool.responses[POLL] = DONE
        self.join()
        first = self.pool.requests[0]
        self.assertNotIn("Authorization", first["headers"])
        body = json.loads(first["body"])
        self.assertIn(body["os"], ("darwin", "linux", "windows"))
        self.assertTrue(0 < len(body["device_name"]) <= 64)

    def test_denied_expired_disabled_each_one_message_and_no_token(self):
        cases = [(err(403, "access_denied"), "拒绝"), (err(403, "person_disabled"), "停用"),
                 (err(410, "poll_expired"), "过期")]
        for answer, word in cases:
            with self.subTest(word=word):
                self.lines.clear()
                self.pool.responses[START] = START_OK
                self.pool.responses[POLL] = answer
                self.assertEqual(self.join(), 1)
                self.assertIn(word, self.text())
                self.assertFalse(pool_client.has_token())

    def test_times_out_when_never_approved(self):
        self.pool.responses[START] = (200, dict(START_OK[1], expires_in=20, interval=5), {})
        self.pool.responses[POLL] = PENDING
        self.assertEqual(self.join(), 1)
        self.assertIn("过期", self.text())
        self.assertFalse(pool_client.has_token())

    def test_start_failures_give_one_line_and_no_token(self):
        self.pool.responses[START] = err(503, "service_unavailable")
        self.assertEqual(self.join(), 1)
        self.assertIn("连不上", self.text())
        self.assertFalse(pool_client.has_token())

    def test_poll_network_blip_keeps_waiting(self):
        self.pool.responses[START] = START_OK
        self.seq_poll(err(503, "service_unavailable"), DONE)
        self.assertEqual(self.join(), 0)
        self.assertEqual(pool_client.load_token(), DEV_TOKEN)

    def test_no_pool_url_or_non_https_reports_without_request(self):
        with open(settings._path(), "w", encoding="utf-8") as f:
            json.dump({}, f)
        self.assertEqual(self.join(), 1)
        self.assertIn("pool-url", self.text())
        self.assertEqual(self.pool.requests, [])

    def test_extra_args_is_usage_error(self):
        self.assertEqual(pool_cmd_join.run(["x"], self.out), 2)
        self.assertEqual(self.pool.requests, [])

    def test_dispatch_from_pool_cmd(self):
        self.pool.responses[START] = START_OK
        self.pool.responses[POLL] = DONE
        self.assertEqual(pool_cmd.run(["join"], self.out), 0)

    def test_bad_token_from_server_is_refused_and_not_saved(self):
        self.pool.responses[START] = START_OK
        self.pool.responses[POLL] = (200, {"status": "done", "device_token": "bad token", "person": {}}, {})
        self.assertEqual(self.join(), 1)
        self.assertFalse(pool_client.has_token())


class CtrlCTests(JoinCase):
    def test_ctrl_c_while_waiting_leaves_nothing_and_keeps_old_token(self):
        self.pool.responses[START] = START_OK
        self.pool.responses[POLL] = PENDING
        pool_client.save_token("old_token_1")

        def boom(n):
            raise KeyboardInterrupt
        with mock.patch.object(pool_cmd_join, "SLEEP", boom):
            self.assertEqual(self.join(), 1)
        self.assertEqual(pool_client.load_token(), "old_token_1")
        self.assertEqual([n for n in os.listdir(self.tmp) if n.endswith(".tmp")], [])

    def test_ctrl_c_while_writing_leaves_no_half_file(self):
        self.pool.responses[START] = START_OK
        self.pool.responses[POLL] = DONE
        with mock.patch("os.replace", side_effect=KeyboardInterrupt):
            self.assertEqual(self.join(), 1)
        self.assertFalse(pool_client.has_token())
        self.assertEqual([n for n in os.listdir(self.tmp) if "pool-device-token" in n], [])
        self.assertIn("取消", self.text())


if __name__ == "__main__":
    unittest.main()
