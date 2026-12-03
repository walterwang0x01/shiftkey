"""自动切换：额度快用完时换到池子里下一个还有额度的账号 + 区域。

开关存 ~/.shiftkey/settings.json（默认关）。都不连真的 Kiro、Kiro Crew、飞书，
也不弹真的系统通知（_support.py 的守门会拦）。
"""
import os
import shutil
import tempfile
import threading
import time
import unittest

import _support  # noqa: F401  把 backend 加进 sys.path

import auto_switch
import pool_state
import settings

US = "arn:aws:codewhisperer:us-east-1:123456789012:profile/AAAA"
EU = "arn:aws:codewhisperer:eu-central-1:123456789012:profile/BBBB"


class FakeStore:
    """两个账号 a、b，各自能用美国和欧洲。"""

    def __init__(self):
        self.accounts = [{"name": "a", "email": "a@example.com"},
                         {"name": "b", "email": "b@example.com"}]
        self.backups = {"a": US, "b": US}
        self.email = "a@example.com"
        self.arn = US
        self.used = []

    def current_for_display(self):
        return {"email": self.email}

    def current_profile(self):
        return {"arn": self.arn}

    def current_login_region(self):
        return "us-east-1"

    def backup_profile(self, name):
        return {"arn": self.backups[name]}

    def list_accounts(self):
        return {"accounts": [dict(a, current=(a["email"] == self.email), duplicate_of="",
                                  no_region=False) for a in self.accounts]}

    def use_account(self, name):
        self.used.append(name)
        acc = next(a for a in self.accounts if a["name"] == name)
        self.email = acc["email"]
        self.arn = self.backups[name]
        return True, "ok"

    def update_backup(self, name):
        self.backups[name] = self.arn
        return True, "ok"


class FakePicker:
    def __init__(self, store, fail=False):
        self.store = store
        self.fail = fail
        self.selected = []

    def list_profiles(self, cli):
        return True, "", [{"arn": US}, {"arn": EU}]

    def select_profile(self, cli, arn):
        self.selected.append(arn)
        if self.fail:
            return False, "按键失败"
        self.store.arn = arn
        return True, ""


