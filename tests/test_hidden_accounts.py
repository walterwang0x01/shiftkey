"""隐藏账号只影响页面显示：额度照常读取，额度提醒照常触发（飞书和铃铛）。"""
from __future__ import annotations

import _support  # noqa: F401
import test_pool_credits as base
from test_pool_credits import A, B, EU_ARN, US_ARN

import settings


class HiddenAccountTests(base.PoolCase):
    def setUp(self):
        super().setUp()
        self.pushes = []
        self.feishu = []
        self.pool_state.pusher = lambda app, text, key, url: (self.pushes.append(key) or (True, ""))
        self.pool_state.feishu_sender = lambda text, hook, secret=None: (self.feishu.append(text) or (True, ""))
        settings.save({"feishu": {"webhook": "https://example.invalid/hook", "secret": ""}}, self.tmp)

    def hide(self, names):
        settings.save({"hidden": names}, self.tmp)

    def test_refresh_still_reads_the_hidden_account(self):
        self.hide(["other.user"])
        self.pool.refresh_all()
        for arn in (US_ARN, EU_ARN):
            self.assertIsNotNone(self.reading(B, arn), arn)
            self.assertEqual(self.reading(B, arn)["seen_at"], base.NOW)
        self.assertTrue(any(s["email"] == B for s in self.pool_state.view()["slots"]))

    def test_credit_alerts_of_a_hidden_account_fire_like_before(self):
        self.api.pct[(B, EU_ARN)] = 97.5
        self.hide([])
        self.pool.refresh_all()
        plain_pushes, plain_feishu = list(self.pushes), len(self.feishu)
        self.assertTrue(any(k.startswith(B) for k in plain_pushes), plain_pushes)

        data = self.data()
        data["alerts"] = {}
        base.pool_state.save(data, self.tmp)
        self.pushes.clear()
        self.feishu.clear()
        self.hide(["other.user"])
        self.pool.refresh_all()
        self.assertEqual(self.pushes, plain_pushes)
        self.assertEqual(len(self.feishu), plain_feishu)
        self.assertGreaterEqual(plain_feishu, 1)
