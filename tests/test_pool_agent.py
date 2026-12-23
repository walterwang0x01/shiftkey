"""账号池 T18：设备小代理。对本机假服务（自签证书）、假额度读数；不连真 Kiro、不碰真钥匙串。

重点防护：连不上绝不删号；只有 4 种「不是你的」才删，而且只删借来的、不删用户自己的号；
到期不在本地删号；换号后旧令牌副本被删。
"""
from __future__ import annotations

import json
import os
import unittest
from unittest import mock

import _support
from _support import EU_ARN, TempCase, US_ARN, cli_from_db, read_kv, save_backup, set_profile, whoami_text

import pool_agent
import pool_client
import pool_guard
import pool_usage
import settings
import test_pool_client as tpc
from test_pool_usage import make_usage_db

EMAIL_MINE, EMAIL_A, EMAIL_B = "mine.user@example.com", "a.user@example.com", "b.user@example.com"
TOKEN = "dtok_Zk3Qx9aB7mN2pLw8"
NOW = 1_800_000_000
ACQUIRE = ("POST", "/api/v1/leases/acquire")
RENEW1 = ("POST", "/api/v1/leases/L1/renew")
SWITCH1 = ("POST", "/api/v1/leases/L1/switch")
RENEW2 = ("POST", "/api/v1/leases/L2/renew")

NOT_YOURS = [(409, "lease_mismatch"), (409, "lease_revoked"), (403, "person_disabled"), (401, "device_revoked")]


def setUpModule():
    tpc.setUpModule()


def tearDownModule():
    tpc.tearDownModule()


def lease(lease_id="L1", account_id="acct_aaaaaa111111", alias="a"):
    return {"lease_id": lease_id, "account_id": account_id, "alias": alias, "expires_at": "2027-01-01T02:00:00Z",
            "grace_until": "2027-01-01T02:30:00Z", "renew_interval_secs": 600, "switch_at": 9500, "stop_at": 10000}


class AgentCase(TempCase):
    def setUp(self):
        super().setUp()
        set_profile(self.db, US_ARN)
        self.who = {}
        self.add("mine", "TOKEN-MINE", EMAIL_MINE)         # 用户自己的号
        self.cred = {}
        for name, token, email in (("srcA", "TOKEN-A", EMAIL_A), ("srcB", "TOKEN-B", EMAIL_B)):
            self.add(name, token, email)
            self.cred[name] = {"kind": "full", "version": 1,
                               "data_b64": pool_agent.pack_credential(self.store, name)}
            self.store.remove_account(name)               # 服务才有这两个号，本机没有
        self.pool = tpc.FakePool()
        self.addCleanup(self.pool.close)
        self.ctx = tpc.trusting_context()
        self.set_url(self.pool.url)
        pool_client.save_token(TOKEN)
        self.reading = {"used": 100.0, "limit": 10000.0, "overage_used": 0.0, "resets": "2027-02-01"}
        self.lines = []
        for name in ("db_path", "sessions_dir"):
            p = mock.patch.object(pool_usage, name, return_value=None)
            p.start()
            self.addCleanup(p.stop)

    def add(self, name, token, email):
        text = whoami_text(email, US_ARN)
        save_backup(self.store, self.db, name, token, text)
        self.who[token] = text
        self.store.cli_runner = cli_from_db(self.db, self.who)

    def set_url(self, url):
        with open(settings._path(), "w", encoding="utf-8") as f:
            json.dump({"pool_url": url}, f)

    def tick(self):
        pool_agent.tick(self.lines.append, context=self.ctx, store=self.store,
                        read_quota=lambda: (True, "", dict(self.reading)), clock=lambda: NOW)

    def grant(self, which="srcA", lease_id="L1", **extra):
        body = {"lease": lease(lease_id, alias="a" if which == "srcA" else "b",
                               account_id="acct_aaaaaa111111" if which == "srcA" else "acct_bbbbbb222222"),
                "credential": self.cred[which], "reading_stale": False}
        body.update(extra)
        return (200, body, {})

    def respond(self, key, status, payload=None):
        self.pool.responses[key] = (status, payload if payload is not None else {}, {})

    def err(self, key, status, code):
        self.respond(key, status, {"code": code, "message": "m", "request_id": "r"})

    def calls(self, key=None):
        return [r for r in self.pool.requests if key is None or (r["method"], r["path"]) == key]

    def names(self):
        return self.store.names()

    def borrow(self):
        """借到 srcA（租约 L1），之后本机是 mine + 借来的 A。"""
        self.pool.responses[ACQUIRE] = self.grant("srcA")
        self.tick()
        self.pool.requests.clear()
        self.lines.clear()

    def borrowed_names(self):
        return pool_agent.load_state()["borrowed"]


