"""设备上登录（R1、R2、R7）号池端：发起、领取、进度、结果入池、拒绝、取消、截止、对账。全部走真实路由。"""
import json
import unittest

import _support  # noqa: F401  整进程防护
import _device_mode_support as D
from poolsvc import config, db, device_login, relogin_guard, routes_servers, routes_web_b

URL = "https://device.sso.us-east-1.amazonaws.com/?user_code=ABCD-EFGH"
ARN = "arn:aws:codewhisperer:us-east-1:123456789012:profile/ABCDEF"


class LoginCase(D.DeviceCase):
    def setUp(self):
        super().setUp()
        self.person("p1", devices=("d1", "d2"))
        self.person("view", devices=("d1",), role="viewer")
        config.set_value(self.conn, "token_mode", "device")
        self.admin_session("adm")

    def start(self, dev="p1-d1", account_id=None, sess="adm"):
        st, js = self.web("POST", "/api/v1/admin/device-logins", {"device_id": dev, "account_id": account_id,
                                                                  "start_url": D.START}, sess)
        self.assertEqual(st, 200, js)
        return js["login_id"]

    def progress(self, lid, dev="p1-d1", **body):
        return self.call(dev, "POST", "/api/v1/device/logins/%s/progress" % lid, body)

    def waiting(self, lid, dev="p1-d1"):
        st, js = self.progress(lid, dev, status="waiting", url=URL, code="ABCD-EFGH", expires_in=600)
        self.assertEqual(js, {"status": "waiting", "accepted": True})

    def authorized(self, lid, aid, dev="p1-d1"):
        return self.progress(lid, dev, status="authorized", account_id=aid)[1]

    def result(self, lid, c, dev="p1-d1", **extra):
        body = dict({"credential": {"kind": "full", "data_b64": c["data_b64"]}, "region": "us-east-1",
                     "regions": [{"region": "us-east-1", "arn": ARN, "name": "P", "used": 12.5, "limit": 1000,
                                  "overage": 0, "resets": "2023-12-01"}]}, **extra)
        return self.call(dev, "POST", "/api/v1/device/logins/%s/result" % lid, body)

    def row(self, lid):
        return device_login.get(self.conn, lid)

    def cipher(self, aid):
        r = self.conn.execute("SELECT token_cipher FROM accounts WHERE id=?", (aid,)).fetchone()
        return bytes(r[0]) if r else None


class StartTest(LoginCase):
    def test_start_rules(self):
        st, js = self.call("p1-d1", "POST", "/api/v1/admin/device-logins", {"device_id": "p1-d1"})
        self.assertEqual(st, 403)       # 设备令牌不是管理员
        self.person("adm2", devices=("d1",), role="admin")
        st, js = self.call("adm2-d1", "POST", "/api/v1/admin/device-logins", {"device_id": "p1-d1"})
        self.assertEqual((st, js["code"]), (403, "web_session_required"))
        self.conn.execute("UPDATE devices SET client_caps='' WHERE id='p1-d2'")
        st, js = self.web("POST", "/api/v1/admin/device-logins", {"device_id": "p1-d2"})
        self.assertEqual((st, js["code"]), (409, "device_unsupported"))
        self.conn.execute("UPDATE devices SET client_caps='device-login', seen_at=? WHERE id='p1-d2'",
                          (self.clock.now() - 3 * 3600,))
        st, js = self.web("POST", "/api/v1/admin/device-logins", {"device_id": "p1-d2"})
        self.assertEqual((st, js["code"]), (409, "device_offline"))
        st, js = self.web("POST", "/api/v1/admin/device-logins", {"device_id": "nope"})
        self.assertEqual(st, 404)
        lid = self.start()
        self.assertTrue(device_login.ID_RE.fullmatch(lid))
        st, js = self.web("POST", "/api/v1/admin/device-logins", {"device_id": "p1-d1"})
        self.assertEqual((st, js["code"]), (409, "device_login_busy"))
        self.assertEqual(len(self.audits("device_login_start")), 1)

    def test_mode_gate(self):
        aid = self.account("a", mode="central")
        st, js = self.web("POST", "/api/v1/admin/device-logins", {"device_id": "p1-d1", "account_id": aid})
        self.assertEqual((st, js["code"]), (409, "device_mode_off"))
        config.set_value(self.conn, "token_mode", "central")
        st, js = self.web("POST", "/api/v1/admin/device-logins", {"device_id": "p1-d1"})
        self.assertEqual((st, js["code"]), (409, "device_mode_off"))

    def test_targets(self):
        self.conn.execute("UPDATE devices SET client_caps='' WHERE id='p1-d2'")
        self.start("p1-d1")
        st, js = self.web("GET", "/api/v1/admin/device-logins/targets")
        why = {i["device_id"]: (i["ready"], i["why"]) for i in js["items"]}
        self.assertEqual(why["p1-d1"], (False, "busy"))
        self.assertEqual(why["p1-d2"], (False, "old_client"))
        self.assertEqual(js["global_mode"], "device")

    def test_caps_header_records_seen_at(self):
        self.conn.execute("UPDATE devices SET client_caps='', seen_at=NULL WHERE id='p1-d2'")
        self.call("p1-d2", "POST", "/api/v1/leases/acquire")
        self.assertEqual(self.conn.execute("SELECT client_caps, seen_at FROM devices WHERE id='p1-d2'").fetchone(),
                         ("", None))
        self.acquire("p1-d2")
        self.assertEqual(self.conn.execute("SELECT client_caps, seen_at FROM devices WHERE id='p1-d2'").fetchone(),
                         ("device-login", self.clock.now()))


