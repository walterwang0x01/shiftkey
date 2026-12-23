"""C：允许超额开关。单独接口、只管理员、审计改前改后、重置日一过自动关回。"""
import json
import unittest

import _support  # noqa: F401  整进程防护
import test_poolsvc_admin as A
from poolsvc import db, jobs_recon, routes_accounts, scheduler


class OverageTest(A.AdminCase):
    def setUp(self):
        super().setUp()
        routes_accounts.register(self.app)
        db.update_account_usage(self.conn, "acc1", used=6000, quota_limit=5000, overage=1000, reset_day="2099-01-01",
                                read_at=self.clock.now())

    def path(self, aid="acc1"):
        return "/api/v1/admin/accounts/%s/overage" % aid

    def lendable(self):
        a = scheduler._account(self.conn, "acc1")
        return scheduler.lend_state(self.conn, a, "", scheduler.resolve_cfg(), now=self.clock.now())[0]

    def test_admin_turns_on_and_off_with_audit(self):
        self.assertFalse(self.lendable())
        st, js, _ = self.call("adm1-d1", "POST", self.path(), {"allow": True})
        self.assertEqual((st, js["allow_overage"]), (200, True))
        self.assertTrue(self.lendable())
        self.call("adm1-d1", "POST", self.path(), {"allow": False})
        self.assertFalse(self.lendable())
        rows = self.audits("account_overage")
        self.assertEqual([(r[0], json.loads(r[3]), json.loads(r[4])) for r in rows],
                         [("adm1", {"allow_overage": False}, {"allow_overage": True}),
                          ("adm1", {"allow_overage": True}, {"allow_overage": False})])

    def test_only_admin_and_bool_and_404(self):
        for dev in ("view1-d1", "u1-d1"):
            st, js, _ = self.call(dev, "POST", self.path(), {"allow": True})
            self.assertEqual((st, js["code"]), (403, "forbidden"))
        self.assertEqual(self.call("adm1-d1", "POST", self.path(), {"allow": "yes"})[0], 400)
        self.assertEqual(self.call("adm1-d1", "POST", self.path("nope"), {"allow": True})[0], 404)
        self.assertEqual(self.audits("account_overage"), [])

    def test_default_off(self):
        self.assertEqual(self.conn.execute("SELECT allow_overage FROM accounts WHERE id='acc1'").fetchone()[0], 0)

    def test_reset_day_turns_it_off(self):
        self.call("adm1-d1", "POST", self.path(), {"allow": True})
        ctx = type("Ctx", (), {"conn": self.conn, "now": self.clock.now()})()
        self.assertEqual(jobs_recon.expire_overage(ctx), 0)          # 重置日还没到
        db.update_account_usage(self.conn, "acc1", used=6000, quota_limit=5000, overage=1000,
                                reset_day=A.http_app.rfc3339(self.clock.now() + 3600)[:19] + "Z",
                                read_at=self.clock.now())
        ctx.now = self.clock.now() + 7200
        self.assertEqual(jobs_recon.expire_overage(ctx), 1)
        self.assertFalse(self.lendable())
        self.assertEqual(self.audits("account_overage")[-1][0], jobs_recon.OVERAGE_ACTOR)

    def test_page_confirm_mentions_real_cost(self):
        import _poolsvc_web_src as W
        src = W.page("Accounts")
        self.assertIn("/overage", src)
        self.assertIn("会产生真实费用", src)
        self.assertIn("不改 Kiro 侧的超额设置", src)
        self.assertIn("danger: true", src)          # 确认按钮是红色的


if __name__ == "__main__":
    unittest.main()
