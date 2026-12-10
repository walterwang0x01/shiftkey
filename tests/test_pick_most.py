"""自动切换可以选「剩余额度最多的那一格先」；默认还是按列表顺序。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest

import _support  # noqa: F401  把 backend 加进 sys.path
from _support import ServerCase
from test_pool_state import EU, US, FakePicker, FakeStore

import auto_switch
import i18n
import pool_state
import settings

HERE = os.path.dirname(os.path.abspath(__file__))
PROBE = os.path.join(HERE, "ui_page_probe.mjs")
CUR = "cur@example.com|arn:aws:codewhisperer:us-east-1:123456789012:profile/CUR"


def slot(name, arn):
    """一格：备份名 + 邮箱 + 区域 ARN。"""
    return {"name": name, "email": name + "@example.com", "arn": arn}


def reading(remaining, limit=1000, percentage=10.0, resets="2099-12-01"):
    """一格读数：剩余、上限、百分比和重置日。"""
    return {"remaining": remaining, "limit": limit, "percentage": percentage,
            "resets": resets}


def key(s):
    """这一格的键。"""
    return pool_state.slot_key(s["email"], s["arn"])


class NextSlotMostTests(unittest.TestCase):
    """next_slot(pick="most")：取剩余额度最多的一格。"""

    def three(self):
        a, b, c = slot("a", US), slot("b", US), slot("c", US)
        reads = {key(a): reading(500), key(b): reading(2000), key(c): reading(1200)}
        return [a, b, c], reads

    def test_picks_the_most_remaining(self):
        slots, reads = self.three()
        self.assertEqual(pool_state.next_slot(slots, CUR, reads, pick="most")["name"], "b")

    def test_full_slot_is_skipped(self):
        slots, reads = self.three()
        reads[key(slots[1])] = reading(2000, percentage=99)
        self.assertEqual(pool_state.next_slot(slots, CUR, reads, pick="most")["name"], "c")

    def test_expired_login_is_skipped(self):
        slots, reads = self.three()
        errors = {key(slots[1]): {"kind": "auth"}}
        self.assertEqual(
            pool_state.next_slot(slots, CUR, reads, errors=errors, pick="most")["name"], "c")

    def test_no_kiro_slot_is_skipped(self):
        slots, reads = self.three()
        errors = {key(slots[1]): {"kind": "no_kiro"}}
        self.assertEqual(
            pool_state.next_slot(slots, CUR, reads, errors=errors, pick="most")["name"], "c")

    def test_tried_slot_is_skipped(self):
        slots, reads = self.three()
        self.assertEqual(
            pool_state.next_slot(slots, CUR, reads, tried={key(slots[1])},
                                 pick="most")["name"], "c")

    def test_skipped_slot_is_ordered_out_first(self):
        slots, reads = self.three()
        ordered = pool_state.ordered_slots(slots, skip=[key(slots[1])])
        self.assertEqual(pool_state.next_slot(ordered, CUR, reads, pick="most")["name"], "c")

    def test_a_tie_goes_to_the_earlier_one(self):
        slots, reads = self.three()
        reads[key(slots[0])] = reading(2000)
        reads[key(slots[1])] = reading(2000)
        self.assertEqual(pool_state.next_slot(slots, CUR, reads, pick="most")["name"], "a")

    def test_only_one_slot_with_a_reading_picks_it(self):
        slots, _reads = self.three()
        reads = {key(slots[1]): reading(2000)}
        self.assertEqual(pool_state.next_slot(slots, CUR, reads, pick="most")["name"], "b")

    def test_no_readings_falls_back_to_the_first(self):
        slots, _reads = self.three()
        self.assertEqual(pool_state.next_slot(slots, CUR, {}, pick="most")["name"], "a")

    def test_nan_is_not_a_reading(self):
        a, b, c = slot("a", US), slot("b", US), slot("c", US)
        reads = {key(a): reading(float("nan")), key(b): reading(500), key(c): reading(900)}
        self.assertEqual(pool_state.next_slot([a, b, c], CUR, reads, pick="most")["name"], "c")

    def test_infinity_is_not_a_reading(self):
        a, b = slot("a", US), slot("b", US)
        reads = {key(a): reading(float("inf")), key(b): reading(300)}
        self.assertEqual(pool_state.next_slot([a, b], CUR, reads, pick="most")["name"], "b")

    def test_a_string_remaining_is_not_a_reading(self):
        a, b = slot("a", US), slot("b", US)
        reads = {key(a): reading("500"), key(b): reading(400)}
        self.assertEqual(pool_state.next_slot([a, b], CUR, reads, pick="most")["name"], "b")

    def test_a_bool_remaining_is_not_a_reading(self):
        a, b = slot("a", US), slot("b", US)
        reads = {key(a): reading(True), key(b): reading(200)}
        self.assertEqual(pool_state.next_slot([a, b], CUR, reads, pick="most")["name"], "b")

    def test_reset_day_passed_counts_as_the_full_limit(self):
        a, b = slot("a", US), slot("b", US)
        reads = {key(a): reading(500),
                 key(b): reading(300, limit=1000, resets="2026-11-01")}
        got = pool_state.next_slot([a, b], CUR, reads, today="2026-11-25", pick="most")
        self.assertEqual(got["name"], "b")


class NextSlotOrderTests(unittest.TestCase):
    """不传 pick，或 pick 是 order：和原来一样取顺序里第一个。"""

    def three(self):
        a, b, c = slot("a", US), slot("b", US), slot("c", US)
        reads = {key(a): reading(500), key(b): reading(2000), key(c): reading(1200)}
        return [a, b, c], reads

    def test_order_matches_no_pick(self):
        slots, reads = self.three()
        self.assertEqual(pool_state.next_slot(slots, CUR, reads)["name"], "a")
        self.assertEqual(pool_state.next_slot(slots, CUR, reads, pick="order")["name"], "a")

    def test_order_skips_a_full_slot_the_same_way(self):
        slots, reads = self.three()
        reads[key(slots[0])] = reading(0, percentage=99)
        self.assertEqual(pool_state.next_slot(slots, CUR, reads)["name"], "b")
        self.assertEqual(pool_state.next_slot(slots, CUR, reads, pick="order")["name"], "b")

    def test_order_takes_the_first_even_with_more_credits_elsewhere(self):
        slots, reads = self.three()
        self.assertEqual(pool_state.next_slot(slots, CUR, reads, pick="order")["name"], "a")


def seed(root, cells):
    """把 profiles 与读数写进池子状态，模拟一次账号池刷新。"""
    data = pool_state.load(root)
    for email in ("a@example.com", "b@example.com"):
        data["profiles"][email] = [US, EU]
    for (email, arn), rem in cells:
        data["readings"][pool_state.slot_key(email, arn)] = reading(rem)
    pool_state.save(data, root)


class ViewPickTests(unittest.TestCase):
    """view()["next"] 跟着设置里的 pick 变。"""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = FakeStore()
        self.state = pool_state.PoolState(
            self.store, "kiro-cli", FakePicker(self.store), root=self.root,
            clock=lambda: 1000, today="2026-11-25", notifier=lambda text: None)
        seed(self.root, [(("a@example.com", EU), 100),
                         (("b@example.com", US), 900),
                         (("b@example.com", EU), 500)])

    def next(self):
        view = self.state.view()
        return (view["next"]["name"], view["next"]["arn"])

    def test_order_picks_the_first_after_current(self):
        self.assertEqual(self.next(), ("a", EU))

    def test_most_picks_the_most_remaining(self):
        settings.save({"pick": "most"}, self.root)
        self.assertEqual(self.next(), ("b", US))


class AutoMostTests(unittest.TestCase):
    """到线以后，自动切换切到剩余最多的那一格。"""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = FakeStore()
        self.remaining = {("a@example.com", EU): 200, ("b@example.com", US): 900,
                          ("b@example.com", EU): 500}
        self.state = pool_state.PoolState(
            self.store, "kiro-cli", FakePicker(self.store), root=self.root,
            clock=lambda: 1000, today="2026-11-25", notifier=lambda text: None)
        settings.save({"auto_switch": True, "pick": "most"}, self.root)
        seed(self.root, list(self.remaining.items()))
        self.auto = auto_switch.AutoSwitch(
            self.state, self.read, terminal=lambda: "", crew=lambda: "",
            clock=lambda: 1000, today="2026-11-25", notifier=lambda text: None)

    def read(self):
        """当前这格：a|US 是 96%，别的按剩余额度算成低百分比。"""
        if (self.store.email, self.store.arn) == ("a@example.com", US):
            return True, "", {"used": 960, "limit": 1000, "remaining": 40,
                              "percentage": 96, "resets": "2026-12-01",
                              "plan": "KIRO PRO", "overage": "disabled"}
        rem = self.remaining.get((self.store.email, self.store.arn), 900)
        return True, "", {"used": 1000 - rem, "limit": 1000, "remaining": rem,
                          "percentage": (1000 - rem) / 10, "resets": "2026-12-01",
                          "plan": "KIRO PRO", "overage": "disabled"}

    def test_switches_to_the_slot_with_the_most_credits_left(self):
        data = self.auto.check_once()
        self.assertEqual(data["status"], "switched")
        self.assertEqual((self.store.email, self.store.arn), ("b@example.com", US))


class NextStillFullMostTests(unittest.TestCase):
    """most 模式下新格也到线：接着往下找，不会绕回出发点那一格。"""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = FakeStore()
        self.remaining = {("a@example.com", US): 40, ("a@example.com", EU): 200,
                          ("b@example.com", US): 600, ("b@example.com", EU): 500}
        self.state = pool_state.PoolState(
            self.store, "kiro-cli", FakePicker(self.store), root=self.root,
            clock=lambda: 1000, today="2026-11-25", notifier=lambda text: None)
        settings.save({"auto_switch": True, "pick": "most"}, self.root)
        seed(self.root, list(self.remaining.items()))
        self.auto = auto_switch.AutoSwitch(
            self.state, self.read, terminal=lambda: "", crew=lambda: "",
            clock=lambda: 1000, today="2026-11-25", notifier=lambda text: None)

    def read(self):
        """两个账号的美国格都是 96%，别的格按剩余额度算成低百分比。"""
        if (self.store.email, self.store.arn) in (("a@example.com", US), ("b@example.com", US)):
            return True, "", {"used": 960, "limit": 1000, "remaining": 40,
                              "percentage": 96, "resets": "2026-12-01",
                              "plan": "KIRO PRO", "overage": "disabled"}
        rem = self.remaining.get((self.store.email, self.store.arn), 900)
        return True, "", {"used": 1000 - rem, "limit": 1000, "remaining": rem,
                          "percentage": (1000 - rem) / 10, "resets": "2026-12-01",
                          "plan": "KIRO PRO", "overage": "disabled"}

    def test_a_full_next_slot_makes_it_look_further_and_not_back(self):
        data = self.auto.check_once()
        self.assertEqual(data["status"], "switched")
        self.assertEqual((self.store.email, self.store.arn), ("b@example.com", EU),
                         "停在还有额度的那一格，不绕回出发的那格")


class SettingsPickTests(ServerCase):
    """pick 设置：默认 order，只认 order / most。"""

    def get(self, path):
        status, raw = self.request("GET", path, headers=self.signed("GET", path))
        return status, json.loads(raw)

    def test_default_is_order(self):
        _status, body = self.get("/api/settings")
        self.assertEqual(body["pick"], "order")

    def test_a_stored_random_reads_as_order(self):
        settings.save({"pick": "random"}, self.tmp)
        self.assertEqual(settings.load(self.tmp)["pick"], "order")
        _status, body = self.get("/api/settings")
        self.assertEqual(body["pick"], "order")

    def test_bad_pick_is_400_with_the_key(self):
        status, body = self.post("/api/settings", {"pick": "random"})
        self.assertEqual(status, 400)
        self.assertEqual(body["msg"], i18n.t("settings.pick_rule"))
        _status, body = self.get("/api/settings")
        self.assertEqual(body["pick"], "order")

    def test_most_is_saved_and_read_back(self):
        status, body = self.post("/api/settings", {"pick": "most"})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        _status, body = self.get("/api/settings")
        self.assertEqual(body["pick"], "most")


class PagePickTests(unittest.TestCase):
    """页面：两个单选、默认顺序、选剩余最多时换说明和顺序那行；英文整页无汉字。"""

    def test_pick_control_and_english_page(self):
        run = subprocess.run(["node", PROBE, "pick"], cwd=HERE,
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)


if __name__ == "__main__":
    unittest.main()