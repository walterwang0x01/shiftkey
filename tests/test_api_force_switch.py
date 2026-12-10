"""手动切换先问再切：/api/use、/api/use-slot、/api/profile 带 force 才不拦。

不带 force 时 Crew 在忙就回 409，最多列 5 个会话；带 force 照样看一次 Crew，但
不拦，切成功后在「最近记录」里只记个数、不记标题。
"""
from __future__ import annotations

import json
import unittest
from unittest import mock

import _support
from _support import ServerCase, whoami_text, EU_ARN
from test_api_regions import FakePicker, item
from test_auto_switch import FakePicker as PoolPicker
from test_auto_switch import FakeStore
from test_pool_state import EU, US

import i18n
import pool_state
import server


IDLE = {"busy": False, "kind": "", "reason": "", "sessions": [], "running": 0, "chats": 0}
LONG = "标" * 80


def busy(kind="running", count=2, titles=None, **kw):
    """一份在忙的运行检查结果。"""
    titles = titles if titles is not None else ["写周报", "跑测试"]
    out = {"busy": True, "kind": kind, "reason": "%d 个任务在运行" % count,
           "running": count, "chats": len(titles),
           "sessions": [{"key": "k%d" % i, "title": t} for i, t in enumerate(titles)]}
    out.update(kw)
    return out


