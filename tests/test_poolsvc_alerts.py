"""T11 五类告警：各触发一次、同日不重发、恢复、发送失败补发、地址不外露。"""
import io
import logging
import time
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from poolsvc import alerts, config, db, http_app, jobs_reports, jobs_runner, notify

SECRET_URL = "https://hook.invalid/bot/SECRET-WEBHOOK-123"
DAY = 86400


class AlertCase(S.PoolCase):
    def setUp(self):
        super().setUp()
        self.sent = []
        self.cfg = config.load(overrides={"data_dir": self.tmp, "alert_webhook": SECRET_URL})
        self.app = http_app.App(self.cfg, self.key, clock=self.clock.now,
                                services={"alert_sender": self.sent.append})
        now = self.clock.now()
        db.add_person(self.conn, "pa", "甲", now=now)
        for i in range(4):                                   # 4 个健康号，池不算快空
            db.upsert_account(self.conn, self.key, "ok%d" % i, "好号%d" % i, "T", now=now)

    def run_alerts(self):
        return alerts.check_alerts(self.conn, self.app, self.clock.now())

    def rows(self, typ=None):
        q = "SELECT type, target, sent, handled FROM alerts"
        if typ:
            return self.conn.execute(q + " WHERE type=? ORDER BY id", (typ,)).fetchall()
        return self.conn.execute(q + " ORDER BY id").fetchall()

    def lease_device(self, did="dev1", account="ok0", renew_ago=0):
        now = self.clock.now()
        db.add_device(self.conn, did, "pa", "tok-" + did, now=now, name="本机")
        lid = S.claim_lease(self.conn, account, "pa", now=now, ttl=3 * DAY)
        db.link_lease_device(self.conn, lid, did)
        self.conn.execute("UPDATE devices SET last_renew_at=? WHERE id=?", (now - renew_ago, did))


