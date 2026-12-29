"""设备令牌模式：下发完整包（R3）、续租发包规则（R5、R8）、回传有条件覆盖（R5）、多台设备失效计数（R6）。"""
import json
import threading
import unittest

import _support  # noqa: F401  整进程防护
import _device_mode_support as D
from poolsvc import db, device_tokens, jobs_token_refresh, relogin_guard, short_token
from poolsvc.jobs_runner import JobContext


class FullGrantTest(D.DeviceCase):
    def setUp(self):
        super().setUp()
        self.person("p1", devices=("d1", "d2", "d3", "d4"))

    def test_second_device_gets_full_package_without_login(self):
        """AC-10：第二台设备借到同一个号拿到含 refresh_token 的完整包；号池不联网；库里令牌过期也能借；满员借不到。"""
        aid = self.account("a", expires_at=self.clock.now() - 100)
        for dev in ("p1-d1", "p1-d2", "p1-d3"):
            st, js = self.acquire(dev)
            self.assertEqual(st, 200, js)
            self.assertEqual(js["lease"]["account_id"], aid)
            self.assertEqual(js["credential"]["kind"], "full")
            self.assertEqual(D.token_json(js["credential"])["refresh_token"], "REFRESH-SECRET-a")
        st, js = self.acquire("p1-d4")
        self.assertEqual((st, js["code"]), (409, "no_available_account"))
        self.assertEqual(self.net.calls, [])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM full_grants WHERE account_id=?", (aid,)).fetchone()[0], 3)

    def test_central_account_still_short(self):
        self.account("a", mode="central")
        st, js = self.acquire("p1-d1")
        self.assertEqual(js["credential"]["kind"], "short")
        self.assertNotIn("refresh_token", D.token_json(js["credential"]))

    def test_no_expires_at_package_still_works(self):
        """R9：包里读不出过期时刻时 version 取包里原值，借号和续租都正常。"""
        aid = self.account("a")
        bad = D.cred("a")
        import base64
        data = json.loads(base64.b64decode(bad["data_b64"]))
        files = next(iter(data["accounts"].values()))
        tok = json.loads(bytes.fromhex(base64.b64decode(files["token.hex"]).decode()))
        tok.pop("expires_at")
        hexed = json.dumps(tok).encode().hex()
        files["token.hex"] = base64.b64encode(hexed.encode()).decode()
        files["auth_kv.tsv"] = base64.b64encode(("kirocli:odic:token\t%s\n" % hexed.upper()).encode()).decode()
        bad["data_b64"] = base64.b64encode(json.dumps(data).encode()).decode()
        bad["version"] = 7
        with db.tx(self.conn):
            db.write_account_token(self.conn, self.key, aid, json.dumps(bad), now=self.clock.now())
        st, js = self.acquire("p1-d1")
        self.assertEqual((st, js["credential"]["version"]), (200, 7))
        self.assertNotIn("expires_at", js["credential"])
        st, js = self.renew("p1-d1", js["lease"]["lease_id"], credential_version=7)
        self.assertEqual(st, 200)
        self.assertNotIn("credential", js)


