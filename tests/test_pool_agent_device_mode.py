"""设备令牌模式的客户端：完整包装号、本机刷新后回传（R5）、本机登录失效的定性（R1、W1、W2、D1、D2）、
完整包的装号规则（R7）、能力头。对本机假服务（FakePool），号池回包、额度读数、刷新探测都是替身。"""
from __future__ import annotations

import base64
import json
import subprocess
from unittest import mock

import _support  # noqa: F401
from _support import START_URL, US_ARN, read_kv, whoami_text

import manual_switch
import pool_agent
import pool_client
import pool_credits
import test_pool_agent as tpa
from poolsvc import kiro_login
from test_pool_agent import ACQUIRE, EMAIL_A, NOW, RENEW1, lease

ROW = "kirocli:odic:token"
CRED1 = ("POST", "/api/v1/leases/L1/credential")
SESS = {"region": "us-east-1", "start_url": START_URL, "client_id": "CID-A", "client_secret": "CSEC-A",
        "client_secret_expires_at": 1900000000}
PROFILE = {"email": EMAIL_A, "name": "KiroProfile-us-east-1", "arn": US_ARN}


def setUpModule():
    tpa.setUpModule()


def tearDownModule():
    tpa.tearDownModule()


def full_cred(access, expires_at, refresh="RT-ONE", client_id="CID-A"):
    tokens = {"access_token": access, "refresh_token": refresh, "expires_at": expires_at}
    c = kiro_login.credential_of("srcA", kiro_login.build_files(dict(SESS, client_id=client_id), tokens, PROFILE))
    return {"kind": "full", "data_b64": c["data_b64"], "version": int(expires_at)}


def token_of(cred):
    files = json.loads(base64.b64decode(cred["data_b64"]))["accounts"]
    return json.loads(bytes.fromhex(base64.b64decode(next(iter(files.values()))["token.hex"]).decode()))


class DeviceAgentCase(tpa.AgentCase):
    def setUp(self):
        super().setUp()
        self.quota = lambda: (True, "", dict(self.reading))
        self.probe_calls = []
        self.probe_result = ("network", False)

    def probe(self, source):
        self.probe_calls.append(source)
        r = self.probe_result
        return r(source) if callable(r) else r

    def tick(self):
        pool_agent.tick(self.lines.append, context=self.ctx, store=self.store, read_quota=self.quota, clock=lambda: NOW,
                        refresh_probe=self.probe)

    def know(self, cred_or_tok, email=EMAIL_A):
        tok = cred_or_tok if isinstance(cred_or_tok, dict) and "access_token" in cred_or_tok else token_of(cred_or_tok)
        self.who[json.dumps(tok, separators=(",", ":"))] = whoami_text(email, US_ARN)

    def install(self, access="ACCESS-1", expires_at=NOW + 3600):
        cred = full_cred(access, expires_at)
        self.know(cred)
        self.pool.responses[ACQUIRE] = (200, {"lease": lease(), "credential": cred, "reading_stale": False}, {})
        self.tick()
        self.pool.requests.clear()
        self.lines.clear()
        return cred

    def live(self):
        return json.loads(bytes.fromhex(read_kv(self.db)[ROW]).decode())

    def set_live(self, tok):
        text = json.dumps(tok, separators=(",", ":")).replace("'", "''")
        subprocess.run(["sqlite3", self.db, "UPDATE auth_kv SET value=CAST('%s' AS TEXT) WHERE key='%s';" % (text, ROW)],
                       check=True)

    def backup_tok(self):
        name = pool_agent.load_state()["lease"]["local_name"]
        return json.loads(self.store.login_rows(name)[ROW])

    def renew_body(self):
        return json.loads(self.calls(RENEW1)[-1]["body"])

    def keep(self, **extra):
        self.respond(RENEW1, 200, dict({"action": "keep", "lease": lease()}, **extra))


class InstallTests(DeviceAgentCase):
    def test_full_package_installed_with_refresh_token(self):
        self.install()
        st = pool_agent.load_state()
        self.assertEqual((st["lease"]["cred_kind"], st["lease"]["cred_version"]), ("full", NOW + 3600))
        self.assertEqual(self.live()["refresh_token"], "RT-ONE")

    def test_tick_requests_carry_caps_header(self):
        self.install()
        self.keep()
        self.tick()
        self.assertEqual(self.calls(RENEW1)[-1]["headers"].get("X-Client-Caps"), "device-login")


