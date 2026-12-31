"""设备令牌模式：号池让本机登录一个号（pool_login.run）和中断后的对账（reconcile）。
AWS 和号池都是替身（不联网），本机登录库用测试的假 kiro-cli 库。"""
from __future__ import annotations

import json
from unittest import mock

import _support  # noqa: F401
from _support import START_URL, US_ARN, read_kv, whoami_text

import export_import
import manual_switch
import pool_agent
import pool_client
import pool_login
import test_pool_agent as tpa
from test_pool_agent import EMAIL_A, EMAIL_MINE, NOW

ACCESS, REFRESH, SECRET, DEVICE_CODE = "ACCESS-SECRET-9", "REFRESH-SECRET-9", "CLIENT-SECRET-9", "DEVICE-CODE-9"
LID = "dl_0123456789abcdef01234567"
TASK = {"login_id": LID, "status": "queued", "start_url": START_URL, "region": "us-east-1",
        "expect_account_id": None, "alias": None}
ROW = "kirocli:odic:token"


def setUpModule():
    tpa.setUpModule()


def tearDownModule():
    tpa.tearDownModule()


class FakeAws:
    def __init__(self):
        self.calls = []
        self.pending = 1
        self.error = None

    def __call__(self, url, headers, body, timeout=15):
        self.calls.append((url, headers.get("User-Agent")))
        if url.endswith("/client/register"):
            return 200, json.dumps({"clientId": "CID9", "clientSecret": SECRET, "clientSecretExpiresAt": 1900000000})
        if url.endswith("/device_authorization"):
            return 200, json.dumps({"deviceCode": DEVICE_CODE, "userCode": "ABCD-EFGH", "interval": 5, "expiresIn": 600,
                                    "verificationUriComplete": "https://device.sso.us-east-1.amazonaws.com/?c=1"})
        if url.endswith("/token"):
            if self.error:
                return 400, json.dumps({"error": self.error})
            if self.pending > 0:
                self.pending -= 1
                return 400, json.dumps({"error": "authorization_pending"})
            return 200, json.dumps({"accessToken": ACCESS, "refreshToken": REFRESH, "expiresIn": 3600})
        target = json.loads(body) if body else {}
        if "us-east-1" not in url:
            return 200, json.dumps({"profiles": []})
        if "profileArn" in target:
            return 200, json.dumps({"userInfo": {"email": EMAIL_A}, "usageBreakdownList": [
                {"resourceType": "CREDIT", "currentUsage": 10, "usageLimit": 1000}]})
        return 200, json.dumps({"profiles": [{"arn": US_ARN, "profileName": "KiroProfile-us-east-1"}]})


class FakePoolCalls:
    """号池替身：按函数名回结果，记下每次调用。"""

    def __init__(self):
        self.log = []
        self.get = [pool_client.Result(pool_client.OK, 200, data={"status": "waiting"})]
        self.progress_ok = {"waiting": True, "authorized": True}
        self.result = [pool_client.Result(pool_client.OK, 200, data={
            "status": "success", "account_id": "acc_x", "alias": "a-user", "result": "created",
            "credential_version": NOW + 3600, "lease": tpa.lease("L9", "acc_x", "a-user")})]

    def __call__(self, fn, *args, **kw):
        self.log.append((fn.__name__, args))
        if fn is pool_client.device_login_progress:
            st = args[1]["status"]
            ok = self.progress_ok.get(st, True)
            return pool_client.Result(pool_client.OK, 200, data={"status": st if ok else "failed", "accepted": ok})
        if fn is pool_client.device_login_get:
            return self.get[0] if len(self.get) == 1 else self.get.pop(0)
        if fn is pool_client.device_login_result:
            return self.result[0] if len(self.result) == 1 else self.result.pop(0)
        return pool_client.Result(pool_client.OK, 200, data={})

    def names(self):
        return [n for n, _ in self.log]

    def bodies(self):
        return [a[1] for n, a in self.log if n in ("device_login_progress", "device_login_result")]


