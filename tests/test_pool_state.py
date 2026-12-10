"""账号池状态：额度提醒、下一格、视图和手动切换。"""
import os
import shutil
import tempfile
import unittest

import _support  # noqa: F401  把 backend 加进 sys.path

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


class ViewTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = FakeStore()
        self.picker = FakePicker(self.store)
        self.notes = []
        self.pool_state = pool_state.PoolState(
            self.store, "kiro-cli", self.picker, root=self.root, clock=lambda: 1000,
            today="2026-11-25", notifier=self.notes.append)

    def seed_profiles(self, emails=("a@example.com", "b@example.com")):
        data = pool_state.load(self.root)
        for email in emails:
            data["profiles"][email] = [US, EU]
        pool_state.save(data, self.root)

    def test_view_lists_every_slot_and_current(self):
        self.seed_profiles()
        view = self.pool_state.view()
        names = [(s["name"], s["arn"]) for s in view["slots"]]
        self.assertIn(("a", US), names)
        self.assertIn(("a", EU), names)
        self.assertIn(("b", US), names)
        self.assertIn(("b", EU), names)
        self.assertEqual(sum(1 for s in view["slots"] if s["current"]), 1)
        for removed in ("enabled", "interval", "status", "detail", "last_check", "checking"):
            self.assertNotIn(removed, view)

    def test_next_skips_every_slot_of_an_expired_login(self):
        self.seed_profiles(("a@example.com", "b@example.com", "c@example.com"))
        self.store.accounts.append({"name": "c", "email": "c@example.com"})
        self.store.backups["c"] = US
        self.store.arn = EU
        data = pool_state.load(self.root)
        data["errors"][pool_state.slot_key("b@example.com", US)] = {
            "kind": "auth", "text": "expired credential"}
        pool_state.save(data, self.root)

        view = self.pool_state.view()
        self.assertEqual((view["next"]["name"], view["next"]["arn"]), ("c", US))

    def test_next_starts_after_current_instead_of_at_pool_beginning(self):
        self.store.arn = EU
        data = pool_state.load(self.root)
        data["profiles"]["a@example.com"] = [US, EU]
        pool_state.save(data, self.root)

        view = self.pool_state.view()
        self.assertEqual((view["next"]["name"], view["next"]["arn"]), ("b", US))

    def test_next_skips_slots_without_kiro(self):
        self.seed_profiles()
        self.store.arn = EU
        data = pool_state.load(self.root)
        data["errors"][pool_state.slot_key("b@example.com", US)] = {
            "kind": "no_kiro", "text": "x"}
        pool_state.save(data, self.root)
        view = self.pool_state.view()
        self.assertEqual((view["next"]["name"], view["next"]["arn"]), ("b", EU))

    def test_next_is_null_when_only_no_kiro_slots_remain(self):
        data = pool_state.load(self.root)
        data["profiles"]["a@example.com"] = [US]
        data["profiles"]["b@example.com"] = [US]
        data["errors"][pool_state.slot_key("b@example.com", US)] = {
            "kind": "no_kiro", "text": "x"}
        pool_state.save(data, self.root)
        self.assertIsNone(self.pool_state.view()["next"])

    def test_next_still_picks_slot_with_other_errors(self):
        self.seed_profiles()
        self.store.arn = EU
        data = pool_state.load(self.root)
        data["errors"][pool_state.slot_key("b@example.com", US)] = {
            "kind": "network", "text": "x"}
        pool_state.save(data, self.root)
        view = self.pool_state.view()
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
        self.assertIsNone(self.pool_state.view()["next"])

        data = pool_state.load(self.root)
        data["readings"] = {}
        data["errors"] = {
            pool_state.slot_key("a@example.com", US): {"kind": "auth", "text": "expired"},
            pool_state.slot_key("b@example.com", EU): {"kind": "auth", "text": "expired"}}
        pool_state.save(data, self.root)
        self.assertIsNone(self.pool_state.view()["next"])

    def test_view_slots_expose_alert_level_overage_and_next_shape(self):
        data = pool_state.load(self.root)
        data["readings"][pool_state.slot_key("a@example.com", US)] = {
            "used": 11234, "limit": 10000, "remaining": 0, "percentage": 112.34,
            "resets": "2026-12-01", "overage": "enabled", "overage_used": 1234}
        pool_state.save(data, self.root)

        view = self.pool_state.view()
        slot = next(s for s in view["slots"] if s["name"] == "a" and s["arn"] == US)
        self.assertEqual(slot["level"], pool_state.OVER)
        self.assertEqual(slot["overage"], 1234)
        self.assertEqual(set(view["next"]), set(view["slots"][0]) | {"switch_at"})

    def test_full_slot_counts_again_after_reset_date(self):
        self.assertTrue(pool_state.is_full({"percentage": 99, "resets": "2026-12-01"}, "2026-11-30"))
        self.assertFalse(pool_state.is_full({"percentage": 99, "resets": "2026-12-01"}, "2026-12-01"))
        self.assertFalse(pool_state.is_full({"percentage": 94, "resets": "2026-12-01"}, "2026-11-30"))
        self.assertFalse(pool_state.is_full(None))

    def test_view_threshold_comes_from_settings(self):
        self.seed_profiles()
        settings.save({"threshold": 90}, self.root)
        view = self.pool_state.view()
        self.assertEqual(view["threshold"], 90)
        data = pool_state.load(self.root)
        data["readings"][pool_state.slot_key("a@example.com", US)] = {
            "used": 91, "limit": 100, "remaining": 9, "percentage": 91,
            "resets": "2026-12-01", "overage": "disabled"}
        pool_state.save(data, self.root)
        slot = next(s for s in self.pool_state.view()["slots"] if s["arn"] == US)
        self.assertEqual(slot["level"], pool_state.NEAR)
        self.assertTrue(slot["full"])
        # 默认 95 时，91% 不算快满
        settings.save({"threshold": 95}, self.root)
        slot = next(s for s in self.pool_state.view()["slots"] if s["arn"] == US)
        self.assertEqual(slot["level"], "")

    def test_view_prediction_uses_the_switch_line(self):
        self.seed_profiles()
        data = pool_state.load(self.root)
        data["readings"][pool_state.slot_key("a@example.com", US)] = {
            "used": 910, "limit": 1000, "remaining": 90, "percentage": 91,
            "resets": "2099-12-01", "overage": "disabled"}
        pool_state.save(data, self.root)
        settings.save({"threshold": 90}, self.root)
        slot = next(s for s in self.pool_state.view()["slots"] if s["arn"] == US)
        self.assertEqual(slot["prediction"]["status"], "passed")
        self.assertEqual(slot["prediction"]["line"], 90)
        # 默认 95 时，91% 还不到线
        settings.save({"threshold": 95}, self.root)
        slot = next(s for s in self.pool_state.view()["slots"] if s["arn"] == US)
        self.assertNotEqual(slot["prediction"]["status"], "passed")
        self.assertEqual(slot["prediction"]["line"], 95)

    def test_view_next_respects_skip(self):
        self.seed_profiles()
        settings.save({"skip": [pool_state.slot_key("a@example.com", EU)]}, self.root)
        view = self.pool_state.view()
        self.assertEqual((view["next"]["name"], view["next"]["arn"]), ("b", US))

    def test_view_next_follows_order(self):
        self.seed_profiles()
        settings.save({"order": [
            pool_state.slot_key("a@example.com", US),
            pool_state.slot_key("b@example.com", US),
            pool_state.slot_key("a@example.com", EU),
            pool_state.slot_key("b@example.com", EU)]}, self.root)
        view = self.pool_state.view()
        # 默认下一格是 a 的欧洲；order 把 b 的美国排到当前格后面，下一格变成它
        self.assertEqual((view["next"]["name"], view["next"]["arn"]), ("b", US))

    def test_view_next_ignores_setting_order_by_default(self):
        self.seed_profiles()
        view = self.pool_state.view()
        self.assertEqual((view["next"]["name"], view["next"]["arn"]), ("a", EU))


