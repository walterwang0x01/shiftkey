"""设备令牌模式第 2 轮返工（W-1、W-3、W-4、W-5）的号池端：老客户端不拿完整包、吊销提示、换注册后的回传和重发、
设备报本机装着的包种类后才算换好。真实路由，令牌包是替身，不联网。"""
import json
import unittest

import _support  # noqa: F401  整进程防护
import _device_mode_support as D
from poolsvc import device_tokens, scheduler, short_token

CENTRAL_DEVICE_REVOKE = "在线设备 1 分钟内收回；关机的设备最晚 1 小时。号不用重新登录。"
CENTRAL_PERSON_REVOKE = "在线设备 1 分钟内收回；关机的设备最晚 1 小时。他用过的号不用重新登录，同号的其他人不受影响。"


class OldClientTest(D.DeviceCase):
    """W-1：不带 device-login 能力头的请求拿不到完整包，也借不到 device 号；central 号和以前一样。"""

    def setUp(self):
        super().setUp()
        self.person("p1", devices=("d1", "d2"))

    def test_old_client_not_lent_device_account(self):
        aid = self.account("a")
        st, js = self.acquire("p1-d1", caps=False)
        self.assertEqual((st, js["code"]), (409, "no_available_account"))
        self.assertEqual(js["message"], scheduler.CLIENT_UPGRADE_TEXT)
        self.assertNotIn(b"REFRESH-SECRET", self.last_body)
        self.assertIsNone(device_tokens.grant_of(self.conn, aid, "p1-d1"))
        st, js = self.acquire("p1-d2")          # 带能力头：照常拿完整包
        self.assertEqual((st, js["credential"]["kind"]), (200, "full"))

    def test_old_client_gets_central_account_instead(self):
        self.account("a")
        central = self.account("b", mode="central")
        st, js = self.acquire("p1-d1", caps=False)
        self.assertEqual((st, js["lease"]["account_id"], js["credential"]["kind"]), (200, central, "short"))
        self.assertEqual(set(js), {"lease", "credential", "reading_stale"})
        self.assertNotIn("refresh_token", D.token_json(js["credential"]))

    def test_old_client_renew_on_device_account_switches_without_full(self):
        aid = self.account("a", mode="central")
        st, js = self.acquire("p1-d1", caps=False)
        lid, ver = js["lease"]["lease_id"], js["credential"]["version"]
        self.conn.execute("UPDATE accounts SET token_mode='device' WHERE id=?", (aid,))
        st, js = self.call("p1-d1", "POST", "/api/v1/leases/%s/renew" % lid,
                           {"quota": None, "credential_version": ver - 1})
        self.assertEqual((st, js["action"], js["reason"]), (200, "switch", scheduler.REASON_CLIENT))
        self.assertNotIn("credential", js)
        self.assertIsNone(device_tokens.grant_of(self.conn, aid, "p1-d1"))

    def test_central_without_caps_unchanged(self):
        """全 central：不带能力头的借号、续租响应和带能力头的一样（键集合、包种类）。"""
        self.account("a", mode="central")
        st, js = self.acquire("p1-d1", caps=False)
        st2, js2 = self.acquire("p1-d2")
        self.assertEqual((st, set(js), js["credential"]["kind"]), (st2, set(js2), js2["credential"]["kind"]))
        lid, ver = js["lease"]["lease_id"], js["credential"]["version"]
        st, js = self.call("p1-d1", "POST", "/api/v1/leases/%s/renew" % lid, {"quota": None, "credential_version": ver})
        self.assertEqual((st, js["action"]), (200, "keep"))
        self.assertEqual(set(js), {"action", "reason", "lease", "server_time"})


class RevokeNoticeTest(D.DeviceCase):
    """W-3：被吊销的设备拿过完整包时列出这些号、提示不再说「不用重新登录」；没拿过时响应和以前逐字相同。"""

    def setUp(self):
        super().setUp()
        self.person("p1", devices=("d1",))
        self.person("p2", devices=("d1",))
        self.person("adm", devices=("d1",), role="admin")
        self.person("adm2", devices=("d1",), role="admin")

    def test_device_with_full_grant(self):
        aid = self.account("a")
        self.acquire("p1-d1")
        st, js = self.call("adm-d1", "POST", "/api/v1/admin/devices/p1-d1/revoke")
        self.assertEqual(st, 200)
        self.assertEqual(js["full_token_accounts"], [{"account_id": aid, "alias": "别名-a"}])
        self.assertNotIn("不用重新登录", js["notice"])
        self.assertIn("别名-a", js["notice"])
        self.assertNotIn(b"REFRESH-SECRET", self.last_body)

    def test_person_with_full_grant(self):
        aid = self.account("a")
        self.acquire("p1-d1")
        st, js = self.call("adm-d1", "POST", "/api/v1/admin/people/p1/revoke")
        self.assertEqual(st, 200)
        self.assertEqual(js["full_token_accounts"], [{"account_id": aid, "alias": "别名-a"}])
        self.assertNotIn("不用重新登录", js["notice"])

    def test_central_unchanged(self):
        self.account("a", mode="central")
        st, js = self.acquire("p1-d1")
        self.acquire("p2-d1")
        st, js = self.call("adm-d1", "POST", "/api/v1/admin/devices/p1-d1/revoke")
        self.assertEqual(js, {"device_id": "p1-d1", "revoked_leases": 1, "accounts_marked_relogin": [],
                              "notice": CENTRAL_DEVICE_REVOKE})
        st, js = self.call("adm-d1", "POST", "/api/v1/admin/people/p2/revoke")
        self.assertEqual(set(js), {"person_id", "devices_revoked", "leases_revoked", "accounts_marked_relogin", "notice"})
        self.assertEqual(js["notice"], CENTRAL_PERSON_REVOKE)


