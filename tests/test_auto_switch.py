"""自动切换：额度快用完时换到池子里下一个还有额度的账号 + 区域。"""
import os
import shutil
import tempfile
import threading
import unittest

import _support  # noqa: F401  把 backend 加进 sys.path

import auto_switch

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
        self.store = FakeStore()
        self.picker = FakePicker(self.store)
        self.pct = {}          # (email, arn) -> 已用百分比
        self.notes = []
        self.busy = False
        self.auto = auto_switch.AutoSwitch(
            self.store, "kiro-cli", self.picker, self.read, busy=lambda: self.busy,
            root=self.root, clock=lambda: 1000, today="2026-11-25",
            notifier=self.notes.append)
        auto_switch.save(dict(auto_switch._blank(), enabled=True), self.root)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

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
        # 先说没地方可切，再列出每一格的额度提醒
        self.assertTrue(any("都快用完了" in n for n in self.notes), self.notes)
        self.assertTrue(self.notes[-1].startswith("额度提醒"), self.notes)

    def test_known_full_slot_is_skipped_without_trying_it(self):
        self.pct[("a@example.com", US)] = 99
        data = auto_switch.load(self.root)
        data["readings"][auto_switch.slot_key("a@example.com", EU)] = {
            "percentage": 99, "resets": "2026-12-01"}
        auto_switch.save(data, self.root)
        self.auto.check_once()
        self.assertNotIn(EU, self.picker.selected)
        self.assertEqual(self.where(), ("b@example.com", US))

    def test_full_slot_counts_again_after_reset_date(self):
        self.assertTrue(auto_switch.is_full({"percentage": 99, "resets": "2026-12-01"}, "2026-11-30"))
        self.assertFalse(auto_switch.is_full({"percentage": 99, "resets": "2026-12-01"}, "2026-12-01"))
        self.assertFalse(auto_switch.is_full({"percentage": 94, "resets": "2026-12-01"}, "2026-11-30"))
        self.assertFalse(auto_switch.is_full(None))

    def test_terminal_chat_open_waits(self):
        self.pct[("a@example.com", US)] = 99
        self.busy = auto_switch.TERMINAL_BUSY
        data = self.auto.check_once()
        self.assertEqual(data["status"], "waiting")
        self.assertIn("终端里开着 kiro-cli", data["detail"])
        self.assertEqual(self.where(), ("a@example.com", US))

    def test_crew_task_running_waits(self):
        self.pct[("a@example.com", US)] = 99
        self.busy = "Kiro Crew 有 2 个任务在运行，等跑完再切"
        data = self.auto.check_once()
        self.assertEqual(data["status"], "waiting")
        self.assertIn("Kiro Crew 有 2 个任务在运行", data["detail"])
        self.assertEqual(self.where(), ("a@example.com", US))
        self.assertEqual(self.picker.selected, [])

    def test_busy_check_that_breaks_never_switches(self):
        self.pct[("a@example.com", US)] = 99

        def broken():
            raise RuntimeError("boom")
        self.auto.busy = broken
        data = self.auto.check_once()
        self.assertEqual(data["status"], "waiting")
        self.assertEqual(self.where(), ("a@example.com", US))

    def test_task_that_starts_before_the_switch_stops_it(self):
        # 第一次看是空的；列完区域、真要切之前再看，已经有任务在跑了
        self.pct[("a@example.com", US)] = 99
        answers = ["", "Kiro Crew 有 1 个任务在运行，等跑完再切"]
        self.auto.busy = lambda: answers.pop(0) if answers else "不该再问"
        data = self.auto.check_once()
        self.assertEqual(data["status"], "waiting")
        self.assertIn("1 个任务在运行", data["detail"])
        self.assertEqual(self.where(), ("a@example.com", US))
        self.assertEqual(self.picker.selected, [])
        self.assertEqual(self.store.used, [])

    def test_disabled_never_switches_even_when_checked_by_hand(self):
        auto_switch.save(auto_switch._blank(), self.root)
        self.pct[("a@example.com", US)] = 99
        data = self.auto.check_once(force=True)
        self.assertEqual(data["status"], "off")
        self.assertEqual(self.where(), ("a@example.com", US))
        data = self.auto.check_once()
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

    def test_view_lists_every_slot(self):
        self.pct[("a@example.com", US)] = 99
        self.auto.check_once()
        view = self.auto.view()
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
        data = auto_switch.load(self.root)
        data["errors"][auto_switch.slot_key("b@example.com", US)] = {
            "kind": "auth", "text": " expired credential "}
        auto_switch.save(data, self.root)

        view = self.auto.view()
        self.assertEqual((view["next"]["name"], view["next"]["arn"]), ("c", US))
        self.auto.check_once()
        self.assertEqual(self.where(), ("c@example.com", US))
        self.assertEqual(self.store.used, ["c"])

    def test_next_starts_after_current_instead_of_at_pool_beginning(self):
        self.store.arn = EU
        data = auto_switch.load(self.root)
        data["profiles"]["a@example.com"] = [US, EU]
        auto_switch.save(data, self.root)

        view = self.auto.view()
        self.assertEqual((view["next"]["name"], view["next"]["arn"]), ("b", US))

    def test_next_is_null_when_all_slots_are_full_or_logins_expired(self):
        data = auto_switch.load(self.root)
        for email in ("a@example.com", "b@example.com"):
            data["profiles"][email] = [US, EU]
            for arn in (US, EU):
                data["readings"][auto_switch.slot_key(email, arn)] = {
                    "used": 100, "limit": 100, "remaining": 0, "percentage": 100,
                    "resets": "2026-12-01", "overage": "disabled"}
        auto_switch.save(data, self.root)
        self.assertIsNone(self.auto.view()["next"])

        data = auto_switch.load(self.root)
        data["readings"] = {}
        data["errors"] = {
            auto_switch.slot_key("a@example.com", US): {"kind": "auth", "text": "expired"},
            auto_switch.slot_key("b@example.com", EU): {"kind": "auth", "text": "expired"}}
        auto_switch.save(data, self.root)
        self.assertIsNone(self.auto.view()["next"])

    def test_view_slots_expose_alert_level_overage_and_next_shape(self):
        data = auto_switch.load(self.root)
        data["readings"][auto_switch.slot_key("a@example.com", US)] = {
            "used": 11234, "limit": 10000, "remaining": 0, "percentage": 112.34,
            "resets": "2026-12-01", "overage": "enabled", "overage_used": 1234}
        auto_switch.save(data, self.root)

        view = self.auto.view()
        slot = next(s for s in view["slots"] if s["name"] == "a" and s["arn"] == US)
        self.assertEqual(slot["level"], auto_switch.OVER)
        self.assertEqual(slot["overage"], 1234)
        self.assertEqual(set(view["next"]), set(view["slots"][0]))