class OrderedSlotsTests(unittest.TestCase):
    """ordered_slots：order 排前面，skip 去掉，其余保持 pool 顺序。"""

    def setUp(self):
        self.slots = [
            {"name": "a", "email": "a@example.com", "arn": US},
            {"name": "a", "email": "a@example.com", "arn": EU},
            {"name": "b", "email": "b@example.com", "arn": US},
            {"name": "b", "email": "b@example.com", "arn": EU},
        ]

    def keys(self, slots):
        return [pool_state.slot_key(s["email"], s["arn"]) for s in slots]

    def test_default_keeps_pool_order(self):
        self.assertEqual(self.keys(pool_state.ordered_slots(self.slots)), self.keys(self.slots))

    def test_none_arguments_keep_pool_order(self):
        self.assertEqual(self.keys(pool_state.ordered_slots(self.slots, [], [])),
                         self.keys(self.slots))

    def test_order_moves_keys_first(self):
        b_eu = pool_state.slot_key("b@example.com", EU)
        a_us = pool_state.slot_key("a@example.com", US)
        out = pool_state.ordered_slots(self.slots, [b_eu, a_us])
        self.assertEqual(self.keys(out)[:2], [b_eu, a_us])
        self.assertEqual(self.keys(out)[2:], self.keys(self.slots)[1:3])

    def test_skip_removes_keys(self):
        out = pool_state.ordered_slots(self.slots, [],
                                       [pool_state.slot_key("a@example.com", EU)])
        self.assertEqual(len(out), 3)
        self.assertNotIn(pool_state.slot_key("a@example.com", EU), self.keys(out))

    def test_order_and_skip_together(self):
        a_us = pool_state.slot_key("a@example.com", US)
        b_us = pool_state.slot_key("b@example.com", US)
        out = pool_state.ordered_slots(self.slots, [a_us], [b_us])
        self.assertEqual(self.keys(out),
                         [a_us, pool_state.slot_key("a@example.com", EU),
                          pool_state.slot_key("b@example.com", EU)])

    def test_unknown_order_keys_are_ignored(self):
        out = pool_state.ordered_slots(self.slots, ["x@example.com|" + US])
        self.assertEqual(self.keys(out), self.keys(self.slots))

    def test_skip_beats_order(self):
        b_us = pool_state.slot_key("b@example.com", US)
        out = pool_state.ordered_slots(self.slots, [b_us], [b_us])
        self.assertNotIn(b_us, self.keys(out))


