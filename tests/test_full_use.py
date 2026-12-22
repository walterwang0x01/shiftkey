"""每格「用到 100%」：勾了的格过了切换线也不切，等到 100% 再切；不勾时和 1.3.0 一样。

判断一律用 status 的值和键，不拿说明文字比。
"""
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

import _support
from _support import ServerCase

import auto_switch
import full_use
import i18n
import pool_state
import settings
from test_auto_switch import EU, US, FakePicker, FakeStore

A = "a@example.com"
B = "b@example.com"
TODAY = "2026-11-25"
A_US = full_use.slot_key(A, US)
A_EU = full_use.slot_key(A, EU)
B_US = full_use.slot_key(B, US)
B_EU = full_use.slot_key(B, EU)


def reading(pct, resets="2026-12-01", remaining=None, limit=1000.0):
    return {"used": pct * 10.0, "limit": limit, "percentage": pct,
            "remaining": limit - pct * 10.0 if remaining is None else remaining,
            "resets": resets, "plan": "KIRO PRO", "overage": "disabled"}


def seed(root, store):
    """两个账号、各两个区域都进池子。"""
    data = pool_state.load(root)
    for email in (A, B):
        data["profiles"][email] = [US, EU]
    pool_state.save(data, root)


class Case(unittest.TestCase):
    """一个假账号池 + 假额度 + 可以唤醒的 60 秒轮询。"""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = FakeStore()
        self.pct = {A_US: 97.0}
        self.remaining = {}
        self.fail_key = ""
        self.notes = []
        self.reads = 0
        self.read_keys = []
        self.slept = []
        self.now = 1000
        self.busy = ""
        self.crew_busy = ""
        self.gate = threading.Event()
        self.addCleanup(self.stop)
        self.picker = FakePicker(self.store)
        self.state = pool_state.PoolState(self.store, "kiro-cli", self.picker,
                                          root=self.root, clock=lambda: self.now,
                                          today=TODAY, notifier=self.notes.append)
        seed(self.root, self.store)
        self.pusher = self.push

    # ---------- 造环境 ----------
    def push(self, app, text, key, url):
        self.notes.append(text)
        return True, ""

    def build(self, full_use_list=None, auto=True, threshold=95, pick="order", skip=None):
        cfg = {"auto_switch": auto, "threshold": threshold, "pick": pick}
        if full_use_list is not None:
            cfg["full_use"] = full_use_list
        if skip is not None:
            cfg["skip"] = skip
        settings.save(cfg, self.root)
        self.auto = auto_switch.AutoSwitch(
            self.state, self.read, terminal=self.terminal, crew=self.crew,
            clock=lambda: self.now, today=TODAY, notifier=self.notes.append,
            pusher=self.pusher, idle_sleep=self.fake_sleep)
        return self.auto

    def read(self):
        self.reads += 1
        key = full_use.slot_key(self.store.email, self.store.arn)
        self.read_keys.append(key)
        if key and key == self.fail_key:      # 只有这一格读不到
            return False, i18n.t("auto_switch.read_failed"), None
        pct = self.pct.get(key, 10.0)
        return True, "", reading(pct, remaining=self.remaining.get(key))

    def terminal(self):
        return auto_switch.Blocked("terminal", "终端里开着 kiro-cli") if self.busy == "terminal" else ""

    def crew(self):
        return auto_switch.Blocked("crew", "Kiro Crew 有 1 个任务在运行") if self.crew_busy == "crew" else ""

    def fake_sleep(self, seconds):
        if not self.slept:
            self.gate.wait(5)
        time.sleep(0)
        self.now += seconds
        self.slept.append(seconds)

    def stop(self):
        """让轮询线程收尾：关掉开关再叫醒它，等它真的退出再走。"""
        try:
            settings.save({"auto_switch": False}, self.root)
        except Exception:
            pass
        self.gate.set()
        for _ in range(500):
            if not waiting_threads():
                break
            time.sleep(0.01)

    def run_rounds(self, count=3, until=None):
        """放行轮询，等它跑几轮（或者等到 until 成立）。"""
        self.gate.set()
        for _ in range(400):
            if until is not None and until():
                return
            if until is None and len(self.slept) >= count:
                return
            time.sleep(0.01)

    def status(self):
        return pool_state.load(self.root)["status"]