class AcceptUpdateTest(D.DeviceCase):
    """AC-13：回传更晚的覆盖，更早或相等的被拒，并发后库里是较晚的，号不符被拒，之后借到最新的。"""

    def setUp(self):
        super().setUp()
        self.person("p1", devices=("d1", "d2"))
        self.aid = self.account("a", expires_at=1_700_003_600)
        st, js = self.acquire("p1-d1")
        self.lid = js["lease"]["lease_id"]

    def test_newer_wins_older_rejected(self):
        st, js = self.push_back("p1-d1", self.lid, D.cred("a", 1_700_007_200, access="ACCESS-NEW"))
        self.assertEqual(js, {"accepted": True, "reason": "ok", "version": 1_700_007_200})
        for exp in (1_700_007_200, 1_700_005_000):
            st, js = self.push_back("p1-d1", self.lid, D.cred("a", exp))
            self.assertEqual(js, {"accepted": False, "reason": "not_newer", "version": 1_700_007_200})
        self.assertEqual(short_token.package_version(self.stored(self.aid)), 1_700_007_200)
        st, js = self.acquire("p1-d2")
        self.assertEqual(D.token_json(js["credential"])["access_token"], "ACCESS-NEW")
        rows = self.audits("account_token_update")
        self.assertEqual(rows[0][2], {"version": 1_700_007_200, "expires": "2023-11-15T00:13:20Z", "device": "p1-d1"})

    def test_rejections(self):
        too_far = self.clock.now() + device_tokens.MAX_AHEAD_SECS + 60
        cases = ((D.cred("b", 1_700_007_200), "account_mismatch"), (D.cred("a", too_far), "bad_expiry"),
                 ({"data_b64": "eyJ4IjoxfQ=="}, "unsupported"))
        for c, why in cases:
            st, js = self.push_back("p1-d1", self.lid, c)
            self.assertEqual((st, js["accepted"], js["reason"]), (200, False, why))
        self.assertEqual(len(self.audits("account_token_update_rejected")), 1)
        self.assertEqual(self.push_back("p1-d2", self.lid, D.cred("a", 1_700_007_200))[1]["code"], "lease_mismatch")
        self.conn.execute("UPDATE accounts SET token_mode='central' WHERE id=?", (self.aid,))
        st, js = self.push_back("p1-d1", self.lid, D.cred("a", 1_700_007_200))
        self.assertEqual(js["reason"], "central_mode")

    def test_concurrent_pushes_keep_the_later(self):
        results = []

        def go(exp):
            c = self.new_conn()
            from poolsvc import http_app
            import io
            raw = json.dumps({"credential": {"kind": "full", "data_b64": D.cred("a", exp)["data_b64"]}}).encode()
            app = self.app
            resp = app.handle("POST", "/api/v1/leases/%s/credential" % self.lid,
                              {"Authorization": "Bearer " + self.tokens["p1-d1"]}, len(raw), io.BytesIO(raw))
            results.append(resp.status)
            c.close()

        ts = [threading.Thread(target=go, args=(e,)) for e in (1_700_007_000, 1_700_006_000, 1_700_005_000)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(results, [200, 200, 200])
        self.assertEqual(short_token.package_version(self.stored(self.aid)), 1_700_007_000)


class RenewCredentialTest(D.DeviceCase):
    def setUp(self):
        super().setUp()
        self.person("p1", devices=("d1", "d2"))
        self.person("adm", devices=("d1",), role="admin")
        self.aid = self.account("a", mode="central", expires_at=1_700_003_600)

    def mode(self, m):
        return self.call("adm-d1", "POST", "/api/v1/admin/accounts/%s/token-mode" % self.aid, {"mode": m})

    def test_switch_both_ways(self):
        """AC-17：central -> device 下一次续租拿完整包；device -> central 拿短期包、held 变 0；两次切换都有审计。"""
        st, js = self.acquire("p1-d1")
        lid, ver = js["lease"]["lease_id"], js["credential"]["version"]
        self.assertEqual(js["credential"]["kind"], "short")
        self.mode("device")
        st, js = self.renew("p1-d1", lid, credential_version=ver)
        self.assertEqual(js["credential"]["kind"], "full")
        st, js = self.renew("p1-d1", lid, credential_version=ver)
        self.assertNotIn("credential", js)
        self.mode("central")
        st, js = self.renew("p1-d1", lid, credential_version=ver)
        self.assertEqual(js["credential"]["kind"], "short")
        self.assertNotIn("refresh_token", D.token_json(js["credential"]))
        self.assertEqual(device_tokens.grant_of(self.conn, self.aid, "p1-d1")["held"], 0)
        st, js = self.renew("p1-d1", lid, credential_version=ver)
        self.assertNotIn("credential", js)
        modes = [(r[1]["effective"], r[2]["effective"]) for r in self.audits("account_token_mode")]
        self.assertEqual(modes, [("central", "device"), ("device", "central")])
        st, js = self.call("adm-d1", "GET", "/api/v1/admin/accounts/%s/full-holders" % self.aid)
        item = js["items"][0]
        self.assertEqual(set(item), {"device_id", "device_name", "person_name", "first_at", "last_at", "version",
                                     "held", "has_lease"})
        self.assertEqual((item["device_id"], item["held"], item["has_lease"]), ("p1-d1", False, True))
        self.assertNotIn(b"REFRESH-SECRET", self.last_body)


    def test_back_to_central_near_expiry_still_downgrades(self):
        """V-5：切回 central 时库里访问令牌剩余不到 MIN_LEFT_SECS，第一次续租照样发短期包把完整包换下来。"""
        self.mode("device")
        st, js = self.acquire("p1-d1")
        lid, ver = js["lease"]["lease_id"], js["credential"]["version"]
        self.assertEqual(js["credential"]["kind"], "full")
        self.mode("central")
        self.clock.advance(1_700_003_600 - self.clock.now() - short_token.MIN_LEFT_SECS + 10)
        st, js = self.renew("p1-d1", lid, credential_version=ver)
        self.assertEqual((st, js["credential"]["kind"]), (200, "short"))
        self.assertNotIn("refresh_token", D.token_json(js["credential"]))
        self.assertEqual(device_tokens.grant_of(self.conn, self.aid, "p1-d1")["held"], 0)
        st, js = self.acquire("p1-d2")      # 新借号仍按原规则：快过期的号不借出
        self.assertNotEqual(st, 200)


class FailCountTest(D.DeviceCase):
    """AC-14 / R6：N 台设备在窗口内都报失效才标需重新登录；版本落后先重发；单台只记设备失败。"""

    def setUp(self):
        super().setUp()
        self.person("p1", devices=("d1", "d2", "d3"))
        self.aid = self.account("a")
        self.leases = {}
        for d in ("p1-d1", "p1-d2"):
            st, js = self.acquire(d)
            self.leases[d] = (js["lease"]["lease_id"], js["credential"]["version"])

    def fail(self, dev, version=None):
        lid, ver = self.leases[dev]
        return self.renew(dev, lid, credential_version=ver if version is None else version,
                          login_error={"kind": "login_failed"})

    def test_two_devices_mark_relogin(self):
        st, js = self.fail("p1-d1")
        self.assertEqual((js["action"], js["reason"]), ("switch", "device_install_failed"))
        self.assertEqual((self.status(self.aid), self.fail_count("p1-d1")), ("available", 1))
        st, js = self.fail("p1-d2")
        self.assertEqual((js["action"], js["reason"]), ("switch", "account_needs_relogin"))
        self.assertNotIn("credential", js)
        self.assertEqual((self.status(self.aid), self.fail_count("p1-d2")), ("relogin", 0))
        self.assertEqual(len(self.audits("account_relogin")), 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM alerts WHERE type='token_invalid'").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM device_fail_reports").fetchone()[0], 0)
        self.assertEqual(self.net.calls, [])
        out = jobs_token_refresh.recover_relogin(JobContext(self.app, self.conn, self.clock.now()))
        self.assertEqual((out, self.status(self.aid)), ({"recovered": [], "still_bad": [], "unknown": []}, "relogin"))

    def test_outside_window_not_counted(self):
        self.fail("p1-d1")
        self.clock.advance(3601)
        self.fail("p1-d2")
        self.assertEqual(self.status(self.aid), "available")

    def test_clean_renew_clears_report(self):
        self.fail("p1-d1")
        lid, ver = self.leases["p1-d1"]
        self.renew("p1-d1", lid, credential_version=ver)
        self.fail("p1-d2")
        self.assertEqual(self.status(self.aid), "available")

    def test_behind_version_gets_resend_not_counted(self):
        with db.tx(self.conn):
            db.write_account_token(self.conn, self.key, self.aid, json.dumps(D.cred("a", 4_000_000_500)),
                                   now=self.clock.now())
        st, js = self.fail("p1-d1", version=0)
        self.assertEqual(js["action"], "keep")
        self.assertEqual((js["credential"]["kind"], js["credential"]["version"]), ("full", 4_000_000_500))
        self.assertEqual(self.fail_count("p1-d1"), 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM device_fail_reports").fetchone()[0], 0)

    def test_resend_cap(self):
        """H10：版本一直落后（别的设备一直有更新的包）时，连续重发 3 次后按设备失败处理。"""
        for i in range(4):
            with db.tx(self.conn):
                db.write_account_token(self.conn, self.key, self.aid, json.dumps(D.cred("a", 4_000_001_000 + i)),
                                       now=self.clock.now())
            with self.assertLogs("poolsvc", "WARNING") if i == 3 else _null():
                st, js = self.fail("p1-d1", version=0)
            if i < 3:
                self.assertEqual(js["action"], "keep", i)
            else:
                self.assertEqual(js["reason"], "device_install_failed")
        self.assertEqual(self.fail_count("p1-d1"), 1)

    def test_give_up_no_credential(self):
        """R5：连续 MAX_FAILS 次报失效、本次收回租约时，响应不带 credential，即使版本落后。"""
        from poolsvc import config
        config.set_value(self.conn, "device_fail_devices", 5)
        self.fail("p1-d1")
        with db.tx(self.conn):
            db.write_account_token(self.conn, self.key, self.aid, json.dumps(D.cred("a", 4_000_000_500)),
                                   now=self.clock.now())
        self.conn.execute("UPDATE full_grants SET resend_n=3 WHERE device_id='p1-d1'")
        with self.assertLogs("poolsvc", "WARNING"):
            st, js = self.fail("p1-d1", version=0)
        self.assertEqual(self.fail_count("p1-d1"), relogin_guard.MAX_FAILS)
        self.assertIsNotNone(self.conn.execute("SELECT revoked_at FROM leases WHERE id=?",
                                               (int(self.leases["p1-d1"][0]),)).fetchone()[0])
        self.assertNotIn("credential", js)


class PremiseBrokenTest(D.DeviceCase):
    """V-3：前提不成立（刷新会作废旧长期令牌）时，拿旧包的设备凑够 N 台把号标成需重新登录；
    持新包的设备随后回传更新的包，号自动恢复可借，新借的设备拿到它的包。别的原因标的需重新登录不被回传恢复。"""

    def setUp(self):
        super().setUp()
        self.person("p1", devices=("d1", "d2", "d3"))
        self.person("p2", devices=("d1",))
        self.aid = self.account("a", expires_at=1_700_003_600)
        self.leases = {}
        for d in ("p1-d1", "p1-d2", "p1-d3"):
            st, js = self.acquire(d)
            self.assertEqual(js["lease"]["account_id"], self.aid)
            self.leases[d] = (js["lease"]["lease_id"], js["credential"]["version"])

    def fail(self, dev):
        lid, ver = self.leases[dev]
        return self.renew(dev, lid, credential_version=ver, login_error={"kind": "login_failed"})

    def test_newer_push_recovers_device_marked_relogin(self):
        self.fail("p1-d2")
        self.fail("p1-d3")
        self.assertEqual(self.status(self.aid), "relogin")
        st, js = self.push_back("p1-d1", self.leases["p1-d1"][0], D.cred("a", 1_700_007_200, access="ACCESS-A"))
        self.assertEqual((st, js["accepted"]), (200, True))
        self.assertEqual(self.status(self.aid), "available")
        rec = self.audits("account_recovered")
        self.assertEqual(len(rec), 1)
        self.assertEqual(rec[0][2], {"status": "available", "why": "device_token_update", "version": 1_700_007_200})
        self.assertNotIn("SECRET", json.dumps(rec))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM device_relogin_marks").fetchone()[0], 0)
        lid, _ = self.leases["p1-d1"]
        st, js = self.renew("p1-d1", lid, credential_version=1_700_007_200)
        self.assertEqual(js["action"], "keep")
        for l2, _v in (self.leases["p1-d2"], self.leases["p1-d3"]):
            self.conn.execute("UPDATE leases SET revoked_at=? WHERE id=?", (self.clock.now(), int(l2)))
        st, js = self.acquire("p2-d1")
        self.assertEqual((st, js["lease"]["account_id"]), (200, self.aid))
        self.assertEqual(D.token_json(js["credential"])["access_token"], "ACCESS-A")

    def test_other_relogin_not_recovered_by_push(self):
        with db.tx(self.conn):
            db.set_account_status(self.conn, self.aid, "relogin", now=self.clock.now())
        st, js = self.push_back("p1-d1", self.leases["p1-d1"][0], D.cred("a", 1_700_007_200))
        self.assertEqual(js["accepted"], True)
        self.assertEqual(self.status(self.aid), "relogin")
        self.assertEqual(self.audits("account_recovered"), [])

    def test_marked_then_other_status_change_drops_mark(self):
        self.fail("p1-d2")
        self.fail("p1-d3")
        with db.tx(self.conn):      # 别的路径再标一次（或管理员处理过）：设备计数的标记作废
            db.set_account_status(self.conn, self.aid, "relogin", now=self.clock.now())
        self.push_back("p1-d1", self.leases["p1-d1"][0], D.cred("a", 1_700_007_200))
        self.assertEqual(self.status(self.aid), "relogin")


class RecoverLoopTest(D.DeviceCase):
    """前提不成立时每个刷新周期都有一段「一台已刷新、还没回传」的窗口，另外两台拿旧包报失效凑满 N 台。
    第一次：标「需重新登录」并告警，之后回传更新的包自动恢复一次。
    自动恢复后的冷却期内再凑满 N 台：照常标记并告警（R6），但不再自动恢复，只能管理员重新登录解除，不会振荡。"""

    def setUp(self):
        super().setUp()
        self.person("p1", devices=("d1", "d2", "d3"))
        self.aid = self.account("a", expires_at=1_700_003_600)
        self.leases = {}
        for d in ("p1-d1", "p1-d2", "p1-d3"):
            st, js = self.acquire(d)
            self.leases[d] = [js["lease"]["lease_id"], js["credential"]["version"]]

    def report_fail(self, dev):
        lid, ver = self.leases[dev]
        return self.renew(dev, lid, credential_version=ver, login_error={"kind": "login_failed"})

    def cycle(self, i, exp):
        devs = sorted(self.leases)
        refresher = devs[i % 3]
        with self.assertLogs("poolsvc", "WARNING"):
            for d in devs:
                if d != refresher:
                    self.report_fail(d)
        st, js = self.push_back(refresher, self.leases[refresher][0], D.cred("a", exp, access="ACCESS-%d" % i))
        self.assertEqual((st, js["accepted"]), (200, True), i)
        self.leases[refresher][1] = exp
        for d in devs:      # 另外两台下一次续租拿到重发的新包、装上
            if d != refresher:
                st, js = self.renew(d, self.leases[d][0], credential_version=self.leases[d][1])
                self.assertEqual(js["credential"]["version"], exp, (i, d))
                self.leases[d][1] = exp
        self.clock.advance(3600)      # 每个周期一小时：包的超前量保持在 MAX_AHEAD_SECS 以内

    def token_alerts(self):
        return self.conn.execute("SELECT COUNT(*) FROM alerts WHERE type='token_invalid'").fetchone()[0]

    def alert_job_resolves(self):
        """告警任务看到号恢复成可借后把 token_invalid 收尾（handled）。这里直接模拟那一步。"""
        self.conn.execute("UPDATE alerts SET handled=1, handled_at=? WHERE type='token_invalid' AND handled=0",
                          (self.clock.now(),))

    def marks(self):
        return self.conn.execute("SELECT COUNT(*) FROM device_relogin_marks WHERE account_id=?",
                                 (self.aid,)).fetchone()[0]

    def test_first_mark_recovers_once(self):
        self.cycle(0, 1_700_007_200)
        self.assertEqual(len(self.audits("account_relogin")), 1)
        self.assertEqual(len(self.audits("account_recovered")), 1)
        self.assertEqual(self.status(self.aid), "available")
        self.assertEqual(self.token_alerts(), 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM device_fail_reports").fetchone()[0], 0)
        rows = self.conn.execute("SELECT * FROM device_recoveries").fetchall()
        self.assertEqual([r[0] for r in rows], [self.aid])
        self.assertNotIn("SECRET", json.dumps(rows))

    def test_mark_in_cooldown_alerts_and_does_not_recover(self):
        """验证门 C15 的场景：自动恢复过一次后 24 小时内，N 台设备拿最新版本报失效。"""
        self.cycle(0, 1_700_007_200)
        self.alert_job_resolves()          # 第一次的告警已收尾：6 小时内按老规则不会再发卡
        with self.assertLogs("poolsvc", "WARNING") as cm:
            self.report_fail("p1-d2")
            self.report_fail("p1-d3")
        self.assertTrue(any("during recovery cooldown" in m for m in cm.output), cm.output)
        self.assertEqual(self.status(self.aid), "relogin")
        relogins = self.audits("account_relogin")
        self.assertEqual(len(relogins), 2)
        self.assertIn("不再自动恢复", json.dumps(relogins[-1], ensure_ascii=False))
        self.assertEqual(self.token_alerts(), 2)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM alerts WHERE type='token_invalid' AND handled=0")
                         .fetchone()[0], 1)
        self.assertEqual(self.marks(), 0)          # 没有自动恢复标记
        # 拿着更新包的设备回传：包照收，号仍停在「需重新登录」，不再自动恢复
        st, js = self.push_back("p1-d1", self.leases["p1-d1"][0], D.cred("a", 1_700_009_000, access="ACCESS-X"))
        self.assertEqual(self.status(self.aid), "relogin")
        self.assertEqual(len(self.audits("account_recovered")), 1)
        # 告警任务跑一轮：号还是 relogin，告警保持未处理
        from poolsvc import alerts
        alerts.check_alerts(self.conn, self.app, self.clock.now())
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM alerts WHERE type='token_invalid' AND handled=0")
                         .fetchone()[0], 1)

    def test_counting_resumes_after_cooldown(self):
        self.cycle(0, 1_700_007_200)
        self.conn.execute("UPDATE device_recoveries SET at=at-?", (device_tokens.RECOVER_COOLDOWN_SECS,))   # 冷却期已过（租约还在）
        self.report_fail("p1-d2")
        self.report_fail("p1-d3")
        self.assertEqual(self.status(self.aid), "relogin")
        self.assertEqual(len(self.audits("account_relogin")), 2)
        self.assertEqual(self.marks(), 1)          # 冷却期过了：这次标记又可以被回传自动恢复

    def test_admin_reimport_clears_cooldown(self):
        self.cycle(0, 1_700_007_200)
        st, js = self.web("POST", "/api/v1/admin/accounts/import", {"items": [
            {"account_id": self.aid, "alias": "a", "credential": D.cred("a", 1_700_007_200 + 1800, access="ACCESS-ADMIN")}]})
        self.assertEqual((st, js["results"][0]["result"]), (200, "updated"), js)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM device_recoveries").fetchone()[0], 0)

    def test_clear_recovery_only_touches_that_account(self):
        self.cycle(0, 1_700_007_200)
        self.conn.execute("INSERT INTO device_recoveries(account_id, at) VALUES ('other', ?)", (self.clock.now(),))
        with db.tx(self.conn):
            device_tokens.clear_recovery(self.conn, self.aid)
        self.assertEqual([r[0] for r in self.conn.execute("SELECT account_id FROM device_recoveries")], ["other"])

    def test_mode_switch_clears_cooldown(self):
        self.cycle(0, 1_700_007_200)
        from poolsvc import token_mode
        with db.tx(self.conn):
            token_mode.set_override(self.conn, self.app.cfg, self.aid, "central", "admin", self.clock.now())
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM device_recoveries").fetchone()[0], 0)


