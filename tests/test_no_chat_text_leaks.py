"""对话的标题和内容只许留在内存里：不落盘、不进日志、通知、最近记录和标准输出。

假行的 title 用 SK-TITLE-MARK、last_message 用 SK-TEXT-MARK，把自动切换的等待和
强切、手动切换的 409 和 force、自检、GET /api/running 都走一遍，再回头扫一遍。
"""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import io
import json
import os
import threading
import unittest
import urllib.request
from unittest import mock

import _support
from _support import ServerCase, whoami_text, EU_ARN
from test_auto_switch import US, FakePicker, FakeStore

import auto_switch
import diagnose
import i18n
import pool_state
import running_check
import server
import settings

ORIGIN = "http://127.0.0.1:9999"
SECRET = "test-secret"
TITLE_MARK = "SK-TITLE-MARK"
TEXT_MARK = "SK-TEXT-MARK"


def env():
    """一套能通过网关地址校验的假环境变量。"""
    return {"KIROCREW_GATEWAY_ORIGIN": ORIGIN,
            "KIROCREW_PROXY_SECRET": SECRET,
            "KIROCREW_GATEWAY_ORIGIN_PROOF": hmac.new(
                SECRET.encode(), ORIGIN.encode(), hashlib.sha256).hexdigest(),
            "KIROCREW_APP_NAME": "shiftkey"}


def row():
    """照 Crew 回的每一行写：标题和最后一句话都带上记号。"""
    return {"key": "dashboard:chat-1", "title": TITLE_MARK, "last_message": TEXT_MARK,
            "prompt_preview": "", "messages": 12, "running": True,
            "admission_queued": False, "compacting": False, "wake_starting": False,
            "preparing": False, "stopping": False, "queue_depth": 0,
            "subagents_running": False, "subagents_queued": 0}


class Resp:
    """支持 with 的假回包。"""

    def __init__(self, payload):
        self.status = 200
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeGateway:
    """换令牌、会话列表、状态三个接口的假实现。"""

    def __call__(self, request, timeout=10):
        if isinstance(request, urllib.request.Request):
            return Resp({"token": "tok"})
        if "/api/chat/slots" in request:
            return Resp([row()])
        return Resp({"subagents": 0})


def crew_state():
    """用假网关跑一次真的运行检查：一行在跑，标题带记号。"""
    return running_check.check_running(env=env(), opener=FakeGateway())


