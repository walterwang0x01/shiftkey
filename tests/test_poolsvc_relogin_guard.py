"""设备本机装号失败不再把共享号标成需重新登录（relogin_guard）：
号池先自己验一次；连续装号失败 2 次暂停给这台设备借新号；被误标的号自动恢复；老入池令牌包的 state.tsv 补齐。
全部用假 HTTP，不连真 AWS。"""
import base64
import json
import threading
import time
from unittest import mock

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
import test_poolsvc_short_token as TS
from poolsvc import alerts, db, jobs_runner, jobs_token_refresh, kiro_login, relogin_guard, short_token

ARN = "arn:aws:codewhisperer:eu-central-1:123456789012:profile/ABCDEF"
LOGIN = {"kind": "login_failed"}


class GuardCase(TS.ShortCase):
    def setUp(self):
        super().setUp()
        self.oidc = (200, {"accessToken": "ACCESS-NEW", "expiresIn": 3600})
        self.kiro_ok = True
        self.in_tx_during_net = []
        self.app.services["oidc_post"] = self.oidc_post
        self.app.services["kiro_login_post"] = self.kiro_post
        self.person("p1")
        self.account("a1", expires_in=20000)
        self.account("a2", expires_in=20000)

    def oidc_post(self, url, headers, raw):
        self.in_tx_during_net.append(self.conn.in_transaction)       # 联网时不能在事务里
        return self.oidc[0], json.dumps(self.oidc[1])

    def kiro_post(self, url, headers, raw):
        self.in_tx_during_net.append(self.conn.in_transaction)
        if not self.kiro_ok:
            return 403, json.dumps({"message": "denied"})
        if headers["X-Amz-Target"].endswith("ListAvailableProfiles"):
            return 200, json.dumps({"profiles": [{"arn": ARN, "profileName": "P"}]})
        return 200, json.dumps({"usageBreakdownList": []})

    def status(self, aid):
        return self.conn.execute("SELECT status FROM accounts WHERE id=?", (aid,)).fetchone()[0]

    def dev(self, dev="p1-d1"):
        return self.conn.execute("SELECT install_fail_count, install_fail_at, install_fail_reason FROM devices WHERE id=?",
                                 (dev,)).fetchone()

    def lease_of(self, dev="p1-d1"):
        st, js = self.acquire(dev)
        self.assertEqual(st, 200, js)
        return js["lease"]["lease_id"], js["lease"]["account_id"]

    def count_audit(self, action):
        return self.conn.execute("SELECT COUNT(*) FROM audit WHERE action=?", (action,)).fetchone()[0]