class UnchangedTests(unittest.TestCase):
    """不勾时和 1.3.0 一模一样：三套设置的结果要一样，也要等于写死的 1.3.0 结果。"""

    def one_round(self, full_use_list, keep_key=True, pct=97.0):
        root = tempfile.mkdtemp()
        try:
            store = FakeStore()
            reads = []

            def read():
                key = full_use.slot_key(store.email, store.arn)
                reads.append(key)
                value = pct if key == A_US else 20.0
                return True, "", reading(value)

            state = pool_state.PoolState(store, "kiro-cli", FakePicker(store), root=root,
                                         clock=lambda: 1000, today=TODAY,
                                         notifier=lambda text: None)
            seed(root, store)
            cfg = {"auto_switch": True, "threshold": 95}
            if keep_key:
                cfg["full_use"] = full_use_list
            with open(os.path.join(root, "settings.json"), "w", encoding="utf-8") as f:
                json.dump(cfg, f)
            auto = auto_switch.AutoSwitch(state, read, terminal=lambda: "",
                                          crew=lambda: "", clock=lambda: 1000, today=TODAY,
                                          notifier=lambda text: None,
                                          idle_sleep=lambda seconds: None)
            data = auto.check_once()
            view = state.view()
            return {"slots": [(s["name"], s["region"], s["full"], s["level"],
                               s["prediction"]["line"]) for s in view["slots"]],
                    "next": (view["next"]["name"], view["next"]["region"]),
                    "status": data["status"], "arn": store.arn, "reads": len(reads)}
        finally:
            shutil.rmtree(root, True)

    def check(self, pct):
        expected = {
            "slots": [("a", "美国 us-east-1", True, "near", 95),
                      ("a", "欧洲 eu-central-1", False, "", 95),
                      ("b", "美国 us-east-1", False, "", 95),
                      ("b", "欧洲 eu-central-1", False, "", 95)],
            "next": ("b", "美国 us-east-1"), "status": "switched", "arn": EU, "reads": 2,
        }
        gone = "b@example.com|arn:aws:codewhisperer:us-east-1:123456789012:profile/ZZZZ"
        runs = [self.one_round(None, keep_key=False, pct=pct),
                self.one_round([], pct=pct),
                self.one_round([gone], pct=pct)]      # 勾的是池子里没有的一格
        for index, got in enumerate(runs):
            self.assertEqual(got, expected, "第 %d 套设置" % index)

    def test_97_percent_switches_like_130(self):
        self.check(97.0)

    def test_99_percent_switches_like_130(self):
        self.check(99.0)


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)

    def write(self, data):
        with open(os.path.join(self.root, "settings.json"), "w", encoding="utf-8") as f:
            json.dump(data, f)

    def test_an_old_file_without_full_use_reads_as_empty(self):
        self.write({"threshold": 92, "order": [A_US]})

        cfg = settings.load(self.root)

        self.assertEqual(cfg["full_use"], [])
        self.assertEqual(cfg["threshold"], 92)

    def test_a_bad_full_use_falls_back_but_others_are_kept(self):
        for bad in ("nope", 5, None, [1], ["no-arn"], ["a@example.com|arn:aws"],
                    ["x" * 301], [A_US] * 201):
            self.write({"threshold": 92, "order": [A_US], "full_use": bad})
            cfg = settings.load(self.root)
            self.assertEqual(cfg["full_use"], [], bad)
            self.assertEqual(cfg["threshold"], 92, bad)
            self.assertEqual(cfg["order"], [A_US], bad)


class RouteTests(ServerCase):
    def test_full_use_round_trips(self):
        status, body = self.post("/api/settings", {"full_use": [A_US]})

        self.assertEqual(status, 200, body)
        self.assertEqual(body["settings"]["full_use"], [A_US])
        status, raw = self.request("GET", "/api/settings",
                                   headers=self.signed("GET", "/api/settings"))
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["full_use"], [A_US])

    def test_a_bad_full_use_is_400(self):
        status, body = self.post("/api/settings", {"full_use": ["bad"]})

        self.assertEqual(status, 400)
        self.assertEqual(body["msg"], i18n.t("settings.full_use_rule"))

    def test_the_threshold_rule_is_unchanged(self):
        status, body = self.post("/api/settings", {"threshold": 100})

        self.assertEqual(status, 400)
        self.assertEqual(body["msg"], i18n.t("settings.threshold_range"))