class ClockAheadTest(D.DeviceCase):
    """Y-3：包版本用的是设备时钟；超前号池现在 MAX_AHEAD_SECS（2 小时）以上的回传被拒，库里不变；范围内的照收。"""

    def setUp(self):
        super().setUp()
        self.person("p1", devices=("d1", "d2"))
        self.aid = self.account("a", expires_at=1_700_003_600)
        self.lids = {d: self.acquire(d)[1]["lease"]["lease_id"] for d in ("p1-d1", "p1-d2")}

    def test_three_hours_ahead_rejected_then_normal_device_accepted(self):
        self.assertLessEqual(device_tokens.MAX_AHEAD_SECS, 7200)
        now = self.clock.now()
        before = self.stored(self.aid)
        st, js = self.push_back("p1-d1", self.lids["p1-d1"], D.cred("a", int(now + 3 * 3600), access="ACCESS-FAST"))
        self.assertEqual((st, js["accepted"], js["reason"]), (200, False, "bad_expiry"))
        self.assertEqual(self.stored(self.aid), before)
        st, js = self.push_back("p1-d2", self.lids["p1-d2"], D.cred("a", int(now + 5400), access="ACCESS-OK"))
        self.assertEqual((js["accepted"], js["version"]), (True, int(now + 5400)))
        self.assertEqual(D.token_json(self.stored(self.aid))["access_token"], "ACCESS-OK")

    def test_within_limit_accepted(self):
        exp = int(self.clock.now() + device_tokens.MAX_AHEAD_SECS - 60)
        st, js = self.push_back("p1-d1", self.lids["p1-d1"], D.cred("a", exp))
        self.assertEqual((js["accepted"], js["version"]), (True, exp))