class ListFieldsGateTest(D.DeviceCase):
    """V-1 / R0：全 central（全局 central、没有号设过覆盖值）时，服务器页、人员页的设备行和以前一样，
    不带「在这台机器上登录」三项；用了令牌模式设置后才带。"""
    KEYS = {"device_login_ready", "device_login_why", "device_login"}

    def setUp(self):
        super().setUp()
        routes_servers.register(self.app)
        routes_web_b.register(self.app)

    def rows(self):
        st, srv = self.web("GET", "/api/v1/admin/servers")
        self.assertEqual(st, 200, srv)
        st, ppl = self.web("GET", "/api/v1/web/people")
        self.assertEqual(st, 200, ppl)
        devs = [d for p in ppl["items"] for d in p["devices"]]
        self.assertTrue(srv["items"] and devs)
        return srv["items"] + devs

    def test_gate(self):
        self.person("p1", devices=("d1",))
        self.conn.execute("INSERT INTO server_meta(device_id, owner, status) VALUES (?,?,?)", ("p1-d1", "p1", "active"))
        self.admin_session("adm")
        self.account("c", mode=None)
        self.conn.execute("UPDATE accounts SET token_mode=NULL")
        for r in self.rows():
            self.assertFalse(self.KEYS & set(r), r)
        self.conn.execute("UPDATE accounts SET token_mode='central'")
        for r in self.rows():
            self.assertTrue(self.KEYS <= set(r), r)
        self.conn.execute("UPDATE accounts SET token_mode=NULL")
        config.set_value(self.conn, "token_mode", "device")
        for r in self.rows():
            self.assertTrue(self.KEYS <= set(r), r)