class VerifyBeforeMarkingTests(GuardCase):
    def test_verified_account_stays_available_and_only_the_device_is_noted(self):
        lid, aid = self.lease_of()
        st, js = self.renew("p1-d1", lid, None, login_error=LOGIN)
        self.assertEqual((st, js["action"], js["reason"]), (200, "switch", "device_install_failed"))
        self.assertEqual(self.status(aid), "available")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM alerts WHERE type='token_invalid'").fetchone()[0], 0)
        self.assertEqual(self.count_audit("account_relogin"), 0)
        self.assertEqual(self.count_audit("device_install_failed"), 1)
        self.assertEqual(self.dev()[0], 1)
        self.assertIn("号池验证", self.dev()[2])
        self.assertNotIn(REFRESH_OF(self), json.dumps(js))

    @mock.patch.object(relogin_guard, "USE_AS_IS_SECS", 10 ** 12)   # 令牌没快过期也要走刷新这条路
    def test_permanent_refresh_failure_still_marks_relogin(self):
        lid, aid = self.lease_of()
        self.oidc = (400, {"error": "invalid_grant"})
        st, js = self.renew("p1-d1", lid, None, login_error=LOGIN)
        self.assertEqual((js["action"], js["reason"]), ("switch", "account_needs_relogin"))
        self.assertEqual(self.status(aid), "relogin")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM alerts WHERE type='token_invalid'").fetchone()[0], 1)
        self.assertEqual(self.dev()[0], 0)                      # 号真失效不算设备的错

    def test_unproven_failures_do_not_mark_relogin(self):
        """连不上 AWS、AWS 5xx、刷新成功但 Kiro 接口全失败：证明不了号坏，号保持可借。"""
        for oidc, kiro_ok in (((500, {}), True), ((429, {}), True), ((200, {"accessToken": "A", "expiresIn": 3600}), False)):
            self.conn.execute("UPDATE devices SET install_fail_count=0")
            lid, aid = self.lease_of()
            self.oidc, self.kiro_ok = oidc, kiro_ok
            st, js = self.renew("p1-d1", lid, None, login_error=LOGIN)
            self.assertEqual((st, js["reason"], self.status(aid)), (200, "device_install_failed", "available"), (oidc, kiro_ok))
            self.conn.execute("UPDATE leases SET revoked_at=1")

    def test_network_calls_happen_outside_the_database_transaction(self):
        lid, _ = self.lease_of()
        self.renew("p1-d1", lid, None, login_error=LOGIN)
        self.assertTrue(self.in_tx_during_net)
        self.assertEqual(set(self.in_tx_during_net), {False})

    @mock.patch.object(relogin_guard, "USE_AS_IS_SECS", 10 ** 12)   # 令牌没快过期也要走刷新这条路
    def test_rotated_long_token_is_written_back(self):
        lid, aid = self.lease_of()
        self.oidc = (200, {"accessToken": "ACCESS-NEW", "refreshToken": "REFRESH-ROTATED", "expiresIn": 3600})
        self.renew("p1-d1", lid, None, login_error=LOGIN)
        stored = json.loads(db.read_account_token(self.conn, self.key, aid))
        self.assertEqual(TS.decode(stored)[0]["refresh_token"], "REFRESH-ROTATED")

    def test_clean_renew_clears_the_counter(self):
        lid, _ = self.lease_of()
        self.renew("p1-d1", lid, None, login_error=LOGIN)
        self.assertEqual(self.dev()[0], 1)
        st, js = self.renew("p1-d1", lid, None)
        self.assertEqual(self.dev()[0], 0)


def REFRESH_OF(case):
    return TS.REFRESH


