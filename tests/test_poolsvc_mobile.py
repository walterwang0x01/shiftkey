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
        self.assertIn('scroll={wide ? { x: 760 } : undefined}', people)      # 横向滚动只在 >= 1024 宽时给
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


def _media_block(css, head):
    m = re.search(re.escape(head) + r" \{\n(.*?)\n\}", css, re.S)
    return m.group(1) if m else None


class TabletCardRuleTest(unittest.TestCase):
    """576–1023 那段和 <=575 那段共用一份选择器（只把 .ant-table-wrapper 换成 .ant-table-wrapper.tablet-card）；
    1023 那段只对 .tablet-card 的表；人员表的横向滚动只在 >= 1024 宽时给（matchMedia）。"""

    def setUp(self):
        self.css = W.src("base.css")
        self.phone = _media_block(self.css, "@media (max-width: 575px)")
        self.tablet = _media_block(self.css, "@media (min-width: 576px) and (max-width: 1023px)")
        self.assertIsNotNone(self.phone)
        self.assertIsNotNone(self.tablet)

    def selectors(self, block):
        return [sel.strip() for rule in block.split("}") if "{" in rule for sel in rule.split("{")[0].split(",")]

    def test_tablet_rules_only_target_tablet_card_wrappers(self):
        sels = self.selectors(self.tablet)
        self.assertTrue(sels)
        for sel in sels:
            self.assertTrue(sel.startswith(".ant-table-wrapper.tablet-card "), sel)

    def test_tablet_and_phone_share_one_selector_list(self):
        self.assertEqual(self.tablet.replace(".ant-table-wrapper.tablet-card", ".ant-table-wrapper"), self.phone)
        for sel in self.selectors(self.phone):
            self.assertTrue(sel.startswith(".ant-table-wrapper "), sel)        # <=575 对所有表

    def test_people_scroll_only_when_wide(self):
        people = W.page("People")
        self.assertIn("const wide = useMinWidth(1024);", people)
        hook = W.src("useMinWidth.js")
        self.assertIn("window.matchMedia(`(min-width: ${px}px)`)", hook)
        self.assertIn("addEventListener('change'", hook)


if __name__ == "__main__":
    unittest.main()