class TickedTests(Case):
    """勾了的当前格：过了切换线也不切，每分钟读一次，到 100 才切。"""

    def test_a_ticked_slot_waits_for_100(self):
        self.build([A_US])
        data = self.auto.check_once()

        self.assertEqual(data["status"], "full_use")
        self.assertEqual(self.store.arn, US)
        self.run_rounds(until=lambda: len(self.slept) >= 2)

        self.assertEqual(self.slept[:2], [60, 60])
        self.assertGreaterEqual(self.read_keys.count(A_US), 3)
        self.assertEqual(self.status(), "full_use")
        self.assertEqual(self.store.arn, US)

    def test_nine_nine_is_still_waiting(self):
        self.pct[A_US] = 99.0
        self.build([A_US])
        self.auto.check_once()
        self.run_rounds(until=lambda: len(self.slept) >= 2)

        self.assertEqual(self.status(), "full_use")
        self.assertEqual(self.store.arn, US)

    def test_100_while_idle_switches(self):
        self.pct[A_US] = 100.0
        self.build([A_US])

        data = self.auto.check_once()

        self.assertEqual(data["status"], "switched")
        self.assertEqual(self.store.arn, EU)

    def test_above_100_switches(self):
        self.pct[A_US] = 101.0
        self.build([A_US])

        data = self.auto.check_once()

        self.assertEqual(data["status"], "switched")
        self.assertEqual(self.store.arn, EU)


class ForceTests(Case):
    """到 100 那一下就算在忙也切（强切），两条路各测一次。"""

    def assert_forced(self, data):
        self.assertEqual(data["status"], "switched")
        self.assertEqual(self.store.arn, EU)
        self.assertIn(i18n.t("auto_switch.forced_prefix"), data["detail"])
        advice = (i18n.t("auto_switch.forced_crew"), i18n.t("auto_switch.forced_terminal"))
        self.assertTrue(any(any(a in text for a in advice) for text in self.notes), self.notes)

    def test_100_from_the_start_with_crew_busy(self):
        self.pct[A_US] = 100.0
        self.crew_busy = "crew"
        self.build([A_US])

        self.assert_forced(self.auto.check_once())

    def test_100_from_the_start_with_the_terminal_busy(self):
        self.pct[A_US] = 100.0
        self.busy = "terminal"
        self.build([A_US])

        self.assert_forced(self.auto.check_once())

    def test_97_to_100_with_crew_busy(self):
        self.crew_busy = "crew"
        self.build([A_US])
        self.assertEqual(self.auto.check_once()["status"], "full_use")

        self.pct[A_US] = 100.0
        self.run_rounds(until=lambda: self.status() == "switched")

        self.assert_forced(pool_state.load(self.root))

    def test_97_to_100_with_the_terminal_busy(self):
        self.busy = "terminal"
        self.build([A_US])
        self.assertEqual(self.auto.check_once()["status"], "full_use")

        self.pct[A_US] = 100.0
        self.run_rounds(until=lambda: self.status() == "switched")

        self.assert_forced(pool_state.load(self.root))


class ReadFailTests(Case):
    def test_a_ticked_slot_without_a_reading_keeps_waiting(self):
        self.build([A_US])
        self.assertEqual(self.auto.check_once()["status"], "full_use")

        self.fail_key = A_US
        data = pool_state.load(self.root)
        data["readings"].pop(A_US, None)
        pool_state.save(data, self.root)
        self.run_rounds(until=lambda: len(self.slept) >= 2)

        self.assertEqual(self.status(), "full_use")
        self.assertEqual(self.store.arn, US)

    def test_a_failed_read_uses_the_last_reading(self):
        self.build([A_US])
        self.assertEqual(self.auto.check_once()["status"], "full_use")

        self.fail_key = A_US
        data = pool_state.load(self.root)
        data["readings"][A_US] = reading(100.0)
        pool_state.save(data, self.root)
        self.run_rounds(until=lambda: self.status() != "full_use")

        self.assertEqual(self.status(), "switched")
        self.assertEqual(self.store.arn, EU)