class TaskDeliveryTest(LoginCase):
    def test_login_task_channels(self):
        st, js = self.acquire("p1-d1")
        self.assertEqual(js["details"], {"login_poll": True})
        st, js = self.call("p1-d1", "POST", "/api/v1/leases/acquire")         # 不带能力头：和以前一样
        self.assertEqual(js["details"], {})
        lid = self.start()
        st, js = self.acquire("p1-d1")
        self.assertEqual(js["details"]["login_task"], {"login_id": lid, "status": "queued",
                                                       "start_url": D.START,
                                                       "region": "us-east-1", "expect_account_id": None, "alias": None})
        st, js = self.call("p1-d1", "GET", "/api/v1/device/status")
        self.assertEqual(js["login_task"]["login_id"], lid)
        st, js = self.call("p1-d2", "GET", "/api/v1/device/status")
        self.assertEqual(js, {"status": "ok"})
        aid = self.account("a")
        st, js = self.acquire("p1-d2")
        st, js = self.renew("p1-d2", js["lease"]["lease_id"], credential_version=0)
        self.assertNotIn("login_task", js)
        st, js = self.acquire("p1-d1")
        st, js = self.renew("p1-d1", js["lease"]["lease_id"], credential_version=0)
        self.assertEqual(js["login_task"]["login_id"], lid)
        self.assertEqual(aid, js["lease"]["account_id"])

    def test_poll_hint_only_in_device_mode(self):
        config.set_value(self.conn, "token_mode", "central")
        st, js = self.acquire("p1-d1")
        self.assertEqual(js["details"], {})
        self.account("a", mode="device")
        self.conn.execute("UPDATE accounts SET status='relogin'")
        st, js = self.acquire("p1-d1")
        self.assertEqual(js["details"], {"login_poll": True})