class FiveAlertsTest(AlertCase):
    def test_healthy_pool_sends_nothing(self):
        self.lease_device(renew_ago=60)
        self.run_alerts()
        self.assertEqual(self.sent, [])
        self.assertEqual(self.rows(), [])

    def test_pool_low(self):
        self.conn.execute("DELETE FROM accounts WHERE id IN ('ok2','ok3')")   # 剩 2 个 < 3
        self.run_alerts()
        self.assertEqual(len(self.sent), 1)
        self.assertIn("池快空", self.sent[0])
        self.assertEqual(self.rows(), [(alerts.POOL_LOW, "pool", 1, 0)])

    def test_pool_low_threshold_from_config_table(self):
        self.conn.execute("INSERT INTO config(key,value) VALUES('alert_pool_low_threshold','5')")
        self.run_alerts()                                   # 4 个 < 5
        self.assertEqual(self.rows(alerts.POOL_LOW), [(alerts.POOL_LOW, "pool", 1, 0)])

    def test_feishu_sync_alert_types_are_sent_once_and_not_auto_resolved(self):
        from poolsvc import jobs_feishu_sync as fs
        now = self.clock.now()
        fs._alert(self.conn, fs.ALERT_FEISHU_FAILED, "", now=now)
        fs._alert(self.conn, fs.ALERT_ADMIN_GROUP_SMALL, "oc_admin", now=now)
        self.run_alerts()
        self.assertEqual(len(self.sent), 2)
        self.assertTrue(any("飞书同步" in t for t in self.sent))
        self.assertTrue(any("管理员群" in t for t in self.sent))
        self.clock.advance(2 * DAY)                      # 过几天仍没处理：不重发、不多记一行、也不被当成恢复
        self.run_alerts()
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.rows(), [("feishu_sync_failed", "", 1, 0), ("admin_group_small", "oc_admin", 1, 0)])

    def test_sync_job_resolves_its_alerts_when_next_run_is_clean(self):
        from poolsvc import jobs_feishu_sync as fs
        fs._alert(self.conn, fs.ALERT_FEISHU_FAILED, "", now=self.clock.now())
        fs._resolve(self.conn, fs.ALERT_FEISHU_FAILED)
        self.run_alerts()
        self.assertEqual(self.sent, [])

    def test_account_stop(self):
        db.update_account_usage(self.conn, "ok0", used=10000, quota_limit=10000, overage=0,
                                reset_day=None, read_at=self.clock.now())
        self.run_alerts()
        self.assertEqual(len(self.sent), 1)
        self.assertIn("停借", self.sent[0])
        self.assertEqual(self.rows(), [(alerts.ACCOUNT_STOP, "ok0", 1, 0)])

    def test_s6_reset_day_passed_is_not_stopped_and_counts_as_borrowable(self):
        now = self.clock.now()
        past = time.strftime("%Y-%m-%d", time.gmtime(now - 2 * DAY))
        for aid in ("ok0", "ok1", "ok2"):               # 原始读数在线上，但重置日已过：调度当 0 用
            db.update_account_usage(self.conn, aid, used=10000, quota_limit=10000, overage=0,
                                    reset_day=past, read_at=now - 5 * DAY)
        self.run_alerts()
        self.assertEqual(self.rows(), [])                # 既没有停借告警，也没有池快空（可借 4 个）

    def test_s6_grace_period_still_holds_slots_for_pool_low(self):
        now = self.clock.now()
        for i in range(3):
            db.add_person(self.conn, "m%d" % i, "成员", now=now)
        for aid in ("ok0", "ok1", "ok2"):
            for i in range(3):
                self.assertIsNotNone(S.claim_lease(self.conn, aid, "m%d" % i, now=now, ttl=60))
        self.clock.advance(100)                          # 到期但在宽限期内：名额仍满，可借只剩 1 个
        self.run_alerts()
        self.assertEqual(self.rows(alerts.POOL_LOW), [(alerts.POOL_LOW, "pool", 1, 0)])

    def test_just_below_stop_line_no_alert(self):
        db.update_account_usage(self.conn, "ok0", used=9999, quota_limit=10000, overage=0,
                                reset_day=None, read_at=self.clock.now())
        self.run_alerts()
        self.assertEqual(self.rows(), [])

    def test_device_offline(self):
        self.lease_device(renew_ago=7200 + 60)
        self.run_alerts()
        self.assertEqual(len(self.sent), 1)
        self.assertIn("没续租", self.sent[0])
        self.assertEqual(self.rows(), [(alerts.DEVICE_OFFLINE, "dev1", 1, 0)])

    def test_device_just_online_no_alert(self):
        self.lease_device(renew_ago=7200 - 60)
        self.run_alerts()
        self.assertEqual(self.rows(), [])

    def test_revoked_device_not_alerted(self):
        self.lease_device(renew_ago=9000)
        self.conn.execute("UPDATE devices SET revoked=1 WHERE id='dev1'")
        self.run_alerts()
        self.assertEqual(self.rows(), [])

    def test_token_invalid(self):
        db.set_account_status(self.conn, "ok1", "relogin", now=self.clock.now())
        self.run_alerts()
        self.assertEqual(len(self.sent), 1)
        self.assertIn("令牌失效", self.sent[0])
        self.assertEqual(self.rows(), [(alerts.TOKEN_INVALID, "ok1", 1, 0)])

    def test_recon_diff_over_ratio(self):
        recon_rows = [("2023-11-12", "ok0", 1000.0, 600.0, 400.0), ("2023-11-13", "ok0", 1000.0, 900.0, 100.0)]
        for r in recon_rows:                                # 合计差额 500 / 增量 2000 = 25%，不告警
            self.conn.execute("INSERT INTO recon(day, account_id, account_delta, reported_sum, diff) VALUES (?,?,?,?,?)", r)
        self.run_alerts()
        self.assertEqual(self.rows(), [])
        self.conn.execute("INSERT INTO recon(day, account_id, account_delta, reported_sum, diff) VALUES ('2023-11-14','ok0',1000,0,1000)")   # 1500/3000 = 50%
        self.run_alerts()
        self.assertEqual(self.rows(), [(alerts.RECON_DIFF, "ok0", 1, 0)])
        self.assertEqual(len(self.sent), 1)
        self.assertIn("对账差额", self.sent[0])

    def test_recon_older_than_7_days_ignored(self):
        self.conn.execute("INSERT INTO recon(day, account_id, account_delta, reported_sum, diff) VALUES ('2023-11-01','ok0',1000,0,1000)")
        self.run_alerts()
        self.assertEqual(self.rows(), [])