class BlockDeviceTests(GuardCase):
    def fail_twice_by_renew(self):
        lid, _ = self.lease_of()
        self.renew("p1-d1", lid, None, login_error=LOGIN)
        st, js = self.switch("p1-d1", lid, reason="manual")
        self.assertEqual(st, 200, js)
        lid2 = js["lease"]["lease_id"]
        st, js2 = self.renew("p1-d1", lid2, None, login_error=LOGIN)
        return lid2, js2

    def test_second_failure_revokes_lease_and_blocks_acquire_and_switch(self):
        lid2, js = self.fail_twice_by_renew()
        self.assertEqual((js["action"], js["reason"]), ("switch", "device_install_failed"))
        self.assertEqual(self.dev()[0], 2)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM leases WHERE revoked_at IS NULL").fetchone()[0], 0)
        st, js = self.acquire("p1-d1")
        self.assertEqual((st, js["code"]), (409, "device_install_blocked"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM leases WHERE revoked_at IS NULL").fetchone()[0], 0)
        self.assertEqual({r[0] for r in self.conn.execute("SELECT status FROM accounts")}, {"available"})   # 号都没被标掉

    def test_other_devices_are_not_blocked(self):
        self.person("p2")
        self.fail_twice_by_renew()
        st, js = self.acquire("p2-d1")
        self.assertEqual(st, 200, js)

    def test_block_expires_after_cooldown_and_next_failure_blocks_again_at_once(self):
        self.fail_twice_by_renew()
        self.clock.advance(relogin_guard.BLOCK_SECS + 1)
        self.account("a1", expires_in=20000)        # 验证时刷新出的访问令牌只有 1 小时，过了冷却期要换新的
        self.account("a2", expires_in=20000)
        st, js = self.acquire("p1-d1")
        self.assertEqual(st, 200, js)
        st, js = self.renew("p1-d1", js["lease"]["lease_id"], None, login_error=LOGIN)
        self.assertEqual(self.dev()[0], 2)                  # 期满后一次失败就重新到线
        self.assertEqual(self.acquire("p1-d1")[1]["code"], "device_install_blocked")

    def test_device_alert_appears_while_blocked_and_clears_after(self):
        self.fail_twice_by_renew()
        cond = alerts._conditions(self.conn, self.app.cfg, self.clock.now())
        key = (alerts.DEVICE_INSTALL_FAILED, "p1-d1")
        self.assertIn(key, cond)
        self.assertFalse([k for k in cond if k[0] == alerts.TOKEN_INVALID])      # 不发号的告警
        self.clock.advance(relogin_guard.BLOCK_SECS + 1)
        self.assertNotIn(key, alerts._conditions(self.conn, self.app.cfg, self.clock.now()))

    def test_install_failures_reported_on_switch_count_too_and_block_on_second(self):
        lid, _ = self.lease_of()
        st, js = self.switch("p1-d1", lid, reason="manual", install_error={"kind": "install_failed"})
        self.assertEqual(st, 200, js)
        self.assertEqual(self.dev()[0], 1)
        st, js = self.switch("p1-d1", js["lease"]["lease_id"], reason="manual", install_error={"kind": "install_failed"})
        self.assertEqual((st, js["code"]), (409, "device_install_blocked"))
        self.assertEqual(self.dev()[0], 2)                  # 记录照常提交
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM leases WHERE revoked_at IS NULL").fetchone()[0], 0)

    def test_plain_manual_switch_does_not_count(self):
        lid, _ = self.lease_of()
        self.switch("p1-d1", lid, reason="manual")
        self.assertEqual(self.dev()[0], 0)

    def test_audit_has_no_token_or_email(self):
        self.fail_twice_by_renew()
        text = json.dumps(self.conn.execute("SELECT actor, target, before, after FROM audit").fetchall())
        self.assertNotIn(TS.REFRESH, text)
        self.assertNotIn("@", text)


class SharedRefreshTests(GuardCase):
    """S3：同一个号的长期令牌同一时刻只有一边刷新；访问令牌还够用就不刷新；写回失败不能算 ok。"""
    def setUp(self):
        super().setUp()
        self.net = {"calls": 0, "active": 0, "max": 0}
        self.lock = threading.Lock()

    def slow_oidc(self, url, headers, raw):
        with self.lock:
            self.net["calls"] += 1
            self.net["active"] += 1
            self.net["max"] = max(self.net["max"], self.net["active"])
        time.sleep(0.15)
        with self.lock:
            self.net["active"] -= 1
        return 200, json.dumps({"accessToken": "ACCESS-NEW", "expiresIn": 3600})

    def test_valid_access_token_is_used_as_is_without_refreshing(self):
        self.app.services["oidc_post"] = self.slow_oidc
        self.assertEqual(relogin_guard.verify_account(self.app, self.conn, "a1", self.clock.now())[0], "ok")
        self.assertEqual(self.net["calls"], 0)                  # 设备路径：a1 还有约 20000 秒，不碰长期令牌

    def test_recovery_mode_refreshes_even_when_access_token_is_valid(self):
        self.app.services["oidc_post"] = self.slow_oidc
        self.assertEqual(relogin_guard.verify_account(self.app, self.conn, "a1", self.clock.now(), require_refresh=True)[0], "ok")
        self.assertEqual(self.net["calls"], 1)

    def test_access_token_about_to_expire_is_refreshed(self):
        self.account("a3", expires_in=relogin_guard.USE_AS_IS_SECS - 60)
        self.app.services["oidc_post"] = self.slow_oidc
        self.assertEqual(relogin_guard.verify_account(self.app, self.conn, "a3", self.clock.now())[0], "ok")
        self.assertEqual(self.net["calls"], 1)

    def test_failed_write_back_is_unknown_not_ok(self):
        self.account("a3", expires_in=60)
        with mock.patch.object(db, "write_account_token", return_value=False):
            verdict, _ = relogin_guard.verify_account(self.app, self.conn, "a3", self.clock.now())
        self.assertEqual(verdict, "unknown")

    def test_verify_and_scheduled_refresh_never_refresh_the_same_account_at_once(self):
        self.account("a3", expires_in=60)
        self.conn.execute("UPDATE accounts SET status='relogin' WHERE id IN ('a1','a2')")   # 定时任务只看 a3
        self.app.services["oidc_post"] = self.slow_oidc
        now = self.clock.now()
        errors = []

        def verify():
            c = self.app.open_conn()
            try:
                relogin_guard.verify_account(self.app, c, "a3", now)
            except Exception as e:      # noqa: BLE001
                errors.append(e)
            finally:
                c.close()

        def job():
            c = self.app.open_conn()
            try:
                jobs_token_refresh.refresh_due(jobs_runner.JobContext(self.app, c, now))
            except Exception as e:      # noqa: BLE001
                errors.append(e)
            finally:
                c.close()
        ts = [threading.Thread(target=verify), threading.Thread(target=job)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(10)
        self.assertEqual(errors, [])
        self.assertEqual(self.net["max"], 1)                    # 从不同时联网刷新
        self.assertEqual(self.net["calls"], 1)                  # 后到的看到新令牌，不再刷新第二次


class RecoverJobTests(GuardCase):
    def setUp(self):
        super().setUp()
        self.ctx = jobs_runner.JobContext(self.app, self.conn, self.clock.now())

    def run_job(self, advance=0):
        self.clock.advance(advance)
        self.ctx = jobs_runner.JobContext(self.app, self.conn, self.clock.now())
        return jobs_token_refresh.recover_relogin(self.ctx)

    def mark(self, aid):
        db.set_account_status(self.conn, aid, "relogin", now=self.clock.now())

    def test_wrongly_marked_account_is_recovered_with_audit_and_alert_clears(self):
        self.mark("a1")
        key = (alerts.TOKEN_INVALID, "a1")
        self.assertIn(key, alerts._conditions(self.conn, self.app.cfg, self.clock.now()))
        out = self.run_job()
        self.assertEqual((out["recovered"], self.status("a1")), (["a1"], "available"))
        rows = self.conn.execute("SELECT actor, target FROM audit WHERE action='account_recovered'").fetchall()
        self.assertEqual(rows, [("system:relogin-recover", "a1")])
        self.assertNotIn(key, alerts._conditions(self.conn, self.app.cfg, self.clock.now()))     # 告警任务据此发恢复卡片
        self.assertEqual(set(self.in_tx_during_net), {False})

    def test_recovery_card_is_sent_through_the_existing_alert_job(self):
        sent = []
        from poolsvc import notify
        orig = notify.send_card
        notify.send_card = lambda app, text, card: sent.append(text) or True
        self.addCleanup(setattr, notify, "send_card", orig)
        self.mark("a1")
        alerts.check_alerts(self.conn, self.app, self.clock.now())
        self.run_job()
        alerts.check_alerts(self.conn, self.app, self.clock.now())
        self.assertTrue([t for t in sent if "已恢复" in t and "别名-a1" in t], sent)

    @mock.patch.object(relogin_guard, "USE_AS_IS_SECS", 10 ** 12)   # 令牌没快过期也要走刷新这条路
    def test_really_dead_account_stays_and_is_not_retried_within_an_hour(self):
        self.mark("a1")
        self.oidc = (400, {"error": "invalid_grant"})
        out = self.run_job()
        self.assertEqual((out["still_bad"], self.status("a1")), (["a1"], "relogin"))
        n = len(self.in_tx_during_net)
        self.assertEqual(self.run_job(60), {"recovered": [], "still_bad": [], "unknown": []})
        self.assertEqual(len(self.in_tx_during_net), n)                 # 没再联网
        self.oidc = (200, {"accessToken": "A", "expiresIn": 3600})
        self.assertEqual(self.run_job(relogin_guard.RECOVER_RETRY_SECS)["recovered"], ["a1"])

    def failed_rows(self):
        return self.conn.execute("SELECT actor, target, after FROM audit WHERE action='account_recover_failed' ORDER BY id").fetchall()

    @mock.patch.object(relogin_guard, "USE_AS_IS_SECS", 10 ** 12)
    def test_dead_account_leaves_an_audit_row_with_the_aws_error_code_and_no_token(self):
        self.mark("a1")
        self.oidc = (400, {"error": "invalid_grant"})
        with self.assertLogs("poolsvc", "WARNING") as lg:
            self.run_job()
        rows = self.failed_rows()
        self.assertEqual([(r[0], r[1]) for r in rows], [("system:relogin-recover", "a1")])
        after = json.loads(rows[0][2])
        self.assertEqual(after["verdict"], "dead")
        self.assertIn("invalid_grant", after["why"])
        self.assertNotIn(TS.REFRESH, rows[0][2])
        self.assertTrue(any("relogin_recover" in m and "a1" in m for m in lg.output))
        self.run_job(60)                                        # 1 小时内不再验，也就不再写
        self.assertEqual(len(self.failed_rows()), 1)

    @mock.patch.object(relogin_guard, "USE_AS_IS_SECS", 10 ** 12)
    def test_temporary_refresh_failure_says_the_http_status_and_error_code(self):
        self.mark("a1")
        self.oidc = (500, {"error": "server_error"})
        self.run_job()
        self.assertEqual(len(self.failed_rows()), 1)
        after = json.loads(self.failed_rows()[0][2])
        self.assertEqual(after["verdict"], "unknown")
        self.assertIn("HTTP 500 server_error", after["why"])

    def test_kiro_failure_lists_status_per_region_without_message_text(self):
        self.mark("a1")
        self.kiro_ok = False
        self.run_job()
        self.assertEqual(len(self.failed_rows()), 1)
        after = json.loads(self.failed_rows()[0][2])
        self.assertEqual(after["verdict"], "unknown")
        for region in kiro_login.REGIONS:
            self.assertIn("%s/profiles 403" % region, after["why"])
        self.assertNotIn("denied", after["why"])

    def test_recovered_account_writes_recovered_and_no_failure_row(self):
        self.mark("a1")
        self.run_job()
        self.assertEqual(self.failed_rows(), [])
        self.assertEqual(self.count_audit("account_recovered"), 1)

    def test_unknown_verdict_is_retried_after_10_minutes_not_1_hour(self):
        self.mark("a1")
        self.kiro_ok = False
        self.assertEqual(self.run_job()["unknown"], ["a1"])
        self.assertEqual(self.run_job(relogin_guard.RECOVER_RETRY_UNKNOWN_SECS - 1), {"recovered": [], "still_bad": [], "unknown": []})
        self.kiro_ok = True
        self.assertEqual(self.run_job(1)["recovered"], ["a1"])      # 刚好 10 分钟：再验，Kiro 回来了就恢复

    def test_unproven_account_is_not_recovered(self):
        self.mark("a1")
        self.kiro_ok = False
        out = self.run_job()
        self.assertEqual((out["recovered"], out["unknown"], self.status("a1")), ([], ["a1"], "relogin"))

    def test_disabled_and_available_accounts_are_left_alone(self):
        db.set_account_status(self.conn, "a2", "disabled", now=self.clock.now())
        n = len(self.in_tx_during_net)
        self.run_job()
        self.assertEqual((self.status("a1"), self.status("a2"), len(self.in_tx_during_net)), ("available", "disabled", n))

    def test_job_is_registered(self):
        from poolsvc import config, http_app
        fresh = http_app.App(config.load(overrides={"data_dir": self.tmp}), self.key, clock=self.clock.now)
        runner = jobs_runner.JobRunner(fresh)
        jobs_runner.discover(fresh, runner)
        self.assertIn("relogin_recover", runner.jobs)


class StateTsvTests(S.PoolCase):
    """Linux 上 kiro-cli 3.x 读不到登录的根因（推断）：页面登录入池的包，state.tsv 和 kiro-cli 自己写的不一样。"""
    SESS = dict(TS.SESS, region="us-east-1")

    def rows(self, state_b64):
        out = {}
        for line in base64.b64decode(state_b64).decode().splitlines():
            k, _, v = line.partition("\t")
            out[k] = bytes.fromhex(v[4:]).decode() if v.startswith("hex:") else v
        return out

    def files_of(self, cred):
        return json.loads(base64.b64decode(cred["data_b64"]))["accounts"]["srcA"]

    def test_new_login_writes_state_like_kiro_cli(self):
        prof = dict(TS.PROFILE, arn=ARN, name="KiroProfile-eu")
        files = kiro_login.build_files(self.SESS, {"access_token": "A", "refresh_token": "R", "expires_at": 4e9}, prof)
        rows = self.rows(files["state.tsv"])
        self.assertEqual(json.loads(rows["api.codewhisperer.profile"]), {"arn": ARN, "profile_name": "KiroProfile-eu"})
        self.assertEqual(json.loads(rows["auth.idc.region"]), "us-east-1")
        self.assertEqual(json.loads(rows["auth.idc.start-url"]), self.SESS["start_url"])
        import account_store
        self.assertEqual(account_store.parse_profile(rows["api.codewhisperer.profile"])["region"], "eu-central-1")

    def old_bundle(self):
        """以前的写法：配置存裸 ARN，没有 auth.idc 两行。"""
        cred = TS.stored_bundle(4_000_000_000)
        data = json.loads(base64.b64decode(cred["data_b64"]))
        files = data["accounts"]["srcA"]
        files["state.tsv"] = base64.b64encode(("api.codewhisperer.profile\thex:%s\n" % ARN.encode().hex()).encode()).decode()
        return dict(cred, data_b64=base64.b64encode(json.dumps(data).encode()).decode())

    def test_old_bundle_state_is_repaired_when_sent_to_a_device(self):
        short = short_token.short_of(self.old_bundle())
        rows = self.rows(self.files_of(short)["state.tsv"])
        self.assertEqual(json.loads(rows["api.codewhisperer.profile"])["arn"], ARN)
        self.assertEqual(json.loads(rows["auth.idc.region"]), "us-east-1")
        self.assertEqual(json.loads(rows["auth.idc.start-url"]), self.SESS["start_url"])
        self.assertNotIn(TS.REFRESH, json.dumps(short))

    def test_repair_also_applies_when_there_is_no_long_token_to_strip(self):
        stored = self.old_bundle()
        data, name, files, tok, row = short_token._parse(stored)
        strip = lambda t: {k: v for k, v in t.items() if k != "refresh_token"}      # noqa: E731
        bare = short_token._repack(stored, data, name, files, strip(tok), strip(row))     # 没有长期令牌，state 仍是老写法
        self.assertFalse(short_token.has_refresh_token(bare))
        out = short_token.short_of(bare)
        self.assertEqual(json.loads(self.rows(self.files_of(out)["state.tsv"])["auth.idc.region"]), "us-east-1")

    def test_bundle_already_in_kiro_cli_format_is_sent_byte_for_byte(self):
        good = TS.stored_bundle(4_000_000_000)
        out = short_token.short_of(good)
        self.assertEqual(self.files_of(out)["state.tsv"], self.files_of(good)["state.tsv"])
        self.assertIsNone(short_token._state_fixed(self.files_of(out), short_token._parse(out)[3]))


class ForcedRecoveryRefreshTests(RecoverJobTests):
    def test_recovery_refuses_to_restore_when_fresh_access_token_cannot_refresh(self):
        self.mark("a1")
        self.oidc = (400, {"error": "invalid_grant"})
        out = self.run_job()
        self.assertEqual((out["recovered"], out["still_bad"], self.status("a1")), ([], ["a1"], "relogin"))
        row = self.conn.execute("SELECT recover_fail_n, recover_fail_why, recover_fail_at FROM accounts WHERE id='a1'").fetchone()
        self.assertEqual((row[0], row[1]), (1, "invalid_grant"))
        self.assertIsNotNone(row[2])

    def test_dead_recovery_backoff_doubles_and_persists(self):
        self.mark("a1")
        self.oidc = (400, {"error": "invalid_grant"})
        self.run_job()
        self.assertEqual(self.run_job(3599), {"recovered": [], "still_bad": [], "unknown": []})
        self.run_job(1)
        row = self.conn.execute("SELECT recover_fail_n FROM accounts WHERE id='a1'").fetchone()
        self.assertEqual(row[0], 2)
        self.assertEqual(self.run_job(7199), {"recovered": [], "still_bad": [], "unknown": []})
