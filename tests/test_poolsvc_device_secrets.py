"""AC-15 / R7：设备令牌模式完整流程跑完后，日志、审计、告警、错误响应里都没有令牌；别的设备拿不到别人的包。"""
import json
import logging
import unittest

import _support  # noqa: F401  整进程防护
import _device_mode_support as D
from poolsvc import config

URL = "https://device.sso.us-east-1.amazonaws.com/?user_code=ABCD-EFGH"
SECRETS = ("REFRESH-SECRET", "ACCESS-SECRET", "CSEC-SECRET", "ACCESS-NEW-SECRET")


class SecretsTest(D.DeviceCase):
    def test_full_flow_leaks_nothing(self):
        self.person("p1", devices=("d1", "d2"))
        self.person("p2", devices=("d1",))
        config.set_value(self.conn, "token_mode", "device")
        bodies = []
        with self.assertLogs(level=logging.DEBUG) as logs:
            logging.getLogger().debug("start")
            st, js = self.web("POST", "/api/v1/admin/device-logins", {"device_id": "p1-d1", "start_url": D.START})
            lid = js["login_id"]
            base = "/api/v1/device/logins/" + lid
            self.call("p1-d1", "POST", base + "/progress",
                      {"status": "waiting", "url": URL, "code": "ABCD-EFGH", "expires_in": 600})
            self.call("p1-d1", "POST", base + "/progress", {"status": "authorized", "account_id": D.aid_of("n")})
            c = D.cred("n", 1_700_003_600)
            st, js = self.call("p1-d1", "POST", base + "/result",
                               {"credential": {"kind": "full", "data_b64": c["data_b64"]}, "region": "us-east-1"})
            self.assertEqual(st, 200)
            bodies.append(self.last_body)
            lease1 = js["lease"]["lease_id"]
            st, js = self.acquire("p1-d2")
            self.assertEqual(D.token_json(js["credential"])["refresh_token"], "REFRESH-SECRET-n")
            lease2 = js["lease"]["lease_id"]
            newer = D.cred("n", 1_700_007_200, access="ACCESS-NEW-SECRET")
            self.assertTrue(self.push_back("p1-d2", lease2, newer)[1]["accepted"])
            st, js = self.push_back("p2-d1", lease2, newer)          # 别人的租约：409，包里的东西不回显
            self.assertEqual((st, js["code"]), (409, "lease_mismatch"))
            bodies.append(self.last_body)
            st, js = self.renew("p2-d1", lease1, credential_version=0)
            self.assertEqual((st, js["code"]), (409, "lease_mismatch"))
            bodies.append(self.last_body)
            self.renew("p1-d1", lease1, credential_version=0, login_error={"kind": "login_failed"})
            self.renew("p1-d2", lease2, credential_version=0, login_error={"kind": "login_failed"})
            st, js = self.push_back("p1-d1", lease1, D.cred("x", 1_700_009_000, access="ACCESS-NEW-SECRET"))
            bodies.append(self.last_body)
            self.web("POST", "/api/v1/admin/accounts/%s/token-mode" % D.aid_of("n"), {"mode": "central"})
            st, js = self.call("p1-d1", "POST", base + "/result",
                               {"credential": {"kind": "full", "data_b64": c["data_b64"]}})
            self.assertEqual(st, 409)
            bodies.append(self.last_body)
            st, js = self.web("GET", "/api/v1/admin/accounts/%s/full-holders" % D.aid_of("n"))
            bodies.append(self.last_body)
        text = "\n".join(logs.output)
        text += json.dumps([list(r) for r in self.conn.execute("SELECT actor, action, target, before, after FROM audit")])
        text += json.dumps([list(r) for r in self.conn.execute("SELECT * FROM alerts")])
        text += json.dumps([list(r) for r in self.conn.execute("SELECT * FROM device_logins")])
        text += b"".join(bodies).decode()
        for s in SECRETS:
            self.assertNotIn(s, text)
        self.assertNotIn(c["data_b64"][:40], text)


if __name__ == "__main__":
    unittest.main()