class UseForceTests(ServerCase):
    """POST /api/use。"""

    def setUp(self):
        super().setUp()
        other = whoami_text("other@example.com", EU_ARN)
        _support.set_token(self.db, "TOKEN-A")
        self.store.save_account("acct")
        _support.save_backup(self.store, self.db, "other", "TOKEN-B", other)
        # 假的 whoami 按数据库里现在的令牌回：切到 other 以后就回 other 那个账号
        self.store.cli_runner = _support.cli_from_db(
            self.db, {"TOKEN-A": _support.WHOAMI, "TOKEN-B": other})

    def patch(self, value):
        patcher = mock.patch.object(server, "RUNNING_CHECK", return_value=value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def log_text(self):
        return [entry["text"] for entry in pool_state.load(self.tmp)["log"]]

    def test_busy_409_lists_at_most_five_and_counts_the_rest(self):
        self.patch(busy(count=7, titles=["会话 %d" % i for i in range(7)]))
        status, body = self.post("/api/use", {"name": "acct"})
        self.assertEqual(status, 409)
        self.assertTrue(body["busy"])
        self.assertEqual(body["kind"], "running")
        self.assertEqual(len(body["sessions"]), 5)
        self.assertEqual(body["more"], 2)
        self.assertEqual(body["running"], 7)

    def test_409_titles_are_cut_to_60(self):
        self.patch(busy(titles=[LONG]))
        status, body = self.post("/api/use", {"name": "acct"})
        self.assertEqual(status, 409)
        self.assertEqual(body["sessions"][0]["title"], "标" * 60)

    def test_force_switching_to_the_same_account_skips_the_record(self):
        self.patch(busy())
        status, body = self.post("/api/use", {"name": "acct", "force": True})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        log = "\n".join(self.log_text())
        self.assertNotIn(i18n.t("server.forced_manual", count=2), log)
        self.assertNotIn(i18n.t("server.forced_manual_subagents", count=2), log)

    def test_force_switching_to_another_account_logs_the_record(self):
        self.patch(busy())
        status, body = self.post("/api/use", {"name": "other", "force": True})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        log = "\n".join(self.log_text())
        self.assertIn(i18n.t("server.forced_manual", count=2), log)

    def test_force_switches_and_logs_the_count_only(self):
        self.patch(busy())
        status, body = self.post("/api/use", {"name": "other", "force": True})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        log = "\n".join(self.log_text())
        self.assertIn(i18n.t("server.forced_manual", count=2), log)
        self.assertNotIn("写周报", log)

    def test_force_with_subagents_logs_the_subagent_wording(self):
        self.patch(busy(kind="subagents", count=2, titles=[], subagents=2))
        status, body = self.post("/api/use", {"name": "other", "force": True})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        log = "\n".join(self.log_text())
        self.assertIn(i18n.t("server.forced_manual_subagents", count=2), log)
        self.assertNotIn(i18n.t("server.forced_manual", count=2), log)
        self.assertIn("子代理正在运行", log)

    def test_force_with_running_chats_keeps_the_task_wording(self):
        self.patch(busy())
        status, body = self.post("/api/use", {"name": "other", "force": True})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        log = "\n".join(self.log_text())
        self.assertIn(i18n.t("server.forced_manual", count=2), log)
        self.assertNotIn(i18n.t("server.forced_manual_subagents", count=2), log)

    def test_unseen_is_a_409_with_its_kind(self):
        self.patch(busy(kind="unseen", count=0, titles=[]))
        status, body = self.post("/api/use", {"name": "acct"})
        self.assertEqual(status, 409)
        self.assertEqual(body["kind"], "unseen")
        self.assertEqual(body["sessions"], [])

    def test_force_as_a_string_is_ignored(self):
        self.patch(busy())
        status, body = self.post("/api/use", {"name": "acct", "force": "true"})
        self.assertEqual(status, 409)
        self.assertTrue(body["busy"])


class UseSlotForceTests(ServerCase):
    """POST /api/use-slot：409 能列会话，force 能切，SWITCH_BUSY 照旧拦。"""

    def setUp(self):
        super().setUp()
        self.fake = FakeStore()
        self.picker = PoolPicker(self.fake)
        self.state = pool_state.PoolState(
            self.fake, "kiro-cli", self.picker, root=self.tmp,
            clock=lambda: 1000, today="2026-11-25", notifier=lambda text: None)
        data = pool_state.load(self.tmp)
        for email in ("a@example.com", "b@example.com"):
            data["profiles"][email] = [US, EU]
        pool_state.save(data, self.tmp)
        for target, name, value in ((server, "POOL_STATE", self.state),
                                    (server, "STORE_OBJ", self.fake),
                                    (server, "RUNNING_CHECK", lambda: IDLE)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def patch(self, value):
        patcher = mock.patch.object(server, "RUNNING_CHECK", return_value=value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def log_text(self):
        return [entry["text"] for entry in pool_state.load(self.tmp)["log"]]

    def test_busy_is_409_with_sessions(self):
        self.patch(busy())
        status, body = self.post("/api/use-slot", {"name": "b", "arn": EU})
        self.assertEqual(status, 409)
        self.assertEqual([s["title"] for s in body["sessions"]], ["写周报", "跑测试"])
        self.assertEqual((self.fake.email, self.fake.arn), ("a@example.com", US))

    def test_force_switches_and_logs_without_titles(self):
        self.patch(busy())
        status, body = self.post("/api/use-slot", {"name": "b", "arn": EU, "force": True})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        self.assertEqual((self.fake.email, self.fake.arn), ("b@example.com", EU))
        log = "\n".join(self.log_text())
        self.assertIn(i18n.t("server.forced_manual", count=2), log)
        self.assertNotIn("写周报", log)

    def test_unseen_409(self):
        self.patch(busy(kind="unseen", count=0, titles=[]))
        status, body = self.post("/api/use-slot", {"name": "b", "arn": EU})
        self.assertEqual(status, 409)
        self.assertEqual(body["kind"], "unseen")

    def test_switching_to_the_current_slot_leaves_no_force_record(self):
        self.patch(busy())
        status, body = self.post("/api/use-slot", {"name": "a", "arn": US, "force": True})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        self.assertEqual(body["msg"], i18n.t(pool_state.ALREADY_THIS_SLOT))
        self.assertEqual(body["notice"], "")
        log = "\n".join(self.log_text())
        self.assertNotIn(i18n.t("server.forced_manual", count=2), log)

    def test_the_already_here_message_follows_the_backend_language(self):
        self.patch(busy())
        i18n.set_ui_lang("en")
        self.addCleanup(i18n.set_ui_lang, "zh")
        status, body = self.post("/api/use-slot", {"name": "a", "arn": US, "force": True})
        self.assertEqual(status, 200)
        self.assertEqual(body["msg"], i18n.t(pool_state.ALREADY_THIS_SLOT))
        self.assertEqual(body["msg"], "Already on this slot")
        self.assertEqual(body["notice"], "")

    def test_force_still_returns_409_when_switch_is_busy(self):
        self.patch(busy())
        self.state.lock.acquire()
        try:
            status, body = self.post("/api/use-slot", {"name": "b", "arn": EU, "force": True})
        finally:
            self.state.lock.release()
        self.assertEqual(status, 409)
        self.assertTrue(body["busy"])
        self.assertEqual(body["msg"], i18n.t(pool_state.SWITCH_BUSY))
        self.assertEqual(self.fake.used, [])

    def test_force_as_a_string_is_ignored(self):
        self.patch(busy())
        status, _body = self.post("/api/use-slot", {"name": "b", "arn": EU, "force": "true"})
        self.assertEqual(status, 409)
        self.assertEqual(self.fake.used, [])


class _ProfileCount:
    """current_profile 的假函数：记调用次数，返回给定 arn。"""

    def __init__(self, arn):
        self.arn = arn
        self.count = 0

    def __call__(self):
        self.count += 1
        return {"arn": self.arn}


class ProfileForceTests(ServerCase):
    """POST /api/profile：换区域同样先问，force 才切。"""

    def setUp(self):
        super().setUp()
        self.picker = FakePicker(self)
        patcher = mock.patch.object(server, "PROFILE_PICKER", self.picker)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.patch(IDLE)

    def patch(self, value):
        patcher = mock.patch.object(server, "RUNNING_CHECK", return_value=value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def log_text(self):
        return [entry["text"] for entry in pool_state.load(self.tmp)["log"]]

    def test_busy_is_409(self):
        self.patch(busy())
        status, body = self.post("/api/profile", {"arn": item(US)["arn"]})
        self.assertEqual(status, 409)
        self.assertEqual(body["kind"], "running")
        self.assertEqual(self.picker.selected, [])

    def test_force_as_a_string_is_ignored(self):
        self.patch(busy())
        status, body = self.post("/api/profile", {"arn": item(US)["arn"], "force": "true"})
        self.assertEqual(status, 409)
        self.assertTrue(body["busy"])
        self.assertEqual(self.picker.selected, [])

    def test_force_switches_the_region_and_logs(self):
        self.store.save_account("me")
        self.patch(busy())
        status, body = self.post("/api/profile", {"arn": item(US)["arn"], "force": True})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        self.assertEqual(self.picker.selected, [item(US)["arn"]])
        log = "\n".join(self.log_text())
        self.assertIn(i18n.t("server.forced_manual", count=2), log)
        self.assertNotIn("写周报", log)

    def test_profile_switching_to_another_region_reads_current_profile_once(self):
        self.store.save_account("me")
        self.patch(busy())
        counter = _ProfileCount(item(EU)["arn"])
        with mock.patch.object(self.store, "current_profile", new=counter):
            with mock.patch.object(server, "switch_region",
                                   return_value=(200, {"ok": True, "msg": "x", "notice": ""})):
                status, body = self.post("/api/profile", {"arn": item(US)["arn"], "force": True})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(counter.count, 1)
        log = "\n".join(self.log_text())
        self.assertIn(i18n.t("server.forced_manual", count=2), log)

    def test_profile_switching_to_same_region_reads_current_profile_once(self):
        self.store.save_account("me")
        self.patch(busy())
        counter = _ProfileCount(item(US)["arn"])
        with mock.patch.object(self.store, "current_profile", new=counter):
            with mock.patch.object(server, "switch_region",
                                   return_value=(200, {"ok": True, "msg": "x", "notice": ""})):
                status, body = self.post("/api/profile", {"arn": item(US)["arn"], "force": True})
        self.assertEqual(status, 200)
        self.assertEqual(counter.count, 1)
        log = "\n".join(self.log_text())
        self.assertNotIn(i18n.t("server.forced_manual", count=2), log)

    def test_profile_switch_failure_reads_current_profile_once(self):
        self.store.save_account("me")
        self.patch(busy())
        counter = _ProfileCount(item(EU)["arn"])
        with mock.patch.object(self.store, "current_profile", new=counter):
            with mock.patch.object(server, "switch_region",
                                   return_value=(200, {"ok": False, "msg": "x", "notice": ""})):
                status, body = self.post("/api/profile", {"arn": item(US)["arn"], "force": True})
        self.assertEqual(status, 200)
        self.assertEqual(counter.count, 1)
        log = "\n".join(self.log_text())
        self.assertNotIn(i18n.t("server.forced_manual", count=2), log)


if __name__ == "__main__":
    unittest.main()