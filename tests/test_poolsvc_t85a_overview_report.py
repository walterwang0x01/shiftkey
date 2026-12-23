"""总览、报告、告警说明的几处口径和文案：两个用量数并排、超额是哪个号、告警对象、统计卡等高、停借线真实规则。"""
import json
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_web_src as W_SRC
from test_poolsvc_web_overview import WebBase


class UsageTwoNumbersTest(WebBase):
    def setUp(self):
        from poolsvc import routes_web_b
        super().setUp()
        routes_web_b.register(self.app)

    def test_overview_has_snapshot_and_reported_side_by_side(self):
        now = self.clock.now()
        self.add_account("a1", used=100)
        self.conn.execute("INSERT INTO usage(report_id, period_start, period_end, person_id, device_id, account_id, credit) VALUES ('r1',?,?,?,?,?,?)", (now - 20, now - 10, "pa", "dev-pa", "a1", 12.5))
        d = self.get_json("/api/v1/web/overview")
        self.assertEqual(d["month_usage_total"], 12.5)
        self.assertIn("month_usage_snapshot", d)     # 没有快照时是 None，页面改用设备上报

    def test_reports_say_which_source_and_keep_the_device_sum(self):
        now = self.clock.now()
        self.add_account("a1", used=100)
        self.conn.execute("INSERT INTO usage(report_id, period_start, period_end, person_id, device_id, account_id, credit) VALUES ('r1',?,?,?,?,?,?)", (now - 20, now - 10, "pa", "dev-pa", "a1", 7.0))
        d = self.get_json("/api/v1/web/reports")
        self.assertEqual((d["pool_usage_total"], d.get("pool_usage_reported"), d.get("pool_usage_source")), (7.0, 7.0, "reported"))

    def test_page_shows_caption_on_both_pages(self):
        ov, rp = W_SRC.page("Overview"), W_SRC.page("Reports")
        self.assertIn("usageCaption(", ov)
        self.assertIn("month_usage_snapshot", ov)
        self.assertIn("usageCaption(d.pool_usage_source", rp)
        self.assertIn("overview-usage-note", ov)


class OverageWhoTest(WebBase):
    def test_region_row_names_the_account_with_overage(self):
        self.add_account("a1", used=15110.0, limit=10000.0, overage=5110.0)
        self.add_account("a2", used=10.0)
        self.conn.execute("UPDATE accounts SET alias='bob@example.test' WHERE id='a1'")
        regions = self.get_json("/api/v1/web/overview")["regions"]
        slots = [s for r in regions for s in r["overage_slots"]]
        self.assertEqual(slots, [{"alias": "bob", "overage": 5110.0}])
        self.assertNotIn("@", json.dumps(regions))

    def test_page_uses_it(self):
        self.assertIn("overageText(x.overage_slots", W_SRC.page("Overview"))


class AlertTargetTest(WebBase):
    def test_removed_account_keeps_name_and_is_flagged(self):
        from poolsvc import db
        self.add_account("a7", used=1)
        db.wipe_account_token(self.conn, "a7", now=self.clock.now())
        self.conn.execute("INSERT INTO alerts(type,target,created_at,handled) VALUES('token_invalid','a7',?,0)", (self.clock.now(),))
        a = self.get_json("/api/v1/web/overview")["open_alerts"][0]
        self.assertEqual((a["target_name"], a.get("target_removed")), ("别名a7", True))

    def test_live_account_has_no_removed_flag(self):
        self.add_account("a8", used=10000)
        self.conn.execute("INSERT INTO alerts(type,target,created_at,handled) VALUES('account_stopped','a8',?,0)", (self.clock.now(),))
        self.assertNotIn("target_removed", self.get_json("/api/v1/web/overview")["open_alerts"][0])


class PageTextTest(unittest.TestCase):
    def test_five_first_row_cards_all_have_a_sub_line_so_heights_match(self):
        src = W_SRC.page("Overview")
        for tid in ("available", "stopped", "relogin", "devices", "usage"):
            line = [l for l in src.splitlines() if 'testid="overview-%s"' % tid in l]
            self.assertEqual(len(line), 1, tid)
            self.assertIn(" sub={", line[0], tid)

    def test_tour_links_name_the_page_in_english(self):
        src = W_SRC.page("Overview")
        self.assertIn("tourLinkText(to, lang)", src)
        self.assertNotIn("'Open')", src)

    def test_alert_help_reads_pool_default_not_a_fixed_number(self):
        src = W_SRC.page("AlertHelp")
        self.assertIn("accountStoppedText(c, x.pd, x.isSet, x.lang)", src)
        self.assertIn("/api/v1/admin/device-settings", src)
        self.assertNotIn("达到停借线 ${c.pool_stop_at}", src)


if __name__ == "__main__":
    unittest.main()
