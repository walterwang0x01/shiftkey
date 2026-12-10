"""手动切换只在「真的什么都没变」时不记那一笔「仍然切了」。

同一份备份、存的区域就是现在的区域，才算没变；同账号的另一份备份、备份里的区域和
现在不一样、切到别的账号，都要记。查号出错也照常切换、照旧记一笔。
"""
from __future__ import annotations

import unittest
from unittest import mock

import _support
from _support import ServerCase, US_ARN, save_backup as store_backup, set_profile, whoami_text
from test_api_force_switch import busy

import i18n
import pool_state
import server


CURRENT_EMAIL = "test.user@example.com"


class UseRecordTests(ServerCase):
    def setUp(self):
        super().setUp()
        set_profile(self.db, US_ARN)
        self.cli_map = {}

    def save(self, name, token, email, arn=US_ARN):
        """存一份带指定令牌的备份，装好按令牌回 whoami 的假 kiro-cli。"""
        text = whoami_text(email, arn)
        store_backup(self.store, self.db, name, token, text)
        self.cli_map[token] = text
        self.store.cli_runner = _support.cli_from_db(self.db, self.cli_map)

    def patch(self, value):
        """让 Crew 的运行检查固定回这一份结果。"""
        patcher = mock.patch.object(server, "RUNNING_CHECK", return_value=value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def log_text(self):
        return [entry["text"] for entry in pool_state.load(self.tmp)["log"]]

    def recorded(self, count=2):
        """「最近记录」里有没有那一笔强切说明。"""
        return i18n.t("server.forced_manual", count=count) in "\n".join(self.log_text())

    def test_same_backup_same_region_is_not_recorded(self):
        self.save("acct", "TOKEN-A", CURRENT_EMAIL)
        self.patch(busy())
        status, body = self.post("/api/use", {"name": "acct", "force": True})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        self.assertFalse(self.recorded(), "真没变，不该记")

    def test_same_backup_with_another_region_is_recorded(self):
        self.save("acct", "TOKEN-A", CURRENT_EMAIL)
        set_profile(self.db, "arn:aws:codewhisperer:eu-central-1:123456789012:profile/OTHER1")
        self.patch(busy())
        status, body = self.post("/api/use", {"name": "acct", "force": True})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        self.assertTrue(self.recorded(), "区域会变，要记一笔")

    def test_another_backup_of_the_same_account_in_the_same_region_is_not_recorded(self):
        self.save("acct", "TOKEN-A", CURRENT_EMAIL)
        self.save("acct2", "TOKEN-C", CURRENT_EMAIL)
        self.patch(busy())
        status, body = self.post("/api/use", {"name": "acct2", "force": True})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        self.assertFalse(self.recorded(), "同一区域、同一账号，切了也不变")

    def test_another_backup_of_the_same_account_with_another_region_is_recorded(self):
        self.save("acct", "TOKEN-A", CURRENT_EMAIL)
        eu = "arn:aws:codewhisperer:eu-central-1:123456789012:profile/OTHER2"
        set_profile(self.db, eu)
        self.save("acct2", "TOKEN-C", CURRENT_EMAIL, eu)
        set_profile(self.db, US_ARN)
        self.patch(busy())
        status, body = self.post("/api/use", {"name": "acct2", "force": True})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        self.assertTrue(self.recorded(), "那份备份存的是另一个区域，要记一笔")

    def test_both_regions_empty_counts_as_a_change(self):
        """两边都没记区域（都是空串）不能当成没变：switch_changes_nothing 要返回 False。

        走 /api/use 时，没区域的备份会被 use_account 挡下（不切、也不记），所以这里
        直接问那个判断函数，钉住「要记一笔」的决定。
        """
        set_profile(self.db, "")
        self.store.save_account("acct", whoami_text(CURRENT_EMAIL))
        self.assertEqual(self.store.backup_profile("acct")["arn"], "")
        self.assertEqual(self.store.current_profile()["arn"], "")
        acc = [a for a in self.store.list_accounts()["accounts"] if a["name"] == "acct"][0]
        self.assertTrue(acc["same_login"], "同一个账号，只差区域")
        self.assertFalse(server.switch_changes_nothing("acct"), "两边都没区域，不能算没变")

    def test_switching_to_another_account_is_recorded(self):
        self.save("acct", "TOKEN-A", CURRENT_EMAIL)
        self.save("other", "TOKEN-B", "other@example.com")
        self.patch(busy())
        status, body = self.post("/api/use", {"name": "other", "force": True})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        self.assertTrue(self.recorded(), "换了账号，要记一笔")

    def test_a_failing_account_list_still_switches(self):
        self.save("acct", "TOKEN-A", CURRENT_EMAIL)
        self.save("other", "TOKEN-B", "other@example.com")
        set_profile(self.db, US_ARN)
        self.patch({"busy": False, "kind": "", "reason": "", "sessions": [],
                    "running": 0, "chats": 0})
        with mock.patch.object(self.store, "list_accounts", side_effect=RuntimeError("坏了")):
            status, body = self.post("/api/use", {"name": "other"})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        self.assertEqual(self.store.last_switch().get("name"), "other", "切换照常进行")

    def test_a_failing_account_list_while_busy_still_switches_and_records(self):
        self.save("acct", "TOKEN-A", CURRENT_EMAIL)
        self.save("other", "TOKEN-B", "other@example.com")
        self.patch(busy())
        with mock.patch.object(self.store, "list_accounts", side_effect=RuntimeError("坏了")):
            status, body = self.post("/api/use", {"name": "other", "force": True})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        self.assertTrue(self.recorded(), "查号出错就照旧记一笔")


if __name__ == "__main__":
    unittest.main()
