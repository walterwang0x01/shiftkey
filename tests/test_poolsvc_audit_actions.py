"""审计页「动作」列的中文说明：代码里每个写审计的动作都要在 lib/auditActions.js 里有一条。
动作名从 poolsvc/*.py 的语法树里取：audit.write 的第 3 个参数，以及把动作名传给 _lease_audit、_decide 的地方，
再加 login_limit.LOGIN_LOCKED。新增动作忘了写说明，这里就会红。
"""
import ast
import glob
import os
import re
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
import _poolsvc_web_src as W_SRC

POOLSVC = os.path.join(S.ROOT, "poolsvc")


def code_actions() -> set:
    found = set()
    for path in glob.glob(os.path.join(POOLSVC, "*.py")):
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        for n in ast.walk(tree):
            if not isinstance(n, ast.Call):
                continue
            f_ = n.func
            if isinstance(f_, ast.Attribute) and f_.attr == "write" and isinstance(f_.value, ast.Name) \
                    and f_.value.id == "audit":
                idx = 2
            elif isinstance(f_, ast.Name) and f_.id == "_lease_audit":
                idx = 2
            elif isinstance(f_, ast.Name) and f_.id == "_decide":
                idx = 2
            else:
                continue
            if len(n.args) > idx and isinstance(n.args[idx], ast.Constant) and isinstance(n.args[idx].value, str):
                found.add(n.args[idx].value)
    from poolsvc import login_limit
    found.add(login_limit.LOGIN_LOCKED)
    return found


def mapped() -> dict:
    src = W_SRC.src("lib/auditActions.js")
    body = src[src.index("ACTION_ZH = {"):src.index("};")]
    return dict(re.findall(r"^\s*([a-z_]+): '([^']+)',?$", body, re.M))


class AuditActionTextTest(unittest.TestCase):
    def test_scan_finds_the_known_actions(self):         # 防止扫描本身失灵（扫到 0 个也算失败）
        acts = code_actions()
        for a in ("account_read_quota", "account_remove", "lease_acquire", "lease_switch", "lease_release",
                  "lease_expire", "server_approve", "login_locked"):
            self.assertIn(a, acts)
        self.assertGreater(len(acts), 40)

    def test_every_written_action_has_a_chinese_text(self):
        missing = sorted(code_actions() - set(mapped()))
        self.assertEqual(missing, [], "这些审计动作还没有中文说明（写进 lib/auditActions.js）：%s" % missing)

    def test_no_stale_entries(self):
        stale = sorted(set(mapped()) - code_actions())
        self.assertEqual(stale, [], "说明表里有代码里已经没有的动作：%s" % stale)

    def test_audit_page_uses_text_and_keeps_original_in_tooltip(self):
        s = W_SRC.page("Audit")
        self.assertIn("actionText(v, lang)", s)
        self.assertIn("actionTip(v, lang)", s)
        self.assertIn("dataIndex: 'action'", s)
        self.assertIn("p.set('action', action)", s)      # 下拉的值是原名，筛选按原名
        self.assertIn("{ value: a, label: actionText(a, lang) }", s)   # 下拉里显示中文名


if __name__ == "__main__":
    unittest.main()
