"""吊销后在线设备 1 分钟内收回：服务端 device/status、小代理 quick_check、sk watch 的 60 秒节奏。全用假时钟，不 sleep。"""
import io
import json
import unittest
from unittest import mock

import _support  # noqa: F401  整进程防护
import cli
import pool_agent
import pool_client
import test_pool_agent as TA
import test_poolsvc_lease as L
from poolsvc import db, routes_admin

STATUS = ("GET", "/api/v1/device/status")


def setUpModule():
    TA.setUpModule()


def tearDownModule():
    TA.tearDownModule()


class ServerStatusTests(L.LeaseCase):
    def setUp(self):
        super().setUp()
        routes_admin.register(self.app)
        self.person("adm", role="admin")
        self.person("u1", devices=("d1", "d2"))
        self.account("a1")
        self.account("a2")
        st, js = self.acquire("u1-d1")
        self.lid = js["lease"]["lease_id"]
        st, js = self.acquire("u1-d2")
        self.lid2 = js["lease"]["lease_id"]

    def status(self, dev, lid):
        return self.call(dev, "GET", "/api/v1/device/status" + ("?lease_id=%s" % lid if lid else ""))

    def test_normal_reads_only_and_issues_nothing(self):
        before = self.conn.total_changes
        renew_at = self.conn.execute("SELECT last_renew_at FROM devices WHERE id='u1-d1'").fetchone()[0]
        with mock.patch("poolsvc.short_token.mint", create=True) as mint:
            st, js = self.status("u1-d1", self.lid)
        self.assertEqual((st, js), (200, {"status": "ok"}))
        self.assertEqual(self.conn.total_changes, before)       # 一行都没写
        self.assertEqual(self.conn.execute("SELECT last_renew_at FROM devices WHERE id='u1-d1'").fetchone()[0], renew_at)
        self.assertFalse(mint.called)

    def test_lease_taken_back_reports_lease_revoked(self):
        db.revoke_lease(self.conn, self.lid, now=self.clock.now())
        self.assertEqual(self.status("u1-d1", self.lid), (200, {"status": "lease_revoked"}))

    def test_other_devices_lease_is_not_ok(self):
        self.assertEqual(self.status("u1-d1", self.lid2), (200, {"status": "lease_revoked"}))

    def test_revoked_device_gets_401_on_next_check(self):
        st, js = self.call("adm-d1", "POST", "/api/v1/admin/devices/u1-d1/revoke")
        self.assertEqual(st, 200, js)
        st, js = self.status("u1-d1", self.lid)
        self.assertEqual((st, js["code"]), (401, "device_revoked"))
        self.assertEqual(self.status("u1-d2", self.lid2)[0], 200)         # 同人的另一台不受影响

    def test_revoking_a_person_covers_all_their_devices(self):
        st, js = self.call("adm-d1", "POST", "/api/v1/admin/people/u1/revoke")
        self.assertEqual(st, 200, js)
        for dev, lid in (("u1-d1", self.lid), ("u1-d2", self.lid2)):
            st, js = self.status(dev, lid)
            self.assertIn((st, js["code"]), ((401, "device_revoked"), (403, "person_disabled")))

    def test_no_lease_id_is_ok(self):
        self.assertEqual(self.status("u1-d1", None), (200, {"status": "ok"}))


class AgentQuickTests(TA.AgentCase):
    def quick(self):
        pool_agent.quick_check(self.lines.append, context=self.ctx, store=self.store, clock=lambda: TA.NOW)

    def test_revoked_device_drops_borrowed_account_at_next_check(self):
        self.borrow()
        self.assertTrue(self.borrowed_names())
        self.err(STATUS, 401, "device_revoked")
        self.quick()
        self.assertEqual(self.borrowed_names(), [])
        self.assertIn("mine", self.names())                               # 用户自己的号不碰
        self.assertEqual(len(self.calls(STATUS)), 1)
        self.assertEqual(len(self.calls(TA.RENEW1)), 0)                   # 没动续租

    def test_person_disabled_drops_too(self):
        self.borrow()
        self.err(STATUS, 403, "person_disabled")
        self.quick()
        self.assertEqual(self.borrowed_names(), [])

    def test_lease_taken_back_drops_account(self):
        self.borrow()
        self.respond(STATUS, 200, {"status": "lease_revoked"})
        self.quick()
        self.assertEqual(self.borrowed_names(), [])
        self.assertIsNone(pool_agent.load_state()["lease"])

    def test_ok_changes_nothing(self):
        self.borrow()
        before = (self.borrowed_names(), pool_agent.load_state()["lease"], sorted(self.names()))
        self.respond(STATUS, 200, {"status": "ok"})
        self.quick()
        self.assertEqual((self.borrowed_names(), pool_agent.load_state()["lease"], sorted(self.names())), before)
        self.assertEqual(self.lines, [])
        self.assertIn("lease_id=L1", self.calls(STATUS)[0]["target"])

    def test_network_failure_is_silent_and_not_an_install_failure(self):
        self.borrow()
        self.pool.close()
        self.set_url("https://127.0.0.1:9")
        self.quick()
        st = pool_agent.load_state()
        self.assertTrue(st["borrowed"])
        self.assertFalse(st["install_failed"] or st["login_failed"])
        self.assertEqual(self.lines, [])

    def test_old_server_404_and_5xx_are_silent(self):
        self.borrow()
        for code in (404, 503):
            self.err(STATUS, code, "x")
            self.quick()
        self.assertTrue(self.borrowed_names())
        self.assertEqual(self.lines, [])

    def test_nothing_borrowed_means_no_request(self):
        self.quick()
        self.assertEqual(self.calls(STATUS), [])

    def test_status_check_sends_no_body_and_never_renews(self):
        self.borrow()
        self.respond(STATUS, 200, {"status": "ok"})
        self.quick()
        self.assertEqual(self.calls(STATUS)[0]["body"], b"")
        self.assertEqual(len(self.calls()), 1)


