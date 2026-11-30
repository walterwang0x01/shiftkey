"""超额费用估算、每 10 美元重复提醒和旧状态兼容；全部使用临时目录。"""
from __future__ import annotations

import shutil
import tempfile
import unittest

import _support

import auto_switch

A = "test.user@example.com"
US = "arn:aws:codewhisperer:us-east-1:123456789012:profile/AAAA"
EU = "arn:aws:codewhisperer:eu-central-1:123456789012:profile/BBBB"
RESETS = "2027-02-01"


class Store:
    """一个账号、两个区域的最小假账号列表。"""

    def list_accounts(self):
        return {"accounts": [{"name": "a", "email": A, "current": False,
                              "duplicate_of": "", "no_region": False}]}

    def current_for_display(self):
        return {"email": A}

    def current_profile(self):
        return {"arn": US}

    def backup_profile(self, name):
        return {"arn": US}


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kirofather-overage-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.notes = []
        self.auto = auto_switch.AutoSwitch(
            Store(), "kiro-cli", None, None, busy=lambda: "", root=self.tmp,
            clock=lambda: 1_800_000_000, today="2027-01-10", notifier=self.notes.append)

    def pool(self, cells, resets=RESETS):
        """cells: {arn: (已用, 上限)}，按账号池刷新路径写入额度与提醒状态。"""
        result = {"email": A, "profiles": [US, EU], "readings": {}, "errors": {}}
        for arn, (used, limit) in cells.items():
            over = max(0.0, used - limit)
            result["readings"][arn] = {"used": used, "limit": limit, "remaining": max(0.0, limit - used),
                                       "percentage": round(used / limit * 100, 2), "resets": resets,
                                       "plan": "KIRO PRO", "overage": "enabled", "overage_used": over}
        return self.auto.record_pool([result])

    def test_amount_and_price_cover_normal_error_and_boundary_cases(self):
        good = {"used": 10153.01, "limit": 10000, "overage": "enabled", "overage_used": 153.01}
        self.assertAlmostEqual(auto_switch.overage_amount(good), 153.01)
        self.assertAlmostEqual(auto_switch.overage_cost(good), 6.1204)
        self.assertEqual(auto_switch.overage_cost({"used": 101, "limit": 100, "overage": "disabled"}), 0)
        self.assertEqual(auto_switch.overage_cost({"used": "bad", "limit": 100, "overage": "enabled"}), 0)
        self.assertEqual(auto_switch.overage_cost({"used": 100, "limit": 100, "overage": "enabled"}), 0)

    def test_alert_text_includes_amount_price_and_disclaimer(self):
        self.pool({US: (10153.01, 10000)})
        self.assertIn("超额约 $6.12", self.notes[0])
        self.assertIn("估算，以账单为准", self.notes[0])

    def test_reminds_at_six_ten_twenty_dollars(self):
        self.pool({US: (10153.01, 10000)})
        self.pool({US: (10250, 10000)})
        self.pool({US: (10500, 10000)})
        self.pool({US: (10600, 10000)})
        self.assertEqual(len(self.notes), 3)
        self.assertIn("$6.12", self.notes[0])
        self.assertIn("$10.00", self.notes[1])
        self.assertIn("$20.00", self.notes[2])

    def test_legacy_alert_without_step_does_not_duplicate(self):
        key = auto_switch.slot_key(A, US)
        data = auto_switch._blank()
        data["alerts"][key] = {"resets": RESETS, "level": auto_switch.OVER}
        auto_switch.save(data, self.tmp)
        self.pool({US: (10153.01, 10000)})
        self.assertEqual(self.notes, [])
        self.assertEqual(auto_switch.load(self.tmp)["alerts"][key]["overage_step"], 0)

    def test_new_period_can_alert_again(self):
        self.pool({US: (10153.01, 10000)}, resets="2027-02-01")
        self.pool({US: (10153.01, 10000)}, resets="2027-03-01")
        self.assertEqual(len(self.notes), 2)

    def test_view_sums_current_overage_cells(self):
        self.pool({US: (10153.01, 10000), EU: (10250, 10000)})
        view = self.auto.view()
        self.assertEqual(view["overage_total"], 16.12)
        cells = {s["arn"]: s for s in view["slots"]}
        self.assertEqual(cells[US]["overage_cost"], 6.12)
        self.assertEqual(cells[EU]["overage_cost"], 10.0)


if __name__ == "__main__":
    unittest.main()