class Case(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = FakeStore()
        self.pct = {}          # (email, arn) -> 已用百分比
        self.notes = []
        self.busy = False       # 终端里 kiro-cli 聊天的检查结果
        self.crew_busy = ""     # Kiro Crew 的检查结果
        self.picker = FakePicker(self.store)
        state = pool_state.PoolState(self.store, "kiro-cli", self.picker, root=self.root,
                                     clock=lambda: 1000, today="2026-11-25",
                                     notifier=self.notes.append)
        self.auto = auto_switch.AutoSwitch(
            state, self.read, terminal=lambda: self.busy,
            crew=lambda: self.crew_busy, clock=lambda: 1000,
            today="2026-11-25", notifier=self.notes.append)
        settings.save({"auto_switch": True}, self.root)

    def read(self):
        pct = self.pct.get((self.store.email, self.store.arn), 10.0)
        return True, "", {"used": pct * 10, "limit": 1000, "percentage": pct,
                          "resets": "2026-12-01", "plan": "KIRO PRO", "overage": "disabled"}

    def where(self):
        return self.store.email, self.store.arn

    def test_below_threshold_does_nothing(self):
        self.pct[("a@example.com", US)] = 94.9
        data = self.auto.check_once()
        self.assertEqual(data["status"], "ok")
        self.assertEqual(self.where(), ("a@example.com", US))

    def test_full_switches_to_next_region_of_same_account_first(self):
        self.pct[("a@example.com", US)] = 95
        data = self.auto.check_once()
        self.assertEqual(data["status"], "switched")
        self.assertEqual(self.where(), ("a@example.com", EU))
        self.assertEqual(self.store.used, [])
        self.assertTrue(self.notes)

    def test_skips_full_slot_and_moves_to_next_account(self):
        self.pct[("a@example.com", US)] = 99
        self.pct[("a@example.com", EU)] = 97
        data = self.auto.check_once()
        self.assertEqual(data["status"], "switched")
        self.assertEqual(self.where(), ("b@example.com", US))

    def test_all_full_stops_and_notifies(self):
        for e in ("a@example.com", "b@example.com"):
            for r in (US, EU):
                self.pct[(e, r)] = 100
        data = self.auto.check_once()
        self.assertEqual(data["status"], "all_full")
        # 推送在测试里不可用（测试环境没有网关），所以退回假 notifier
        self.assertTrue(any("都快用完了" in n for n in self.notes), self.notes)
        self.assertTrue(self.notes[-1].startswith("额度提醒"), self.notes)

    def test_known_full_slot_is_skipped_without_trying_it(self):
        self.pct[("a@example.com", US)] = 99
        data = pool_state.load(self.root)
        data["readings"][pool_state.slot_key("a@example.com", EU)] = {
            "percentage": 99, "resets": "2026-12-01"}
        pool_state.save(data, self.root)
        self.auto.check_once()
        self.assertNotIn(EU, self.picker.selected)
        self.assertEqual(self.where(), ("b@example.com", US))

    def test_terminal_chat_open_waits(self):
        self.pct[("a@example.com", US)] = 99
        self.busy = auto_switch.terminal_busy_msg()
        data = self.auto.check_once()
        self.assertEqual(data["status"], "waiting")
        self.assertIn("终端里开着 kiro-cli", data["detail"])
        self.assertEqual(self.where(), ("a@example.com", US))

    def test_crew_task_running_waits(self):
        self.pct[("a@example.com", US)] = 99
        self.crew_busy = "Kiro Crew 有 2 个任务在运行，等跑完再切"
        data = self.auto.check_once()
        self.assertEqual(data["status"], "waiting")
        self.assertIn("Kiro Crew 有 2 个任务在运行", data["detail"])
        self.assertEqual(self.where(), ("a@example.com", US))
        self.assertEqual(self.picker.selected, [])

    def test_busy_check_that_breaks_never_switches(self):
        self.pct[("a@example.com", US)] = 99

        def broken():
            raise RuntimeError("boom")
        self.auto.crew = broken
        data = self.auto.check_once()
        self.assertEqual(data["status"], "waiting")
        self.assertEqual(self.where(), ("a@example.com", US))

    def test_task_that_starts_before_the_switch_stops_it(self):
        # 第一次看是空的；列完区域、真要切之前再看，已经有任务在跑了
        self.pct[("a@example.com", US)] = 99
        answers = ["", "Kiro Crew 有 1 个任务在运行，等跑完再切"]
        self.auto.crew = lambda: answers.pop(0) if answers else "不该再问"
        data = self.auto.check_once()
        self.assertEqual(data["status"], "waiting")
        self.assertIn("1 个任务在运行", data["detail"])
        self.assertEqual(self.where(), ("a@example.com", US))
        self.assertEqual(self.picker.selected, [])
        self.assertEqual(self.store.used, [])

    def test_disabled_never_switches_even_when_checked_by_hand(self):
        settings.save({"auto_switch": False}, self.root)
        self.pct[("a@example.com", US)] = 99
        data = self.auto.check_once(force=True)
        self.assertEqual(data["status"], "off")
        self.assertEqual(self.where(), ("a@example.com", US))
        # 定时路径（不 force）连额度都不读，也不切
        reads = []
        self.auto.usage_reader = lambda: reads.append(1) or (True, "", {
            "used": 990, "limit": 1000, "percentage": 99,
            "resets": "2026-12-01", "plan": "", "overage": "disabled"})
        self.auto.check_once()
        self.assertEqual(reads, [])
        self.assertEqual(self.where(), ("a@example.com", US))

    def test_unreadable_usage_never_switches(self):
        self.auto.usage_reader = lambda: (False, "网络断了", None)
        data = self.auto.check_once()
        self.assertEqual(data["status"], "error")
        self.assertEqual(self.where(), ("a@example.com", US))

    def test_failed_region_press_tries_the_next_slot(self):
        self.pct[("a@example.com", US)] = 99
        self.picker.fail = True
        data = self.auto.check_once()
        # 欧洲按不过去，b 的美国不用按键，换账号就到了
        self.assertEqual(data["status"], "switched")
        self.assertEqual(self.where(), ("b@example.com", US))

    def test_threshold_90_switches_at_91(self):
        settings.save({"auto_switch": True, "threshold": 90}, self.root)
        self.pct[("a@example.com", US)] = 91
        data = self.auto.check_once()
        self.assertEqual(data["status"], "switched")
        self.assertEqual(self.where(), ("a@example.com", EU))

    def test_91_stays_with_the_default_threshold(self):
        self.pct[("a@example.com", US)] = 91
        data = self.auto.check_once()
        self.assertEqual(data["status"], "ok")
        self.assertEqual(self.where(), ("a@example.com", US))

    def test_skip_setting_is_not_picked(self):
        self.pct[("a@example.com", US)] = 99
        settings.save({"auto_switch": True,
                       "skip": [pool_state.slot_key("a@example.com", EU)]}, self.root)
        data = self.auto.check_once()
        self.assertEqual(data["status"], "switched")
        self.assertEqual(self.where(), ("b@example.com", US))
        self.assertNotIn(EU, self.picker.selected)

    def test_skipped_slot_can_still_be_switched_to_by_hand(self):
        data = pool_state.load(self.root)
        data["profiles"]["a@example.com"] = [US, EU]
        pool_state.save(data, self.root)
        settings.save({"skip": [pool_state.slot_key("a@example.com", EU)]}, self.root)
        ok, msg = self.auto.state.use_slot("a", EU)
        self.assertTrue(ok, msg)
        self.assertEqual(self.where(), ("a@example.com", EU))

    def test_order_setting_changes_what_comes_next(self):
        # order 把 b 的美国排在当前格后面：下一格从 a 的欧洲变成 b 的美国
        settings.save({"auto_switch": True, "order": [
            pool_state.slot_key("a@example.com", US),
            pool_state.slot_key("b@example.com", US),
            pool_state.slot_key("a@example.com", EU),
            pool_state.slot_key("b@example.com", EU)]}, self.root)
        self.pct[("a@example.com", US)] = 99
        data = self.auto.check_once()
        self.assertEqual(data["status"], "switched")
        self.assertEqual(self.where(), ("b@example.com", US))

    def test_switched_after_switch_logs_and_notifies_once(self):
        self.pct[("a@example.com", US)] = 99
        self.auto.check_once()
        log = [e["text"] for e in pool_state.load(self.root)["log"]]
        self.assertTrue(any(t.startswith("已切换到") for t in log), log)
        switched = [n for n in self.notes if "已切换到" in n]
        self.assertEqual(len(switched), 1, self.notes)

    def test_view_lists_every_slot(self):
        self.pct[("a@example.com", US)] = 99
        self.auto.check_once()
        view = self.auto.state.view()
        names = [(s["name"], s["arn"]) for s in view["slots"]]
        self.assertIn(("a", US), names)
        self.assertIn(("a", EU), names)
        self.assertIn(("b", US), names)
        self.assertEqual(sum(1 for s in view["slots"] if s["current"]), 1)

    def test_check_and_next_skip_every_slot_of_an_expired_login(self):
        self.store.accounts.append({"name": "c", "email": "c@example.com"})
        self.store.backups["c"] = US
        self.store.arn = EU
        self.pct[("a@example.com", EU)] = 99
        data = pool_state.load(self.root)
        data["errors"][pool_state.slot_key("b@example.com", US)] = {
            "kind": "auth", "text": " expired credential "}
        pool_state.save(data, self.root)

        view = self.auto.state.view()
        self.assertEqual((view["next"]["name"], view["next"]["arn"]), ("c", US))
        self.auto.check_once()
        self.assertEqual(self.where(), ("c@example.com", US))
        self.assertEqual(self.store.used, ["c"])

    def test_next_starts_after_current_instead_of_at_pool_beginning(self):
        self.store.arn = EU
        data = pool_state.load(self.root)
        data["profiles"]["a@example.com"] = [US, EU]
        pool_state.save(data, self.root)

        view = self.auto.state.view()
        self.assertEqual((view["next"]["name"], view["next"]["arn"]), ("b", US))

    def test_next_is_null_when_all_slots_are_full_or_logins_expired(self):
        data = pool_state.load(self.root)
        for email in ("a@example.com", "b@example.com"):
            data["profiles"][email] = [US, EU]
            for arn in (US, EU):
                data["readings"][pool_state.slot_key(email, arn)] = {
                    "used": 100, "limit": 100, "remaining": 0, "percentage": 100,
                    "resets": "2026-12-01", "overage": "disabled"}
        pool_state.save(data, self.root)
        self.assertIsNone(self.auto.state.view()["next"])

        data = pool_state.load(self.root)
        data["readings"] = {}
        data["errors"] = {
            pool_state.slot_key("a@example.com", US): {"kind": "auth", "text": "expired"},
            pool_state.slot_key("b@example.com", EU): {"kind": "auth", "text": "expired"}}
        pool_state.save(data, self.root)
        self.assertIsNone(self.auto.state.view()["next"])

    def test_status_view_exposes_enabled_status_and_interval(self):
        view = self.auto.status_view()
        self.assertTrue(view["enabled"])
        self.assertEqual(view["interval"], 600)
        self.assertEqual(view["status"], "")
        self.assertFalse(view["checking"])
        self.assertEqual(view["last_check"], 0)
        self.pct[("a@example.com", US)] = 99
        data = self.auto.check_once()
        view = self.auto.status_view()
        self.assertEqual(view["status"], data["status"])
        self.assertEqual(view["last_check"], 1000)

    def test_set_enabled_off_clears_status(self):
        self.pct[("a@example.com", US)] = 99
        self.auto.check_once()
        self.assertNotEqual(pool_state.load(self.root)["status"], "")
        self.auto.set_enabled(False)
        self.assertFalse(settings.load(self.root)["auto_switch"])
        data = pool_state.load(self.root)
        self.assertEqual(data["status"], "")
        self.assertEqual(data["detail"], "")


class SettingsDefaults(unittest.TestCase):
    """settings.json 不在、坏了、auto_switch 不是布尔值，都当关着。"""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)

    def assert_off(self, root):
        """load 的回包等于默认值（开关关着）。"""
        self.assertEqual(settings.load(root), settings.defaults())

    def test_missing_file_is_default(self):
        self.assert_off(self.root)

    def test_broken_json_is_default(self):
        os.makedirs(self.root, exist_ok=True)
        with open(os.path.join(self.root, "settings.json"), "w", encoding="utf-8") as f:
            f.write("{oops")
        self.assert_off(self.root)

    def test_non_dict_json_is_default(self):
        os.makedirs(self.root, exist_ok=True)
        with open(os.path.join(self.root, "settings.json"), "w", encoding="utf-8") as f:
            f.write("[1,2,3]")
        self.assert_off(self.root)

    def test_wrong_type_auto_switch_is_default(self):
        os.makedirs(self.root, exist_ok=True)
        with open(os.path.join(self.root, "settings.json"), "w", encoding="utf-8") as f:
            f.write('{"auto_switch": "yes"}')
        self.assert_off(self.root)

    def test_bad_auto_switch_never_switches(self):
        store = FakeStore()
        notes = []
        state = pool_state.PoolState(store, "kiro-cli", FakePicker(store), root=self.root,
                                     clock=lambda: 1000, today="2026-11-25",
                                     notifier=notes.append)
        auto = auto_switch.AutoSwitch(state, lambda: (
            True, "", {"used": 990, "limit": 1000, "percentage": 99,
                       "resets": "2026-12-01", "plan": "", "overage": "disabled"}),
            clock=lambda: 1000, today="2026-11-25",
            notifier=notes.append)
        os.makedirs(self.root, exist_ok=True)
        with open(os.path.join(self.root, "settings.json"), "w", encoding="utf-8") as f:
            f.write('{"auto_switch": "yes"}')
        # 定时路径：当关着，什么都不做
        data = auto.check_once()
        self.assertEqual(data["status"], "")
        self.assertEqual((store.email, store.arn), ("a@example.com", US))
        # 手动检查（force）：只读额度，到线也不切
        data = auto.check_once(force=True)
        self.assertEqual(data["status"], "off")
        self.assertEqual((store.email, store.arn), ("a@example.com", US))
        self.assertFalse(settings.load(self.root)["auto_switch"])

    def test_save_round_trip_and_permissions(self):
        settings.save({"auto_switch": True}, self.root)
        self.assertTrue(settings.load(self.root)["auto_switch"])
        path = os.path.join(self.root, "settings.json")
        self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o600")

    def test_unknown_field_is_ignored(self):
        os.makedirs(self.root, exist_ok=True)
        with open(os.path.join(self.root, "settings.json"), "w", encoding="utf-8") as f:
            f.write('{"auto_switch": true, "future_field": 1}')
        # 未知字段不报错也不影响已认识的字段
        self.assertTrue(settings.load(self.root)["auto_switch"])
        settings.save({"auto_switch": False}, self.root)
        self.assertFalse(settings.load(self.root)["auto_switch"])