class AlertTests(unittest.TestCase):
    """额度提醒：用到 95%、用完、开始超额各提醒一次；升级了再提醒；新周期重新算。"""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = FakeStore()
        self.notes = []
        self.pool_state = pool_state.PoolState(
            self.store, "kiro-cli", FakePicker(self.store), root=self.root,
            clock=lambda: 1000, today="2026-11-25", notifier=self.notes.append)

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
        return self.pool_state.record_pool(list(results.values()))

    def test_below_95_is_quiet(self):
        self.pool({("a@example.com", US): (94.9, 100, "disabled")})
        self.assertEqual(self.notes, [])

    def test_threshold_90_alerts_at_91(self):
        settings.save({"threshold": 90}, self.root)
        self.pool({("a@example.com", US): (91, 100, "disabled")})
        self.assertEqual(len(self.notes), 1)
        self.assertIn("已用 91.0%", self.notes[0])

    def test_91_is_quiet_with_the_default_threshold(self):
        self.pool({("a@example.com", US): (91, 100, "disabled")})
        self.assertEqual(self.notes, [])

    def test_record_pool_sends_an_alert_at_95(self):
        self.pool({("a@example.com", US): (95, 100, "disabled")})
        self.assertEqual(len(self.notes), 1)
        self.assertIn("已用 95.0%", self.notes[0])

    def test_95_alerts_once_with_fake_notifier(self):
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
        log = [e["text"] for e in pool_state.load(self.root)["log"]]
        self.assertEqual(sum(1 for t in log if t.startswith("额度提醒：")), 2)

    def test_a_broken_alert_check_does_not_lose_the_readings(self):
        def broken():
            raise RuntimeError("boom")
        self.store.list_accounts = broken
        self.pool({("a@example.com", US): (96, 100, "disabled")})
        self.assertEqual(self.notes, [])
        key = pool_state.slot_key("a@example.com", US)
        self.assertEqual(pool_state.load(self.root)["readings"][key]["used"], 96)

    def test_levels(self):
        level = pool_state.alert_level
        self.assertEqual(level({"used": 94, "limit": 100, "percentage": 94}), "")
        self.assertEqual(level({"used": 95, "limit": 100, "percentage": 95}), pool_state.NEAR)
        self.assertEqual(level({"used": 100, "limit": 100, "percentage": 100, "overage": "disabled"}),
                         pool_state.FULL)
        self.assertEqual(level({"used": 100, "limit": 100, "percentage": 100}), pool_state.FULL)
        self.assertEqual(level({"used": 101, "limit": 100, "percentage": 101, "overage": "enabled"}),
                         pool_state.OVER)
        for bad in (None, {}, {"used": "x", "limit": 1, "percentage": 1},
                    {"used": 1, "limit": 0, "percentage": 1}):
            self.assertEqual(level(bad), "", bad)


class EndpointTests(_support.ServerCase):
    """/api/pool：只读账号池视图和签名检查。"""

    def setUp(self):
        super().setUp()
        from unittest import mock
        import server
        self.fake = FakeStore()
        self.pool_state = pool_state.PoolState(
            self.fake, "kiro-cli", FakePicker(self.fake), root=self.tmp,
            clock=lambda: 1000, today="2026-11-25", notifier=lambda t: None)
        patcher = mock.patch.object(server, "POOL_STATE", self.pool_state)
        patcher.start()
        self.addCleanup(patcher.stop)

    def get(self, path):
        import json
        status, raw = self.request("GET", path, headers=self.signed("GET", path))
        return status, json.loads(raw)

    def test_read_only_pool_view_has_slots_and_switch_fields(self):
        status, body = self.get("/api/pool")
        self.assertEqual(status, 200)
        self.assertEqual(body["threshold"], 95)
        self.assertIsInstance(body["slots"], list)
        self.assertIn("next", body)
        self.assertEqual(body["pool_refreshing"], False)
        # 自动切换（默认关）的开关和上次检查也并进这个回包
        self.assertFalse(body["enabled"])
        self.assertEqual(body["status"], "")
        self.assertEqual(body["detail"], "")
        self.assertEqual(body["last_check"], 0)
        self.assertFalse(body["checking"])
        self.assertEqual(body["interval"], 600)

    def test_post_is_not_available(self):
        status, _ = self.post("/api/pool", {"enabled": True})
        self.assertEqual(status, 404)

    def test_unsigned_request_is_refused(self):
        status, _ = self.request("GET", "/api/pool")
        self.assertEqual(status, 401)


if __name__ == "__main__":
    unittest.main()
