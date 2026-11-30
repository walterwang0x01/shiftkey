"""切换 Kiro 区域、备份当前、账号列表的接口。kiro-cli 的选择列表用假的代替，假的会像 kiro-cli 一样改数据库。"""
from __future__ import annotations

import json
import unittest
from unittest import mock

import _support
from _support import EU_ARN, US_ARN, ServerCase, fake_cli, set_profile, whoami_text

import server

EMAIL = "test.user@example.com"
OTHER = "other.person@example.com"
IDLE = {"busy": False, "reason": "", "sessions": []}
BUSY = {"busy": True, "reason": "1 个任务在运行", "sessions": [{"key": "a", "title": "写报告"}]}


def item(arn, active=False):
    region = arn.split(":")[3]
    label = {"us-east-1": "美国 us-east-1", "eu-central-1": "欧洲 eu-central-1"}[region]
    return {"name": "KiroProfile-" + region, "arn": arn, "region": region, "label": label, "active": active}


class FakePicker:
    def __init__(self, case):
        self.case = case
        self.listed = 0
        self.selected = []
        self.writes = True             # 像 kiro-cli 一样真的改数据库
        self.list_result = (True, "", [item(US_ARN), item(EU_ARN)])

    def list_profiles(self, cli_path, **kw):
        self.listed += 1
        return self.list_result

    def select_profile(self, cli_path, arn, **kw):
        self.selected.append(arn)
        if self.writes:
            set_profile(self.case.db, arn)
            self.case.store.cli_runner = fake_cli(whoami_text(EMAIL, arn))
        return True, ""


class RegionApiTests(ServerCase):
    def setUp(self):
        super().setUp()
        self.picker = FakePicker(self)
        patcher = mock.patch.object(server, "PROFILE_PICKER", self.picker)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.patch_running(IDLE)

    def patch_running(self, value):
        patcher = mock.patch.object(server, "RUNNING_CHECK", return_value=value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def get(self, path):
        status, raw = self.request("GET", path, headers=self.signed("GET", path))
        return status, json.loads(raw)

    # ---------- 列出区域 ----------
    def test_list_marks_the_region_in_use_from_the_database(self):
        status, body = self.get("/api/profiles")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual([p["active"] for p in body["profiles"]], [False, True])
        self.assertEqual(body["current_arn"], EU_ARN)

    def test_list_without_a_login(self):
        self.store.cli_runner = fake_cli("")
        status, body = self.get("/api/profiles")
        self.assertEqual(status, 200)
        self.assertFalse(body["ok"])
        self.assertIn("没有登录", body["msg"])
        self.assertEqual(self.picker.listed, 0)

    # ---------- 切换区域 ----------
    def test_switch_goes_through_kiro_cli_and_updates_the_backup(self):
        self.store.save_account("me")
        status, body = self.post("/api/profile", {"arn": US_ARN})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        self.assertEqual(self.picker.selected, [US_ARN])
        self.assertIn("美国 us-east-1", body["msg"])
        self.assertIn("备份「me」也已更新", body["msg"])
        self.assertIn("已切到美国 us-east-1", body["notice"])
        self.assertIn("不用重启", body["notice"])
        self.assertIn("新开的对话用这个区域", body["notice"])
        self.assertNotIn("kirocrew restart", body["notice"])
        self.assertEqual(self.store.current_profile()["arn"], US_ARN)
        self.assertEqual(self.store.backup_profile("me")["arn"], US_ARN)

    def test_switch_without_a_backup(self):
        status, body = self.post("/api/profile", {"arn": US_ARN})
        self.assertTrue(body["ok"], body)
        self.assertEqual(self.store.names(), [], "没备份过就不新建")

    def test_busy_is_409_and_nothing_runs(self):
        self.patch_running(BUSY)
        status, body = self.post("/api/profile", {"arn": US_ARN})
        self.assertEqual(status, 409)
        self.assertTrue(body["busy"])
        self.assertEqual(self.picker.selected, [])
        self.assertEqual(self.store.current_profile()["arn"], EU_ARN)

    def test_bad_arn_is_400(self):
        for bad in ("us-east-1", "", "arn:aws:s3:::bucket", EU_ARN + "; rm -rf /"):
            status, _ = self.post("/api/profile", {"arn": bad})
            self.assertEqual(status, 400, bad)
        self.assertEqual(self.picker.selected, [])

    def test_the_database_decides_not_the_keypresses(self):
        self.picker.writes = False        # 按键那一步说成功了，数据库却没变
        status, body = self.post("/api/profile", {"arn": US_ARN})
        self.assertFalse(body["ok"])
        self.assertIn("现在的区域没变", body["msg"])

    def test_switching_to_the_region_in_use_does_nothing(self):
        status, body = self.post("/api/profile", {"arn": EU_ARN})
        self.assertTrue(body["ok"])
        self.assertIn("已经是", body["msg"])
        self.assertEqual(self.picker.selected, [])

    # ---------- 备份当前 / 更新备份 ----------
    def test_backup_current_updates_the_same_accounts_backup(self):
        self.store.save_account("walter", whoami_text(EMAIL, EU_ARN))
        set_profile(self.db, US_ARN)
        self.store.cli_runner = fake_cli(whoami_text(EMAIL, US_ARN))
        status, body = self.post("/api/save", {})
        self.assertTrue(body["ok"], body)
        self.assertEqual(body["name"], "walter")
        self.assertEqual(self.store.names(), ["walter"])

    def test_update_of_another_accounts_backup_is_refused(self):
        self.store.save_account("other", whoami_text(OTHER, EU_ARN))
        status, body = self.post("/api/save", {"name": "other"})
        self.assertFalse(body["ok"])
        self.assertIn("另一个账号", body["msg"])

    # ---------- 列表 ----------
    def test_list_shows_kiro_regions_and_whether_the_switch_took(self):
        self.store.save_account("me")
        self.store.use_account("me")
        status, body = self.get("/api/list")
        self.assertEqual(status, 200)
        self.assertEqual(body["accounts"][0]["kiro_label"], "欧洲 eu-central-1")
        self.assertEqual(body["current_kiro_label"], "欧洲 eu-central-1")
        self.assertEqual(body["switch_state"], "ok")


if __name__ == "__main__":
    unittest.main()