class RefreshPushTests(DeviceAgentCase):
    def test_local_refresh_is_pushed_and_not_a_failure(self):
        """AC-12：本机刷新后过期时刻变大：同一周期先回传再续租，不报 login_failed、不重装。"""
        self.install()
        newer = dict(self.live(), access_token="ACCESS-2", expires_at="2027-01-15T10:00:00.000000Z")
        self.know(newer)
        self.set_live(newer)
        self.respond(CRED1, 200, {"accepted": True, "reason": "ok", "version": NOW + 7200})
        self.keep()
        self.tick()
        paths = [r["path"] for r in self.pool.requests]
        self.assertLess(paths.index(CRED1[1]), paths.index(RENEW1[1]))
        pushed = json.loads(self.calls(CRED1)[0]["body"])["credential"]
        self.assertEqual(token_of(pushed)["access_token"], "ACCESS-2")
        self.assertNotIn("login_error", self.renew_body())
        self.assertEqual(self.live()["access_token"], "ACCESS-2")
        self.assertEqual(pool_agent.load_state()["lease"]["cred_version"], NOW + 7200)

    def test_rejected_push_does_not_block_renew(self):
        self.install()
        newer = dict(self.live(), access_token="ACCESS-2", expires_at="2027-01-15T10:00:00.000000Z")
        self.know(newer)
        self.set_live(newer)
        self.respond(CRED1, 200, {"accepted": False, "reason": "not_newer", "version": 1})
        self.keep()
        self.tick()
        self.assertEqual(len(self.calls(RENEW1)), 1)
        self.assertEqual(pool_agent.load_state()["lease"]["cred_version"], NOW + 3600)

    def test_newer_package_from_another_device_only_updates_backup(self):
        """R7：本机令牌有效时，别的设备回传的更晚的包只进备份，本机登录库字节不变。"""
        self.install()
        before = read_kv(self.db)
        other = full_cred("ACCESS-OTHER", NOW + 9000)
        self.know(other)
        self.keep(credential=other)
        self.tick()
        self.assertEqual(read_kv(self.db), before)
        self.assertEqual(self.backup_tok()["access_token"], "ACCESS-OTHER")

    def test_downgrade_replaces_local_full_with_short(self):
        self.install()
        from poolsvc import short_token
        short = short_token.short_of(dict(full_cred("ACCESS-S", NOW + 5000), version=1))
        short = {"kind": "short", "data_b64": short["data_b64"], "version": short["version"]}
        self.know(short)
        self.keep(credential=short)
        self.tick()
        self.assertNotIn("refresh_token", self.live())
        self.assertEqual(pool_agent.load_state()["lease"]["cred_kind"], "short")


class RevokeCleanupTests(DeviceAgentCase):
    """V-4 / R7：完整包租约被收回、号被移出后，本机 kiro-cli 登录库里不再留着这个号的长期令牌；短期包租约和以前一样。"""
    STATUS = ("GET", "/api/v1/device/status")

    def kv_text(self):
        return " ".join(bytes.fromhex(v).decode("utf-8", "replace") for v in read_kv(self.db).values())

    def test_full_lease_not_yours_clears_local_refresh_token(self):
        for status, code in tpa.NOT_YOURS:
            with self.subTest(code=code):
                self.install()
                self.assertIn("RT-ONE", self.kv_text())
                self.err(RENEW1, status, code)
                self.tick()
                st = pool_agent.load_state()
                self.assertIsNone(st["lease"])
                self.assertEqual(st["borrowed"], [])
                self.assertNotIn("RT-ONE", self.kv_text())
                self.assertEqual(self.store.current()["email"], tpa.EMAIL_MINE)     # 退回本机自己的号
                self.assertEqual(self.names(), ["mine"])
                self.pool.responses.clear()

    def test_full_lease_without_own_account_goes_logged_out(self):
        self.store.remove_account("mine")
        self.install()
        self.err(RENEW1, 409, "lease_revoked")
        self.tick()
        self.assertNotIn("RT-ONE", self.kv_text())
        self.assertNotIn(ROW, read_kv(self.db))

    def test_full_lease_account_removed_clears_local_refresh_token(self):
        self.install()
        self.respond(self.STATUS, 200, {"status": "lease_revoked", "reason": "account_removed"})
        self.respond(ACQUIRE, 409, {"code": "no_available_account", "message": "m", "details": {}})
        pool_agent.quick_check(self.lines.append, context=self.ctx, store=self.store, clock=lambda: NOW)
        self.assertIsNone(pool_agent.load_state()["lease"])
        self.assertNotIn("RT-ONE", self.kv_text())
        self.assertEqual(self.names(), ["mine"])

    def test_short_lease_not_yours_unchanged(self):
        from poolsvc import short_token
        short = short_token.short_of(dict(full_cred("ACCESS-S", NOW + 5000), version=1))
        short = {"kind": "short", "data_b64": short["data_b64"], "version": short["version"]}
        self.know(short)
        self.pool.responses[ACQUIRE] = (200, {"lease": lease(), "credential": short, "reading_stale": False}, {})
        self.tick()
        self.assertEqual(pool_agent.load_state()["lease"]["cred_kind"], "short")
        before = read_kv(self.db)
        self.err(RENEW1, 409, "lease_revoked")
        self.tick()
        self.assertEqual(read_kv(self.db), before)      # 基线：只删借来的备份，本机登录不动
        self.assertEqual(self.names(), ["mine"])