class _null:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class SwitchEntryTest(D.DeviceCase):
    """V1：换号入口（reason=login_failed + install_error）进同一个计数。"""

    def setUp(self):
        super().setUp()
        self.person("p1", devices=("d1", "d2"))
        self.aid = self.account("a")
        self.other = self.account("b", mode="central", used=9000)    # 挑号先给 a（剩余多）

    def first(self, dev):
        st, js = self.acquire(dev)
        self.assertEqual(js["lease"]["account_id"], self.aid)
        return js["lease"]["lease_id"]

    def bad_switch(self, dev, lid, reason="login_failed"):
        return self.switch(dev, lid, reason, install_error={"kind": "install_failed"})

    def test_two_devices_switch_mark_relogin(self):
        st, js = self.bad_switch("p1-d1", self.first("p1-d1"))
        self.assertEqual((st, js["lease"]["account_id"]), (200, self.other))
        self.assertEqual((self.fail_count("p1-d1"), self.status(self.aid)), (1, "available"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM device_fail_reports").fetchone()[0], 1)
        st, js = self.bad_switch("p1-d2", self.first("p1-d2"))
        self.assertEqual((st, js["lease"]["account_id"]), (200, self.other))
        self.assertEqual((self.fail_count("p1-d2"), self.status(self.aid)), (0, "relogin"))
        self.assertEqual(len(self.audits("account_relogin")), 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM alerts WHERE type='token_invalid'").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM device_fail_reports").fetchone()[0], 0)

    def test_manual_only_device_failure(self):
        self.bad_switch("p1-d1", self.first("p1-d1"), reason="manual")
        self.assertEqual(self.fail_count("p1-d1"), 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM device_fail_reports").fetchone()[0], 0)

    def test_behind_version_resends_without_switching(self):
        lid = self.first("p1-d1")
        with db.tx(self.conn):
            db.write_account_token(self.conn, self.key, self.aid, json.dumps(D.cred("a", 4_000_000_900)),
                                   now=self.clock.now())
        n_switch = len(self.audits("lease_switch"))
        st, js = self.bad_switch("p1-d1", lid)
        self.assertEqual(st, 200)
        self.assertEqual((js["lease"]["lease_id"], js["previous_lease_id"]), (lid, lid))
        self.assertEqual(set(js), {"lease", "credential", "reading_stale", "previous_lease_id"})
        self.assertEqual(js["credential"]["version"], 4_000_000_900)
        self.assertEqual(D.token_json(js["credential"])["refresh_token"], "REFRESH-SECRET-a")
        self.assertEqual((self.fail_count("p1-d1"), len(self.audits("lease_switch"))), (0, n_switch))

    def test_central_unchanged(self):
        self.conn.execute("UPDATE accounts SET token_mode='central' WHERE id=?", (self.aid,))
        st, js = self.bad_switch("p1-d1", self.first("p1-d1"))
        self.assertEqual(js["lease"]["account_id"], self.other)
        self.assertEqual(self.fail_count("p1-d1"), 1)
        why = self.audits("device_install_failed")[-1][2]["why"]
        self.assertEqual(why, "本机装号失败（写文件、令牌包格式或切换命令）")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM device_fail_reports").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