class TransitionTests(Case):
    def test_unticking_in_the_middle_switches_when_idle(self):
        self.build([A_US])
        self.assertEqual(self.auto.check_once()["status"], "full_use")

        settings.save({"full_use": []}, self.root)
        self.run_rounds(until=lambda: self.status() != "full_use")

        self.assertEqual(self.status(), "switched")
        self.assertEqual(self.store.arn, EU)

    def test_unticking_during_the_full_use_wait_goes_back_to_waiting(self):
        """勾着的格在等 100%、Crew 在忙；中途取消勾选：下一轮按没勾的规则，97 没到 98 就等着。"""
        self.crew_busy = "crew"
        self.build([A_US])
        self.assertEqual(self.auto.check_once()["status"], "full_use")
        notes = list(self.notes)

        settings.save({"full_use": []}, self.root)
        with mock.patch.object(self.auto, "_switch_next",
                               wraps=self.auto._switch_next) as switch_next:
            self.run_rounds(until=lambda: self.status() != "full_use")

        self.assertEqual(self.status(), "waiting")
        self.assertEqual(self.store.arn, US, "没切走")
        switch_next.assert_not_called()
        expected = (i18n.t("auto_switch.waiting_prefix") + self.crew()
                    + i18n.t("auto_switch.force_note", line=auto_switch.FORCE_LINE))
        self.assertEqual(pool_state.load(self.root)["detail"], expected)
        self.assertEqual(self.notes, notes, "没有多推提醒")

    def test_ticking_during_a_wait_turns_it_into_full_use(self):
        self.crew_busy = "crew"
        self.pct[A_US] = 96.0
        self.build([])
        self.assertEqual(self.auto.check_once()["status"], "waiting")

        settings.save({"full_use": [A_US]}, self.root)
        self.run_rounds(until=lambda: self.status() != "waiting")

        self.assertEqual(self.status(), "full_use")

    def test_raising_the_threshold_stops_the_wait(self):
        self.build([A_US])
        self.auto.check_once()

        settings.save({"threshold": 99}, self.root)
        self.run_rounds(until=lambda: self.status() != "full_use")

        self.assertEqual(self.status(), "ok")
        self.assertEqual(self.store.arn, US)

    def test_a_manual_slot_change_stops_the_thread(self):
        self.build([A_US])
        self.auto.check_once()

        self.store.email = B                 # 用户手动换了格
        self.store.arn = US
        self.run_rounds(until=lambda: self.status() != "full_use")

        self.assertEqual(self.status(), "ok")
        self.assertEqual(self.store.arn, US)


class OffTests(Case):
    """自动切换关着：勾了的 97% 记 ok、不起线程、不切；100% 记 off。"""

    def test_off_at_97_is_ok(self):
        self.build([A_US], auto=False)

        data = self.auto.check_once(force=True)

        self.assertEqual(data["status"], "ok")
        self.assertFalse(self.auto.waiting)
        self.assertEqual(self.reads, 1)
        self.assertEqual(self.store.arn, US)

    def test_off_at_100_is_off(self):
        self.pct[A_US] = 100.0
        self.build([A_US], auto=False)

        data = self.auto.check_once(force=True)

        self.assertEqual(data["status"], "off")

    def test_a_forced_check_acts_the_same(self):
        self.build([A_US], auto=False)
        self.assertEqual(self.auto.check_once(force=True)["status"], "ok")
        self.pct[A_US] = 100.0
        self.assertEqual(self.auto.check_once(force=True)["status"], "off")


def waiting_threads():
    """现在有几个等待轮询线程在跑（_start_wait 起的那个）。"""
    return [t for t in threading.enumerate()
            if getattr(getattr(t, "_target", None), "__qualname__", "")
            == "AutoSwitch._start_wait.<locals>.loop"]


class LoopOnceTests(Case):
    def test_a_check_while_the_loop_runs_adds_no_thread_and_no_notice(self):
        self.build([A_US])
        self.auto.check_once()
        rounds, notes = len(self.slept), list(self.notes)
        self.assertEqual(len(waiting_threads()), 1, "只有刚开始的那一个")

        data = self.auto.check_once()
        time.sleep(0.02)

        self.assertEqual(data["status"], "full_use")
        self.assertTrue(self.auto.waiting)
        self.assertEqual(len(waiting_threads()), 1, "没有再起一个")
        self.assertEqual(self.notes, notes, "没有重复提醒")
        self.assertGreaterEqual(len(self.slept), rounds)


