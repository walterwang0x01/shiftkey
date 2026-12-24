"""借号写进 kiro-cli 的 Kiro 区域（profile）要跟租约区域一致。假服务、假 kiro-cli、假的区域选择器，不碰真环境。

令牌包里的 profile 是入池时那个区域；租约区域是设备借号前报的区域。两者不同时，借到后要把 profile 换成租约区域的；
那个区域没有 profile 就装不上（走换号），本机登录退回原样。"""
from __future__ import annotations

import unittest
from unittest import mock

import _support  # noqa: F401
from _support import EU_ARN, US_ARN, set_profile

import pool_agent
import profile_picker
import test_pool_agent as tpa
from test_pool_agent import ACQUIRE, EMAIL_A, RENEW1, AgentCase, lease

setUpModule = tpa.setUpModule
tearDownModule = tpa.tearDownModule


class FakePicker:
    """像 profile_picker：列出账号有的 profile，选中就写进 kiro-cli 数据库。"""

    region_of = staticmethod(profile_picker.region_of)

    def __init__(self, db, arns):
        self.db, self.arns, self.selected = db, list(arns), []

    def list_profiles(self, cli_path, **_kw):
        return True, "", [{"name": "p", "arn": a, "region": self.region_of(a), "label": "", "active": False}
                          for a in self.arns]

    def select_profile(self, cli_path, arn, **_kw):
        self.selected.append(arn)
        set_profile(self.db, arn)
        return True, ""


class RegionCase(AgentCase):
    def use_picker(self, arns):
        self.picker = FakePicker(self.db, arns)
        p = mock.patch.object(pool_agent, "_default_picker", return_value=(self.picker, "kiro-cli"))
        p.start()
        self.addCleanup(p.stop)

    def region_grant(self, region):
        body = self.grant("srcA")
        body[1]["lease"]["region"] = region
        return body

    def arn(self):
        return self.store.current_profile()["arn"]


class BorrowRegionTests(RegionCase):
    def test_lease_region_differs_from_package_profile_switches_profile(self):
        self.use_picker([US_ARN, EU_ARN])
        self.pool.responses[ACQUIRE] = self.region_grant("eu-central-1")
        self.tick()
        self.assertEqual(self.arn(), EU_ARN)
        self.assertEqual(self.picker.selected, [EU_ARN])
        name = pool_agent.load_state()["lease"]["local_name"]
        self.assertEqual(self.store.backup_profile(name)["arn"], EU_ARN)       # 备份跟着记下，以后切回来还是它
        self.assertEqual(self.store.current()["email"], EMAIL_A)

    def test_same_region_does_not_touch_the_picker(self):
        self.use_picker([US_ARN, EU_ARN])
        self.pool.responses[ACQUIRE] = self.region_grant("us-east-1")
        self.tick()
        self.assertEqual(self.arn(), US_ARN)
        self.assertEqual(self.picker.selected, [])

    def test_no_lease_region_does_not_touch_the_picker(self):
        self.use_picker([US_ARN, EU_ARN])
        self.pool.responses[ACQUIRE] = self.grant("srcA")          # 老服务端：租约里没有 region
        self.tick()
        self.assertEqual(self.arn(), US_ARN)
        self.assertEqual(self.picker.selected, [])

    def test_account_without_profile_in_lease_region_is_not_installed(self):
        self.use_picker([US_ARN])
        before = self.store.current()["email"]
        self.pool.responses[ACQUIRE] = self.region_grant("eu-central-1")
        self.tick()
        self.assertEqual(self.picker.selected, [])
        self.assertEqual(self.store.current()["email"], before)    # 登录退回借号前的样子
        self.assertEqual(self.names(), ["mine"])                       # 借来的备份删掉
        self.assertTrue(any("eu-central-1" in line for line in self.lines))
        self.assertTrue(pool_agent.load_state()["install_failed"])     # 下个周期向服务端换号

    def test_renewed_token_rewrite_keeps_lease_region_profile(self):
        self.use_picker([US_ARN, EU_ARN])
        self.pool.responses[ACQUIRE] = self.region_grant("eu-central-1")
        self.tick()
        self.assertEqual(self.arn(), EU_ARN)
        self.picker.selected.clear()
        cred = dict(self.cred["srcA"], version=2)                  # 续租带来新令牌包（里面还是入池时的 US profile）
        self.respond(RENEW1, 200, {"action": "keep", "lease": lease(), "credential": cred})
        self.tick()
        self.assertEqual(pool_agent.load_state()["lease"]["cred_version"], 2)
        self.assertEqual(self.arn(), EU_ARN)


