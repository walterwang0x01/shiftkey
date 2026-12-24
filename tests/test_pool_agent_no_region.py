"""第 14 条（客户端）：借来的号在租约区域没有 Kiro 配置时，换号请求带 no_region_profile；读不到列表不算。"""
from __future__ import annotations

import json
import os
import unittest

import _support  # noqa: F401
from _support import EU_ARN, US_ARN

import pool_agent
import test_pool_agent as tpa
from test_pool_agent import ACQUIRE, RENEW1, SWITCH1
from test_pool_agent_region import RegionCase

setUpModule = tpa.setUpModule
tearDownModule = tpa.tearDownModule

NRP = {"kind": "no_region_profile", "region": "eu-central-1"}


class NoRegionClientTests(RegionCase):
    def switch_bodies(self):
        return [json.loads(c["body"]) for c in self.calls(SWITCH1)]

    def test_list_ok_without_lease_region_sends_no_region_profile_and_it_survives_the_state_file(self):
        self.use_picker([US_ARN])
        self.pool.responses[ACQUIRE] = self.region_grant("eu-central-1")
        self.err(SWITCH1, 409, "no_available_account")
        self.tick()
        self.assertEqual(self.switch_bodies()[0]["install_error"], NRP)
        self.assertEqual(pool_agent.load_state()["install_error"], NRP)        # 存盘再读回仍在
        self.calls().clear()
        self.pool.requests.clear()
        self.tick()                                                             # 下个周期：仍带着它向服务端申请换号
        self.assertEqual(self.switch_bodies()[0]["install_error"], NRP)

    def test_list_failure_or_empty_list_is_plain_install_failed(self):
        for arns in ([], None):
            self.pool.requests.clear()
            self.use_picker([US_ARN])
            if arns is None:
                self.picker.list_profiles = lambda cli_path, **_kw: (False, "kiro-cli busy", [])
            else:
                self.picker.arns = arns
            self.pool.responses[ACQUIRE] = self.region_grant("eu-central-1")
            self.err(SWITCH1, 409, "no_available_account")
            pool_agent.save_state(pool_agent._blank())
            self.tick()
            self.assertEqual(self.switch_bodies()[0]["install_error"], {"kind": "install_failed"}, arns)
            self.assertIsNone(pool_agent.load_state()["install_error"])

    def test_successful_install_clears_it(self):
        self.use_picker([US_ARN, EU_ARN])
        st = pool_agent._blank()
        st["lease"] = {"lease_id": "L1", "account_id": "acct_aaaaaa111111", "alias": "a", "local_name": "",
                       "cred_version": None}
        st["install_failed"] = True
        st["install_error"] = dict(NRP)
        pool_agent.save_state(st)
        self.pool.responses[SWITCH1] = self.region_grant("eu-central-1")
        self.tick()
        self.assertEqual(self.switch_bodies()[0]["install_error"], NRP)
        after = pool_agent.load_state()
        self.assertIsNone(after["install_error"])
        self.assertTrue(after["lease"]["local_name"])

    def test_revoked_lease_next_cycle_drops_state_and_leaves_users_own_login_alone(self):
        self.use_picker([US_ARN])
        st = pool_agent._blank()
        st["lease"] = {"lease_id": "L1", "account_id": "acct_aaaaaa111111", "alias": "a", "local_name": "",
                       "cred_version": None}
        st["install_error"] = dict(NRP)
        pool_agent.save_state(st)
        before = self.store.current()["email"]
        self.err(RENEW1, 409, "lease_revoked")
        self.tick()
        after = pool_agent.load_state()
        self.assertIsNone(after["lease"])
        self.assertIsNone(after["install_error"])
        self.assertEqual(self.names(), ["mine"])
        self.assertEqual(self.store.current()["email"], before)


class StateValidationTests(RegionCase):
    def load_with(self, value):
        pool_agent.save_state(dict(pool_agent._blank(), install_error=value))
        return pool_agent.load_state()["install_error"]

    def test_only_known_kind_with_short_region_string_is_kept(self):
        self.assertEqual(self.load_with(dict(NRP)), NRP)
        for bad in ("x", ["a"], {"kind": "install_failed", "region": "eu-central-1"}, {"kind": "no_region_profile"},
                    {"kind": "no_region_profile", "region": 5}, {"kind": "no_region_profile", "region": "x" * 41}):
            self.assertIsNone(self.load_with(bad), bad)

    def test_old_state_file_without_the_key_loads_as_none(self):
        pool_agent.save_state({"lease": None, "borrowed": []})
        self.assertIsNone(pool_agent.load_state()["install_error"])


if __name__ == "__main__":
    unittest.main()
