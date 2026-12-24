"""号池网页窄屏：表格变卡片的样式和接线，暗色侧栏背景。只读源码，真浏览器的宽度检查见 t85e 截图脚本。"""
import re
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_web_src as W


class MobileShellTest(unittest.TestCase):
    def setUp(self):
        self.css = W.src("base.css")
        self.app = W.src("App.jsx")

    def test_card_rules_only_on_narrow_screens(self):
        m = re.search(r"@media \(max-width: 575px\) \{(.*)\n\}", self.css, re.S)
        self.assertIsNotNone(m, "窄屏样式块不见了")
        block = m.group(1)
        for need in (".ant-table-thead", "attr(data-label)", "tr.ant-table-row", "ant-table-cell-fix-left", "min-width: 0 !important"):
            self.assertIn(need, block)
        tablet = re.search(r"@media \(min-width: 576px\) and \(max-width: 1023px\) \{(.*?)\n\}", self.css, re.S)
        self.assertIsNotNone(tablet, "人员表的平板卡片样式块不见了")
        other = self.css.replace(block, "").replace(tablet.group(0), "")
        self.assertNotIn("attr(data-label)", other, "卡片样式不能漏到宽屏")

    def test_people_cards_on_tablet_only(self):
        people = W.page("People")
        self.assertIn('className="tablet-card"', people)
        self.assertIn('scroll={{ x: 760 }}', people)
        m = re.search(r"@media \(min-width: 576px\) and \(max-width: 1023px\) \{(.*?)\n\}", self.css, re.S)
        self.assertIsNotNone(m, "人员表的平板卡片样式块不见了")
        block = m.group(1)
        for need in (".tablet-card .ant-table-thead", "attr(data-label)", "tr.ant-table-row", "min-width: 0 !important"):
            self.assertIn(need, block)
        self.assertNotIn(".tablet-card", self.css.replace(m.group(0), ""), "平板卡片样式不能漏到桌面")

    def test_page_never_wider_than_screen(self):
        self.assertRegex(self.css, r"#root \{[^}]*max-width: 100vw")

    def test_shell_labels_cells_for_cards(self):
        self.assertIn("watchTables", self.app)
        self.assertRegex(self.app, r"useEffect\(\(\) => watchTables\(\)")
        self.assertIn("export function watchTables", W.src("lib/mobileTable.js"))

    def test_dark_sider_fills_with_page_colour(self):
        self.assertRegex(self.app, r"<Sider[^>]*>?[\s\S]{0,300}background: token\.colorBgContainer")
        self.assertIn("height: '100vh'", self.app)

    def test_topbar_short_on_phone(self):
        self.assertRegex(self.app, r"mobile \? \(lang === 'zh' \? 'EN' : '中'\)")


if __name__ == "__main__":
    unittest.main()