class LoginCase(tpa.AgentCase):
    def setUp(self):
        super().setUp()
        self.aws = FakeAws()
        self.calls_ = FakePoolCalls()
        self.t = [NOW]
        tok = {"access_token": ACCESS, "expires_at": None, "oauth_flow": "DeviceCode", "refresh_token": REFRESH}
        self.who_new = whoami_text(EMAIL_A, US_ARN)
        self.state = pool_agent.load_state()
        real = self.store.cli_runner

        def runner(args, inp=None):        # 新登上的号：令牌行里带着 ACCESS 就回 A 的 whoami
            names = [str(a) for a in (args or [])]
            if "whoami" in names[:2]:
                try:
                    row = bytes.fromhex(read_kv(self.db).get(ROW, "")).decode()
                except ValueError:
                    row = ""
                if ACCESS in row:
                    return _support.Proc(0, self.who_new)
            return real(args, inp)
        self.store.cli_runner = runner
        del tok
        self.first = self.store.current()["email"]      # 装号前本机登着的号（测试库自带的那个，没有备份）

    def clock(self):
        return self.t[0]

    def sleep(self, secs):
        self.t[0] += secs

    def do_login(self, task=TASK):
        return pool_login.run(dict(task), store=self.store, state=self.state, root=None, call=self.calls_,
                              say=lambda key, **kw: self.lines.append(key), clock=self.clock, sleep=self.sleep,
                              post=self.aws)

    def tick(self):
        t = pool_agent._Tick(self.lines.append, None, self.ctx, self.store, lambda: (True, "", dict(self.reading)),
                             self.clock)
        t.call = self.calls_
        return t

    def secret_free(self):
        text = json.dumps(self.calls_.bodies()[:-1] if self.calls_.names()[-1] == "device_login_result"
                          else self.calls_.bodies())
        for s in (ACCESS, REFRESH, SECRET, DEVICE_CODE):
            self.assertNotIn(s, text)
        self.assertNotIn(SECRET, " ".join(self.lines))


class RunTests(LoginCase):
    def test_success(self):
        """AC-5 成功：本机装上、上报、记进 borrowed、恢复点清掉；UA 是客户端的；进度里没有令牌。"""
        self.assertEqual(self.do_login(), "success")
        st = pool_agent.load_state()
        self.assertEqual(st["lease"]["lease_id"], "L9")
        self.assertEqual(st["lease"]["cred_kind"], "full")
        self.assertIn(st["lease"]["local_name"], st["borrowed"])
        self.assertIsNone(st["login_pending"])
        self.assertEqual(self.store.current()["email"], EMAIL_A)
        self.assertTrue(all(ua == "ShiftKey-client/1.0" for _, ua in self.aws.calls))
        result = self.calls_.bodies()[-1]
        self.assertEqual(result["credential"]["kind"], "full")
        self.secret_free()
        with open(pool_agent.os.path.join(self.tmp, pool_agent.STATE_FILE), encoding="utf-8") as f:
            self.assertNotIn(REFRESH, f.read())

    def test_denied_and_expired(self):
        self.aws.error = "access_denied"
        before = read_kv(self.db)
        self.assertEqual(self.do_login(), "denied")
        self.assertEqual(self.calls_.bodies()[-1]["status"], "denied")
        self.aws.error = "expired_token"
        self.assertEqual(self.do_login(), "expired")
        self.aws.error, self.aws.pending = None, 10_000
        self.assertEqual(self.do_login(), "expired")
        self.assertEqual(read_kv(self.db), before)

    def test_cancelled_stops_polling(self):
        self.calls_.get = [pool_client.Result(pool_client.OK, 200, data={"status": "cancelled"})]
        self.assertEqual(self.do_login(), "closed")
        self.assertFalse(any(u.endswith("/token") for u, _ in self.aws.calls))

    def test_account_mismatch_changes_nothing(self):
        self.calls_.progress_ok["authorized"] = False
        before, names = read_kv(self.db), self.names()
        self.assertEqual(self.do_login(), "rejected")
        self.assertEqual((read_kv(self.db), self.names()), (before, names))
        self.assertIsNone(pool_agent.load_state()["login_pending"])

    def test_install_check_fails_restores(self):
        before, names = read_kv(self.db), self.names()
        with mock.patch.object(manual_switch, "use_account_checked", return_value=(False, "nope", False)):
            self.assertEqual(self.do_login(), "failed")
        self.assertEqual((read_kv(self.db), self.names()), (before, names))
        self.assertEqual(self.calls_.bodies()[-1]["status"], "failed")

    def test_no_lease_restores(self):
        self.calls_.result = [pool_client.Result(pool_client.OK, 200, data={"status": "success", "lease": None,
                                                                             "account_id": "x"})]
        names = self.names()
        self.assertEqual(self.do_login(), "no_lease")
        self.assertEqual(self.names(), names)
        self.assertEqual(self.store.current()["email"], self.first)

    def test_409_success_means_reconcile_and_cancelled_means_restore(self):
        """W3：结果请求收到 409 login_closed：success 时去对账，cancelled 时恢复本机。"""
        closed = lambda st: pool_client.Result(pool_client.REJECTED, 409, "login_closed",   # noqa: E731
                                               {"code": "login_closed", "details": {"status": st}})
        self.calls_.result = [closed("success")]
        self.assertEqual(self.do_login(), "reconcile")
        self.assertEqual(pool_agent.load_state()["login_pending"]["phase"], "reported")
        self.state["login_pending"] = None
        self.calls_.result = [closed("cancelled")]
        names, cur = self.names(), self.store.current()["email"]
        self.assertEqual(self.do_login(), "rejected")
        self.assertEqual(self.store.current()["email"], cur)
        self.assertNotIn("device_login_get", self.calls_.names()[-1:])
        self.assertGreaterEqual(len(self.names()), len(names) - 1)