class BorrowTests(AgentCase):
    def test_no_lease_borrows_imports_and_switches(self):
        self.pool.responses[ACQUIRE] = self.grant("srcA")
        self.tick()
        st = pool_agent.load_state()
        self.assertEqual(st["lease"]["lease_id"], "L1")
        self.assertEqual(len(st["borrowed"]), 1)
        self.assertIn(st["borrowed"][0], self.names())
        self.assertIn("mine", self.names())
        self.assertEqual(self.store.current()["email"], EMAIL_A)       # 已切过去
        self.assertEqual(self.calls()[0]["headers"]["Authorization"], "Bearer " + TOKEN)

    def test_state_file_is_0600_and_holds_no_tokens(self):
        self.pool.responses[ACQUIRE] = self.grant("srcA")
        self.tick()
        path = os.path.join(self.tmp, pool_agent.STATE_FILE)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        with open(path, encoding="utf-8") as f:
            text = f.read()
        for secret in (TOKEN, "TOKEN-A", self.cred["srcA"]["data_b64"]):
            self.assertNotIn(secret, text)
            self.assertFalse(any(secret in line for line in self.lines))

    def test_no_account_to_borrow_keeps_everything_and_retries(self):
        self.err(ACQUIRE, 409, "no_available_account")
        self.tick()
        self.assertEqual(self.names(), ["mine"])
        self.assertTrue(any("没有可借的号" in line for line in self.lines))
        self.pool.responses[ACQUIRE] = self.grant("srcA")
        self.tick()
        self.assertEqual(pool_agent.load_state()["lease"]["lease_id"], "L1")

    def test_stale_reading_over_line_switches_right_away(self):
        self.pool.responses[ACQUIRE] = self.grant("srcA", reading_stale=True)
        self.pool.responses[SWITCH1] = self.grant("srcB", lease_id="L2")
        self.reading["used"] = 9600.0
        self.tick()
        self.assertEqual(len(self.calls(SWITCH1)), 1)
        self.assertEqual(self.calls(SWITCH1)[0]["body"] and json.loads(self.calls(SWITCH1)[0]["body"])["reason"],
                         "quota_line")
        self.assertEqual(pool_agent.load_state()["lease"]["lease_id"], "L2")

    def test_stale_reading_under_line_does_not_switch(self):
        self.pool.responses[ACQUIRE] = self.grant("srcA", reading_stale=True)
        self.tick()
        self.assertEqual(self.calls(SWITCH1), [])

    def test_borrow_sends_region_and_reports_reading_in_the_same_tick(self):
        """借到号后同一轮就发一次带读数的续租（不等下一轮 10 分钟）；借号请求带本机区域。"""
        self.pool.responses[ACQUIRE] = self.grant("srcA")
        self.respond(RENEW1, 200, {"action": "keep", "reason": None, "lease": lease()})
        self.tick()
        self.assertEqual(json.loads(self.calls(ACQUIRE)[0]["body"])["region"], "us-east-1")
        renews = self.calls(RENEW1)
        self.assertEqual(len(renews), 1)
        q = json.loads(renews[0]["body"])["quota"]
        self.assertEqual((q["used"], q["limit"]), (100.0, 10000.0))
        self.assertEqual(pool_agent.load_state()["lease"]["lease_id"], "L1")

    def test_failed_first_report_keeps_the_borrowed_account(self):
        self.pool.responses[ACQUIRE] = self.grant("srcA")
        self.err(RENEW1, 500, "internal")
        self.tick()
        self.assertEqual(pool_agent.load_state()["lease"]["lease_id"], "L1")
        self.assertEqual(self.store.current()["email"], EMAIL_A)

    def test_unreadable_quota_after_borrow_sends_no_renew(self):
        self.pool.responses[ACQUIRE] = self.grant("srcA")
        pool_agent.tick(self.lines.append, context=self.ctx, store=self.store,
                        read_quota=lambda: (False, "x", None), clock=lambda: NOW)
        self.assertEqual(self.calls(RENEW1), [])

    def test_bad_credential_changes_no_account_then_asks_switch_manual(self):
        bad = self.grant("srcA")
        bad[1]["credential"] = {"kind": "full", "version": 1, "data_b64": "###"}
        self.pool.responses[ACQUIRE] = bad
        before = read_kv(self.db)
        self.tick()
        self.assertEqual(self.names(), ["mine"])
        self.assertEqual(read_kv(self.db), before)
        st = pool_agent.load_state()
        self.assertTrue(st["install_failed"])
        self.assertFalse(st["login_failed"])
        self.pool.responses[SWITCH1] = self.grant("srcB", lease_id="L2")
        self.tick()
        self.assertEqual(self.calls(RENEW1), [])                           # S2：不走续租，也不带 login_error
        self.assertEqual(json.loads(self.calls(SWITCH1)[0]["body"])["reason"], "manual")
        self.assertEqual(pool_agent.load_state()["lease"]["lease_id"], "L2")
        self.assertFalse(pool_agent.load_state()["install_failed"])
        self.assertEqual(self.store.current()["email"], EMAIL_B)

    def test_s2_local_write_failure_asks_switch_manual_not_login_error(self):
        self.pool.responses[ACQUIRE] = self.grant("srcA")
        with mock.patch.object(pool_agent.export_import, "_write_account", return_value=False):
            self.tick()
        self.assertTrue(pool_agent.load_state()["install_failed"])
        self.pool.responses[SWITCH1] = self.grant("srcB", lease_id="L2")
        self.tick()
        body = json.loads(self.calls(SWITCH1)[0]["body"])
        self.assertEqual(body["reason"], "manual")
        self.assertNotIn("login_error", json.dumps([json.loads(r["body"] or "{}") for r in self.calls()]))

    def test_s2_kiro_cli_cannot_read_login_still_reports_login_failed(self):
        self.pool.responses[ACQUIRE] = self.grant("srcA")
        dead = (False, "切到x没有生效（切完读不到 kiro-cli 的登录信息），已换回原来的账号。", False)
        with mock.patch.object(pool_agent.manual_switch, "use_account_checked", return_value=dead):
            self.tick()
        st = pool_agent.load_state()
        self.assertTrue(st["login_failed"])
        self.assertFalse(st["install_failed"])
        self.pool.responses[RENEW1] = (200, {"action": "keep", "lease": lease()}, {})
        self.tick()
        self.assertEqual(json.loads(self.calls(RENEW1)[0]["body"])["login_error"], {"kind": "login_failed"})

    def test_failed_check_returns_the_account_and_tries_the_next_one_in_the_same_tick(self):
        """Loop 执行机实测：借来的号切完核对不过。当场还号换下一个，不停在未登录上，也不等下个周期。"""
        self.who["TOKEN-A"] = whoami_text("someone.else@example.com", US_ARN)     # A 切过去读到的不是 A：核对不过
        self.store.cli_runner = cli_from_db(self.db, self.who)
        self.pool.responses[ACQUIRE] = self.grant("srcA")
        self.pool.responses[SWITCH1] = self.grant("srcB", lease_id="L2")
        self.tick()
        self.assertEqual(len(self.calls(SWITCH1)), 1)
        body = json.loads(self.calls(SWITCH1)[0]["body"])
        self.assertEqual(body["install_error"], {"kind": "install_failed"})
        st = pool_agent.load_state()
        self.assertEqual(st["lease"]["lease_id"], "L2")
        self.assertFalse(st["install_failed"])
        self.assertEqual(self.store.current()["email"], EMAIL_B)

    def test_when_every_account_fails_the_original_login_stays(self):
        self.who["TOKEN-A"] = whoami_text("someone.else@example.com", US_ARN)
        self.store.cli_runner = cli_from_db(self.db, self.who)
        before, who_before = read_kv(self.db), self.store.current()["email"]
        self.pool.responses[ACQUIRE] = self.grant("srcA")
        self.pool.responses[SWITCH1] = self.grant("srcA")             # 换来换去都是装不上的号
        self.tick()
        self.assertEqual(len(self.calls(SWITCH1)), pool_agent.INSTALL_TRIES - 1)   # 有上限，不死循环
        self.assertEqual(read_kv(self.db), before)                    # 原来的登录原样还在
        self.assertEqual(self.store.current()["email"], who_before)
        self.assertTrue(pool_agent.load_state()["install_failed"])
        self.assertTrue(any("失败" in x or "Could not" in x for x in self.lines), self.lines)

    def test_own_account_with_the_same_name_is_never_overwritten(self):
        name = pool_agent._local_name(self.store, {"borrowed": []}, "a", "acct_aaaaaa111111")
        self.add(name, "TOKEN-OWN", EMAIL_MINE)
        self.pool.responses[ACQUIRE] = self.grant("srcA")
        # 本机有两个自己的号，真守卫会拒；这条只验同名不覆盖，守卫行为在 test_pool_guard 里验
        with mock.patch.object(pool_guard, "check_single_account", return_value=(True, "")):
            self.tick()
        st = pool_agent.load_state()
        self.assertNotIn(name, st["borrowed"])
        self.assertIn(name, self.names())
        self.assertEqual(len(st["borrowed"]), 1)


