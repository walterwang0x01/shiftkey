"""poolsvc.roles 测试：用 HTTP 替身，不连真飞书。"""
from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import _support  # noqa: E402,F401  进程级防护：不碰真钥匙串和真设置
from poolsvc import roles  # noqa: E402
from poolsvc.feishu_client import FeishuError  # noqa: E402
from test_poolsvc_feishu import make  # noqa: E402


class RolesTest(unittest.TestCase):
    def setUp(self):
        self.c, self.f = make()
        self.f.chats["adm"] = ["ou_admin", "ou_both"]
        self.f.chats["view"] = ["ou_view", "ou_both"]

    def role(self, oid):
        return roles.get_role(self.c, oid, "adm", "view")

    def test_three_roles(self):
        self.assertEqual(self.role("ou_admin"), "admin")
        self.assertEqual(self.role("ou_view"), "viewer")
        self.assertEqual(self.role("ou_x"), "normal")

    def test_in_both_groups_is_admin(self):
        self.assertEqual(self.role("ou_both"), "admin")

    def test_role_follows_group_change(self):
        self.assertEqual(self.role("ou_view"), "viewer")
        self.f.chats["view"].remove("ou_view")
        self.f.chats["adm"].append("ou_view")
        self.assertEqual(self.role("ou_view"), "admin")
        self.f.chats["adm"].remove("ou_view")
        self.assertEqual(self.role("ou_view"), "normal")

    def test_feishu_error_raises_not_normal(self):
        self.f.fail = TimeoutError("slow")
        with self.assertRaises(FeishuError):
            self.role("ou_admin")

    def test_one_group_failing_raises(self):
        del self.f.chats["view"]
        with self.assertRaises(FeishuError):
            self.role("ou_admin")

    def test_all_roles(self):
        self.assertEqual(roles.all_roles(self.c, "adm", "view"),
                         {"ou_admin": "admin", "ou_both": "admin", "ou_view": "viewer"})


if __name__ == "__main__":
    unittest.main()