class NotificationLockTests(unittest.TestCase):
    """「全满」「已切换」的联网推送必须在自动切换锁放开以后才进行。"""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = FakeStore()
        self.pct = {}
        self.push_started = threading.Event()
        self.release_push = threading.Event()

        def push(title, body, key, url):
            self.push_started.set()
            self.release_push.wait(2)
            return True, ""

        state = pool_state.PoolState(self.store, "kiro-cli", FakePicker(self.store),
                                     root=self.root, clock=lambda: 1000,
                                     today="2026-11-25", notifier=lambda text: None,
                                     pusher=push)
        self.auto = auto_switch.AutoSwitch(
            state, self.read, clock=lambda: 1000,
            today="2026-11-25", notifier=lambda text: None, pusher=push)
        settings.save({"auto_switch": True}, self.root)

    def read(self):
        pct = self.pct.get((self.store.email, self.store.arn), 10.0)
        return True, "", {"used": pct * 10, "limit": 1000, "percentage": pct,
                          "resets": "2026-12-01", "plan": "KIRO PRO", "overage": "disabled"}

    def seed_known_slots(self, full):
        data = pool_state.load(self.root)
        for email in ("a@example.com", "b@example.com"):
            data["profiles"][email] = [US, EU]
        for label, pct in full:
            email = "a@example.com" if label.startswith("a-") else "b@example.com"
            arn = US if label.endswith("-us") else EU
            data["readings"][pool_state.slot_key(email, arn)] = {
                "used": pct * 10, "limit": 1000, "percentage": pct,
                "resets": "2026-12-01", "overage": "disabled"}
        pool_state.save(data, self.root)

    def check_while_push_is_blocked(self, expected_status):
        thread = threading.Thread(target=self.auto.check_once, daemon=True)
        thread.start()
        try:
            self.assertTrue(self.push_started.wait(2), "检查没有走到推送")
            self.assertFalse(self.auto.lock.locked(), "推送时仍锁着自动切换")
        finally:
            self.release_push.set()
            thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(pool_state.load(self.root)["status"], expected_status)

    def test_all_full_notification_is_sent_after_unlock(self):
        self.pct[("a@example.com", US)] = 99
        self.seed_known_slots([("a-eu", 100), ("b-us", 100), ("b-eu", 100)])
        self.check_while_push_is_blocked("all_full")

    def test_switched_notification_is_sent_after_unlock(self):
        self.pct[("a@example.com", US)] = 99
        self.seed_known_slots([])
        self.check_while_push_is_blocked("switched")


