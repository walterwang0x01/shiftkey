"""等待线程：看时空着、真要切时又忙上，不能收工——下一轮还要接着看。

1.2.1 里 _switch_next 把状态记回 waiting 时线程照样 return，之后没人每分钟再查，
最多会晚 10 分钟。这里让线程 continue，等到 98% 那一轮强切。
"""
from __future__ import annotations

import shutil
import tempfile
import threading
import time
import unittest

import _support  # noqa: F401  把 backend 加进 sys.path
from test_auto_switch import US, FakePicker, FakeStore

import auto_switch
import pool_state
import settings


def wait_until(pred, timeout=5.0):
    """等到条件成立；超时返回 False。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


class WaitLoopTests(unittest.TestCase):
    """等待中：忙闲检查先空后忙，读数 96、97、98，线程读到 98 那一轮强切。"""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = FakeStore()
        self.picker = FakePicker(self.store)
        self.pcts = [96, 97, 98, 99, 99]
        # check_once：忙 → 进入等待；线程第一轮：先空后忙；第二轮：忙（98% 强切）
        self.crew_answers = ["busy", "", "busy", "busy", "busy"]
        self.notes = []

        def read():
            """原来那格按 96、97、98 走；切过去的格都还有额度。"""
            if (self.store.email, self.store.arn) == ("a@example.com", US):
                pct = self.pcts.pop(0) if len(self.pcts) > 1 else self.pcts[0]
            else:
                pct = 10
            return True, "", {"used": pct * 10, "limit": 1000, "percentage": pct,
                              "resets": "2026-12-01", "plan": "KIRO PRO", "overage": "disabled"}

        def crew():
            if self.crew_answers:
                if self.crew_answers.pop(0) == "":
                    return ""
            blocked = auto_switch.Blocked(auto_switch.BLOCK_CREW, "Kiro Crew 有 1 个任务在运行，等跑完再切")
            return blocked

        state = pool_state.PoolState(self.store, "kiro-cli", self.picker, root=self.root,
                                     clock=lambda: 1000, today="2026-11-25",
                                     notifier=self.notes.append)
        self.auto = auto_switch.AutoSwitch(
            state, read, terminal=lambda: "", crew=crew, clock=lambda: 1000,
            today="2026-11-25", notifier=self.notes.append,
            idle_sleep=lambda seconds: time.sleep(0.01))
        settings.save({"auto_switch": True}, self.root)

    def test_the_thread_keeps_polling_after_a_switch_ends_up_waiting_again(self):
        first = self.auto.check_once()      # 96% + 忙：进入等待
        self.assertEqual(first["status"], "waiting")
        self.assertTrue(self.auto.waiting)
        # 线程第一轮看时空着 → _switch_next 里再看又忙上（97%，没到 98）→ 记回 waiting
        # 第二轮读到 98% → 强切。线程若在第一轮就 return，这里永远等不到 switched。
        ok = wait_until(lambda: pool_state.load(self.root)["status"] == "switched")
        data = pool_state.load(self.root)
        self.assertTrue(ok, data["status"] + " / " + data.get("detail", ""))
        self.assertEqual(data["status"], "switched")
        # 强切走的是切过去以后还有额度的格，不是原来那格
        self.assertNotEqual((self.store.email, self.store.arn), ("a@example.com", US))
        self.assertTrue(wait_until(lambda: self.auto.waiting is False))
        # 线程收尾之后没有遗留的后台线程仍握着锁
        self.assertFalse(self.auto.lock.locked())

    def test_fixed_line_and_no_reading_ends_quietly_without_switching(self):
        """设了固定用量线、读不到额度也没有缓存读数：线程不抛异常、不切。"""
        settings.save({"threshold_amount": 10000}, self.root)
        self.auto.usage_reader = lambda: (False, "读不到", None)
        errors = []
        old_hook = threading.excepthook
        threading.excepthook = lambda args: errors.append(args.exc_type)
        self.addCleanup(setattr, threading, "excepthook", old_hook)
        data = pool_state.load(self.root)
        data["status"] = "waiting"
        data["readings"] = {}
        pool_state.save(data, self.root)
        email, arn = self.store.email, self.store.arn
        self.auto._waiting_slot = pool_state.slot_key(email, arn)
        self.auto._start_wait()
        self.assertTrue(wait_until(lambda: self.auto.waiting is False))
        self.assertEqual(errors, [])
        self.assertEqual((self.store.email, self.store.arn), (email, arn))
        data = pool_state.load(self.root)
        self.assertEqual(data["status"], "ok")
        self.assertIn("-", data["detail"])
        self.assertFalse(self.auto.lock.locked())


if __name__ == "__main__":
    unittest.main()