class FailureProbeTests(DeviceAgentCase):
    def test_auth_reading_reports_login_failed(self):
        self.install()
        self.quota = lambda: (False, pool_credits.ErrorText("x", "auth"), None)
        self.keep()
        self.tick()
        self.assertEqual(self.renew_body()["login_error"], {"kind": "login_failed"})

    def test_network_or_ok_reading_does_not(self):
        self.install()
        for q in ((False, pool_credits.ErrorText("x", "network"), None), (True, "", dict(self.reading))):
            self.quota = lambda q=q: q
            self.keep()
            self.tick()
            self.assertNotIn("login_error", self.renew_body())

    def test_short_lease_auth_reading_unchanged(self):
        self.pool.responses[ACQUIRE] = self.grant("srcA")
        self.tick()
        self.quota = lambda: (False, pool_credits.ErrorText("x", "auth"), None)
        self.keep()
        self.tick()
        self.assertNotIn("login_error", self.renew_body())

    def test_whoami_gone_uses_refresh_probe(self):
        """W2：whoami 读不出身份时用一次本机刷新定性，只有 auth 才报。"""
        self.install()
        self.quota = lambda: (False, pool_credits.ErrorText("未登录", ""), None)
        with mock.patch.object(pool_agent, "_live_key", return_value=None):
            for result, want in ((("network", False), False), (("network", False), False), (("ok", False), False),
                                 (("auth", False), True)):
                self.probe_result = result
                self.keep()
                self.tick()
                self.assertEqual("login_error" in self.renew_body(), want, result)
        self.assertEqual(self.probe_calls, [None] * 4)

    def test_probe_not_called_when_refresh_token_differs(self):
        self.install()
        self.set_live(dict(self.live(), refresh_token="SOMEONE-ELSE"))
        self.quota = lambda: (False, pool_credits.ErrorText("未登录", ""), None)
        with mock.patch.object(pool_agent, "_live_key", return_value=None):
            self.keep()
            self.tick()
        self.assertEqual(self.probe_calls, [])

    def test_rotated_on_whoami_gone_is_pushed(self):
        """D1 (a)：refresh_probe(None) 刷新成功且换发了长期令牌、whoami 为空：同一次续租里回传新包。"""
        self.install()

        def rotate(source):
            self.set_live(dict(self.live(), access_token="ACCESS-R", refresh_token="RT-TWO",
                               expires_at="2027-01-15T10:00:00.000000Z"))
            return ("ok", True)

        self.probe_result = rotate
        self.quota = lambda: (False, pool_credits.ErrorText("未登录", ""), None)
        self.respond(CRED1, 200, {"accepted": True, "reason": "ok", "version": NOW + 7200})
        self.keep()
        with mock.patch.object(pool_agent, "_live_key", return_value=None):
            self.tick()
        pushed = json.loads(self.calls(CRED1)[0]["body"])["credential"]
        self.assertEqual(token_of(pushed)["refresh_token"], "RT-TWO")
        self.assertNotIn("login_error", self.renew_body())


