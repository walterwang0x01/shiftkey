"""t96: 总览每日曲线空状态写明起点日，不再写「本月还没有用量」。只读源码；数字口径在 test_poolsvc_t85a_overview_report.py。"""
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_web_src as W


class OverviewEmptyTest(unittest.TestCase):
    def test_empty_state_uses_start_day(self):
        ov = W.src("pages/Overview.jsx")
        self.assertIn("dailyEmptyText(trend.data && trend.data.first_snapshot_day, lang)", ov)
        self.assertNotIn("{t('本月还没有用量'", ov)


if __name__ == "__main__":
    unittest.main()
