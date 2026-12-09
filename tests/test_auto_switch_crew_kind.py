"""按 kind 说为什么等 Kiro Crew：说明和强切提醒都只看种类，不拿翻译后的文字拼。

1.2.2 起运行检查回 kind：running 有对话在跑、subagents 有子代理在跑、unseen 看不到
对话、unreadable 读不到、"" 空着。等的时候说哪一种，强切时 unseen 接自己那句提醒。
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import _support  # noqa: F401  把 backend 加进 sys.path
from _support import ROOT
from test_auto_switch import US, FakePicker, FakeStore

import auto_switch
import i18n
import pool_state
import server
import settings


def state(**over):
    """一份运行检查结果，默认空着。"""
    base = {"busy": False, "kind": "", "reason": "", "sessions": [],
            "running": 0, "chats": 0}
    base.update(over)
    return base


class ZhCase(unittest.TestCase):
    """中文断言要稳定：每个用例前后把后台语言固定成中文。"""

    def setUp(self):
        self._lang = i18n.get_ui_lang()
        i18n.set_ui_lang("zh")
        self.addCleanup(i18n.set_ui_lang, self._lang)


class KindTextTests(ZhCase):
    """server.auto_crew_busy：每种 kind 的说法都照 1.2.2 写的那几句。"""

    def text_for(self, value):
        with mock.patch.object(server, "RUNNING_CHECK", return_value=value):
            return server.auto_crew_busy()

    def test_running_counts_the_chats(self):
        text = self.text_for(state(busy=True, kind="running", running=2,
                                   sessions=[{"key": "a", "title": "x"}]))
        self.assertEqual(text, "Kiro Crew 有 2 个任务在运行，等跑完再切")

    def test_subagents_counts_the_subagents(self):
        text = self.text_for(state(busy=True, kind="subagents", subagents=3))
        self.assertEqual(text, "Kiro Crew 有 3 个子代理正在运行，等跑完再切")

    def test_unseen_says_it_cannot_see_the_chats(self):
        text = self.text_for(state(busy=True, kind="unseen"))
        self.assertEqual(text, i18n.t("auto_switch.crew_unseen"))
        self.assertIn("看不到 Kiro Crew 里的对话", text)
        self.assertEqual(getattr(text, "kind", ""), auto_switch.BLOCK_CREW_UNSEEN)

    def test_unreadable_wraps_the_reason(self):
        text = self.text_for(state(busy=True, kind="unreadable",
                                   reason="读不到运行状态：会话接口返回 500",
                                   why="会话接口返回 500"))
        self.assertEqual(text, "读不到 Kiro Crew 的运行状态：会话接口返回 500，先不切")

    def test_an_idle_crew_returns_empty(self):
        self.assertEqual(self.text_for(state()), "")

    def test_english_unseen_text_has_no_hanzi(self):
        i18n.set_ui_lang("en")
        text = self.text_for(state(busy=True, kind="unseen"))
        self.assertTrue(text)
        self.assertIsNone(re.search(r"[\u4e00-\u9fff]", text), text)


class WaitingAndForcingTests(ZhCase):
    """AutoSwitch 接上真的 auto_crew_busy：96% 等，98% 强切，提醒按 kind 接。"""

    def build(self, pct):
        """建一个自动切换：当前格 a/US 用 pct%，别的格都是 10%。"""
        self.root = tempfile.mkdtemp()
        self.addCleanup(self._drop_root)
        self.store = FakeStore()
        self.picker = FakePicker(self.store)
        self.notes = []
        state_obj = pool_state.PoolState(self.store, "kiro-cli", self.picker, root=self.root,
                                         clock=lambda: 1000, today="2026-11-25",
                                         notifier=self.notes.append)
        auto = auto_switch.AutoSwitch(
            state_obj, self.reader(pct),
            terminal=lambda: "", crew=server.auto_crew_busy,
            clock=lambda: 1000, today="2026-11-25", notifier=self.notes.append,
            idle_sleep=lambda seconds: None)
        settings.save({"auto_switch": True}, self.root)
        return auto

    def reader(self, pct):
        """当前格按给定百分比，切过去的格都还有额度。"""
        def read():
            now = pct if (self.store.email, self.store.arn) == ("a@example.com", US) else 10
            return True, "", {"used": now * 10, "limit": 1000, "percentage": now,
                              "resets": "2026-12-01", "plan": "KIRO PRO", "overage": "disabled"}
        return read

    def _drop_root(self):
        shutil.rmtree(self.root, True)

    def test_unseen_waits_at_96_and_forces_at_98(self):
        unseen = state(busy=True, kind="unseen")
        with mock.patch.object(server, "RUNNING_CHECK", return_value=unseen):
            auto = self.build(96)
            data = auto.check_once()
        self.assertEqual(data["status"], "waiting")
        self.assertIn("看不到 Kiro Crew 里的对话", data["detail"])
        with mock.patch.object(server, "RUNNING_CHECK", return_value=unseen):
            auto = self.build(98)
            data = auto.check_once()
        self.assertEqual(data["status"], "switched")
        notice = "\n".join(self.notes)
        self.assertIn(i18n.t("auto_switch.forced_crew_unseen"), notice)

    def test_running_force_uses_the_plain_crew_advice(self):
        running = state(busy=True, kind="running", running=1,
                        sessions=[{"key": "a", "title": "x"}])
        with mock.patch.object(server, "RUNNING_CHECK", return_value=running):
            auto = self.build(98)
            data = auto.check_once()
        self.assertEqual(data["status"], "switched")
        notice = "\n".join(self.notes)
        self.assertIn(i18n.t("auto_switch.forced_crew"), notice)
        self.assertNotIn(i18n.t("auto_switch.forced_crew_unseen"), notice)


class StaticTests(unittest.TestCase):
    """后台不许再拿翻译后的文字做前缀匹配或替换。"""

    def test_no_startswith_or_replace_on_translated_text(self):
        run = subprocess.run(
            ["git", "grep", "-n", "-I", "-E", r"startswith\(i18n\.t|replace\(i18n\.t", "--", "backend"],
            cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(run.stdout, "")


if __name__ == "__main__":
    unittest.main()