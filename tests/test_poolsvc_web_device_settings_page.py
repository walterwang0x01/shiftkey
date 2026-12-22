"""自动切换设置页：下发列显示固定线、状态列带设备上次确认时间、不一致标黄、设备名和负责人列宽。"""
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_web_src as W_SRC
import test_poolsvc_device_settings as T


class DeviceSettingsPageSource(unittest.TestCase):
    def setUp(self):
        self.page = W_SRC.page("DeviceSettings")
        self.comp = W_SRC.src("components/DeviceSettings.jsx")

    def test_sent_and_reported_columns_show_fixed_line_even_when_empty(self):
        self.assertEqual(self.page.count("showFixed"), 2)
        self.assertIn("固定线 无", self.comp)
        self.assertIn("Fixed: none", self.comp)

    def test_status_column_has_last_confirmed_time_both_languages(self):
        self.assertIn("devset-confirmed-", self.page)
        self.assertIn("设备上次确认：", self.page)
        self.assertIn("Device last confirmed: ", self.page)
        self.assertIn("设备还没确认过", self.page)
        self.assertIn("Device has not confirmed yet", self.page)
        self.assertIn("confirmedAt(x)", self.page)

    def test_mismatch_is_flagged_yellow_in_both_cells_and_status(self):
        self.assertIn("devset-diff-", self.page)
        self.assertIn("和设备上报不一致", self.page)
        self.assertIn("Differs from device", self.page)
        self.assertEqual(self.page.count("differs(x) ? YELLOW"), 2)

    def test_name_and_owner_column_widths(self):
        self.assertIn("width: 200, ellipsis: { showTitle: false }", self.page)
        self.assertIn("width: 96", self.page)
        self.assertIn("whiteSpace: 'nowrap'", self.page)
        self.assertIn("title={v + ' (' + x.os + ')'}", self.page)

    def test_fixed_line_warning_from_previous_line_kept(self):
        self.assertIn("fixedLineWarning", self.comp)
        self.assertIn("fixed-line-warn-tag", self.comp)
        self.assertIn("fixed-line-warn", self.comp)

    def test_shared_ui_files_untouched_by_this_page(self):
        self.assertNotIn("devset", W_SRC.src("ui.jsx"))


class DeviceSettingsConfirmedField(T.SettingsCase):
    def test_item_carries_last_confirmed_time_and_both_sides(self):
        lid = self.borrow("a")
        self.call("PUT", "/api/v1/admin/devices/dev-a/settings", T.OWN, who="pa")
        item = self.call("GET", "/api/v1/admin/device-settings", who="pv")[1]["items"]
        item = next(i for i in item if i["device_id"] == "dev-a")
        self.assertIsNone(item["reported_at"])           # 设备还没报过
        self.renew("a", lid, device_settings=dict(T.DEFAULT))
        item = next(i for i in self.call("GET", "/api/v1/admin/device-settings", who="pv")[1]["items"] if i["device_id"] == "dev-a")
        self.assertIsNotNone(item["reported_at"])
        self.assertEqual(item["reported"], T.DEFAULT)
        self.assertEqual(item["settings"]["amount"], 8000)   # 下发 8000，设备报空：页面据此标黄


if __name__ == "__main__":
    unittest.main()
