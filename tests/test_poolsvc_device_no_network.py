"""R4 / AC-11：号池对设备令牌模式的号不刷新、不验证、不读额度，替身一次都不被调；central 对照组照旧联网。"""
import json
import unittest
from unittest import mock

import _support  # noqa: F401  整进程防护
import _device_mode_support as D
from poolsvc import account_lock, db, jobs_quota, jobs_token_refresh, relogin_guard, short_token
from poolsvc.jobs_runner import JobContext

SOON = 1_700_000_600       # 访问令牌快过期：central 号会被刷新、读额度会跳过


class NoNetworkTest(D.DeviceCase):
    def setUp(self):
        super().setUp()
        self.person("adm", devices=("d1",), role="admin")
        self.person("p1", devices=("d1",))

    def ctx(self):
        return JobContext(self.app, self.conn, self.clock.now())

    def run_all(self, aid):
        jobs_token_refresh.refresh_due(self.ctx())
        self.conn.execute("UPDATE accounts SET status='relogin' WHERE id=?", (aid,))
        jobs_token_refresh.recover_relogin(self.ctx())
        self.conn.execute("UPDATE accounts SET status='available' WHERE id=?", (aid,))
        with db.tx(self.conn):
            db.write_account_token(self.conn, self.key, aid, json.dumps(D.cred("a", 4_000_000_000)),
                                   now=self.clock.now())
        jobs_quota.read_due(self.ctx())
        self.app.services.pop("quota_try_at", None)
        jobs_quota.read_now(self.app, self.clock.now() + 1000)
        relogin_guard.verify_account(self.app, self.conn, aid, self.clock.now(), require_refresh=True)
        self.call("adm-d1", "POST", "/api/v1/admin/accounts/%s/pause" % aid)
        st, js = self.call("adm-d1", "POST", "/api/v1/admin/accounts/%s/resume" % aid)
        st2, acq = self.acquire("p1-d1")
        if st2 == 200:      # central 对照组：号池验证不了（替身回 500），号保持暂停，借不到
            self.renew("p1-d1", acq["lease"]["lease_id"], credential_version=0,
                       login_error={"kind": "login_failed"})
        return js

    def test_device_account_zero_calls(self):
        aid = self.account("a", expires_at=SOON)
        js = self.run_all(aid)
        self.assertEqual(js, {"account_id": aid, "status": "available"})
        self.assertEqual(self.audits("account_resume")[0][2]["why"], "设备令牌模式，未联网验证")
        self.assertEqual(self.net.calls, [])

    def test_central_control_group_calls_network(self):
        aid = self.account("a", mode="central", expires_at=SOON)
        self.run_all(aid)
        self.assertGreater(len(self.net.calls), 0)

    def test_switched_to_device_after_lock(self):
        """R6 竞态：选完号、拿到账号锁之后才切成 device，也不刷新、不写恢复失败。"""
        aid = self.account("a", mode="central", expires_at=SOON)
        real = account_lock.of

        def flip(data_dir, a):
            self.conn.execute("UPDATE accounts SET token_mode='device' WHERE id=?", (a,))
            return real(data_dir, a)

        with mock.patch.object(short_token, "refresh", side_effect=AssertionError("refreshed")), \
                mock.patch.object(account_lock, "of", flip):
            out = jobs_token_refresh.refresh_due(self.ctx())
        self.assertEqual(out["refreshed"] + out["relogin"], [])
        self.conn.execute("UPDATE accounts SET token_mode='central', status='relogin' WHERE id=?", (aid,))
        real_verify = relogin_guard.verify_account

        def flip_verify(*a, **kw):
            raise AssertionError("verified")

        orig = jobs_token_refresh.token_mode.is_device
        calls = []

        def is_device(conn, cfg, a):
            calls.append(a)
            if len(calls) == 1:     # 选号用 SQL；循环里这一次看到的已经是 device
                conn.execute("UPDATE accounts SET token_mode='device' WHERE id=?", (a,))
            return orig(conn, cfg, a)

        with mock.patch.object(relogin_guard, "verify_account", flip_verify), \
                mock.patch.object(jobs_token_refresh.token_mode, "is_device", is_device):
            out = jobs_token_refresh.recover_relogin(self.ctx())
        self.assertEqual(out, {"recovered": [], "still_bad": [], "unknown": []})
        self.assertEqual(self.audits("account_recover_failed"), [])
        self.assertIs(relogin_guard.verify_account, real_verify)
        self.assertEqual(self.net.calls, [])


if __name__ == "__main__":
    unittest.main()