class NearAlertTests(Case):
    def test_the_near_alert_still_uses_the_global_line(self):
        data = pool_state.load(self.root)
        data["readings"][A_US] = reading(96.0)
        pool_state.save(data, self.root)
        cfg = settings.load(self.root)
        cfg["full_use"] = [A_US]
        settings.save(cfg, self.root)

        found = self.state._alerts(pool_state.load(self.root), cfg["threshold"])

        self.assertEqual([a["entry"]["level"] for a in found if a["slot"] == A_US], ["near"])


class PickTests(Case):
    def next_slot(self, cfg_patch=None):
        """改一下设置再看一次 view；取 next 的字段之前先确认真的挑出了下一格。"""
        cfg = settings.load(self.root)
        cfg.update(cfg_patch or {})
        settings.save(cfg, self.root)
        view = self.state.view()
        self.assertIsNotNone(view["next"], "应该挑得出下一格")
        return view

    def test_a_ticked_97_is_a_candidate(self):
        data = pool_state.load(self.root)
        data["readings"][A_EU] = reading(97.0)
        data["readings"][B_US] = reading(97.0)
        data["readings"][B_EU] = reading(97.0)
        data["readings"][A_US] = reading(10.0)
        pool_state.save(data, self.root)

        view = self.next_slot({"full_use": [B_US], "skip": []})

        self.assertEqual((view["next"]["name"], view["next"]["arn"]), ("b", US))

    def test_an_unticked_97_is_skipped(self):
        data = pool_state.load(self.root)
        data["readings"][A_EU] = reading(97.0)
        data["readings"][B_US] = reading(97.0)
        data["readings"][B_EU] = reading(97.0)
        data["readings"][A_US] = reading(10.0)
        pool_state.save(data, self.root)

        view = self.next_slot({"full_use": [B_EU], "skip": []})

        self.assertEqual((view["next"]["name"], view["next"]["arn"]), ("b", EU))

    def test_switching_to_a_ticked_97_counts_as_done(self):
        self.build([B_US])
        self.pct[A_US] = 96.0
        self.pct[A_EU] = 97.0
        self.pct[B_US] = 97.0

        data = self.auto.check_once()

        self.assertEqual(data["status"], "switched")
        self.assertEqual(self.store.email, B)
        self.assertEqual(self.store.arn, US)
        # 下一轮它自己在 97% 但勾了「用到 100%」，进入 full_use
        self.assertEqual(self.auto.check_once()["status"], "full_use")

    def test_pick_most_takes_a_ticked_97(self):
        data = pool_state.load(self.root)
        data["readings"][A_EU] = reading(97.0)
        data["readings"][B_US] = reading(97.0, remaining=30.0)
        data["readings"][B_EU] = reading(97.0, remaining=20.0)
        data["readings"][A_US] = reading(10.0)
        pool_state.save(data, self.root)

        view = self.next_slot({"full_use": [B_US], "skip": [], "pick": "most"})

        self.assertEqual((view["next"]["name"], view["next"]["arn"]), ("b", US))

    def test_a_ticked_and_skipped_slot_is_still_out(self):
        data = pool_state.load(self.root)
        data["readings"][A_EU] = reading(97.0)
        data["readings"][B_US] = reading(97.0)
        data["readings"][B_EU] = reading(20.0)
        data["readings"][A_US] = reading(10.0)
        pool_state.save(data, self.root)

        view = self.next_slot({"full_use": [B_US], "skip": [B_US]})

        self.assertEqual((view["next"]["name"], view["next"]["arn"]), ("b", EU))

    def test_a_ticked_next_slot_is_still_picked_by_auto_switch(self):
        """自动切换挑下一格也按每格自己的线：勾了的 97% 的格照样能被选中。"""
        pool = pool_state.load(self.root)
        pool["readings"][A_US] = reading(96.0)
        for key in (A_EU, B_US, B_EU):
            pool["readings"][key] = reading(97.0)
        pool_state.save(pool, self.root)
        self.pct.update({A_US: 96.0, A_EU: 97.0, B_US: 97.0, B_EU: 97.0})
        self.build([B_US])

        with mock.patch.object(self.state, "_apply", wraps=self.state._apply) as apply:
            data = self.auto.check_once()

        self.assertEqual(data["status"], "switched")
        self.assertEqual((self.store.email, self.store.arn), (B, US))
        self.assertEqual(apply.call_count, 1, "只切了一格")
        tried = apply.call_args[0][0]
        self.assertEqual(full_use.slot_key(tried["email"], tried["arn"]), B_US)

    def test_a_ticked_current_slot_uses_its_own_line(self):
        data = pool_state.load(self.root)
        data["readings"][A_US] = reading(97.0)
        pool_state.save(data, self.root)

        view = self.next_slot({"full_use": [A_US], "skip": [A_US]})

        current = next(s for s in view["slots"] if s["current"])
        self.assertFalse(current["full"])
        self.assertEqual(current["line"], 100)