class RowMissingTests(DeviceAgentCase):
    def delete_rows(self):
        subprocess.run(["sqlite3", self.db, "DELETE FROM auth_kv;"], check=True)

    def test_row_missing_reports_zero_and_rewrites(self):
        """W1：本机令牌行没了：报 credential_version=0、不带 login_error；号池重发的包写回本机。"""
        cred = self.install()
        self.delete_rows()
        self.keep(credential=cred)
        self.tick()
        body = self.renew_body()
        self.assertEqual(body["credential_version"], 0)
        self.assertNotIn("login_error", body)
        self.assertEqual(self.live()["access_token"], "ACCESS-1")
        self.assertFalse(pool_agent.load_state()["install_failed"])

    def test_row_missing_without_package_sets_install_failed(self):
        self.install()
        self.delete_rows()
        self.keep()
        self.tick()
        st = pool_agent.load_state()
        self.assertEqual((st["install_failed"], st["login_failed"]), (True, False))

    def test_write_back_fails_probe_auth_counts(self):
        cred = self.install()
        self.delete_rows()
        self.probe_result = ("auth", False)
        self.keep(credential=cred)
        with mock.patch.object(manual_switch, "use_account_checked", return_value=(False, "x", False)):
            self.tick()
        st = pool_agent.load_state()
        self.assertEqual((st["install_failed"], st["login_failed"]), (False, True))
        self.assertEqual(self.probe_calls, [st["lease"]["local_name"]])
        self.keep()
        self.tick()
        self.assertEqual(self.renew_body()["login_error"], {"kind": "login_failed"})

    def test_write_back_fails_probe_network_is_install_failed(self):
        cred = self.install()
        self.delete_rows()
        self.keep(credential=cred)
        with mock.patch.object(manual_switch, "use_account_checked", return_value=(False, "x", False)):
            self.tick()
        st = pool_agent.load_state()
        self.assertEqual((st["install_failed"], st["login_failed"]), (True, False))

    def test_write_back_fails_rotated_backup_pushed_first(self):
        """D1 (b)：refresh_probe(local_name) 刷新成功并换了备份的长期令牌、本机令牌行不在：先回传，再置 install_failed。"""
        cred = self.install()
        self.delete_rows()
        name = pool_agent.load_state()["lease"]["local_name"]

        def rotate(source):
            old = self.store.login_rows(source)[ROW]
            new = json.dumps(dict(json.loads(old), refresh_token="RT-TWO", expires_at="2027-01-15T10:00:00.000000Z"),
                             separators=(",", ":"))
            self.store.replace_login_row(source, ROW, old, new)
            return ("ok", True)

        self.probe_result = rotate
        self.respond(CRED1, 200, {"accepted": True, "reason": "ok", "version": NOW + 7200})
        self.keep(credential=cred)
        with mock.patch.object(manual_switch, "use_account_checked", return_value=(False, "x", False)):
            self.tick()
        self.assertEqual(self.probe_calls, [name])
        pushed = json.loads(self.calls(CRED1)[0]["body"])["credential"]
        self.assertEqual(token_of(pushed)["refresh_token"], "RT-TWO")
        self.assertTrue(pool_agent.load_state()["install_failed"])


class DefaultProbeTests(DeviceAgentCase):
    def test_missing_client_secret_is_other_without_network(self):
        """D2：本机注册缺 client_secret：不联网，返回 other。"""
        class PC:
            store = self.store
            called = []

            def _access(self, creds, force=False):
                self.called.append(1)

        rows = {ROW: json.dumps({"access_token": "a", "refresh_token": "r"}),
                "kirocli:odic:device-registration": json.dumps({"client_id": "c"})}
        pc = PC()
        with mock.patch("cli.credits_instance", return_value=pc), mock.patch.object(self.store, "login_rows",
                                                                                     return_value=rows):
            self.assertEqual(pool_agent._default_refresh_probe(None), ("other", False))
        self.assertEqual(PC.called, [])

    def test_kinds(self):
        import kiro_api
        rows = {ROW: json.dumps({"access_token": "a", "refresh_token": "r"}),
                "kirocli:odic:device-registration": json.dumps({"client_id": "c", "client_secret": "s"})}
        for exc, want in ((kiro_api.ApiError("auth", "x"), "auth"), (kiro_api.ApiError("network", "x"), "network"),
                          (kiro_api.ApiError("other", "x"), "other"), (RuntimeError("x"), "other"), (None, "ok")):
            pc = mock.Mock()
            pc.store.login_rows.return_value = rows
            pc._access.side_effect = exc
            with mock.patch("cli.credits_instance", return_value=pc):
                self.assertEqual(pool_agent._default_refresh_probe(None)[0], want)