class FlowTest(LoginCase):
    def test_new_account_success(self):
        """AC-9：入池、模式、来源、持有记录、额度和配置、接管租约、审计无令牌。"""
        lid = self.start()
        self.waiting(lid)
        st, view = self.web("GET", "/api/v1/admin/device-logins/" + lid)
        self.assertEqual((view["status"], view["url"], view["code"], view["mine"]), ("waiting", URL, "ABCD-EFGH", True))
        st, other = self.web("GET", "/api/v1/admin/device-logins/" + lid, sess="adm9")
        self.assertNotIn("url", other)
        self.assertNotIn("code", other)
        st, v2 = self.call("view-d1", "GET", "/api/v1/admin/device-logins/" + lid)
        self.assertEqual((st, "url" in v2), (200, False))
        aid = D.aid_of("n")
        self.assertEqual(self.authorized(lid, aid), {"status": "authorized", "accepted": True})
        self.conn.execute("UPDATE accounts SET token_mode=NULL")
        st, js = self.result(lid, D.cred("n", 1_700_003_600), alias="newone")
        self.assertEqual(st, 200, js)
        self.assertEqual((js["status"], js["account_id"], js["alias"], js["result"], js["credential_version"]),
                         ("success", aid, "newone", "created", 1_700_003_600))
        self.assertEqual(js["lease"]["account_id"], aid)
        view_lease = js["lease"]["lease_id"]
        self.assertEqual(D.token_json(self.stored(aid))["refresh_token"], "REFRESH-SECRET-n")
        row = self.conn.execute("SELECT token_mode, origin_device, origin_login, status FROM accounts WHERE id=?",
                                (aid,)).fetchone()
        self.assertEqual(row, ("device", "p1-d1", lid, "available"))
        self.assertEqual(self.conn.execute("SELECT held, version FROM full_grants WHERE account_id=?", (aid,)).fetchone(),
                         (1, 1_700_003_600))
        self.assertEqual(db.slot_profile(self.conn, aid, "us-east-1")[0], ARN)
        self.assertEqual(self.conn.execute("SELECT used FROM account_slots WHERE account_id=? AND region='us-east-1'",
                                           (aid,)).fetchone()[0], 12.5)
        self.assertEqual(self.row(lid)["status"], "success")
        self.assertIsNone(self.row(lid)["url"])
        audit = self.audits("account_device_login")[0][2]
        self.assertEqual((audit["result"], audit["regions"], audit["version"]), ("created", ["us-east-1"], 1_700_003_600))
        dump = json.dumps([r for r in self.conn.execute("SELECT before, after FROM audit")])
        self.assertNotIn("SECRET", dump)
        st, js = self.result(lid, D.cred("n", 1_700_003_600))
        self.assertEqual((st, js["code"], js["details"]["status"]), (409, "login_closed", "success"))
        # 对账：设备端查到 success 和那条租约；别的设备 404；释放后 lease 为 null
        st, g = self.call("p1-d1", "GET", "/api/v1/device/logins/" + lid)
        self.assertEqual((g["status"], g["account_id"], g["lease"]["lease_id"]), ("success", aid, view_lease))
        self.assertNotIn(b"SECRET", self.last_body)
        self.assertEqual(self.call("p1-d2", "GET", "/api/v1/device/logins/" + lid)[0], 404)
        self.call("p1-d1", "POST", "/api/v1/leases/%s/release" % view_lease)
        self.assertIsNone(self.call("p1-d1", "GET", "/api/v1/device/logins/" + lid)[1]["lease"])

    def test_takeover_replaces_old_lease(self):
        old = self.account("o", mode="central")
        st, js = self.acquire("p1-d1")
        old_lid = js["lease"]["lease_id"]
        lid = self.start()
        self.waiting(lid)
        self.authorized(lid, D.aid_of("n"))
        st, js = self.result(lid, D.cred("n", 1_700_003_600))
        self.assertNotEqual(js["lease"]["lease_id"], old_lid)
        self.assertTrue(js["took_over"])
        self.assertEqual(self.conn.execute("SELECT end_reason FROM leases WHERE id=?", (int(old_lid),)).fetchone()[0],
                         "switched")
        self.assertEqual(self.audits("lease_switch")[-1][2]["why"], "device_login")
        self.assertEqual(old, self.audits("lease_switch")[-1][1]["account_id"])

    def test_takeover_full_or_blocked_gives_null_lease(self):
        config.set_value(self.conn, "pool_max_users", 1)
        aid = self.account("x")
        self.person("p2", devices=("d1",))
        self.acquire("p2-d1")
        lid = self.start(account_id=aid)
        self.waiting(lid)
        self.authorized(lid, aid)
        st, js = self.result(lid, D.cred("x", 1_700_003_600))
        self.assertEqual((st, js["result"], js["lease"], js["took_over"]), (200, "updated", None, False))
        g = self.call("p1-d1", "GET", "/api/v1/device/logins/" + lid)[1]
        self.assertEqual((g["status"], g["lease"], g["took_over"]), ("success", None, False))
        config.set_value(self.conn, "pool_max_users", 3)
        self.conn.execute("UPDATE devices SET install_fail_count=?, install_fail_at=? WHERE id='p1-d1'",
                          (relogin_guard.MAX_FAILS, self.clock.now()))
        lid = self.start(account_id=aid)
        self.waiting(lid)
        self.authorized(lid, aid)
        self.assertIsNone(self.result(lid, D.cred("x", 1_700_003_700))[1]["lease"])

    def test_existing_account_states(self):
        """已有号：relogin -> available（恢复计数清零）；disabled 保持且不接管；available 保持。"""
        for tag, status, want, lease in (("r", "relogin", "available", True), ("s", "disabled", "disabled", False),
                                         ("v", "available", "available", True)):
            aid = self.account(tag)
            self.conn.execute("UPDATE accounts SET status=?, recover_fail_n=3 WHERE id=?", (status, aid))
            self.conn.execute("UPDATE leases SET revoked_at=? WHERE revoked_at IS NULL", (self.clock.now(),))
            lid = self.start(account_id=aid)
            self.waiting(lid)
            self.authorized(lid, aid)
            st, js = self.result(lid, D.cred(tag, 1_700_003_600))
            self.assertEqual((st, self.status(aid), js["lease"] is not None), (200, want, lease), tag)
            self.assertEqual(self.conn.execute("SELECT alias FROM accounts WHERE id=?", (aid,)).fetchone()[0],
                             "别名-" + tag)
        self.assertEqual(self.conn.execute("SELECT recover_fail_n FROM accounts WHERE id=?",
                                           (D.aid_of("r"),)).fetchone()[0], 0)
        self.assertEqual(len(self.audits("account_recovered")), 1)

    def test_denied_expired_failed_and_cancel(self):
        for status in ("denied", "expired", "failed"):
            lid = self.start()
            self.waiting(lid)
            st, js = self.progress(lid, status=status, reason="x a@b.com " + "A" * 30)
            self.assertEqual(js, {"status": status, "accepted": True})
            self.assertNotIn("a@b.com", self.row(lid)["reason"])
            self.assertEqual(self.progress(lid, status="waiting", url=URL, code="ABCD-EFGH", expires_in=60)[1],
                             {"status": status, "accepted": False})
        lid = self.start()
        st, js = self.web("POST", "/api/v1/admin/device-logins/%s/cancel" % lid)
        self.assertEqual(js["status"], "cancelled")
        st, js = self.call("p1-d1", "GET", "/api/v1/device/logins/" + lid)
        self.assertEqual(js["status"], "cancelled")
        st, js = self.web("GET", "/api/v1/admin/device-logins?active=1")
        self.assertEqual(js["items"], [])

    def test_progress_validation(self):
        lid = self.start()
        for bad in ({"status": "nope"}, {"status": "waiting", "url": "https://evil.example.com/x", "code": "ABCD",
                                         "expires_in": 60},
                    {"status": "waiting", "url": URL, "code": "abc", "expires_in": 60},
                    {"status": "waiting", "url": URL, "code": "ABCD", "expires_in": 901}):
            self.assertEqual(self.progress(lid, **bad)[0], 400, bad)
        # 主机只认本待办区域的 device.sso.<区域>.amazonaws.com 和 start_url 的主机，开放后缀一律不收
        for url in ("https://evil.s3.amazonaws.com/x", "https://x.execute-api.us-east-1.amazonaws.com/x",
                    "https://device.sso.eu-west-1.amazonaws.com/?user_code=ABCD", "https://view.awsapps.com/start",
                    "https://x.app.aws/d", "https://device.sso.us-east-1.amazonaws.com.evil.com/",
                    "https://device.sso.us-east-1.amazonaws.com@evil.com/"):
            st, js = self.progress(lid, status="waiting", url=url, code="ABCD", expires_in=60)
            self.assertEqual((st, js.get("code")), (400, "invalid_request"), url)
        for good in (URL, D.START + "/#/device?user_code=ABCD"):
            l2 = self.start("p1-d2")
            st, js = self.progress(l2, "p1-d2", status="waiting", url=good, code="ABCD", expires_in=60)
            self.assertTrue(js["accepted"], good)
            self.web("POST", "/api/v1/admin/device-logins/%s/cancel" % l2)
        self.assertEqual(self.progress(lid, "p1-d2", status="failed")[0], 404)
        self.assertEqual(self.progress(lid, status="authorized", account_id="acc_1")[1]["accepted"], False)