class RenewTests(AgentCase):
    def test_keep_sends_quota_and_changes_no_account(self):
        self.borrow()
        self.respond(RENEW1, 200, {"action": "keep", "lease": lease()})
        names = self.names()
        self.tick()
        body = json.loads(self.calls(RENEW1)[0]["body"])
        self.assertEqual(body["quota"]["used"], 100.0)
        self.assertEqual(body["quota"]["limit"], 10000.0)
        self.assertEqual(body["quota"]["reset_at"], "2027-02-01")
        self.assertEqual(self.names(), names)
        self.assertEqual(self.calls(ACQUIRE), [])

    def test_unreadable_quota_is_sent_as_null(self):
        self.borrow()
        self.respond(RENEW1, 200, {"action": "keep", "lease": lease()})
        pool_agent.tick(self.lines.append, context=self.ctx, store=self.store,
                        read_quota=lambda: (False, "x", None), clock=lambda: NOW)
        self.assertIsNone(json.loads(self.calls(RENEW1)[0]["body"])["quota"])

    def test_switch_imports_new_account_and_deletes_the_old_copy(self):
        self.borrow()
        old = self.borrowed_names()[0]
        self.respond(RENEW1, 200, {"action": "switch", "reason": "quota_at_switch_line", "lease": lease()})
        self.pool.responses[SWITCH1] = self.grant("srcB", lease_id="L2", previous_lease_id="L1")
        self.tick()
        st = pool_agent.load_state()
        self.assertEqual(st["lease"]["lease_id"], "L2")
        self.assertEqual(len(st["borrowed"]), 1)
        self.assertNotEqual(st["borrowed"][0], old)
        self.assertNotIn(old, self.names())                     # 旧令牌副本被删
        self.assertIn(st["borrowed"][0], self.names())
        self.assertIn("mine", self.names())
        self.assertEqual(self.store.current()["email"], EMAIL_B)
        self.assertEqual(json.loads(self.calls(SWITCH1)[0]["body"])["reason"], "quota_line")
        self.assertEqual([s[1] for s in st["segments"]], ["acct_aaaaaa111111", "acct_bbbbbb222222"])

    def test_needs_relogin_switch_uses_login_failed_reason(self):
        self.borrow()
        self.respond(RENEW1, 200, {"action": "switch", "reason": "account_needs_relogin", "lease": lease()})
        self.pool.responses[SWITCH1] = self.grant("srcB", lease_id="L2")
        self.tick()
        self.assertEqual(json.loads(self.calls(SWITCH1)[0]["body"])["reason"], "login_failed")

    def test_switch_with_no_available_account_keeps_the_lease_and_account(self):
        self.borrow()
        names = self.names()
        self.respond(RENEW1, 200, {"action": "switch", "reason": "quota_at_switch_line", "lease": lease()})
        self.err(SWITCH1, 409, "no_available_account")
        self.tick()
        self.assertEqual(pool_agent.load_state()["lease"]["lease_id"], "L1")
        self.assertEqual(self.names(), names)
        self.assertEqual(self.store.current()["email"], EMAIL_A)

    def test_newer_credential_in_renew_replaces_the_local_copy(self):
        self.borrow()
        newer = dict(self.cred["srcA"], version=2)
        self.respond(RENEW1, 200, {"action": "keep", "lease": lease(), "credential": newer})
        self.tick()
        self.assertEqual(pool_agent.load_state()["lease"]["cred_version"], 2)
        self.assertEqual(self.store.current()["email"], EMAIL_A)