class LoginPollTests(DeviceAgentCase):
    def test_poll_hint_from_409(self):
        self.respond(ACQUIRE, 409, {"code": "no_available_account", "message": "m", "details": {"login_poll": True}})
        self.tick()
        self.assertTrue(pool_agent.load_state()["login_poll"])
        self.pool.requests.clear()
        pool_agent.quick_check(self.lines.append, context=self.ctx, store=self.store, clock=lambda: NOW)
        self.assertEqual([r["path"] for r in self.pool.requests], ["/api/v1/device/status"])

    def test_no_poll_no_request(self):
        self.respond(ACQUIRE, 409, {"code": "no_available_account", "message": "m", "details": {}})
        self.tick()
        self.assertFalse(pool_agent.load_state()["login_poll"])
        self.pool.requests.clear()
        pool_agent.quick_check(self.lines.append, context=self.ctx, store=self.store, clock=lambda: NOW)
        self.assertEqual(self.pool.requests, [])


class LeaveCleanupTests(DeviceAgentCase):
    """W-2：sk pool leave（卸载前）在通知号池之前清掉完整包租约留在本机的长期令牌；短期包租约和以前一样。"""

    def kv_text(self):
        return " ".join(bytes.fromhex(v).decode("utf-8", "replace") for v in read_kv(self.db).values())

    def leave(self):
        import pool_cmd_admin
        out = []
        done = pool_client.Result(pool_client.OK, 200, data={"device_id": "d", "revoked_leases": 1})
        with mock.patch.object(pool_agent, "_default_store", return_value=self.store), \
                mock.patch.object(pool_client, "device_leave", return_value=done) as sent:
            code = pool_cmd_admin._leave([], out.append)
        self.assertEqual((code, sent.call_count), (0, 1))

    def test_full_lease_cleared_on_leave(self):
        self.install()
        self.assertIn("RT-ONE", self.kv_text())
        self.leave()
        st = pool_agent.load_state()
        self.assertIsNone(st["lease"])
        self.assertEqual(st["borrowed"], [])
        self.assertNotIn("RT-ONE", self.kv_text())
        self.assertEqual(self.names(), ["mine"])
        self.assertEqual(self.store.current()["email"], tpa.EMAIL_MINE)

    def test_full_lease_cleared_even_if_pool_unreachable(self):
        self.install()
        import pool_cmd_admin
        down = pool_client.Result(pool_client.UNREACHABLE)
        with mock.patch.object(pool_agent, "_default_store", return_value=self.store), \
                mock.patch.object(pool_client, "device_leave", return_value=down):
            self.assertEqual(pool_cmd_admin._leave([], lambda _m: None), 1)
        self.assertNotIn("RT-ONE", self.kv_text())

    def test_short_lease_leave_unchanged(self):
        from poolsvc import short_token
        short = short_token.short_of(dict(full_cred("ACCESS-S", NOW + 5000), version=1))
        short = {"kind": "short", "data_b64": short["data_b64"], "version": short["version"]}
        self.know(short)
        self.pool.responses[ACQUIRE] = (200, {"lease": lease(), "credential": short, "reading_stale": False}, {})
        self.tick()
        before, st_before = read_kv(self.db), pool_agent.load_state()
        self.leave()
        self.assertEqual(read_kv(self.db), before)
        self.assertEqual(pool_agent.load_state(), st_before)