class AutoSwitchCheckAlerts(unittest.TestCase):
    """自动切换自己的读数也走额度提醒那一条路。"""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = FakeStore()
        self.pct = {("a@example.com", US): 99.0}
        self.notes = []
        state = pool_state.PoolState(self.store, "kiro-cli", FakePicker(self.store),
                                     root=self.root, clock=lambda: 1000,
                                     today="2026-11-25", notifier=self.notes.append)
        self.auto = auto_switch.AutoSwitch(
            state, self.read, clock=lambda: 1000, today="2026-11-25",
            notifier=self.notes.append)
        settings.save({"auto_switch": True}, self.root)

    def read(self):
        pct = self.pct.get((self.store.email, self.store.arn), 10.0)
        return True, "", {"used": pct, "limit": 100.0, "percentage": pct,
                          "resets": "2026-12-01", "plan": "KIRO PRO",
                          "overage": "disabled", "overage_used": 0.0}

    def test_auto_switch_check_alerts_from_its_own_reading(self):
        data = self.auto.check_once()
        self.assertEqual(data["status"], "switched")
        self.assertTrue(any("已切换到" in n for n in self.notes))
        self.assertIn("额度提醒：「a」美国 us-east-1 已用 99.0%（99 / 100）", self.notes)


class BusyOverrideTests(unittest.TestCase):
    """busy_override（实验）：Crew 在忙也切，读不到 Crew 也切；终端里开着 kiro-cli 照样不切。"""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = FakeStore()
        self.pct = {}
        self.notes = []
        self.terminal = ""
        self.crew_busy = ""
        state = pool_state.PoolState(self.store, "kiro-cli", FakePicker(self.store),
                                     root=self.root, clock=lambda: 1000,
                                     today="2026-11-25", notifier=self.notes.append)
        self.auto = auto_switch.AutoSwitch(
            state, self.read, terminal=lambda: self.terminal,
            crew=lambda: self.crew_busy, clock=lambda: 1000, today="2026-11-25",
            notifier=self.notes.append)

    def read(self):
        pct = self.pct.get((self.store.email, self.store.arn), 10.0)
        return True, "", {"used": pct * 10, "limit": 1000, "percentage": pct,
                          "resets": "2026-12-01", "plan": "KIRO PRO", "overage": "disabled"}

    def where(self):
        return self.store.email, self.store.arn

    def test_switches_while_crew_busy_with_override(self):
        settings.save({"auto_switch": True, "busy_override": True}, self.root)
        self.pct[("a@example.com", US)] = 99
        self.crew_busy = "Kiro Crew 有 2 个任务在运行，等跑完再切"
        data = self.auto.check_once()
        self.assertEqual(data["status"], "switched")
        self.assertEqual(self.where(), ("a@example.com", EU))

    def test_crew_busy_still_waits_without_override(self):
        settings.save({"auto_switch": True}, self.root)
        self.pct[("a@example.com", US)] = 99
        self.crew_busy = "Kiro Crew 有 2 个任务在运行，等跑完再切"
        data = self.auto.check_once()
        self.assertEqual(data["status"], "waiting")
        self.assertEqual(self.where(), ("a@example.com", US))
        self.assertEqual(self.auto.state.picker.selected, [])

    def test_switches_when_crew_state_is_unreadable_with_override(self):
        settings.save({"auto_switch": True, "busy_override": True}, self.root)
        self.pct[("a@example.com", US)] = 99

        def broken():
            raise RuntimeError("boom")
        self.auto.crew = broken
        data = self.auto.check_once()
        self.assertEqual(data["status"], "switched")
        self.assertEqual(self.where(), ("a@example.com", EU))

    def test_terminal_chat_waits_even_with_override(self):
        settings.save({"auto_switch": True, "busy_override": True}, self.root)
        self.pct[("a@example.com", US)] = 99
        self.terminal = auto_switch.terminal_busy_msg()
        data = self.auto.check_once()
        self.assertEqual(data["status"], "waiting")
        self.assertIn("终端", data["detail"])
        self.assertEqual(self.where(), ("a@example.com", US))
        self.assertEqual(self.auto.state.picker.selected, [])

    def test_override_switches_even_if_a_task_starts_before_the_switch(self):
        # busy_override 开着：列完区域、真要切之前 Crew 开始跑——实验选项就是接受了这个风险
        settings.save({"auto_switch": True, "busy_override": True}, self.root)
        self.pct[("a@example.com", US)] = 99
        self.crew_busy = "Kiro Crew 有 1 个任务在运行，等跑完再切"
        data = self.auto.check_once()
        self.assertEqual(data["status"], "switched")
        self.assertEqual(self.where(), ("a@example.com", EU))

    def test_without_override_a_task_that_starts_stops_the_switch(self):
        # busy_override 关着：切前再看一次，刚好有任务开始跑就不切
        settings.save({"auto_switch": True}, self.root)
        self.pct[("a@example.com", US)] = 99
        answers = ["", "Kiro Crew 有 1 个任务在运行，等跑完再切"]
        self.auto.crew = lambda: answers.pop(0) if answers else "不该再问"
        data = self.auto.check_once()
        self.assertEqual(data["status"], "waiting")
        self.assertIn("1 个任务在运行", data["detail"])
        self.assertEqual(self.store.used, [])


