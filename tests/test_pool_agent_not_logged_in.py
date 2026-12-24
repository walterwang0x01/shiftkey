"""第 15 条：借号最终失败且本机没有登录时，多说一句「借号失败，当前未登录」；中途换号成功、或本来有登录时不说。"""
from __future__ import annotations

import subprocess
import unittest

import _support  # noqa: F401
from _support import EU_ARN, US_ARN

import i18n
import pool_agent
import test_pool_agent as tpa
from test_pool_agent import ACQUIRE, SWITCH1
from test_pool_agent_region import RegionCase

setUpModule = tpa.setUpModule
tearDownModule = tpa.tearDownModule


class NotLoggedInTests(RegionCase):
    def text(self):
        return i18n.t("pool.agent_not_logged_in", time="")

    def said(self):
        marker = self.text().replace("[] ", "")
        return [ln for ln in self.lines if marker in ln]

    def log_out(self):
        """本机退成未登录：kiro-cli 登录表清空（借号前没登录）。"""
        subprocess.run(["sqlite3", self.db, "DELETE FROM auth_kv;"], check=True)

    def test_text_is_in_both_languages(self):
        from i18n_pool_agent_en import EN
        from i18n_pool_agent_zh import ZH
        self.assertEqual(ZH["pool.agent_not_logged_in"], "[{time}] 借号失败，当前未登录")
        self.assertEqual(EN["pool.agent_not_logged_in"], "[{time}] Borrowing failed; this machine is currently not logged in")

    def test_final_failure_without_login_says_it_once(self):
        self.use_picker([US_ARN])                                   # 没有租约区域（欧区）的配置：装不上
        self.log_out()
        self.pool.responses[ACQUIRE] = self.region_grant("eu-central-1")
        self.err(SWITCH1, 409, "no_available_account")
        self.tick()
        self.assertEqual(len(self.said()), 1, self.lines)

    def test_failure_then_successful_switch_does_not_say_it(self):
        self.use_picker([US_ARN])
        self.log_out()
        self.pool.responses[ACQUIRE] = self.region_grant("eu-central-1")
        self.pool.responses[SWITCH1] = self.grant("srcB", lease_id="L2")          # 换来的号在美区，装得上
        body = self.pool.responses[SWITCH1][1]
        body["lease"]["region"] = "us-east-1"
        self.tick()
        self.assertTrue(pool_agent.load_state()["lease"]["local_name"])
        self.assertEqual(self.said(), [])

    def test_final_failure_with_login_before_borrowing_does_not_say_it(self):
        self.use_picker([US_ARN])
        self.pool.responses[ACQUIRE] = self.region_grant("eu-central-1")
        self.err(SWITCH1, 409, "no_available_account")
        self.tick()
        self.assertTrue(any("eu-central-1" in ln for ln in self.lines))             # 装号失败那句还在
        self.assertEqual(self.said(), [])

    def test_every_retry_failing_says_it_once_and_next_cycle_final_failure_says_it_again(self):
        self.use_picker([US_ARN])
        self.log_out()
        self.pool.responses[ACQUIRE] = self.region_grant("eu-central-1")
        self.pool.responses[SWITCH1] = self.region_grant("eu-central-1")           # 换来的号还是欧区没有配置
        self.tick()
        self.assertEqual(len(self.said()), 1, self.lines)                         # 重试全失败后只说一次
        self.lines.clear()
        self.tick()                                                                # 下个周期走 run() 里的换号，仍装不上
        self.assertEqual(len(self.said()), 1, self.lines)


if __name__ == "__main__":
    unittest.main()