class KeepOldLeaseTests(LoginCase):
    """V-6：设备本来有一条租约，本机登录入池成功但号池没接管（号满员、设备暂停借号，took_over=False）：
    号池那边旧租约不动，本机也保留它、退回原来的借号登录，下一轮照旧续租而不是去借号（单账号守卫不会卡住）。"""

    def borrow_first(self):
        self.pool.responses[tpa.ACQUIRE] = self.grant("srcB")
        pool_agent.tick(self.lines.append, context=self.ctx, store=self.store,
                        read_quota=lambda: (True, "", dict(self.reading)), clock=lambda: NOW)
        self.state = pool_agent.load_state()
        self.assertEqual(self.state["lease"]["lease_id"], "L1")
        self.assertEqual(self.store.current()["email"], tpa.EMAIL_B)
        self.pool.requests.clear()
        return dict(self.state["lease"])

    def next_tick_renews(self, old):
        st = pool_agent.load_state()
        self.assertEqual(st["lease"]["lease_id"], old["lease_id"])
        self.assertEqual(st["lease"]["local_name"], old["local_name"])
        self.assertIn(old["local_name"], st["borrowed"])
        self.assertEqual(self.store.current()["email"], tpa.EMAIL_B)
        self.respond(tpa.RENEW1, 200, {"action": "keep", "lease": tpa.lease()})
        pool_agent.tick(self.lines.append, context=self.ctx, store=self.store,
                        read_quota=lambda: (True, "", dict(self.reading)), clock=lambda: NOW)
        self.assertEqual(len(self.calls(tpa.RENEW1)), 1)
        self.assertEqual(self.calls(tpa.ACQUIRE), [])

    def test_success_without_takeover_keeps_old_lease(self):
        old = self.borrow_first()
        self.calls_.result = [pool_client.Result(pool_client.OK, 200, data={
            "status": "success", "lease": None, "took_over": False, "account_id": "x"})]
        self.assertEqual(self.do_login(), "no_lease")
        self.next_tick_renews(old)

    def test_reconcile_without_takeover_keeps_old_lease(self):
        old = self.borrow_first()
        self.calls_.result = [pool_client.Result(pool_client.UNREACHABLE, code="network_error")]
        self.assertEqual(self.do_login(), "pending")
        self.calls_.get = [pool_client.Result(pool_client.OK, 200, data={
            "status": "success", "account_id": "x", "lease": None, "took_over": False})]
        self.assertTrue(self.tick()._recover_login())
        self.assertIsNone(pool_agent.load_state()["login_pending"])
        self.next_tick_renews(old)

    def test_success_with_takeover_gone_clears_lease(self):
        """号池接管过（旧租约已按换号收回）但新租约已没了：照旧清掉本机租约（H18）。"""
        self.borrow_first()
        self.calls_.result = [pool_client.Result(pool_client.OK, 200, data={
            "status": "success", "lease": None, "took_over": True, "account_id": "x"})]
        self.assertEqual(self.do_login(), "no_lease")
        self.assertIsNone(pool_agent.load_state()["lease"])