class WaitForIdleTests(unittest.TestCase):
    """到线但在忙：每 60 秒看一次 Crew 和终端，一空就切，期间不重读额度。"""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = FakeStore()
        self.pct = {("a@example.com", US): 99.0}
        self.notes = []
        self.now = 1000.0
        self.reads = 0
        self.slept = []
        self.gate = threading.Event()   # 测试布置完才放行轮询线程的第一轮
        self.addCleanup(self.gate.set)
        self.state = pool_state.PoolState(self.store, "kiro-cli", FakePicker(self.store),
                                          root=self.root, clock=lambda: int(self.now),
                                          today="2026-11-25", notifier=self.notes.append)

    def build(self, idle_at):
        def crew():
            if self.now >= idle_at:
                return ""
            return "Kiro Crew 有 1 个任务在运行，等跑完再切"

        def read():
            self.reads += 1
            pct = self.pct.get((self.store.email, self.store.arn), 10.0)
            return True, "", {"used": pct * 10, "limit": 1000, "percentage": pct,
                              "resets": "2026-12-01", "plan": "KIRO PRO",
                              "overage": "disabled"}

        def fake_sleep(seconds):
            # 第一次先等测试布置完（gate.set），以后不再等；假时钟只推进数字。
            if not self.slept:
                self.gate.wait(5)
            time.sleep(0)
            self.now += seconds
            self.slept.append((self.now, seconds))

        settings.save({"auto_switch": True}, self.root)
        self.auto = auto_switch.AutoSwitch(
            self.state, read, terminal=lambda: "", crew=crew,
            clock=lambda: int(self.now), today="2026-11-25",
            notifier=self.notes.append, idle_sleep=fake_sleep)

    def test_switches_within_60s_after_crew_freed(self):
        # Crew 忙 3 分钟后空下来：第 3 次 60 秒轮询发现空闲，马上切
        self.build(idle_at=1180)
        data = self.auto.check_once()
        self.assertEqual(data["status"], "waiting")
        self.assertEqual(self.reads, 1)
        self.gate.set()
        for _ in range(100):
            if pool_state.load(self.root)["status"] == "switched":
                break
            time.sleep(0.02)
        self.assertEqual(pool_state.load(self.root)["status"], "switched")
        self.assertEqual((self.store.email, self.store.arn), ("a@example.com", EU))
        # 只在最初检查和切完确认时各读了一次额度，60 秒轮询期间没有读
        self.assertEqual(self.reads, 2)
        self.assertEqual([s for _, s in self.slept], [60, 60, 60])

    def test_wait_started_after_a_hop_remembers_the_hopped_slot(self):
        # 切到的第一格 (a|EU) 也过了线，接着找下一格时 Crew 变忙：
        # 记下的格是 a|EU，空下来后轮询接着切到没过线的格，而不是误以为「格已经换了」
        self.pct[("a@example.com", EU)] = 99.0
        calls = []

        def crew():
            calls.append(1)
            # 第 1、2 次空闲（检查、切第一格前），第 3 次忙，之后空闲
            return "Kiro Crew 有 1 个任务在运行，等跑完再切" if len(calls) == 3 else ""
        self.build(idle_at=0)
        self.auto.crew = crew
        data = self.auto.check_once()
        self.assertEqual(data["status"], "waiting")
        self.assertEqual((self.store.email, self.store.arn), ("a@example.com", EU))
        self.assertEqual(self.auto._waiting_slot,
                         pool_state.slot_key("a@example.com", EU))
        self.gate.set()
        for _ in range(100):
            if pool_state.load(self.root)["status"] == "switched":
                break
            time.sleep(0.02)
        self.assertEqual(pool_state.load(self.root)["status"], "switched")
        self.assertEqual((self.store.email, self.store.arn), ("b@example.com", US))

    def test_stops_waiting_when_the_switch_is_turned_off(self):
        self.build(idle_at=1180)
        self.auto.check_once()
        settings.save({"auto_switch": False}, self.root)
        self.gate.set()
        for _ in range(100):
            if not self.auto.waiting:
                break
            time.sleep(0.02)
        self.assertFalse(self.auto.waiting)
        self.assertEqual((self.store.email, self.store.arn), ("a@example.com", US))
        self.assertEqual(self.reads, 1)

    # ---------- 等待期间用户换格 / 额度变化 ----------

    def test_manual_switch_during_wait_is_not_switched_away(self):
        # 第一次 60 秒等待里，用户手动切到 a|EU（读数 10%）；终端一关也不把它切走
        self.build(idle_at=1180)
        data = self.auto.check_once()
        self.assertEqual(data["status"], "waiting")
        # 模拟用户手动切换（use_slot 不改 status）
        data = pool_state.load(self.root)
        data["profiles"]["a@example.com"] = [US, EU]
        pool_state.save(data, self.root)
        ok, msg = self.auto.state.use_slot("a", EU)
        self.assertTrue(ok, msg)
        self.pct[("a@example.com", EU)] = 10.0
        self.reads = 0
        self.gate.set()
        for _ in range(100):
            if pool_state.load(self.root)["status"] == "ok":
                break
            time.sleep(0.02)
        data = pool_state.load(self.root)
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["detail"], "当前这格已经换了，这次不切")
        self.assertEqual((self.store.email, self.store.arn), ("a@example.com", EU))
        self.assertEqual(self.reads, 0)      # 只用已有的读数，没有重新读额度

    def test_refreshed_reading_below_threshold_stops_the_wait(self):
        # 当前格没变，等待里额度被刷新成 20%（月初重置）：不切
        self.build(idle_at=1180)
        data = self.auto.check_once()
        self.assertEqual(data["status"], "waiting")
        key = pool_state.slot_key("a@example.com", US)
        data = pool_state.load(self.root)
        data["readings"][key] = {"used": 20, "limit": 100, "remaining": 80,
                                 "percentage": 20, "resets": "2027-01-01",
                                 "overage": "disabled"}
        pool_state.save(data, self.root)
        self.gate.set()
        for _ in range(100):
            if pool_state.load(self.root)["status"] == "ok":
                break
            time.sleep(0.02)
        data = pool_state.load(self.root)
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["detail"], "已用 20%，不用切")
        self.assertEqual((self.store.email, self.store.arn), ("a@example.com", US))

    def test_raised_threshold_stops_the_wait(self):
        # 当前格没变，等待里把切换线调到 99（读数 96%）：不切
        self.build(idle_at=1180)
        data = self.auto.check_once()
        self.assertEqual(data["status"], "waiting")
        settings.save({"threshold": 99}, self.root)
        key = pool_state.slot_key("a@example.com", US)
        data = pool_state.load(self.root)
        data["readings"][key] = {"used": 960, "limit": 1000, "remaining": 40,
                                 "percentage": 96, "resets": "2026-12-01",
                                 "overage": "disabled"}
        pool_state.save(data, self.root)
        self.gate.set()
        for _ in range(100):
            if pool_state.load(self.root)["status"] == "ok":
                break
            time.sleep(0.02)
        data = pool_state.load(self.root)
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["detail"], "已用 96%，不用切")
        self.assertEqual((self.store.email, self.store.arn), ("a@example.com", US))

    def test_no_reading_still_switches_when_idle(self):
        # 等待里没有读数的格（读不到额度的情形）：一空照旧切
        self.build(idle_at=1060)
        data = self.auto.check_once()
        self.assertEqual(data["status"], "waiting")
        data = pool_state.load(self.root)
        data["readings"] = {}
        pool_state.save(data, self.root)
        self.gate.set()
        for _ in range(100):
            if pool_state.load(self.root)["status"] == "switched":
                break
            time.sleep(0.02)
        self.assertEqual(pool_state.load(self.root)["status"], "switched")
        self.assertEqual((self.store.email, self.store.arn), ("a@example.com", EU))

    def test_notices_push_the_bell_before_feishu(self):
        # 直接切换路径（不走等待线程）：「已切换」提醒和 99% 的额度提醒
        # 都是铃铛先推（失败退回假 notifier），飞书最后发
        self.build(idle_at=1000)
        order = []
        self.auto.pusher = lambda *a: order.append("bell") or (False, "no gateway")
        self.auto.state.pusher = lambda *a: order.append("bell") or (False, "no gateway")
        self.auto.state.feishu_sender = \
            lambda *a: order.append("feishu") or (True, "")
        settings.save({"feishu": {
            "webhook": "https://open.feishu.cn/open-apis/bot/v2/hook/test-hook-token-01",
            "secret": ""}}, self.root)
        data = self.auto.check_once()
        self.assertEqual(data["status"], "switched")
        # 一条「已切换」+ 一条 99% 额度提醒，各自成对：bell 在前、feishu 在后
        self.assertEqual(order, ["bell", "feishu", "bell", "feishu"], order)