class RegistrationTest(D.DeviceCase):
    """W-4：号重新登录换了设备注册后，旧注册的包回传一律被拒（过期时刻再晚也不收）；还拿着旧包的设备续租时拿到新包。"""

    def setUp(self):
        super().setUp()
        self.person("p1", devices=("d1", "d2"))
        self.aid = self.account("a", expires_at=1_700_003_600)
        st, js = self.acquire("p1-d1")
        self.lid = js["lease"]["lease_id"]
        self.old_ver = js["credential"]["version"]
        new = D.cred("a", 1_700_005_000, access="ACCESS-NEWREG", client_id="CID-NEW")      # 别处重新登录的结果
        from poolsvc import db
        with db.tx(self.conn):
            db.write_account_token(self.conn, self.key, self.aid, json.dumps(new), now=self.clock.now())

    def test_old_registration_push_rejected(self):
        st, js = self.push_back("p1-d1", self.lid, D.cred("a", 1_700_007_000, access="ACCESS-OLDREG"))
        self.assertEqual((st, js["accepted"], js["reason"]), (200, False, "registration_mismatch"))
        self.assertEqual(short_token.client_id_of(self.stored(self.aid)), "CID-NEW")
        self.assertEqual(D.token_json(self.stored(self.aid))["access_token"], "ACCESS-NEWREG")
        self.assertNotIn(b"REFRESH-SECRET", self.last_body)

    def test_stale_holder_gets_new_package_even_with_later_local_expiry(self):
        st, js = self.renew("p1-d1", self.lid, credential_version=1_700_009_000, credential_kind="full")
        self.assertEqual(js["credential"]["kind"], "full")
        self.assertEqual(D.token_json(js["credential"])["access_token"], "ACCESS-NEWREG")
        st, js = self.renew("p1-d1", self.lid, credential_version=1_700_009_000, credential_kind="full")
        self.assertNotIn("credential", js)


class KindReportTest(D.DeviceCase):
    """W-5：切换方向的包要等设备报本机装好了（credential_kind）才算换好，响应丢了下次续租还发。"""

    def setUp(self):
        super().setUp()
        self.person("p1", devices=("d1",))
        self.aid = self.account("a", mode="central", expires_at=1_700_003_600)

    def held(self):
        return device_tokens.grant_of(self.conn, self.aid, "p1-d1")["held"]

    def set_mode(self, m):
        self.conn.execute("UPDATE accounts SET token_mode=? WHERE id=?", (m, self.aid))

    def test_downgrade_resent_until_device_reports_short(self):
        self.set_mode("device")
        st, js = self.acquire("p1-d1")
        lid, ver = js["lease"]["lease_id"], js["credential"]["version"]
        self.set_mode("central")
        for _ in range(2):          # 第一次的响应丢了 / 设备没装上：还报 full
            st, js = self.renew("p1-d1", lid, credential_version=ver, credential_kind="full")
            self.assertEqual(js["credential"]["kind"], "short")
            self.assertEqual(self.held(), 1)
        st, js = self.renew("p1-d1", lid, credential_version=ver, credential_kind="short")
        self.assertNotIn("credential", js)
        self.assertEqual(self.held(), 0)

    def test_upgrade_resent_until_device_reports_full(self):
        st, js = self.acquire("p1-d1")
        lid, ver = js["lease"]["lease_id"], js["credential"]["version"]
        self.assertEqual(js["credential"]["kind"], "short")
        self.set_mode("device")
        for _ in range(2):          # 响应丢了：设备还报 short
            st, js = self.renew("p1-d1", lid, credential_version=ver, credential_kind="short")
            self.assertEqual(js["credential"]["kind"], "full")
        st, js = self.renew("p1-d1", lid, credential_version=ver, credential_kind="full")
        self.assertNotIn("credential", js)

    def test_short_holder_login_failure_resends_not_counted(self):
        st, js = self.acquire("p1-d1")
        lid, ver = js["lease"]["lease_id"], js["credential"]["version"]
        self.set_mode("device")
        self.renew("p1-d1", lid, credential_version=ver, credential_kind="short")      # 完整包这次的响应丢了
        st, js = self.renew("p1-d1", lid, credential_version=ver, credential_kind="short",
                            login_error={"kind": "login_failed"})
        self.assertEqual((js["action"], js["credential"]["kind"]), ("keep", "full"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM device_fail_reports").fetchone()[0], 0)
        self.assertEqual(self.fail_count("p1-d1"), 0)


if __name__ == "__main__":
    unittest.main()