class ReconcileTests(LoginCase):
    def unreachable_result(self):
        self.calls_.result = [pool_client.Result(pool_client.UNREACHABLE, code="network_error")]
        self.assertEqual(self.do_login(), "pending")
        lp = pool_agent.load_state()["login_pending"]
        self.assertEqual(lp["phase"], "reported")
        self.assertEqual(self.store.current()["email"], EMAIL_A)       # 没收到回包：先不恢复
        return lp

    def test_success_with_lease_is_adopted(self):
        lp = self.unreachable_result()
        self.calls_.get = [pool_client.Result(pool_client.OK, 200, data={
            "status": "success", "account_id": "acc_x", "lease": tpa.lease("L9", "acc_x", "a")})]
        t = self.tick()
        self.assertTrue(t._recover_login())
        st = pool_agent.load_state()
        self.assertEqual((st["lease"]["lease_id"], st["login_pending"]), ("L9", None))
        self.assertIn(lp["name"], st["borrowed"])
        self.assertNotIn("lease_acquire", self.calls_.names())

    def test_success_but_backup_gone_releases(self):
        lp = self.unreachable_result()
        self.store.remove_account(lp["name"])
        self.calls_.get = [pool_client.Result(pool_client.OK, 200, data={
            "status": "success", "lease": tpa.lease("L9", "acc_x", "a")})]
        self.tick()._recover_login()
        self.assertIn("lease_release", self.calls_.names())
        self.assertIsNone(pool_agent.load_state()["login_pending"])
        self.assertIsNone(pool_agent.load_state()["login_pending"])

    def test_authorized_reports_failed_and_restores(self):
        lp = self.unreachable_result()
        self.calls_.get = [pool_client.Result(pool_client.OK, 200, data={"status": "authorized"})]
        self.tick()._recover_login()
        self.assertEqual(self.calls_.bodies()[-1]["status"], "failed")
        self.assertNotIn(lp["name"], self.names())

    def test_pool_unreachable_waits_then_gives_up(self):
        self.unreachable_result()
        self.calls_.get = [pool_client.Result(pool_client.UNREACHABLE, code="network_error")]
        self.assertFalse(self.tick()._recover_login())
        self.t[0] += pool_login.RECONCILE_MAX_SECS + 1
        self.assertTrue(self.tick()._recover_login())
        self.assertIsNone(pool_agent.load_state()["login_pending"])

    def test_restore_switches_back_to_prev_backup(self):
        lp = self.unreachable_result()
        self.state = pool_agent.load_state()
        self.state["login_pending"]["prev_name"] = "mine"
        pool_agent.save_state(self.state)
        self.calls_.get = [pool_client.Result(pool_client.OK, 200, data={"status": "failed"})]
        with mock.patch.object(pool_agent, "_same_login", return_value=True):
            self.tick()._recover_login()
        self.assertEqual(self.store.current()["email"], EMAIL_MINE)
        self.assertNotIn(lp["name"], self.names())

    def test_crash_after_install_cleans_up(self):
        """第 7 步之后进程退出：下次启动对账，号池是 authorized -> 报失败、删新备份、换回原来的登录。"""
        real = export_import._write_account

        def write_then_die(store, name, files):
            real(store, name, files)
            raise SystemExit(1)

        with mock.patch.object(export_import, "_write_account", write_then_die):
            with self.assertRaises(SystemExit):
                self.do_login()
        lp = pool_agent.load_state()["login_pending"]
        self.assertEqual(lp["phase"], "installing")
        self.calls_.get = [pool_client.Result(pool_client.OK, 200, data={"status": "authorized"})]
        self.tick()._recover_login()
        self.assertNotIn(lp["name"], self.names())
        self.assertIsNone(pool_agent.load_state()["login_pending"])
        self.assertEqual(self.calls_.bodies()[-1]["status"], "failed")


class TaskTests(LoginCase):
    def test_interrupted_task_reported_failed(self):
        t = self.tick()
        t.login(dict(TASK, status="waiting"))
        self.assertEqual(self.calls_.bodies()[-1], {"status": "failed", "reason": "设备上的登录被中断（客户端重启）"})

    def test_bad_task_reported(self):
        self.assertEqual(self.do_login(dict(TASK, start_url="http://evil")), "failed")
        self.assertEqual(self.calls_.bodies()[-1]["status"], "failed")