class RegistrationChangeTests(DeviceAgentCase):
    """W-4：号在别处重新登录换了设备注册：本机还登着旧注册时续租拿到的新包要写回本机；判断本机登着的是不是借来的号
    按账号身份，不要求注册相同；收回后新旧两份长期令牌都不留。"""
    DEVREG = "kirocli:odic:device-registration"

    def kv_text(self):
        return " ".join(bytes.fromhex(v).decode("utf-8", "replace") for v in read_kv(self.db).values())

    def live_cid(self):
        return json.loads(bytes.fromhex(read_kv(self.db)[self.DEVREG]).decode())["client_id"]

    def test_new_registration_installed_then_cleared(self):
        self.install()
        self.assertEqual(self.live_cid(), "CID-A")
        new = full_cred("ACCESS-NEW", NOW + 3000, refresh="RT-TWO", client_id="CID-NEW")    # 本机令牌没过期
        self.know(new)
        self.keep(credential=new)
        self.tick()
        self.assertEqual(self.live_cid(), "CID-NEW")
        self.assertEqual(self.live()["refresh_token"], "RT-TWO")
        self.assertEqual(pool_agent.load_state()["lease"]["cred_kind"], "full")
        self.err(RENEW1, 409, "lease_revoked")
        self.tick()
        text = self.kv_text()
        self.assertNotIn("RT-ONE", text)
        self.assertNotIn("RT-TWO", text)
        self.assertEqual(self.names(), ["mine"])

    def test_cleanup_by_identity_when_registration_differs(self):
        """备份已换成新注册、本机还是旧注册（访问令牌也不同）：收回时照样清掉本机的长期令牌。"""
        self.install()
        import export_import
        new = full_cred("ACCESS-NEW", NOW + 3000, refresh="RT-TWO", client_id="CID-NEW")
        name = pool_agent.load_state()["lease"]["local_name"]
        self.assertTrue(export_import._write_account(self.store, name, pool_agent._unpack(new)))
        self.assertFalse(pool_agent._same_login(self.store, name))
        self.err(RENEW1, 409, "lease_revoked")
        self.tick()
        self.assertNotIn("RT-ONE", self.kv_text())
        self.assertEqual(self.store.current()["email"], tpa.EMAIL_MINE)


class KindReportTests(DeviceAgentCase):
    """W-5：续租报本机实际装着的包（credential_kind）；降级包没装上时仍记 full，收回时照样清本机长期令牌。"""

    def kv_text(self):
        return " ".join(bytes.fromhex(v).decode("utf-8", "replace") for v in read_kv(self.db).values())

    def test_renew_reports_kind(self):
        self.install()
        self.keep()
        self.tick()
        self.assertEqual(self.renew_body()["credential_kind"], "full")

    def test_failed_downgrade_keeps_full_and_cleanup_still_runs(self):
        self.install()
        from poolsvc import short_token
        short = short_token.short_of(dict(full_cred("ACCESS-S", NOW + 5000), version=1))
        short = {"kind": "short", "data_b64": short["data_b64"], "version": short["version"]}
        self.know(short)
        self.keep(credential=short)
        with mock.patch.object(manual_switch, "use_account_checked", return_value=(False, "x")):
            self.tick()
        self.assertEqual(pool_agent.load_state()["lease"]["cred_kind"], "full")
        self.assertEqual(self.live()["refresh_token"], "RT-ONE")
        self.keep(credential=short)
        self.tick()         # 号池再发一次降级包：这次装上了
        self.assertEqual(self.renew_body()["credential_kind"], "full")
        self.assertEqual(pool_agent.load_state()["lease"]["cred_kind"], "short")
        self.assertNotIn("refresh_token", self.live())

    def test_failed_downgrade_then_revoked_clears(self):
        self.install()
        from poolsvc import short_token
        short = short_token.short_of(dict(full_cred("ACCESS-S", NOW + 5000), version=1))
        short = {"kind": "short", "data_b64": short["data_b64"], "version": short["version"]}
        self.know(short)
        self.keep(credential=short)
        with mock.patch.object(manual_switch, "use_account_checked", return_value=(False, "x")):
            self.tick()
        self.err(RENEW1, 409, "lease_revoked")
        self.tick()
        self.assertNotIn("RT-ONE", self.kv_text())
        self.assertEqual(self.names(), ["mine"])