if __name__ == "__main__":
    unittest.main()


class LateWritePicker(FakePicker):
    """select 返回成功，但 kiro-cli 的库晚一点才写；late=False 表示一直不写（真失败）。"""

    def __init__(self, db, arns, late=True):
        super().__init__(db, arns)
        self.late = late

    def select_profile(self, cli_path, arn, **_kw):
        self.selected.append(arn)
        return True, ""


class RegionRecheckTests(RegionCase):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(pool_agent, "REGION_RECHECK_SECS", 0)
        p.start()
        self.addCleanup(p.stop)

    def test_late_db_write_is_seen_by_one_recheck(self):
        self.picker = LateWritePicker(self.db, [US_ARN, EU_ARN])
        p = mock.patch.object(pool_agent, "_default_picker", return_value=(self.picker, "kiro-cli"))
        p.start()
        self.addCleanup(p.stop)
        real_sleep = pool_agent.time.sleep

        def sleep_then_write(secs):
            real_sleep(0)
            set_profile(self.db, EU_ARN)       # 等的这一下里，库才被写上

        with mock.patch.object(pool_agent.time, "sleep", side_effect=sleep_then_write):
            self.pool.responses[ACQUIRE] = self.region_grant("eu-central-1")
            self.tick()
        self.assertEqual(self.arn(), EU_ARN)
        self.assertFalse(pool_agent.load_state()["install_failed"])

    def test_db_write_slower_than_the_first_recheck_is_still_seen(self):
        self.picker = LateWritePicker(self.db, [US_ARN, EU_ARN])
        p = mock.patch.object(pool_agent, "_default_picker", return_value=(self.picker, "kiro-cli"))
        p.start()
        self.addCleanup(p.stop)
        calls = []
        step = mock.patch.object(pool_agent, "REGION_RECHECK_SECS", 0.0123)   # 只数重查的那几下，别的 sleep 不算
        step.start()
        self.addCleanup(step.stop)

        def sleep_write_on_fourth(secs):
            if secs != 0.0123:
                return
            calls.append(secs)
            if len(calls) == 4:
                set_profile(self.db, EU_ARN)       # 前三次重查都还没写上

        with mock.patch.object(pool_agent.time, "sleep", side_effect=sleep_write_on_fourth):
            self.pool.responses[ACQUIRE] = self.region_grant("eu-central-1")
            self.tick()
        self.assertEqual(len(calls), 4)             # 查到就停，不再多等
        self.assertEqual(self.arn(), EU_ARN)
        self.assertFalse(pool_agent.load_state()["install_failed"])

    def test_real_failure_still_fails_and_logs_masked_reason(self):
        self.picker = LateWritePicker(self.db, [US_ARN, EU_ARN])
        p = mock.patch.object(pool_agent, "_default_picker", return_value=(self.picker, "kiro-cli"))
        p.start()
        self.addCleanup(p.stop)
        self.pool.responses[ACQUIRE] = self.region_grant("eu-central-1")
        self.tick()
        self.assertTrue(pool_agent.load_state()["install_failed"])
        self.assertEqual(self.names(), ["mine"])
        line = next(x for x in self.lines if "read_back=" in x)
        self.assertIn("read_back=us-east-1:...", line)
        self.assertNotIn(US_ARN, line)
        self.assertNotIn(EU_ARN, line)


class UpdateBackupFailureTests(RegionCase):
    def test_update_backup_reason_reaches_the_log_masked(self):
        self.use_picker([US_ARN, EU_ARN])
        self.pool.responses[ACQUIRE] = self.region_grant("eu-central-1")
        reason = "NOT-LOGGED-IN-REASON for someone@example.org"
        with mock.patch.object(self.store, "update_backup", return_value=(False, reason)):
            self.tick()
        self.assertTrue(pool_agent.load_state()["install_failed"])
        hits = [x for x in self.lines if "NOT-LOGGED-IN-REASON" in x]
        self.assertTrue(hits, "the update_backup reason never reached the log")
        line = hits[0]
        self.assertNotIn("someone@example.org", line)
        self.assertIn("update_backup", line)