class NotificationLockTests(unittest.TestCase):
    """「全满」「已切换」的联网推送必须在自动切换锁放开以后才进行。"""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = FakeStore()
        self.pct = {}
        self.push_started = threading.Event()
        self.release_push = threading.Event()
        self.auto = auto_switch.AutoSwitch(
            self.store, "kiro-cli", FakePicker(self.store), self.read,
            busy=lambda: "", root=self.root, clock=lambda: 1000, today="2026-11-25",
            notifier=lambda text: None, pusher=self.push)
        auto_switch.save(dict(auto_switch._blank(), enabled=True), self.root)

    def read(self):
        pct = self.pct.get((self.store.email, self.store.arn), 10.0)
        return True, "", {"used": pct * 10, "limit": 1000, "percentage": pct,
                          "resets": "2026-12-01", "plan": "KIRO PRO", "overage": "disabled"}

    def push(self, title, body, key, url):
        self.push_started.set()
        self.release_push.wait(2)
        return True, ""

    def seed_known_slots(self, full):
        data = auto_switch.load(self.root)
        for email in ("a@example.com", "b@example.com"):
            data["profiles"][email] = [US, EU]
        for label, pct in full:
            email = "a@example.com" if label.startswith("a-") else "b@example.com"
            arn = US if label.endswith("-us") else EU
            data["readings"][auto_switch.slot_key(email, arn)] = {
                "used": pct * 10, "limit": 1000, "percentage": pct,
                "resets": "2026-12-01", "overage": "disabled"}
        auto_switch.save(data, self.root)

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
        self.assertEqual(auto_switch.load(self.root)["status"], expected_status)

    def test_all_full_notification_is_sent_after_unlock(self):
        self.pct[("a@example.com", US)] = 99
        self.seed_known_slots([("a-eu", 100), ("b-us", 100), ("b-eu", 100)])
        self.check_while_push_is_blocked("all_full")

    def test_switched_notification_is_sent_after_unlock(self):
        self.pct[("a@example.com", US)] = 99
        self.seed_known_slots([])
        self.check_while_push_is_blocked("switched")


