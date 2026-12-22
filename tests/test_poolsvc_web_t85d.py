"""号池网页：账号、人员、接入、敏感参数页的接线（源码契约）。纯函数的行为在 poolsvc/web/src/lib/t85d.test.js。"""
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_web_src as W


class WiringTest(unittest.TestCase):
    def test_accounts_device_column_names_users_and_summary_color(self):
        s = W.page("Accounts")
        self.assertIn("deviceUsers(a, lang)", s)
        self.assertIn("{du.text}", s)
        self.assertIn("du.tip", s)
        self.assertIn("<Alert type={summaryType(sum)}", s)
        self.assertNotIn("台在用`", s)

    def test_accounts_takes_focus_from_people_page(self):
        s = W.page("Accounts")
        self.assertIn("takeFocus()", s)
        self.assertIn("useState(focusAlias)", s)
        self.assertIn("defaultExpandedRowKeys", s)

    def test_people_lease_tag_links_to_accounts(self):
        s = W.page("People")
        self.assertIn("setFocus(d.lease.alias); go('accounts')", s)
        self.assertIn("'people-lease-' + d.device_id", s)

    def test_people_no_device_is_grey_summary_row_not_blue_alert(self):
        s = W.page("People")
        self.assertIn("Table.Summary.Row", s)
        self.assertIn('data-testid="people-no-device"', s)
        self.assertNotIn("have no device yet", s)
        self.assertIn("personLabel(", s)

    def test_sensitive_clear_confirms_with_consequence_and_is_apart_from_save(self):
        s = W.page("Sensitive")
        self.assertIn("<Popconfirm", s)
        self.assertIn("clearConsequence(it.key, lang)", s)
        i_save, i_clear = s.index("settings-save-"), s.index("<Popconfirm")
        self.assertIn("</Space.Compact>", s[i_save:i_clear])    # 清除不在保存所在的紧挨组里
        self.assertIn("gap: 32", s)

    def test_connect_uses_labelled_copy_button(self):
        s = W.page("Connect")
        self.assertIn("<CopyBlock", s)
        self.assertNotIn("copyable", s)
        c = W.src("components/CopyBlock.jsx")
        self.assertIn("t('已复制', 'Copied')", c)
        self.assertIn("t('复制', 'Copy')", c)

    def test_overview_page_untouched_link_text(self):
        self.assertIn("t('去看看', 'Open')", W.page("Overview"))    # 总览链接由总览线改，这条线不碰


if __name__ == "__main__":
    unittest.main()