class UpgradeHalfWrittenTests(DeviceAgentCase):
    """X-1：短期包租约收到完整包，写回本机后换区域失败：本机退回写之前的样子，下次续租仍报 short（号池重发）；
    退不回去时记 full，收回时照样清掉本机的长期令牌。"""

    def kv_text(self):
        return " ".join(bytes.fromhex(v).decode("utf-8", "replace") for v in read_kv(self.db).values())

    def short_lease(self):
        from poolsvc import short_token
        short = short_token.short_of(dict(full_cred("ACCESS-S", NOW + 5000), version=1))
        short = {"kind": "short", "data_b64": short["data_b64"], "version": short["version"]}
        self.know(short)
        self.pool.responses[ACQUIRE] = (200, {"lease": lease(), "credential": short, "reading_stale": False}, {})
        self.tick()
        self.assertEqual(pool_agent.load_state()["lease"]["cred_kind"], "short")
        full = full_cred("ACCESS-F", NOW + 6000)
        self.know(full)
        self.keep(credential=full)
        return full

    def test_region_fail_restores_and_retries(self):
        self.short_lease()
        with mock.patch.object(pool_agent, "_match_region", return_value=(False, "x", "")):
            self.tick()
        self.assertEqual(pool_agent.load_state()["lease"]["cred_kind"], "short")
        self.assertNotIn("RT-ONE", self.kv_text())
        self.assertEqual(self.live()["access_token"], "ACCESS-S")
        self.tick()         # 下一次续租仍报 short，号池按 W-5 重发；这次装上了
        self.assertEqual(self.renew_body()["credential_kind"], "short")
        self.assertEqual(pool_agent.load_state()["lease"]["cred_kind"], "full")
        self.assertEqual(self.live()["refresh_token"], "RT-ONE")

    def test_region_fail_restore_fails_then_revoked_clears(self):
        self.short_lease()
        with mock.patch.object(pool_agent, "_match_region", return_value=(False, "x", "")), \
                mock.patch.object(pool_agent.switch_check, "restore", return_value=(False, "x")):
            self.tick()
        self.assertEqual(pool_agent.load_state()["lease"]["cred_kind"], "full")
        self.assertIn("RT-ONE", self.kv_text())
        self.err(RENEW1, 409, "lease_revoked")
        self.tick()
        self.assertNotIn("RT-ONE", self.kv_text())
        self.assertEqual(self.names(), ["mine"])


class GrantHalfWrittenTests(DeviceAgentCase):
    """Y-1：借号、换号收到完整包没装好又退不回借号前的样子时，kiro-cli 里不留没记账的长期令牌：
    当场按 drop_full_login 的规则清；还清不掉时临时租约记 stray_full，收回、卸载时再清。短期包和退回成功时不变。"""

    def kv_text(self):
        return " ".join(bytes.fromhex(v).decode("utf-8", "replace") for v in read_kv(self.db).values())

    def offer(self):
        cred = full_cred("ACCESS-1", NOW + 3600)
        self.know(cred)
        self.pool.responses[ACQUIRE] = (200, {"lease": lease(), "credential": cred, "reading_stale": False}, {})

    def test_region_and_restore_fail_cleared_at_once_then_revoked(self):
        self.offer()
        with mock.patch.object(pool_agent, "_match_region", return_value=(False, "x", "")), \
                mock.patch.object(pool_agent.switch_check, "restore", return_value=(False, "x")):
            self.tick()
        st = pool_agent.load_state()
        self.assertEqual((st["lease"]["local_name"], st["lease"].get("stray_full")), ("", None))
        self.assertNotIn("RT-ONE", self.kv_text())
        self.assertEqual(self.store.current()["email"], tpa.EMAIL_MINE)     # 切回了本机唯一的自有号
        self.err(RENEW1, 409, "lease_revoked")
        self.err(tpa.SWITCH1, 409, "lease_revoked")
        self.tick()
        self.assertNotIn("RT-ONE", self.kv_text())
        self.assertEqual(self.names(), ["mine"])

    def revert_failed(self, store, name):
        """use_account_checked 替身：借来的号写进了本机、退不回去（REVERT_FAILED）；切回自有号也失败。"""
        if name != "mine":
            store.use_account(name)
        return False, pool_agent.switch_check.outcome(pool_agent.switch_check.REVERT_FAILED, name, "x"), False

    def stray(self):
        self.offer()
        with mock.patch.object(manual_switch, "use_account_checked", side_effect=self.revert_failed), \
                mock.patch.object(pool_agent.switch_check, "restore", return_value=(False, "x")):
            self.tick()
        st = pool_agent.load_state()
        self.assertEqual((st["lease"]["local_name"], st["lease"].get("cred_kind")), ("", None))
        self.assertTrue(st["lease"]["stray_full"])
        self.assertIn(st["lease"]["stray_full"], st["borrowed"])
        self.assertIn("RT-ONE", self.kv_text())

    def test_revert_failed_then_leave_clears(self):
        self.stray()
        self.assertTrue(pool_agent.drop_full_for_leave(store=self.store))
        self.assertNotIn("RT-ONE", self.kv_text())
        self.assertEqual(self.names(), ["mine"])
        self.assertIsNone(pool_agent.load_state()["lease"])

    def test_revert_failed_then_revoked_clears(self):
        self.stray()
        self.err(tpa.SWITCH1, 409, "lease_revoked")      # 下个周期照常申请换号（install_failed），号池说租约已收回
        self.tick()
        self.assertEqual(json.loads(self.calls(tpa.SWITCH1)[-1]["body"])["reason"], "manual")
        self.assertNotIn("RT-ONE", self.kv_text())
        self.assertEqual(self.names(), ["mine"])

    def test_revert_ok_unchanged(self):
        """对照组：退回成功时临时租约和以前一样（不记 full、不记 stray_full），下个周期照常申请换号。"""
        self.offer()
        with mock.patch.object(pool_agent, "_match_region", return_value=(False, "x", "")):
            self.tick()
        st = pool_agent.load_state()
        self.assertEqual(st["lease"], {"lease_id": "L1", "account_id": "acct_aaaaaa111111", "alias": "a",
                                       "local_name": "", "cred_version": None})
        self.assertNotIn("RT-ONE", self.kv_text())
        self.pool.requests.clear()
        self.tick()
        self.assertEqual(json.loads(self.calls(tpa.SWITCH1)[-1]["body"])["reason"], "manual")