class FakeStop:
    """假的停止信号：wait 只推进假时钟，满 n 次后停。"""
    def __init__(self, clock, n):
        self.clock, self.n, self.waits = clock, n, []

    def is_set(self):
        return len(self.waits) >= self.n

    def wait(self, secs):
        self.waits.append(secs)
        self.clock[0] += secs


class WatchRhythmTests(unittest.TestCase):
    def run_loop(self, n, interval=600):
        t, events = [0.0], []
        stop = FakeStop(t, n)
        with mock.patch.object(cli, "_is_linux", lambda: True), \
                mock.patch.object(cli, "watch_once", lambda out, was_off: events.append("full") or was_off), \
                mock.patch.object(cli, "watch_quick", lambda out: events.append("quick")):
            cli.cmd_watch(lambda s: None, stop=stop, interval=interval, clock=lambda: t[0])
        return events, stop.waits

    def test_full_every_600s_quick_every_60s_between(self):
        events, waits = self.run_loop(21)
        self.assertEqual(set(waits), {60})
        self.assertEqual(events[0], "full")
        self.assertEqual(events[1:10], ["quick"] * 9)
        self.assertEqual(events[10], "full")
        self.assertEqual(events.count("full"), 3)         # 第 0、10、20 轮

    def test_old_behaviour_when_interval_is_short(self):
        events, waits = self.run_loop(3, interval=0.01)
        self.assertEqual(events, ["full"] * 3)
        self.assertEqual(waits, [0.01] * 3)

    def test_quick_check_does_nothing_when_pool_sync_is_off(self):
        with mock.patch.object(cli.settings, "pool_load", return_value={"pool_sync": False}), \
                mock.patch.object(pool_agent, "quick_check") as q:
            cli.watch_quick(lambda s: None)
        self.assertFalse(q.called)


class OldClientTests(TA.AgentCase):
    def test_old_client_never_calls_the_status_endpoint(self):
        self.borrow()
        self.respond(TA.RENEW1, 200, {"action": "keep", "lease": TA.lease()})
        self.tick()
        self.assertEqual(self.calls(STATUS), [])             # 完整续租路径不碰新接口，行为同前



class AccountRemovedFastRecoveryTests(AgentQuickTests):
    def test_account_removed_reacquires_in_the_same_quick_check(self):
        self.borrow()
        self.respond(STATUS, 200, {"status": "lease_revoked", "reason": "account_removed"})
        self.pool.responses[TA.ACQUIRE] = self.grant("srcB", lease_id="L2")
        self.quick()
        self.assertEqual(pool_agent.load_state()["lease"]["lease_id"], "L2")
        self.assertEqual(self.store.current()["email"], TA.EMAIL_B)
        self.assertEqual(len(self.calls(TA.ACQUIRE)), 1)

    def test_plain_lease_revoked_does_not_reacquire(self):
        self.borrow()
        self.respond(STATUS, 200, {"status": "lease_revoked"})
        self.quick()
        self.assertEqual(self.borrowed_names(), [])
        self.assertEqual(self.calls(TA.ACQUIRE), [])


class AccountPausedFastRecoveryTests(AgentQuickTests):
    def test_paused_account_switches_like_removed_and_says_paused(self):
        self.borrow()
        self.respond(STATUS, 200, {"status": "lease_revoked", "reason": "account_removed", "cause": "account_paused"})
        self.pool.responses[TA.ACQUIRE] = self.grant("srcB", lease_id="L2")
        self.quick()
        self.assertEqual(pool_agent.load_state()["lease"]["lease_id"], "L2")
        self.assertTrue(any("暂停" in x for x in self.lines), self.lines)
        self.assertFalse(any("移出" in x for x in self.lines), self.lines)


if __name__ == "__main__":
    unittest.main()
