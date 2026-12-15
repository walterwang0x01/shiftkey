"""cli.py watch：不起网关也能自动切换。

用 test_auto_switch 的假账号库和假选择器；读额度、终端忙检查都是假的。
"""
from __future__ import annotations

import os
import shutil
import tempfile
import threading
import unittest
from unittest import mock

import _support  # noqa: F401

import auto_switch
import cli
import pool_credits
import pool_state
import settings
from test_auto_switch import EU, US, FakePicker, FakeStore


class FakeCredits:
    """代替 PoolCredits：读数按 pct 给，不联网。"""
    pct = {}
    store = None
    refreshed = 0

    def __init__(self, store, state):
        FakeCredits.store = store

    def read_current(self):
        pct = FakeCredits.pct.get((FakeCredits.store.email, FakeCredits.store.arn), 10.0)
        return True, "", {"used": pct * 10, "limit": 1000, "percentage": pct,
                          "resets": "2026-12-01", "plan": "KIRO PRO", "overage": "disabled"}

    def refresh_in_background(self):
        pass

    def refresh_all(self):
        FakeCredits.refreshed += 1
        return []


class WatchCase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = FakeStore()
        self.picker = FakePicker(self.store)
        self.notes = []
        self.busy = ""
        FakeCredits.pct = {}
        FakeCredits.refreshed = 0
        state = pool_state.PoolState(self.store, "kiro-cli", self.picker, root=self.root,
                                     clock=lambda: 1000, today="2026-11-25",
                                     notifier=self.notes.append)
        self.wake = threading.Event()
        self.addCleanup(self.stop_waiting)
        for target, name, value in (
                (cli, "_is_linux", lambda: True),
                (cli, "STORE", self.store), (cli, "POOL", state), (cli, "AUTO", None),
                (cli, "CREDITS", None),
                (pool_credits, "PoolCredits", FakeCredits),
                (auto_switch, "terminal_busy", lambda: self.busy)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        # 没有网关环境变量：Kiro Crew 的检查读不到，也不能把自动切换卡住
        env = mock.patch.dict(os.environ, {}, clear=False)
        env.start()
        self.addCleanup(env.stop)
        for key in ("KIROCREW_GATEWAY_ORIGIN", "KIROCREW_PROXY_SECRET"):
            os.environ.pop(key, None)

    def stop_waiting(self):
        settings.save({"auto_switch": False}, self.root)
        self.wake.set()

    def auto(self):
        auto = cli.auto_instance()
        auto.notifier = self.notes.append
        auto.idle_sleep = lambda seconds: self.wake.wait(seconds)
        auto.clock = lambda: 1000
        auto.today = "2026-11-25"
        return auto

    def where(self):
        return self.store.email, self.store.arn

    def tick(self, was_off=False):
        lines = []
        off = cli.watch_once(lines.append, was_off)
        return off, lines


class WatchTests(WatchCase):
    def test_auto_switch_off_never_switches_and_says_so_once(self):
        self.auto()
        settings.save({"auto_switch": False}, self.root)
        FakeCredits.pct[("a@example.com", US)] = 99
        off, lines = self.tick()
        self.assertTrue(off)
        self.assertEqual(len(lines), 2, lines)      # 一行「没打开」+ 一行额度
        self.assertEqual(self.where(), ("a@example.com", US))
        off, lines = self.tick(was_off=True)
        self.assertEqual(len(lines), 1, lines)      # 「没打开」只说一回，额度每轮读
        self.assertIn("额度", lines[0])

    def test_on_and_below_the_line_does_not_switch(self):
        self.auto()
        settings.save({"auto_switch": True}, self.root)
        FakeCredits.pct[("a@example.com", US)] = 50
        off, lines = self.tick()
        self.assertFalse(off)
        self.assertIn("ok", lines[0])
        self.assertEqual(self.where(), ("a@example.com", US))

    def test_on_and_over_the_line_switches_without_a_crew_gateway(self):
        self.auto()
        settings.save({"auto_switch": True}, self.root)
        FakeCredits.pct[("a@example.com", US)] = 96
        off, lines = self.tick()
        self.assertIn("switched", lines[0])
        self.assertEqual(self.where(), ("a@example.com", EU))

    def test_crew_check_is_the_idle_one(self):
        self.assertIs(self.auto().crew, auto_switch._idle_crew)

    def test_busy_terminal_blocks_the_switch(self):
        self.auto()
        settings.save({"auto_switch": True}, self.root)
        FakeCredits.pct[("a@example.com", US)] = 96
        self.busy = auto_switch.terminal_busy_msg()
        off, lines = self.tick()
        self.assertIn("waiting", lines[0])
        self.assertEqual(self.where(), ("a@example.com", US))
        self.assertEqual(self.picker.selected, [])


class LoopTests(WatchCase):
    def test_stop_event_ends_the_loop_cleanly(self):
        self.auto()
        stop = threading.Event()
        lines = []
        out = lambda text: (lines.append(text), stop.set())
        ok, msg = cli.cmd_watch(out, stop=stop, interval=0.01)
        self.assertTrue(ok)
        self.assertTrue(lines)

    def test_a_failing_tick_is_reported_and_the_loop_goes_on(self):
        stop = threading.Event()
        lines = []

        def out(text):
            lines.append(text)
            stop.set()
        with mock.patch.object(cli, "watch_once", side_effect=RuntimeError("boom")):
            ok, msg = cli.cmd_watch(out, stop=stop, interval=0.01)
        self.assertTrue(ok)
        self.assertIn("boom", lines[0])

    def test_watch_fails_with_exit_1_when_not_linux(self):
        lines = []
        with mock.patch.object(cli, "_is_linux", lambda: False), \
                mock.patch.object(cli, "watch_once") as once:
            code = cli.run(["watch"], out=lines.append)
        self.assertEqual(code, 1, lines)
        self.assertIn("Mac/Windows", lines[0])
        once.assert_not_called()

    def test_run_watch_with_extra_arguments_is_a_usage_error(self):
        self.assertEqual(cli.run(["watch", "x"], out=lambda text: None), 2)


if __name__ == "__main__":
    unittest.main()