class StaleLiveTokenTests(DeviceAgentCase):
    """X-2：备份里是号池后来发的新包（本机令牌有效时只换了备份），本机旧长期令牌被 AWS 拒：先装上备份再读，
    读得到就不报失效（不进 N 台计数）；最新的包也被拒才报。"""

    def setUp(self):
        super().setUp()
        self.dead = set()

    def reading_by_token(self):
        return (False, pool_credits.ErrorText("x", "auth"), None) if self.live()["refresh_token"] in self.dead \
            else (True, "", dict(self.reading))

    def stale(self):
        self.install()
        newer = full_cred("ACCESS-2", NOW + 9000, refresh="RT-TWO")
        self.know(newer)
        self.keep(credential=newer)
        self.tick()
        self.assertEqual(self.live()["refresh_token"], "RT-ONE")     # 本机令牌有效：只换备份（AC-12）
        self.assertEqual(self.backup_tok()["refresh_token"], "RT-TWO")
        self.quota = self.reading_by_token
        self.keep()

    def test_old_local_token_dead_installs_backup_no_report(self):
        self.stale()
        self.dead.add("RT-ONE")
        self.tick()
        self.assertNotIn("login_error", self.renew_body())
        self.assertEqual(self.live()["refresh_token"], "RT-TWO")
        self.assertFalse(pool_agent.load_state()["login_failed"])
        self.tick()
        self.assertNotIn("login_error", self.renew_body())

    def test_backup_also_dead_reports(self):
        self.stale()
        self.dead.update({"RT-ONE", "RT-TWO"})
        self.tick()
        self.assertEqual(self.live()["refresh_token"], "RT-TWO")
        self.assertEqual(self.renew_body()["login_error"], {"kind": "login_failed"})

    def test_backup_install_fails_not_reported_unless_backup_rejected(self):
        self.stale()
        self.dead.add("RT-ONE")
        with mock.patch.object(manual_switch, "use_account_checked", return_value=(False, "x", False)):
            self.tick()
            self.assertNotIn("login_error", self.renew_body())
            self.probe_result = ("auth", False)
            self.tick()
        self.assertEqual(self.renew_body()["login_error"], {"kind": "login_failed"})

    def test_same_token_dead_reports_as_before(self):
        self.install()
        self.quota = lambda: (False, pool_credits.ErrorText("x", "auth"), None)
        self.keep()
        self.tick()
        self.assertEqual(self.renew_body()["login_error"], {"kind": "login_failed"})
        self.assertEqual(self.live()["refresh_token"], "RT-ONE")