class NoLeakTests(ServerCase):
    """所有出口都不许出现 SK-TITLE-MARK / SK-TEXT-MARK，409 回包只许有标题。"""

    def setUp(self):
        super().setUp()
        self.notes = []          # 假系统通知 / 铃铛
        self.feishu = []         # 假飞书
        self.pusher = self.pusher_fn

    def pusher_fn(self, app, text, key, url):
        """假推送：记下内容，返回失败，让系统通知那条路也走一遍。"""
        self.notes.append(text)
        return False, "no gateway"

    # ---------- 各个入口 ----------
    def run_auto(self, pct):
        """跑一次自动切换：当前格 pct%，别的格都空着。"""
        root = os.path.join(self.tmp, "auto-%d" % pct)
        os.makedirs(root, exist_ok=True)
        store = FakeStore()
        picker = FakePicker(store)

        def read():
            now = pct if (store.email, store.arn) == ("a@example.com", US) else 10
            return True, "", {"used": now * 10, "limit": 1000, "percentage": now,
                              "resets": "2026-12-01", "plan": "KIRO PRO", "overage": "disabled"}

        state = pool_state.PoolState(store, "kiro-cli", picker, root=root,
                                     clock=lambda: 1000, today="2026-11-25",
                                     notifier=self.notes.append)
        state.feishu_sender = lambda text: self.feishu.append(text) or (True, "")
        # 等待线程的 60 秒轮询换成可唤醒的等待：测试结束时叫醒它、关掉开关，
        # 线程立刻收尾，不留一个还在睡的守护线程。
        wake = threading.Event()

        def stop_waiting():
            settings.save({"auto_switch": False}, root)
            wake.set()

        self.addCleanup(stop_waiting)
        # 走真的 server.auto_crew_busy：等待说明和强切提醒都是它出的那几句，
        # 不是只拿原始字典让 AutoSwitch 说通用的一句。
        auto = auto_switch.AutoSwitch(
            state, read, terminal=lambda: "", crew=server.auto_crew_busy,
            clock=lambda: 1000, today="2026-11-25", notifier=self.notes.append,
            pusher=self.pusher, idle_sleep=lambda seconds: wake.wait(seconds))
        settings.save({"auto_switch": True}, root)
        with mock.patch.object(server, "RUNNING_CHECK", side_effect=crew_state):
            return auto.check_once()

    def run_manual(self, payload):
        """手动切换一次，返回 (状态码, 回包, 原始回包文字)。"""
        other = whoami_text("other@example.com", EU_ARN)
        _support.save_backup(self.store, self.db, "acct", "TOKEN-OTHER", other)
        self.store.cli_runner = _support.cli_from_db(self.db, {"TOKEN-OTHER": other})
        with mock.patch.object(server, "RUNNING_CHECK", side_effect=crew_state):
            status, body = self.post("/api/use", payload)
        return status, body, json.dumps(body, ensure_ascii=False)

    def run_running_endpoint(self):
        with mock.patch.object(server, "RUNNING_CHECK", side_effect=crew_state):
            status, raw = self.request("GET", "/api/running",
                                       headers=self.signed("GET", "/api/running"))
        self.assertEqual(status, 200)
        return raw.decode("utf-8")

    def assert_clean(self, text, label):
        self.assertNotIn(TEXT_MARK, text, label)
        self.assertNotIn(TITLE_MARK, text, label)

    def scan_files(self):
        """临时目录里所有文件的内容，一个不落。"""
        out = []
        for current, _dirs, files in os.walk(self.tmp):
            for name in files:
                path = os.path.join(current, name)
                try:
                    with open(path, "rb") as handle:
                        out.append((path, handle.read().decode("utf-8", "replace")))
                except OSError:
                    pass
        return out

    # ---------- 用例 ----------
    def test_every_outlet_stays_clean(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            waiting = self.run_auto(96)
            forced = self.run_auto(98)
            status, body, raw = self.run_manual({"name": "acct"})
            force_status, force_body, force_raw = self.run_manual({"name": "acct", "force": True})
            endpoint = self.run_running_endpoint()
            item = diagnose.check_crew_chats(crew_state)

        # 状态和回包本身
        self.assertEqual(waiting["status"], "waiting")
        self.assertEqual(forced["status"], "switched")
        # 走的确实是 server.auto_crew_busy 那条路
        count = crew_state()["running"]
        self.assertIn(i18n.t("server.crew_running", count=count), waiting["detail"])
        self.assertTrue(any(i18n.t("auto_switch.forced_crew") in text for text in self.notes),
                        self.notes)
        self.assertEqual(status, 409)
        self.assertEqual(force_status, 200)
        # 409 只许有标题，内容一个字都不许有
        self.assertIn(TITLE_MARK, [s["title"] for s in body["sessions"]])
        self.assertNotIn(TEXT_MARK, raw)
        # 别的出口连标题都不许有
        self.assert_clean(json.dumps(item, ensure_ascii=False), "自检结果")
        self.assert_clean(endpoint, "GET /api/running")
        for text in [waiting["detail"], forced["detail"]]:
            self.assert_clean(text, "自动切换的状态说明")
        # 铃铛 / 系统通知 / 飞书 / 最近记录
        for text in self.notes + self.feishu:
            self.assert_clean(text, "通知")
        logs = "\n".join(entry["text"] for entry in pool_state.load(self.tmp)["log"])
        self.assert_clean(logs, "最近记录")
        self.assertIn("1 个任务在运行", logs)
        # 标准输出 / 标准错误
        self.assert_clean(out.getvalue(), "标准输出")
        self.assert_clean(err.getvalue(), "标准错误")
        # 临时目录里的每一个文件
        for path, text in self.scan_files():
            self.assert_clean(text, "文件 " + os.path.basename(path))


if __name__ == "__main__":
    unittest.main()