class ResetTests(Case):
    def test_a_past_reset_date_is_not_full_even_when_ticked(self):
        data = pool_state.load(self.root)
        data["readings"][A_US] = reading(100.0, resets="2026-11-01")
        pool_state.save(data, self.root)
        settings.save({"full_use": [A_US]}, self.root)

        view = self.state.view()

        current = next(s for s in view["slots"] if s["current"])
        self.assertFalse(current["full"])
        self.assertFalse(pool_state.is_full(reading(100.0, resets="2026-11-01"),
                                            TODAY, full_use.FULL_LINE))


class ViewTests(Case):
    def test_view_carries_each_slots_line(self):
        data = pool_state.load(self.root)
        data["readings"][A_US] = reading(97.0)
        pool_state.save(data, self.root)
        settings.save({"full_use": [A_US]}, self.root)

        view = self.state.view()
        current = next(s for s in view["slots"] if s["current"])

        self.assertEqual(current["line"], 100)
        self.assertEqual(current["prediction"]["line"], 100)
        self.assertFalse(current["full"])
        self.assertEqual(view["next"]["switch_at"], 100)
        others = [s for s in view["slots"] if not s["current"]]
        self.assertEqual({s["line"] for s in others}, {95})

    def test_view_says_which_amount_line_is_in_force(self):
        """显示用：设了固定用量线才有 switch_amount；当前格勾了 100% 时那条优先，不报。"""
        data = pool_state.load(self.root)
        data["readings"][A_US] = reading(50.0)
        pool_state.save(data, self.root)
        self.assertIsNone(self.state.view()["switch_amount"])

        settings.save({"threshold_amount": 10000}, self.root)
        self.assertEqual(self.state.view()["switch_amount"], 10000)

        settings.save({"full_use": [A_US]}, self.root)
        self.assertIsNone(self.state.view()["switch_amount"])

    def test_slot_forecast_uses_the_amount_line_unless_ticked_to_100(self):
        """显示用：预测按 switch_amount 的同一条线说；勾了 100% 的格仍按百分比。"""
        settings.save({"threshold_amount": 10000}, self.root)
        view = self.state.view()
        self.assertEqual({s["prediction"].get("amount") for s in view["slots"]}, {10000})

        settings.save({"full_use": [A_US]}, self.root)
        view = self.state.view()
        current = next(s for s in view["slots"] if s["current"])
        self.assertNotIn("amount", current["prediction"])
        others = [s for s in view["slots"] if not s["current"]]
        self.assertEqual({s["prediction"].get("amount") for s in others}, {10000})


class UpgradeTests(Case):
    def test_after_an_upgrade_the_slot_is_low_again(self):
        self.pct[A_US] = 100.0
        self.build([A_US])
        self.assertEqual(self.auto.check_once()["status"], "switched")

        # 升档：上限变大，比例掉到 20%
        self.pct[A_US] = 20.0
        self.pct[EU] = 20.0
        self.store.email = A
        self.store.arn = US
        data = pool_state.load(self.root)
        data["readings"][A_US] = reading(20.0, limit=5000.0)
        pool_state.save(data, self.root)

        self.assertEqual(self.auto.check_once()["status"], "ok")
        slots = [{"name": s["name"], "email": s["email"], "arn": s["arn"]}
                 for s in self.state.pool(data)]
        lines = {A_US: full_use.FULL_LINE}
        self.assertEqual(
            pool_state.next_slot(slots, A_EU, data["readings"], data["errors"],
                                 tried={A_EU}, today=TODAY, lines=lines)["arn"], US)


if __name__ == "__main__":
    unittest.main()