class AlertTests(unittest.TestCase):
    """额度提醒：用到 95%、用完、开始超额各提醒一次；升级了再提醒；新周期重新算。开关关着也提醒。"""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = FakeStore()
        self.notes = []
        self.auto = auto_switch.AutoSwitch(
            self.store, "kiro-cli", FakePicker(self.store), None, busy=lambda: "",
            root=self.root, clock=lambda: 1000, today="2026-11-25", notifier=self.notes.append)

    def pool(self, cells, resets="2026-12-01"):
        """cells: {(email, arn): (已用, 上限, 超额开没开)}，像账号池刷新那样并进来。"""
        results = {}
        for (email, arn), (used, limit, overage) in cells.items():
            r = results.setdefault(email, {"email": email, "profiles": [US, EU],
                                           "readings": {}, "errors": {}})
            r["readings"][arn] = {"used": used, "limit": limit, "remaining": max(0.0, limit - used),
                                  "percentage": round(used / limit * 100, 2), "resets": resets,
                                  "plan": "KIRO PRO", "overage": overage,
                                  "overage_used": max(0.0, used - limit)}
        return self.auto.record_pool(list(results.values()))

    def test_below_95_is_quiet(self):
        self.pool({("a@example.com", US): (94.9, 100, "disabled")})
        self.assertEqual(self.notes, [])

    def test_95_alerts_once_even_with_auto_switch_off(self):
        self.assertFalse(auto_switch.load(self.root)["enabled"])
        self.pool({("a@example.com", US): (96, 100, "disabled")})
        self.pool({("a@example.com", US): (97, 100, "disabled")})
        self.assertEqual(self.notes, ["额度提醒：「a」美国 us-east-1 已用 96.0%（96 / 100）"])

    def test_overage_that_costs_money_says_so(self):
        self.pool({("a@example.com", EU): (10153.01, 10000, "enabled")})
        self.assertEqual(len(self.notes), 1)
        self.assertIn("「a」欧洲 eu-central-1 开始超额：已超出 153.01", self.notes[0])
        self.assertIn("要另外付钱", self.notes[0])

    def test_used_up_without_overage_says_it_stops(self):
        self.pool({("b@example.com", US): (100, 100, "disabled")})
        self.assertIn("「b」美国 us-east-1 额度用完了（100 / 100），超额没开，用满就停", self.notes[0])

    def test_getting_worse_alerts_again_but_only_once(self):
        cell = ("a@example.com", US)
        self.pool({cell: (96, 100, "enabled")})
        self.pool({cell: (101, 100, "enabled")})
        self.pool({cell: (102, 100, "enabled")})
        self.assertEqual(len(self.notes), 2)
        self.assertIn("已用 96.0%", self.notes[0])
        self.assertIn("开始超额", self.notes[1])

    def test_new_period_alerts_again(self):
        cell = ("a@example.com", US)
        self.pool({cell: (96, 100, "disabled")}, resets="2026-12-01")
        self.pool({cell: (96, 100, "disabled")}, resets="2027-01-01")
        self.assertEqual(len(self.notes), 2)

    def test_several_alerts_make_one_notification_and_each_is_logged(self):
        self.pool({("a@example.com", US): (96, 100, "disabled"),
                   ("b@example.com", EU): (101, 100, "enabled")})
        self.assertEqual(len(self.notes), 1)
        self.assertTrue(self.notes[0].startswith("额度提醒（2 条）："))
        self.assertIn("「a」", self.notes[0])
        self.assertIn("「b」", self.notes[0])
        log = [e["text"] for e in auto_switch.load(self.root)["log"]]
        self.assertEqual(sum(1 for t in log if t.startswith("额度提醒：")), 2)

    def test_a_broken_alert_check_does_not_lose_the_readings(self):
        def broken():
            raise RuntimeError("boom")
        self.store.list_accounts = broken
        self.pool({("a@example.com", US): (96, 100, "disabled")})
        self.assertEqual(self.notes, [])
        key = auto_switch.slot_key("a@example.com", US)
        self.assertEqual(auto_switch.load(self.root)["readings"][key]["used"], 96)

    def test_auto_switch_check_alerts_from_its_own_reading(self):
        auto_switch.save(dict(auto_switch._blank(), enabled=True), self.root)
        pct = {("a@example.com", US): 99.0}

        def read():
            p = pct.get((self.store.email, self.store.arn), 10.0)
            return True, "", {"used": p, "limit": 100.0, "percentage": p, "resets": "2026-12-01",
                              "plan": "KIRO PRO", "overage": "disabled", "overage_used": 0.0}
        self.auto.usage_reader = read
        data = self.auto.check_once()
        self.assertEqual(data["status"], "switched")
        self.assertTrue(any("已切换到" in n for n in self.notes))
        self.assertIn("额度提醒：「a」美国 us-east-1 已用 99.0%（99 / 100）", self.notes)

    def test_levels(self):
        level = auto_switch.alert_level
        self.assertEqual(level({"used": 94, "limit": 100, "percentage": 94}), "")
        self.assertEqual(level({"used": 95, "limit": 100, "percentage": 95}), auto_switch.NEAR)
        self.assertEqual(level({"used": 100, "limit": 100, "percentage": 100, "overage": "disabled"}),
                         auto_switch.FULL)
        self.assertEqual(level({"used": 100, "limit": 100, "percentage": 100}), auto_switch.FULL)
        self.assertEqual(level({"used": 101, "limit": 100, "percentage": 101, "overage": "enabled"}),
                         auto_switch.OVER)
        for bad in (None, {}, {"used": "x", "limit": 1, "percentage": 1},
                    {"used": 1, "limit": 0, "percentage": 1}):
            self.assertEqual(level(bad), "", bad)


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

    def test_terminal_chat_blocks(self):
        self.terminal = True
        self.assertEqual(self.server.auto_busy(), auto_switch.TERMINAL_BUSY)

    def test_crew_tasks_block(self):
        self.crew = {"busy": True, "reason": "2 个任务在运行", "sessions": [{"key": "a", "title": "x"}]}
        self.assertEqual(self.server.auto_busy(), "Kiro Crew 有 2 个任务在运行，等跑完再切")

    def test_crew_subagents_block(self):
        self.crew = {"busy": True, "reason": "有 3 个子代理正在运行", "sessions": []}
        self.assertEqual(self.server.auto_busy(), "Kiro Crew 有 3 个子代理正在运行，等跑完再切")

    def test_unreadable_crew_blocks(self):
        self.crew = {"busy": True, "reason": "读不到运行状态：会话接口返回 500", "sessions": []}
        self.assertEqual(self.server.auto_busy(), "读不到 Kiro Crew 的运行状态：会话接口返回 500，先不切")

    def test_broken_check_blocks(self):
        def boom():
            raise RuntimeError("boom")
        self.server.RUNNING_CHECK = boom
        self.assertIn("先不切", self.server.auto_busy())

    def test_wired_into_auto_switch_and_stops_a_switch(self):
        from unittest import mock
        with mock.patch.object(self.server, "AUTO", None):
            self.assertIs(self.server.auto_instance().busy, self.server.auto_busy)
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        store = FakeStore()
        picker = FakePicker(store)
        auto = auto_switch.AutoSwitch(
            store, "kiro-cli", picker,
            lambda: (True, "", {"used": 990, "limit": 1000, "percentage": 99,
                                "resets": "2026-12-01", "plan": "", "overage": "disabled"}),
            busy=self.server.auto_busy, root=root, clock=lambda: 1000, today="2026-11-25",
            notifier=lambda t: None)
        auto_switch.save(dict(auto_switch._blank(), enabled=True), root)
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
        self.auto = auto_switch.AutoSwitch(
            self.fake, "kiro-cli", FakePicker(self.fake),
            lambda: (True, "", {"used": 990, "limit": 1000, "percentage": 99,
                                "resets": "2026-12-01", "plan": "", "overage": "disabled"}),
            busy=lambda: False, root=self.tmp, clock=lambda: 1000, today="2026-11-25",
            notifier=lambda t: None)
        patcher = mock.patch.object(server, "AUTO", self.auto)
        patcher.start()
        self.addCleanup(patcher.stop)

    def get(self, path):
        import json
        status, raw = self.request("GET", path, headers=self.signed("GET", path))
        return status, json.loads(raw)

    def test_off_by_default(self):
        status, body = self.get("/api/auto-switch")
        self.assertEqual(status, 200)
        self.assertFalse(body["enabled"])
        self.assertEqual(body["threshold"], 95)

    def test_bad_enabled_value_is_400(self):
        status, _ = self.post("/api/auto-switch", {"enabled": "yes"})
        self.assertEqual(status, 400)
        self.assertFalse(auto_switch.load(self.tmp)["enabled"])

    def test_turning_on_checks_and_switches(self):
        import time
        status, body = self.post("/api/auto-switch", {"enabled": True})
        self.assertEqual(status, 200)
        self.assertTrue(body["state"]["enabled"])
        for _ in range(50):
            if auto_switch.load(self.tmp)["status"] == "all_full":
                break
            time.sleep(0.05)
        self.assertEqual(auto_switch.load(self.tmp)["status"], "all_full")

    def test_unsigned_request_is_refused(self):
        status, _ = self.request("GET", "/api/auto-switch")
        self.assertEqual(status, 401)
        status, _ = self.request("POST", "/api/auto-switch", b'{"enabled": true}')
        self.assertEqual(status, 401)
        self.assertFalse(auto_switch.load(self.tmp)["enabled"])


if __name__ == "__main__":
    unittest.main()