class ProtectionTests(AgentCase):
    """最要紧的防护：连不上不删号；只有 4 种不是你的才删，只删借来的。"""

    def assert_nothing_deleted(self):
        st = pool_agent.load_state()
        self.assertEqual(st["lease"]["lease_id"], "L1")
        self.assertEqual(len(st["borrowed"]), 1)
        self.assertEqual(sorted(self.names()), sorted(["mine"] + st["borrowed"]))

    def test_unreachable_renew_never_deletes_and_next_cycle_renews(self):
        self.borrow()
        for status, code in ((500, "internal_error"), (503, "service_unavailable"), (502, "feishu_unavailable")):
            self.err(RENEW1, status, code)
            self.tick()
            self.assert_nothing_deleted()
        self.respond(RENEW1, 200, {"action": "keep", "lease": lease()})
        self.tick()
        self.assert_nothing_deleted()
        self.assertTrue(any("续租成功" in line for line in self.lines))

    def test_unreachable_when_server_is_down_never_deletes(self):
        self.borrow()
        self.pool.close()
        for _ in range(3):
            self.tick()
            self.assert_nothing_deleted()
        self.assertTrue(any("连不上号池" in line for line in self.lines))

    def test_unreachable_at_acquire_and_switch_never_deletes(self):
        self.borrow()
        self.respond(RENEW1, 200, {"action": "switch", "reason": "quota_at_switch_line", "lease": lease()})
        self.err(SWITCH1, 503, "service_unavailable")
        self.tick()
        self.assert_nothing_deleted()
        self.pool.responses.clear()
        self.err(ACQUIRE, 503, "service_unavailable")
        st = pool_agent.load_state()
        st["lease"] = None
        pool_agent.save_state(st)
        self.tick()
        self.assertEqual(sorted(self.names()), sorted(["mine"] + st["borrowed"]))   # 没有租约时连不上也不删

    def reset(self):
        """回到只有用户自己的号、没有租约。"""
        for n in self.names():
            if n != "mine":
                self.store.remove_account(n)
        pool_agent.save_state(pool_agent._blank())
        self.pool.responses.clear()

    def test_four_not_yours_delete_only_the_borrowed_account(self):
        for status, code in NOT_YOURS:
            with self.subTest(code=code):
                self.reset()
                self.borrow()
                self.assertEqual(len(self.borrowed_names()), 1)
                self.err(RENEW1, status, code)
                self.tick()
                st = pool_agent.load_state()
                self.assertIsNone(st["lease"])
                self.assertEqual(st["borrowed"], [])
                self.assertEqual(self.names(), ["mine"])              # 用户自己的号还在

    def test_after_not_yours_next_cycle_borrows_again(self):
        self.borrow()
        self.err(RENEW1, 409, "lease_mismatch")
        self.tick()
        self.pool.requests.clear()
        self.pool.responses[ACQUIRE] = self.grant("srcB", lease_id="L2")
        self.tick()
        self.assertEqual(len(self.calls(ACQUIRE)), 1)
        self.assertEqual(pool_agent.load_state()["lease"]["lease_id"], "L2")
        self.assertEqual(self.store.current()["email"], EMAIL_B)

    def test_not_yours_at_acquire_and_switch_also_delete_only_borrowed(self):
        self.borrow()
        self.respond(RENEW1, 200, {"action": "switch", "reason": "quota_at_switch_line", "lease": lease()})
        self.err(SWITCH1, 409, "lease_revoked")
        self.tick()
        self.assertEqual(self.names(), ["mine"])
        self.assertIsNone(pool_agent.load_state()["lease"])

    def test_other_rejections_do_not_delete_or_count_as_unreachable(self):
        self.borrow()
        for status, code in ((400, "invalid_request"), (403, "forbidden"), (404, "not_found"), (429, "rate_limited")):
            self.err(RENEW1, status, code)
            self.tick()
            self.assert_nothing_deleted()
            self.assertTrue(any(code in line for line in self.lines), code)
        self.assertFalse(any("连不上" in line for line in self.lines))

    def test_lease_past_expiry_and_grace_is_never_deleted_locally(self):
        self.borrow()
        st = pool_agent.load_state()
        st["lease"]["expires_at"] = "2020-01-01T00:00:00Z"
        st["lease"]["grace_until"] = "2020-01-01T00:30:00Z"
        pool_agent.save_state(st)
        self.pool.close()
        for _ in range(3):
            self.tick()
        self.assert_nothing_deleted()

    def test_outage_then_recovery_keeps_account_and_login(self):
        self.borrow()
        self.pool.close()
        for _ in range(4):      # 停服务一阵（假装 30 分钟，每周期 10 分钟）
            self.tick()
            self.assert_nothing_deleted()
            self.assertEqual(self.store.current()["email"], EMAIL_A)
        self.pool = tpc.FakePool()
        self.addCleanup(self.pool.close)
        self.set_url(self.pool.url)
        self.respond(RENEW1, 200, {"action": "keep", "lease": lease()})
        self.tick()
        self.assert_nothing_deleted()
        self.assertEqual(len(self.calls(RENEW1)), 1)
        self.assertEqual(self.store.current()["email"], EMAIL_A)

    def test_leftover_borrowed_account_not_in_current_lease_is_cleaned_but_own_stays(self):
        self.borrow()
        self.add("pool-stale-aaaaaa", "TOKEN-OLD", EMAIL_B)
        st = pool_agent.load_state()
        st["borrowed"].append("pool-stale-aaaaaa")
        pool_agent.save_state(st)
        self.respond(RENEW1, 200, {"action": "keep", "lease": lease()})
        self.tick()
        self.assertNotIn("pool-stale-aaaaaa", self.names())
        self.assertIn("mine", self.names())
        self.assert_nothing_deleted()


