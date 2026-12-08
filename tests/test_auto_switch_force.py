"""强切：到了切换线但在忙，读数到 98% 就不等了，直接切。

等的时候每分钟读一次额度；读数没到 98% 就接着等。全部用假时钟、假读数、
假的终端和 Crew 检查，不碰真的 pgrep、kiro-cli 和网络。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

import _support

import auto_switch
import i18n
import pool_state
import settings
from test_auto_switch import EU, US, FakePicker, FakeStore

HERE = os.path.dirname(os.path.abspath(__file__))
PROBE = os.path.join(HERE, "ui_page_probe.mjs")


class ZhCase(unittest.TestCase):
    """中文断言要稳定：每个用例前后把后台语言固定成中文。"""

    def setUp(self):
        self._lang = i18n.get_ui_lang()
        i18n.set_ui_lang("zh")
        self.addCleanup(i18n.set_ui_lang, self._lang)


class ForceCase(ZhCase):
    """一个账号 a 的美国和欧洲、一个账号 b 的美国，读数和忙闲都能安排。"""

    def setUp(self):
        super().setUp()
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = FakeStore()
        self.pct = {}
        self.queue = []          # 依次返回的读数；空了就看 pct
        self.fail_reads = False
        self.notes = []
        self.sent = []           # (key, 正文)
        self.busy_terminal = ""
        self.crew = ""
        self.now = 1000
        self.reads = 0
        self.slept = []
        self.gate = threading.Event()
        self.addCleanup(self.gate.set)
        self.state = pool_state.PoolState(self.store, "kiro-cli", FakePicker(self.store),
                                          root=self.root, clock=lambda: self.now,
                                          today="2026-11-25", notifier=self.notes.append,
                                          pusher=self.push)

    def push(self, title, body, key, url):
        """假推送：记下正文，算成功（不走系统通知）。"""
        self.sent.append((key, body))
        return True, ""

    def read(self):
        """假读数：先按队列给，队列空了看 pct；fail_reads 时一律读不到。"""
        self.reads += 1
        if self.fail_reads:
            return False, "网络断了", None
        pct = self.queue.pop(0) if self.queue else self.pct.get(
            (self.store.email, self.store.arn), 10.0)
        return True, "", {"used": pct * 10, "limit": 1000, "percentage": pct,
                          "resets": "2026-12-01", "plan": "KIRO PRO",
                          "overage": "disabled"}

    def sleep(self, seconds):
        """假时钟：第一轮先等测试布置完，以后只推进数字。"""
        if not self.slept:
            self.gate.wait(5)
        time.sleep(0)
        self.now += seconds
        self.slept.append(seconds)

    def build(self, threshold=95):
        """建一个自动切换；开关开着，终端和 Crew 用 self 里的假值。"""
        settings.save({"auto_switch": True, "threshold": threshold}, self.root)
        self.auto = auto_switch.AutoSwitch(
            self.state, self.read, terminal=lambda: self.busy_terminal,
            crew=lambda: self.crew, clock=lambda: self.now, today="2026-11-25",
            notifier=self.notes.append, pusher=self.push, idle_sleep=self.sleep)

    def switched_notices(self):
        """推出去的「已切换」提醒正文，拼在一起。"""
        return " ".join(body for key, body in self.sent if key == "switched")

    def stop_waiting(self):
        """让轮询线程自己退出，别留到测试收尾之后。"""
        settings.save({"auto_switch": False}, self.root)
        self.gate.set()
        for _ in range(300):
            if not self.auto.waiting:
                return
            time.sleep(0.01)

    def wait_until(self, check, rounds=300):
        """等轮询线程走到某个状态；超时就返回 False。"""
        for _ in range(rounds):
            if check():
                return True
            time.sleep(0.01)
        return False

    def where(self):
        return self.store.email, self.store.arn


class ForceNowTests(ForceCase):
    """读数到了 98%：不等了，直接切，提醒里按原因各接一句。"""

    def test_96_with_a_terminal_open_waits(self):
        self.build()
        self.pct[("a@example.com", US)] = 96
        self.busy_terminal = auto_switch.terminal_busy_msg()
        data = self.auto.check_once()
        self.assertEqual(data["status"], "waiting")
        self.assertIn("到 98% 还没空下来就直接切", data["detail"])
        self.assertEqual(self.where(), ("a@example.com", US))
        self.stop_waiting()

    def test_98_with_a_terminal_open_switches_anyway(self):
        self.build()
        self.pct[("a@example.com", US)] = 98
        self.busy_terminal = auto_switch.terminal_busy_msg()
        data = self.auto.check_once()
        self.assertEqual(data["status"], "switched")
        self.assertTrue(data["detail"].startswith("没等空下来，已切换到"), data["detail"])
        self.assertEqual(self.where(), ("a@example.com", EU))
        notice = self.switched_notices()
        self.assertIn("额度用到 98% 还没空下来", notice)
        self.assertIn("请关掉再重新打开", notice)
        self.assertEqual(self.slept, [])

    def test_99_with_crew_busy_switches_anyway(self):
        self.build()
        self.pct[("a@example.com", US)] = 99
        self.crew = "Kiro Crew 有 2 个任务在运行，等跑完再切"
        data = self.auto.check_once()
        self.assertEqual(data["status"], "switched")
        self.assertIn("可能出错", self.switched_notices())

    def test_99_with_an_unreadable_crew_switches_anyway(self):
        self.build()
        self.pct[("a@example.com", US)] = 99

        def broken():
            raise RuntimeError("boom")
        self.auto.crew = broken
        data = self.auto.check_once()
        self.assertEqual(data["status"], "switched")
        self.assertIn("可能出错", self.switched_notices())

    def test_99_with_unseen_processes_switches_anyway(self):
        self.build()
        self.pct[("a@example.com", US)] = 99
        self.busy_terminal = auto_switch.Blocked(
            auto_switch.BLOCK_UNSEEN,
            i18n.t("auto_switch.processes_unseen", why=i18n.t("process_check.timeout")))
        data = self.auto.check_once()
        self.assertEqual(data["status"], "switched")
        self.assertIn("看不到正在跑的程序", self.switched_notices())

    def test_terminal_and_crew_both_busy_gives_both_sentences(self):
        self.build()
        self.pct[("a@example.com", US)] = 99
        self.busy_terminal = auto_switch.terminal_busy_msg()
        self.crew = "Kiro Crew 有 1 个任务在运行，等跑完再切"
        data = self.auto.check_once()
        self.assertEqual(data["status"], "switched")
        notice = self.switched_notices()
        self.assertIn("请关掉再重新打开", notice)
        self.assertIn("可能出错", notice)

    def test_threshold_98_switches_at_once(self):
        # 切换线就是 98：到线就不等，直接切
        self.build(threshold=98)
        self.pct[("a@example.com", US)] = 98
        self.busy_terminal = auto_switch.terminal_busy_msg()
        data = self.auto.check_once()
        self.assertEqual(data["status"], "switched")
        self.assertEqual(self.slept, [])
        self.assertEqual(self.where(), ("a@example.com", EU))

    def test_forced_switch_keeps_looking_without_waiting(self):
        # 强切以后新的这格也到线：接着往下找，中间不再等
        self.build()
        self.pct[("a@example.com", US)] = 99
        self.pct[("a@example.com", EU)] = 99
        self.busy_terminal = auto_switch.terminal_busy_msg()
        data = self.auto.check_once()
        self.assertEqual(data["status"], "switched")
        self.assertEqual(self.where(), ("b@example.com", US))
        self.assertEqual(self.slept, [])

    def test_forced_switch_with_everything_full_is_all_full(self):
        self.build()
        for email in ("a@example.com", "b@example.com"):
            for arn in (US, EU):
                self.pct[(email, arn)] = 100
        self.busy_terminal = auto_switch.terminal_busy_msg()
        data = self.auto.check_once()
        self.assertEqual(data["status"], "all_full")
        self.assertEqual(self.slept, [])

    def test_status_view_reports_the_force_line(self):
        self.build()
        view = self.auto.status_view()
        self.assertEqual(view["force_line"], 98)
        self.assertEqual(view["force_line"], auto_switch.FORCE_LINE)


class WaitThenForceTests(ForceCase):
    """等的时候每分钟读一次额度：读到 98% 的那一轮强切。"""

    def test_waiting_reads_every_minute_and_forces_at_98(self):
        self.build()
        self.queue = [96, 97, 98]
        self.busy_terminal = auto_switch.terminal_busy_msg()
        data = self.auto.check_once()
        self.assertEqual(data["status"], "waiting")
        self.gate.set()
        self.assertTrue(self.wait_until(
            lambda: pool_state.load(self.root)["status"] == "switched"), "没有强切")
        # 最初一次 + 两轮等待各一次 + 切完确认一次
        self.assertEqual(self.reads, 4)
        self.assertEqual(self.slept, [60, 60])
        self.assertEqual(self.where(), ("a@example.com", EU))

    def test_unreadable_credits_with_96_in_the_pool_keep_waiting(self):
        # 读额度一直失败，pool.json 里是 96%：一直等，不强切
        self.build()
        self.pct[("a@example.com", US)] = 96
        self.busy_terminal = auto_switch.terminal_busy_msg()
        data = self.auto.check_once()
        self.assertEqual(data["status"], "waiting")
        self.fail_reads = True
        self.gate.set()
        self.assertTrue(self.wait_until(lambda: len(self.slept) >= 3), "轮询没有继续")
        self.assertEqual(pool_state.load(self.root)["status"], "waiting")
        self.assertEqual(self.where(), ("a@example.com", US))
        self.stop_waiting()

    def test_idle_before_98_switches_normally(self):
        # 96% 在忙，没到 98% 就空下来了：照常切，提醒里没有强切那几句
        self.build()
        self.pct[("a@example.com", US)] = 96
        self.busy_terminal = auto_switch.terminal_busy_msg()
        data = self.auto.check_once()
        self.assertEqual(data["status"], "waiting")
        self.busy_terminal = ""
        self.gate.set()
        self.assertTrue(self.wait_until(
            lambda: pool_state.load(self.root)["status"] == "switched"), "没有切")
        data = pool_state.load(self.root)
        self.assertTrue(data["detail"].startswith("已切换到"), data["detail"])
        notice = self.switched_notices()
        self.assertIn("额度快用完了，已切换到", notice)
        self.assertNotIn("没再等", notice)
        self.assertNotIn("请关掉再重新打开", notice)


class PageRuleTests(ZhCase):
    """页面上的说明按切换线换：小于 98 先说等，等于 98 直接说切。"""

    def probe(self, case):
        run = subprocess.run(["node", PROBE, case], cwd=HERE,
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_auto_switch_rule_follows_the_force_line(self):
        self.probe("auto-rule")


if __name__ == "__main__":
    unittest.main()
