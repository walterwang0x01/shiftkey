"""T106 报告页简化：只改排版和文字。数据、接口、筛选、排序、分页一个不少；新排版的关键部件都在。"""
from __future__ import annotations

import re
import unittest

import _support  # noqa: F401  整进程防护

import _poolsvc_web_src as W_SRC


class ReportsLayoutTest(unittest.TestCase):
    def setUp(self):
        self.src = W_SRC.page("Reports")

    def test_old_testids_kept(self):
        for tid in ("reports-month-input", "reports-total", "reports-stop-count", "reports-daily", "reports-daily-account", "reports-daily-person",
                    "reports-daily-start", "reports-compare", "reports-compare-this", "reports-compare-prev", "reports-compare-pct", "reports-compare-since",
                    "reports-forecast", "reports-forecast-total", "reports-forecast-remaining", "reports-forecast-verdict",
                    "reports-per-person", "reports-per-account", "reports-per-device", "reports-recon", "reports-recon-zero", "reports-review", "reports-empty"):
            self.assertIn("'" + tid + "'", self.src.replace('"', "'"), tid)
        self.assertIn("'reports-device-' + r.device_id", self.src)

    def test_new_layout_testids(self):
        for tid in ("reports-head", "reports-head-line", "reports-cards", "reports-people-count", "reports-idle-count", "reports-idle-pop",
                    "reports-daily-help", "reports-who", "reports-who-empty", "reports-admin"):
            self.assertIn("'" + tid + "'", self.src.replace('"', "'"), tid)

    def test_who_card_has_three_tabs_and_empty_sentence_instead_of_empty_tables(self):
        self.assertIn("<Tabs", self.src)
        self.assertEqual(len(re.findall(r"key: '(person|account|device)'", self.src)), 3)
        self.assertIn("noReport(d)", self.src)
        self.assertIn("W.noReport", self.src)             # 一句话来自 reportWords，不在页面里另写一份

    def test_admin_fold_is_collapsed_by_default(self):
        self.assertIn("<Collapse", self.src)
        self.assertNotIn("defaultActiveKey", self.src)

    def test_page_uses_layout_helpers_and_keeps_data_calls(self):
        self.assertIn("from '../lib/reportLayout.js'", self.src)
        self.assertIn("capacityHead(", self.src)
        self.assertIn("'/api/v1/web/reports?month='", self.src)
        self.assertIn("/api/v1/web/reports/trend?month=", self.src)
        for k in ("per_person", "per_account", "per_device", "recon", "review_list", "stop_count", "pool_usage_total", "pool_usage_reported"):
            self.assertIn(k, self.src, k)
        self.assertIn("sorter", self.src)
        self.assertIn("pagination", self.src)

    def test_old_names_are_gone_from_the_page(self):
        for old in ("每号差额", "闲置复核名单", "闲置待复核", "停借次数", "Reconciliation gap", "Idle accounts to review", "Idle to review", "Stop events", "title: t('差额'", "title: t('差额', 'Gap')"):
            self.assertNotIn(old, self.src, old)

    def test_dark_and_narrow_screens_use_theme_tokens_not_fixed_colors(self):
        self.assertIn("theme.useToken", self.src)
        self.assertIn("colorWarningBg", self.src)
        self.assertNotRegex(self.src, r"background:\s*'#(fff|ffffff|fffbe6)'", "亮色写死的底色在暗色下看不清")
        self.assertIn("xs={24}", self.src)                # 窄屏每块占满一行


if __name__ == "__main__":
    unittest.main()