class GuardAndSetupTests(AgentCase):
    def test_guard_refusal_stops_before_any_request_when_no_lease(self):
        with mock.patch.object(pool_guard, "check_single_account", return_value=(False, "本机有多个账号")):
            self.tick()
        self.assertEqual(self.pool.requests, [])
        self.assertTrue(any("本机有多个账号" in line for line in self.lines))

    def test_guard_is_not_asked_once_a_lease_is_held(self):
        self.borrow()
        self.respond(RENEW1, 200, {"action": "keep", "lease": lease()})
        with mock.patch.object(pool_guard, "check_single_account", return_value=(False, "x")) as g:
            self.tick()
        g.assert_not_called()
        self.assertEqual(len(self.calls(RENEW1)), 1)

    def test_missing_url_or_token_says_so_and_does_not_raise(self):
        os.unlink(settings._path())
        self.tick()
        self.assertTrue(any("号池没设好" in line for line in self.lines))
        self.set_url(self.pool.url)
        pool_client.delete_token()
        self.lines.clear()
        self.tick()
        self.assertTrue(any("号池没设好" in line for line in self.lines))
        self.assertEqual(self.names(), ["mine"])


class UsageTests(AgentCase):
    def with_usage_db(self):
        db = os.path.join(self.tmp, "kiro-data.sqlite3")
        make_usage_db(db, [("k1", "c1", [1.5, 2.5], NOW * 1000 - 60_000)])
        p = mock.patch.object(pool_usage, "db_path", return_value=db)
        p.start()
        self.addCleanup(p.stop)

    def test_report_is_resent_unchanged_until_ok_and_then_committed(self):
        self.borrow()
        self.with_usage_db()
        st = pool_agent.load_state()
        st["segments"] = [[NOW * 1000 - 3_600_000, "acct_aaaaaa111111"]]
        pool_agent.save_state(st)
        self.err(RENEW1, 503, "service_unavailable")
        self.tick()
        first = json.loads(self.calls(RENEW1)[0]["body"]).get("usage_report")
        self.assertIsNotNone(first)
        self.assertAlmostEqual(first["items"][0]["credit"], 4.0)
        self.respond(RENEW1, 200, {"action": "keep", "lease": lease()})
        self.tick()
        second = json.loads(self.calls(RENEW1)[1]["body"]).get("usage_report")
        self.assertEqual(second["report_id"], first["report_id"])      # 连不上时游标没前移，重发同一包
        self.pool.requests.clear()
        self.tick()
        self.assertIsNone(json.loads(self.calls(RENEW1)[0]["body"]).get("usage_report"))   # 成功后已提交

    def test_m1_report_rejected_by_server_is_dropped_and_not_resent(self):
        self.borrow()
        self.with_usage_db()
        st = pool_agent.load_state()
        st["segments"] = [[NOW * 1000 - 3_600_000, "acct_aaaaaa111111"]]
        pool_agent.save_state(st)
        self.err(RENEW1, 403, "account_not_leased")
        self.tick()
        self.assertIsNotNone(json.loads(self.calls(RENEW1)[0]["body"]).get("usage_report"))
        self.assertTrue(any("丢掉" in line for line in self.lines))
        self.respond(RENEW1, 200, {"action": "keep", "lease": lease()})
        self.pool.requests.clear()
        self.tick()
        self.assertIsNone(json.loads(self.calls(RENEW1)[0]["body"]).get("usage_report"))   # 下个周期不带旧包

    def test_m1_other_rejection_keeps_the_report(self):
        self.borrow()
        self.with_usage_db()
        st = pool_agent.load_state()
        st["segments"] = [[NOW * 1000 - 3_600_000, "acct_aaaaaa111111"]]
        pool_agent.save_state(st)
        self.err(RENEW1, 429, "rate_limited")
        self.tick()
        first = json.loads(self.calls(RENEW1)[0]["body"]).get("usage_report")
        self.respond(RENEW1, 200, {"action": "keep", "lease": lease()})
        self.tick()
        self.assertEqual(json.loads(self.calls(RENEW1)[1]["body"])["usage_report"]["report_id"], first["report_id"])

    def test_t100_renew_carries_usage_probe_even_when_nothing_is_readable(self):
        self.borrow()
        self.respond(RENEW1, 200, {"action": "keep", "lease": lease()})
        self.tick()
        probe = json.loads(self.calls(RENEW1)[0]["body"]).get("usage_probe")
        self.assertIsInstance(probe, dict)
        self.assertFalse(probe["v3_dir"])
        self.assertFalse(probe["v2_db"])
        self.assertEqual(probe["sessions"], 0)
        self.assertNotIn("token", json.dumps(probe).lower())

    def test_t100_probe_sees_the_usage_db_and_the_dropped_turns(self):
        self.borrow()
        self.with_usage_db()
        self.respond(RENEW1, 200, {"action": "keep", "lease": lease()})
        self.tick()     # state["segments"] 没有覆盖这一轮的时刻：读到了，但归不到号
        probe = json.loads(self.calls(RENEW1)[0]["body"]).get("usage_probe")
        self.assertTrue(probe["v2_db"])
        self.assertEqual(probe["v2_turns"], 1)


if __name__ == "__main__":
    unittest.main()