class RejectTest(LoginCase):
    def test_authorized_checks(self):
        aid = self.account("a")
        lid = self.start(account_id=aid)
        self.waiting(lid)
        js = self.authorized(lid, D.aid_of("b"))
        self.assertEqual((js["accepted"], js["code"]), (False, "account_mismatch"))
        self.assertEqual((self.row(lid)["status"], self.row(lid)["reason"]), ("failed", "登录的账号与所选号不符"))
        lid = self.start()
        self.waiting(lid)
        js = self.authorized(lid, aid)
        self.assertEqual(js["code"], "account_exists")
        st, _ = self.web("POST", "/api/v1/admin/accounts/%s/remove" % aid)
        lid = self.start()
        self.waiting(lid)
        self.authorized(lid, aid)
        self.assertEqual(self.row(lid)["reason"], "这个号已移出号池，请在账号页先恢复")

    def test_result_clock_ahead_rejected_with_reason(self):
        """Y-3：设备登录结果的访问令牌过期时刻超前号池 3 小时（目标机器时钟偏快）：拒绝，待办失败原因说明时钟。"""
        from poolsvc import routes_device_login
        aid = self.account("a")
        before = self.cipher(aid)
        lid = self.start(account_id=aid)
        self.waiting(lid)
        self.authorized(lid, aid)
        st, js = self.result(lid, D.cred("a", int(self.clock.now() + 3 * 3600)))
        self.assertEqual((st, js["code"]), (400, "credential_unsupported"))
        self.assertEqual((self.row(lid)["status"], self.row(lid)["reason"]), ("failed", routes_device_login.CLOCK_TEXT))
        self.assertEqual(self.cipher(aid), before)

    def test_result_rejections_keep_cipher(self):
        """AC-8：各种拒绝后令牌密文字节不变、待办是带原因的终态、有 device_login_rejected 审计。"""
        aid = self.account("a")
        before = self.cipher(aid)
        cases = [("mismatch", D.cred("b", 1_700_003_600), 409, "account_mismatch"),
                 ("bad", {"data_b64": "eyJ4IjoxfQ=="}, 400, "credential_unsupported"),
                 ("far", D.cred("a", 1_800_000_000), 400, "credential_unsupported"),
                 ("mode", D.cred("a", 1_700_003_600), 409, "device_mode_off")]
        for name, c, code, err in cases:
            lid = self.start(account_id=aid)
            self.waiting(lid)
            self.authorized(lid, aid)
            if name == "mode":
                self.conn.execute("UPDATE accounts SET token_mode='central' WHERE id=?", (aid,))
            st, js = self.result(lid, c)
            self.assertEqual((st, js["code"]), (code, err), name)
            self.assertEqual(self.row(lid)["status"], "failed", name)
            self.assertTrue(self.row(lid)["reason"], name)
        self.assertEqual(self.cipher(aid), before)
        self.assertEqual(len(self.audits("device_login_rejected")), 4)
        self.assertEqual(self.result(lid, D.cred("a"), dev="p1-d2")[0], 404)

    def test_removed_or_deleted_during_login(self):
        aid = self.account("a")
        lid = self.start(account_id=aid)
        self.waiting(lid)
        self.authorized(lid, aid)
        self.web("POST", "/api/v1/admin/accounts/%s/remove" % aid)
        self.assertEqual((self.row(lid)["status"], self.row(lid)["reason"]), ("cancelled", "号已移出号池"))
        st, js = self.result(lid, D.cred("a", 1_700_003_600))
        self.assertEqual((st, js["code"]), (409, "login_closed"))
        self.assertTrue(db.account_removed(self.conn, aid))

    def test_mode_switch_cancels(self):
        aid = self.account("a")
        lid = self.start(account_id=aid)
        lid2 = self.start("p1-d2")
        self.web("POST", "/api/v1/admin/accounts/%s/token-mode" % aid, {"mode": "central"})
        self.assertEqual(self.row(lid)["status"], "cancelled")
        self.web("PUT", "/api/v1/admin/config", {"changes": {"token_mode": "central"}})
        self.assertEqual(self.row(lid2)["status"], "cancelled")


