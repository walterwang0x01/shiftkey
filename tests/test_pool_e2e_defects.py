"""账号池端到端验收（T29）发现的产品缺陷。

每条用例按 v8 / api-contract 的正确行为写，目前产品代码做不到，所以用 unittest.expectedFailure 标出：
全量测试里它们算「预期失败」不让整体变红；哪天缺陷修了，用例会变成「意外成功」提醒去掉标记。
想看真实失败原因：POOL_E2E_SHOW_DEFECTS=1 python3 -s -m unittest test_pool_e2e_defects。
T29 不修产品代码，每条缺陷的文件和行号写在对应用例的文档字符串里，同样列进 work_report。
"""
import os
import unittest

import _support  # noqa: F401  整进程防护
from test_pool_e2e_harness import E2ECase

import export_import
import pool_client
import pool_cmd_admin

KNOWN = os.environ.get("POOL_E2E_SHOW_DEFECTS") != "1"


def known_defect(fn):
    return unittest.expectedFailure(fn) if KNOWN else fn


# api-contract.md 第 7 节：写审计的任务只许用这些动作名
CONTRACT_AUDIT_ACTIONS = {"account_push", "account_import", "account_remove", "account_labels_update",
                          "account_keep", "account_stop", "device_register", "device_revoke",
                          "person_disabled_revoke", "role_sync", "lease_revoke", "config_update"}


class KnownDefects(E2ECase):
    @known_defect
    def test_s2_defect_credential_made_by_sk_pool_import_can_be_installed_by_agent(self):
        """缺陷 1：sk pool push / import 打的令牌包和设备小代理认的格式对不上。

        backend/pool_cmd_admin.py:47-50 pack_credential 打成 {"files": {...}}；
        backend/pool_agent.py:91-102 _unpack 只认 {"accounts": {名字: files}}（和 .skex 同形）。
        结果：用 sk pool push/import 入池的号，设备借到后走 _install 返回 bad_grant，装不上，
        下个周期还会拿到同一个坏包（bad_grant 在 pool_agent.py:159、162）。
        本用例的入池包由 pool_cmd_admin._item_of（import 命令的真实打包函数）生成。"""
        carl = self.new_device("carl-mac", "carl")
        self.seed.add("src-x", "TOKEN-POOL-x", "pool.x@example.com")
        files = export_import.ExportImport(self.seed.store).build_payload(["src-x"])["accounts"]["src-x"]
        item = pool_cmd_admin._item_of("src-x", files)
        self.assertIsNotNone(item)
        res = self.admin.call(pool_client.account_push, item["account_id"], item["alias"], item["credential"],
                              quota={"used": 100, "limit": 5000, "overage": 0})
        self.assertTrue(res.ok, res)
        carl.tick()
        self.assertEqual(carl.current_email(), "pool.x@example.com", carl.lines)
        self.assertEqual(len(carl.borrowed()), 1)

    @known_defect
    def test_s3_defect_daily_recon_runs_by_itself(self):
        """缺陷 2：对账差额没有任何调用方。

        poolsvc/recon.py 的 reconcile/reconcile_day 在 poolsvc、backend 里没有一处调用（grep reconcile 只有定义），
        jobs_*.py 里也没有对账任务（jobs_feishu_sync.py:26、jobs_reports.py:91-92 只注册了同步、告警、月报）。
        结果：recon 表永远是空的，报告页「差额」一栏和「对账差额过大」告警在真服务上永远不会出现。"""
        self.pool_account("a", used=100)
        carl = self.new_device("carl-mac", "carl")
        carl.tick()
        carl.add_turn([3.0])
        self.set_reading(self.accounts["a"], 112)
        self.clock.advance(600)
        carl.tick()
        self.clock.advance(86400)                         # 过一天，该有的每日任务都到点
        self.server.runner.run_due()
        self.assertGreater(self.server.sql("SELECT COUNT(*) FROM recon")[0][0], 0)

    @known_defect
    def test_s6_defect_device_offline_alert_fires_with_default_settings(self):
        """缺陷 3：默认配置下「设备掉线」告警永远触发不了。

        poolsvc/alerts.py:56-63：条件是「持有有效租约（expires_at > now）且 now - 最近续租 > alert_offline_secs」。
        租约时长 lease_ttl_secs 默认 7200，alert_offline_secs 默认也是 7200（config.py:34、38）；
        续租时 expires_at = 续租时刻 + 7200，所以 now - 最近续租 > 7200 时租约必已到期，两个条件互斥。
        v8 第 8.2 节写的是「持有租约的设备超过 2 小时没续租」。要触发只能把 alert_offline_secs 调到比 7200 小
        （test_pool_e2e_stage3456 的 s6_1 就是调成 3600 才触发的）。"""
        carl = self.new_device("carl-mac", "carl")
        self.pool_account("a", used=100)
        carl.tick()
        for _ in range(3):
            self.clock.advance(3000)                      # 到 9000 秒：超过 2 小时，且每 300 秒都跑了告警检查
            self.server.runner.run_now("alerts")
        types = {r[0] for r in self.server.sql("SELECT type FROM alerts")}
        self.assertIn("device_offline", types)

    @known_defect
    def test_s4_defect_audit_action_names_are_in_the_contract_list(self):
        """缺陷 4（小）：审计动作名不在 api-contract.md 第 7 节的名单里。

        poolsvc/routes_auth.py:126 写 "device.join"（合同写 device_register）、:156 写 "person.create"、
        :190 写 "web.login"、:213 写 "web.logout"，后三个名字合同里没有。合同要求「写审计的任务只许用这些名字」。"""
        self.new_device("carl-mac", "carl", own_account=False)
        self.web_login("alice")
        actions = {r[0] for r in self.server.sql("SELECT DISTINCT action FROM audit")}
        self.assertTrue(actions)
        self.assertEqual(actions - CONTRACT_AUDIT_ACTIONS, set())


if __name__ == "__main__":
    unittest.main()