class AutoBusy(unittest.TestCase):
    """server.auto_busy：终端和 Kiro Crew 都空着才能切；读不到 Crew 的运行状态也不切。"""

    def setUp(self):
        from unittest import mock
        import server
        self.server = server
        self.terminal = False
        self.crew = {"busy": False, "reason": "", "sessions": []}
        for target, name, value in (
                (auto_switch, "terminal_chat_running", lambda: self.terminal),
                (server, "RUNNING_CHECK", lambda: self.crew)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_both_idle_can_switch(self):
        self.assertEqual(self.server.auto_busy(), "")
        self.assertEqual(self.server.auto_crew_busy(), "")

    def test_terminal_chat_blocks(self):
        self.terminal = True
        self.assertEqual(self.server.auto_busy(), auto_switch.terminal_busy_msg())

    def test_crew_tasks_block(self):
        self.crew = {"busy": True, "reason": "2 个任务在运行", "sessions": [{"key": "a", "title": "x"}]}
        self.assertEqual(self.server.auto_crew_busy(), "Kiro Crew 有 2 个任务在运行，等跑完再切")

    def test_crew_subagents_block(self):
        self.crew = {"busy": True, "reason": "有 3 个子代理正在运行", "sessions": []}
        self.assertEqual(self.server.auto_crew_busy(), "Kiro Crew 有 3 个子代理正在运行，等跑完再切")

    def test_unreadable_crew_blocks(self):
        self.crew = {"busy": True, "reason": "读不到运行状态：会话接口返回 500", "sessions": []}
        self.assertEqual(self.server.auto_crew_busy(),
                         "读不到 Kiro Crew 的运行状态：会话接口返回 500，先不切")

    def test_broken_check_blocks(self):
        def boom():
            raise RuntimeError("boom")
        self.server.RUNNING_CHECK = boom
        self.assertIn("先不切", self.server.auto_crew_busy())

    def test_auto_busy_combines_terminal_and_crew(self):
        self.assertEqual(self.server.auto_busy(), "")
        self.terminal = True
        self.assertEqual(self.server.auto_busy(), auto_switch.terminal_busy_msg())
        self.terminal = False
        self.crew = {"busy": True, "reason": "1 个任务在运行", "sessions": []}
        self.assertIn("Kiro Crew", self.server.auto_busy())

    def test_wired_into_auto_switch_and_stops_a_switch(self):
        from unittest import mock
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        store = FakeStore()
        picker = FakePicker(store)
        state = pool_state.PoolState(store, "kiro-cli", picker, root=root,
                                     clock=lambda: 1000, today="2026-11-25",
                                     notifier=lambda t: None)
        auto = auto_switch.AutoSwitch(
            state, lambda: (True, "", {"used": 990, "limit": 1000, "percentage": 99,
                                       "resets": "2026-12-01", "plan": "", "overage": "disabled"}),
            terminal=auto_switch.terminal_busy, crew=self.server.auto_crew_busy,
            clock=lambda: 1000, today="2026-11-25",
            notifier=lambda t: None)
        settings.save({"auto_switch": True}, root)
        self.crew = {"busy": True, "reason": "1 个任务在运行", "sessions": [{"key": "a", "title": "x"}]}
        data = auto.check_once()
        self.assertEqual(data["status"], "waiting")
        self.assertIn("Kiro Crew 有 1 个任务在运行", data["detail"])
        self.assertEqual((store.email, store.arn), ("a@example.com", US))
        self.assertEqual(picker.selected, [])


class TerminalCheck(unittest.TestCase):
    def test_terminal_chat_counts(self):
        for cmd in ("/Users/x/.local/bin/kiro-cli", "/Users/x/.local/bin/kiro-cli chat",
                    "kiro-cli --tui", "/opt/kiro-cli-chat chat"):
            self.assertTrue(auto_switch.terminal_chat_running("123 " + cmd), cmd)

    def test_crew_acp_and_other_commands_do_not_count(self):
        ps = ("1 /Users/x/.local/bin/kiro-cli acp --agent-engine v2\n"
              "2 /Users/x/.local/bin/kiro-cli whoami\n3 /bin/zsh\n4 grep kiro-cli chat")
        self.assertFalse(auto_switch.terminal_chat_running(ps))


class EndpointTests(_support.ServerCase):
    """/api/auto-switch：开关、检查一次、没签名拒绝。用假的读数，不开真 kiro-cli。"""

    def setUp(self):
        super().setUp()
        from unittest import mock
        import server
        self.fake = FakeStore()
        self.pct = {}
        state = pool_state.PoolState(self.fake, "kiro-cli", FakePicker(self.fake),
                                     root=self.tmp, clock=lambda: 1000,
                                     today="2026-11-25", notifier=lambda t: None)
        self.auto = auto_switch.AutoSwitch(
            state, lambda: (True, "", {"used": 990, "limit": 1000, "percentage": 99,
                                       "resets": "2026-12-01", "plan": "", "overage": "disabled"}),
            terminal=lambda: "", crew=lambda: "", clock=lambda: 1000, today="2026-11-25",
            notifier=lambda t: None)
        for target, name, value in ((server, "AUTO", self.auto),):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def get(self, path):
        import json
        status, raw = self.request("GET", path, headers=self.signed("GET", path))
        return status, json.loads(raw)

    def test_pool_view_reports_switch_fields_off_by_default(self):
        status, body = self.get("/api/pool")
        self.assertEqual(status, 200)
        self.assertFalse(body["enabled"])
        self.assertEqual(body["threshold"], 95)
        self.assertEqual(body["interval"], 600)
        self.assertEqual(body["status"], "")
        self.assertFalse(body["checking"])

    def test_bad_enabled_value_is_400(self):
        status, body = self.post("/api/auto-switch", {"enabled": "yes"})
        self.assertEqual(status, 400)
        self.assertFalse(settings.load(self.tmp)["auto_switch"])

    def test_turning_on_checks_and_switches(self):
        import time
        status, body = self.post("/api/auto-switch", {"enabled": True})
        self.assertEqual(status, 200)
        self.assertTrue(body["state"]["enabled"])
        for _ in range(50):
            if pool_state.load(self.tmp)["status"] == "all_full":
                break
            time.sleep(0.05)
        self.assertEqual(pool_state.load(self.tmp)["status"], "all_full")

    def test_turning_off_clears_status(self):
        import time
        self.post("/api/auto-switch", {"enabled": True})
        for _ in range(50):
            if pool_state.load(self.tmp)["status"] == "all_full":
                break
            time.sleep(0.05)
        status, body = self.post("/api/auto-switch", {"enabled": False})
        self.assertEqual(status, 200)
        self.assertFalse(body["state"]["enabled"])
        self.assertEqual(body["state"]["status"], "")

    def test_check_endpoint_starts_a_check(self):
        import time
        status, body = self.post("/api/auto-switch/check", {})
        self.assertEqual(status, 200)
        self.assertEqual(body["msg"], "开始检查，几秒就好")
        # 开关还关着：手动检查只读额度，到线也不切（状态是 off）
        for _ in range(50):
            if pool_state.load(self.tmp)["status"] == "off":
                break
            time.sleep(0.05)
        self.assertEqual(pool_state.load(self.tmp)["status"], "off")
        self.assertEqual((self.fake.email, self.fake.arn), ("a@example.com", US))

    def test_check_while_running_says_wait(self):
        self.auto.lock.acquire()
        try:
            status, body = self.post("/api/auto-switch/check", {})
            self.assertEqual(status, 200)
            self.assertIn("正在检查", body["msg"])
        finally:
            self.auto.lock.release()

    def test_unsigned_request_is_refused(self):
        status, _ = self.request("GET", "/api/auto-switch")
        self.assertEqual(status, 401)
        status, _ = self.request("POST", "/api/auto-switch", b'{"enabled": true}')
        self.assertEqual(status, 401)
        self.assertFalse(settings.load(self.tmp)["auto_switch"])


if __name__ == "__main__":
    unittest.main()