class DeadlineTest(LoginCase):
    def test_reads_show_expired_without_writes(self):
        """R10：只推进时钟、不写库，管理页和设备端读到的都是 expired，deadline 为 null。"""
        lid = self.start()
        self.clock.advance(device_login.QUEUED_SECS)
        st, js = self.web("GET", "/api/v1/admin/device-logins/" + lid)
        self.assertEqual((js["status"], js["deadline"], js["reason"]), ("expired", None, device_login.WHY_QUEUED))
        self.assertEqual(self.call("p1-d1", "GET", "/api/v1/device/logins/" + lid)[1]["status"], "expired")
        self.assertEqual(self.row(lid)["status"], "queued")
        self.assertNotIn("login_task", self.call("p1-d1", "GET", "/api/v1/device/status")[1])
        self.start()        # 截止过了的不挡新发起
        self.assertEqual(self.row(lid)["status"], "expired")

    def test_authorized_timeout_fails(self):
        lid = self.start()
        self.waiting(lid)
        self.authorized(lid, D.aid_of("n"))
        self.clock.advance(device_login.AUTHORIZED_SECS)
        st, js = self.result(lid, D.cred("n", 1_700_003_600))
        self.assertEqual((js["code"], js["details"]["status"]), ("login_closed", "failed"))


if __name__ == "__main__":
    unittest.main()
