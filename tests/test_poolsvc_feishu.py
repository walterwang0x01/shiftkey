"""poolsvc.feishu_client 测试：只用 HTTP 替身，不连真飞书。"""
from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import _support  # noqa: E402,F401  进程级防护：不碰真钥匙串和真设置
from poolsvc.feishu_client import FeishuClient, FeishuError  # noqa: E402


class FakeFeishu:
    """按路径返回预设内容的 HTTP 替身，记录每次调用。"""

    def __init__(self):
        self.calls = []
        self.users = {}      # open_id -> status dict
        self.chats = {}      # chat_id -> [成员 open_id ...]
        self.page_size = 2
        self.fail = None     # None 或 异常实例 或 (状态码, body)

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, dict(headers), body))
        if isinstance(self.fail, Exception):
            raise self.fail
        if self.fail is not None:
            return self.fail
        path = url.split("feishu.cn", 1)[1]
        if path.startswith("/open-apis/auth/v3/tenant_access_token/internal"):
            return 200, {"code": 0, "tenant_access_token": "t-1", "expire": 7200}
        if path.startswith("/open-apis/authen/v2/oauth/token"):
            if body.get("code") == "good":
                return 200, {"code": 0, "access_token": "u-1"}
            return 400, {"code": 20003, "error": "invalid_grant"}
        if path.startswith("/open-apis/authen/v1/user_info"):
            if headers.get("Authorization") == "Bearer u-1":
                return 200, {"code": 0, "data": {"open_id": "ou_a", "name": "甲", "union_id": "on_a"}}
            return 401, {"code": 99991668}
        if path.startswith("/open-apis/contact/v3/users/"):
            oid = path.split("?")[0].rsplit("/", 1)[1]
            if oid not in self.users:
                return 200, {"code": 41050}
            return 200, {"code": 0, "data": {"user": {"name": "n-" + oid, "status": self.users[oid]}}}
        if path.startswith("/open-apis/im/v1/chats/"):
            chat = path.split("/chats/")[1].split("/")[0]
            if chat not in self.chats:
                return 200, {"code": 232006}
            q = dict(p.split("=") for p in path.split("?")[1].split("&"))
            start = int(q.get("page_token") or 0)
            ids = self.chats[chat]
            items = [{"member_id": i} for i in ids[start:start + self.page_size]]
            more = start + self.page_size < len(ids)
            d = {"items": items, "has_more": more}
            if more:
                d["page_token"] = str(start + self.page_size)
            return 200, {"code": 0, "data": d}
        return 404, {}


def make(fake=None):
    fake = fake or FakeFeishu()
    return FeishuClient("app", "secret", "https://pool/cb", http=fake), fake


class LoginTest(unittest.TestCase):
    def test_login_with_code_returns_identity(self):
        c, _ = make()
        self.assertEqual(c.login_with_code("good"),
                         {"open_id": "ou_a", "name": "甲", "union_id": "on_a"})

    def test_bad_code_raises(self):
        c, _ = make()
        with self.assertRaises(FeishuError):
            c.login_with_code("bad")


class UserStatusTest(unittest.TestCase):
    def test_active_user_not_disabled(self):
        c, f = make()
        f.users["ou_a"] = {"is_activated": True}
        self.assertFalse(c.is_user_disabled("ou_a"))
        self.assertEqual(c.get_user("ou_a")["name"], "n-ou_a")

    def test_frozen_resigned_exited_are_disabled(self):
        for flag in ("is_frozen", "is_resigned", "is_exited"):
            c, f = make()
            f.users["ou_a"] = {"is_activated": True, flag: True}
            self.assertTrue(c.is_user_disabled("ou_a"), flag)

    def test_feishu_error_is_not_disabled(self):
        """飞书出错必须抛错，不能当成「停用」。"""
        errors = [
            TimeoutError("slow"),
            ConnectionError("down"),
            (500, {}),
            (200, {"code": 99991400}),
        ]
        for err in errors:
            c, f = make()
            f.users["ou_a"] = {"is_frozen": True}
            f.fail = err
            with self.assertRaises(FeishuError, msg=repr(err)):
                c.is_user_disabled("ou_a")

    def test_user_not_found_raises(self):
        c, _ = make()
        with self.assertRaises(FeishuError):
            c.is_user_disabled("ou_none")

    def test_missing_status_raises(self):
        c, f = make()
        f.users["ou_a"] = None
        with self.assertRaises(FeishuError):
            c.is_user_disabled("ou_a")


class ChatMembersTest(unittest.TestCase):
    def test_pages_are_merged(self):
        c, f = make()
        f.chats["g1"] = ["a", "b", "c", "d", "e"]
        self.assertEqual(c.list_chat_members("g1"), {"a", "b", "c", "d", "e"})

    def test_error_on_later_page_raises_not_partial(self):
        c, f = make()
        f.chats["g1"] = ["a", "b", "c", "d"]
        orig = f.__call__
        n = {"i": 0}

        def flaky(method, url, headers, body):
            if "/members" in url:
                n["i"] += 1
                if n["i"] == 2:
                    return 500, {}
            return orig(method, url, headers, body)
        c._http = flaky
        with self.assertRaises(FeishuError):
            c.list_chat_members("g1")

    def test_unknown_chat_raises(self):
        c, _ = make()
        with self.assertRaises(FeishuError):
            c.list_chat_members("nope")

    def test_tenant_token_reused(self):
        c, f = make()
        f.chats["g1"] = ["a"]
        c.list_chat_members("g1")
        c.list_chat_members("g1")
        n = [x for x in f.calls if "tenant_access_token" in x[1]]
        self.assertEqual(len(n), 1)

    def test_secret_not_in_member_calls(self):
        c, f = make()
        f.chats["g1"] = ["a"]
        c.list_chat_members("g1")
        for _, url, _, _ in f.calls:
            self.assertNotIn("secret", url)


if __name__ == "__main__":
    unittest.main()