class DedupAndRecoverTest(AlertCase):
    def stop_account(self, used):
        db.update_account_usage(self.conn, "ok0", used=used, quota_limit=10000, overage=0,
                                reset_day=None, read_at=self.clock.now())

    def test_same_day_not_resent(self):
        self.stop_account(10000)
        self.run_alerts()
        self.clock.advance(300)
        self.run_alerts()
        self.clock.advance(300)
        self.run_alerts()
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(len(self.rows(alerts.ACCOUNT_STOP)), 1)

    def test_next_day_sends_again_while_unresolved(self):
        self.stop_account(10000)
        self.run_alerts()
        self.clock.advance(DAY)
        self.run_alerts()
        self.assertEqual(len(self.sent), 2)

    def test_recovered_when_condition_clears(self):
        self.stop_account(10000)
        self.run_alerts()
        self.stop_account(100)
        out = self.run_alerts()
        self.assertEqual(out["resolved"], 1)
        self.assertEqual(self.rows(), [(alerts.ACCOUNT_STOP, "ok0", 1, 1)])
        self.assertEqual(alerts.open_alerts(self.conn), [])

    def test_failed_send_retried_without_duplicate_row(self):
        calls = []

        def flaky(text):
            calls.append(text)
            if len(calls) == 1:
                raise OSError("down")
        self.app.services["alert_sender"] = flaky
        self.stop_account(10000)
        self.run_alerts()
        self.assertEqual(self.rows(), [(alerts.ACCOUNT_STOP, "ok0", 0, 0)])
        self.clock.advance(300)
        self.run_alerts()
        self.assertEqual(self.rows(), [(alerts.ACCOUNT_STOP, "ok0", 1, 0)])
        self.assertEqual(len(calls), 2)

    def test_no_webhook_no_sender_keeps_unsent(self):
        del self.app.services["alert_sender"]
        self.app.cfg.alert_webhook = ""
        self.stop_account(10000)
        self.run_alerts()
        self.assertEqual(self.rows(), [(alerts.ACCOUNT_STOP, "ok0", 0, 0)])


class SecretTest(AlertCase):
    def test_webhook_not_in_messages_logs_or_repr(self):
        buf = io.StringIO()
        h = logging.StreamHandler(buf)
        logging.getLogger("poolsvc").addHandler(h)
        self.addCleanup(logging.getLogger("poolsvc").removeHandler, h)

        def boom(text):
            raise RuntimeError(SECRET_URL)
        self.app.services["alert_sender"] = boom
        db.set_account_status(self.conn, "ok1", "relogin", now=self.clock.now())
        self.run_alerts()
        self.assertNotIn("SECRET-WEBHOOK", buf.getvalue())
        self.assertNotIn("SECRET-WEBHOOK", repr(self.cfg))
        self.app.services["alert_sender"] = self.sent.append
        self.run_alerts()
        self.assertTrue(self.sent)
        self.assertFalse(any("SECRET-WEBHOOK" in m for m in self.sent))

    def test_default_sender_posts_to_configured_url(self):
        calls = []
        orig = notify._post_webhook
        notify._post_webhook = lambda url, text: calls.append((url, text))
        self.addCleanup(setattr, notify, "_post_webhook", orig)
        del self.app.services["alert_sender"]
        self.assertTrue(notify.send(self.app, "hi"))
        self.assertEqual(calls, [(SECRET_URL, "hi")])


class RegisterTest(AlertCase):
    def test_register_adds_jobs_and_alert_job_runs(self):
        runner = jobs_runner.JobRunner(self.app)
        jobs_reports.register(runner)
        self.assertEqual(set(runner.jobs), {"alerts", "monthly_report"})
        db.set_account_status(self.conn, "ok1", "relogin", now=self.clock.now())
        self.clock.advance(301)
        self.assertIn("alerts", runner.run_due())
        self.assertEqual(len(self.sent), 1)


if __name__ == "__main__":
    unittest.main()
