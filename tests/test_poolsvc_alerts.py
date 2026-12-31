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
            db.update_account_usage(self.conn, "ok%d" % i, used=100, quota_limit=10000, overage=0,
                                    reset_day=None, read_at=now)       # 有读数才算可借（告警口径）

    def drop_accounts(self, *ids):
        for i in ids:
            self.conn.execute("DELETE FROM account_slots WHERE account_id=?", (i,))
            self.conn.execute("DELETE FROM accounts WHERE id=?", (i,))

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
        self.drop_accounts('ok2', 'ok3')   # 剩 2 个 < 3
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
        fs._resolve(self.conn, fs.ALERT_FEISHU_FAILED, now=self.clock.now())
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

    def test_just_below_lending_line_no_alert(self):
        db.update_account_usage(self.conn, "ok0", used=9499, quota_limit=10000, overage=0,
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
        self.conn.execute("INSERT INTO usage(report_id, period_start, period_end, person_id, device_id, account_id, credit) "
                          "VALUES ('u1', ?, ?, 'pa', 'd1', 'ok1', 5)", (self.clock.now() - 100, self.clock.now() - 50))   # 池里有上报才算差额
        self.run_alerts()
        self.assertEqual(self.rows(), [(alerts.RECON_DIFF, "ok0", 1, 0)])
        self.assertEqual(len(self.sent), 1)
        self.assertIn("对账差额", self.sent[0])

    def test_recon_older_than_7_days_ignored(self):
        self.conn.execute("INSERT INTO recon(day, account_id, account_delta, reported_sum, diff) VALUES ('2023-11-01','ok0',1000,0,1000)")
        self.run_alerts()
        self.assertEqual(self.rows(), [])


class StopKeyMigrationTest(AlertCase):
    """停借告警的对象从「号 id」改成「号 id|区域」：部署后老的未处理行接着用，不重发卡、不发恢复卡。"""

    def stop(self, region, used=10000):
        db.update_account_usage(self.conn, "ok0", used=used, quota_limit=10000, overage=0,
                                reset_day=None, read_at=self.clock.now(), region=region)

    def old_row(self, sent=1):
        self.conn.execute("INSERT INTO alerts(type, target, created_at, sent) VALUES (?,?,?,?)",
                          (alerts.ACCOUNT_STOP, "ok0", self.clock.now(), sent))

    def test_old_key_row_is_renamed_not_resent(self):
        self.old_row()
        self.stop("us-east-1")
        out = self.run_alerts()
        self.assertEqual(self.sent, [])
        self.assertEqual(out["new"], 0)
        self.assertEqual(self.rows(alerts.ACCOUNT_STOP), [(alerts.ACCOUNT_STOP, "ok0|us-east-1", 1, 0)])
        self.run_alerts()
        self.assertEqual(self.sent, [])

    def test_two_stopped_regions_share_the_old_row_and_stay_silent(self):
        self.old_row()
        self.stop("us-east-1")
        self.stop("eu-central-1")
        self.run_alerts()
        self.assertEqual(self.sent, [])
        self.assertEqual(sorted(r[1] for r in self.rows(alerts.ACCOUNT_STOP)), ["ok0|eu-central-1", "ok0|us-east-1"])
        self.assertTrue(all(r[3] == 0 for r in self.rows(alerts.ACCOUNT_STOP)))

    def test_no_old_row_still_sends_new_card(self):
        self.stop("us-east-1")
        self.run_alerts()
        self.assertEqual(len(self.sent), 1)

    def test_recovery_after_rename_is_a_normal_recovery(self):
        self.old_row()
        self.stop("us-east-1")
        self.run_alerts()
        self.stop("us-east-1", used=100)
        out = self.run_alerts()
        self.assertEqual(out["resolved"], 1)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("已恢复", self.sent[0])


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

    def test_next_day_does_not_send_again_while_unresolved(self):
        self.stop_account(10000)
        self.run_alerts()
        self.clock.advance(DAY)
        self.run_alerts()
        self.assertEqual(len(self.sent), 1)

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

    def test_row_inserted_by_another_thread_between_the_loops_does_not_break_the_round(self):
        """别处（login_locked）在「标已处理」之后、「发送」之前插入一行：这一轮不能 KeyError 中断。"""
        conn, now = self.conn, self.clock.now()

        class Racy:
            def __getattr__(self, name):
                return getattr(conn, name)

            def execute(self, sql, *a):
                if "sent=0 AND handled=0" in sql:
                    conn.execute("INSERT INTO alerts(type, target, created_at) VALUES ('login_locked', 'x', ?)", (now,))
                return conn.execute(sql, *a)
        self.stop_account(10000)
        try:
            out = alerts.check_alerts(Racy(), self.app, now)
        except KeyError as e:
            self.fail("告警任务这一轮被中断：KeyError %s" % e)
        self.assertEqual(out["sent"], 1)                                     # 本轮正常告警照发
        self.assertEqual(self.rows("login_locked"), [("login_locked", "x", 0, 0)])   # 外部那行没丢，等下一轮

    def test_no_webhook_no_sender_keeps_unsent(self):
        del self.app.services["alert_sender"]
        self.app.cfg.alert_webhook = ""
        self.stop_account(10000)
        self.run_alerts()
        self.assertEqual(self.rows(), [(alerts.ACCOUNT_STOP, "ok0", 0, 0)])


class OpenOnceTest(AlertCase):
    """device_offline 和 pool_low：还有未处理的一条就不再记、不再发；其他类型照旧每天一条。"""

    def test_device_offline_not_repeated_next_day(self):
        self.lease_device(renew_ago=7200 + 60)
        self.run_alerts()
        self.clock.advance(DAY)
        self.conn.execute("UPDATE devices SET last_renew_at=? WHERE id='dev1'", (self.clock.now() - 9000,))
        self.run_alerts()
        self.assertEqual(self.rows(alerts.DEVICE_OFFLINE), [(alerts.DEVICE_OFFLINE, "dev1", 1, 0)])
        self.assertEqual(len(self.sent), 1)

    def test_device_offline_new_episode_after_recovery(self):
        self.lease_device(renew_ago=9000)
        self.run_alerts()
        self.conn.execute("UPDATE devices SET last_renew_at=?", (self.clock.now(),))
        self.run_alerts()                                    # 恢复：标已处理
        self.clock.advance(9000)
        self.run_alerts()                                    # 再掉线：新的一次
        self.assertEqual(self.rows(alerts.DEVICE_OFFLINE),
                         [(alerts.DEVICE_OFFLINE, "dev1", 1, 1), (alerts.DEVICE_OFFLINE, "dev1", 1, 0)])
        self.assertEqual(len(self.sent), 3)                  # 掉线、恢复卡片、再掉线
        self.assertIn("已恢复", self.sent[1])

    def test_pool_low_not_repeated_next_day(self):
        self.drop_accounts('ok2', 'ok3')
        self.run_alerts()
        self.clock.advance(DAY)
        self.run_alerts()
        self.assertEqual(len(self.rows(alerts.POOL_LOW)), 1)
        self.assertEqual(len(self.sent), 1)

    def test_unsent_open_one_still_retried_not_duplicated(self):
        calls = []

        def flaky(text):
            calls.append(text)
            if len(calls) == 1:
                raise OSError("down")
        self.app.services["alert_sender"] = flaky
        self.drop_accounts('ok2', 'ok3')
        self.run_alerts()
        self.clock.advance(DAY)
        self.run_alerts()
        self.assertEqual(self.rows(alerts.POOL_LOW), [(alerts.POOL_LOW, "pool", 1, 0)])

    def test_other_types_still_once_per_day(self):
        db.set_account_status(self.conn, "ok1", "relogin", now=self.clock.now())
        self.run_alerts()
        self.clock.advance(DAY)
        self.run_alerts()
        self.assertEqual(len(self.rows(alerts.TOKEN_INVALID)), 2)


class CollapseDuplicatesTest(AlertCase):
    def add(self, typ, target, handled=0):
        self.conn.execute("INSERT INTO alerts(type,target,created_at,sent,handled) VALUES (?,?,?,1,?)",
                          (typ, target, self.clock.now(), handled))

    def test_keeps_latest_open_marks_rest_handled(self):
        for _ in range(3):
            self.add(alerts.DEVICE_OFFLINE, "dev1")
        self.add(alerts.DEVICE_OFFLINE, "dev2")
        self.add(alerts.POOL_LOW, "pool")
        self.add(alerts.POOL_LOW, "pool")
        self.assertEqual(alerts.collapse_open_duplicates(self.conn), 3)
        ids = self.conn.execute("SELECT id, handled FROM alerts ORDER BY id").fetchall()
        self.assertEqual([h for _, h in ids], [1, 1, 0, 0, 1, 0])
        self.assertEqual(len(ids), 6)                        # 不删行

    def test_nothing_to_collapse_and_other_types_untouched(self):
        self.add(alerts.TOKEN_INVALID, "ok0")
        self.add(alerts.TOKEN_INVALID, "ok0")
        self.add(alerts.DEVICE_OFFLINE, "dev1", handled=1)
        self.add(alerts.DEVICE_OFFLINE, "dev1", handled=1)
        self.assertEqual(alerts.collapse_open_duplicates(self.conn), 0)
        self.assertEqual(self.conn.execute("SELECT SUM(handled) FROM alerts").fetchone()[0], 2)

    def test_check_alerts_collapses_before_running(self):
        self.lease_device(renew_ago=9000)
        self.add(alerts.DEVICE_OFFLINE, "dev1")
        self.add(alerts.DEVICE_OFFLINE, "dev1")
        self.run_alerts()
        self.assertEqual([r[3] for r in self.rows(alerts.DEVICE_OFFLINE)], [1, 0])


class OfflineTextTest(AlertCase):
    def test_lease_still_valid_shows_beijing_expiry(self):
        self.lease_device(renew_ago=9000)                    # ttl 3 天，没过期
        self.run_alerts()
        exp = self.conn.execute("SELECT MAX(expires_at) FROM leases").fetchone()[0]
        hhmm = time.strftime("%H:%M", time.gmtime(exp + 8 * 3600))
        self.assertIn("设备 本机 已 150 分钟没续租，持有的租约 %s（北京时间）到期" % hhmm, self.sent[0])

    def test_lease_expired_past_grace_says_slot_returned(self):
        self.lease_device(renew_ago=9000)
        self.conn.execute("UPDATE leases SET expires_at=?", (self.clock.now() - 1801,))
        self.run_alerts()
        self.assertIn("设备 本机 已 150 分钟没续租，租约已过期，名额已放回", self.sent[0])

    def test_expired_but_inside_grace_still_holds(self):
        self.lease_device(renew_ago=9000)
        self.conn.execute("UPDATE leases SET expires_at=?", (self.clock.now() - 1799,))
        self.run_alerts()
        self.assertIn("北京时间）到期", self.sent[0])

    def test_no_name_uses_id(self):
        self.lease_device(renew_ago=9000)
        self.conn.execute("UPDATE devices SET name=''")
        self.run_alerts()
        self.assertIn("设备 dev1 已", self.sent[0])


class UnknownReadingTest(AlertCase):
    def test_unknown_account_not_counted_and_text_has_unknown(self):
        self.drop_accounts('ok2', 'ok3')
        self.conn.execute("DELETE FROM account_slots WHERE account_id='ok1'")      # ok1 读数未知
        self.run_alerts()
        self.assertIn("池快空：可借的号只剩 1 个（阈值 3），另有 1 个号读数未知", self.sent[0])

    def test_no_unknown_suffix_when_all_known(self):
        self.drop_accounts('ok2', 'ok3')
        self.run_alerts()
        self.assertIn("池快空：可借的号只剩 2 个（阈值 3）", self.sent[0])
        self.assertNotIn("读数未知", self.sent[0])

    def test_all_unknown_counts_zero(self):
        self.conn.execute("DELETE FROM account_slots")
        self.run_alerts()
        self.assertEqual(len(self.sent), 1)
        self.assertIn("只剩 0 个（阈值 3），另有 4 个号读数未知", self.sent[0])

    def test_one_region_with_reading_is_known(self):
        self.drop_accounts('ok2', 'ok3')
        db.update_account_usage(self.conn, "ok1", used=5, quota_limit=10000, overage=0, reset_day=None,
                                read_at=self.clock.now(), region="us-east-1")
        self.assertEqual(alerts.alert_pool_counts(self.conn, self.cfg, self.clock.now()), (2, 0))

    def test_old_counters_unchanged_for_other_callers(self):
        self.conn.execute("DELETE FROM account_slots WHERE account_id='ok1'")
        self.assertEqual(alerts.borrowable_count(self.conn, self.cfg, self.clock.now()), 4)
        self.assertEqual(alerts.pool_counts(self.conn, self.cfg, self.clock.now())["available"], 4)


class CrossRegionCountsTest(AlertCase):
    """总览「可借号/停借号」和池快空告警：一个号只要有一个区域的槽可借，就算可借。"""

    def two_region(self, aid, eu_used, us_used):
        now = self.clock.now()
        for region, used in (("eu-central-1", eu_used), ("us-east-1", us_used)):
            db.update_account_usage(self.conn, aid, used=used, quota_limit=10000, overage=0, reset_day=None,
                                    read_at=now, region=region)

    def test_one_region_at_stop_line_other_has_room_counts_as_available(self):
        self.drop_accounts("ok1", "ok2", "ok3")
        self.two_region("ok0", eu_used=10000, us_used=100)
        c = alerts.pool_counts(self.conn, self.cfg, self.clock.now())
        self.assertEqual((c["available"], c["stopped"]), (1, 0))
        self.assertEqual(alerts.alert_pool_counts(self.conn, self.cfg, self.clock.now()), (1, 0))

    def test_all_regions_at_stop_line_counts_as_stopped(self):
        self.drop_accounts("ok1", "ok2", "ok3")
        self.two_region("ok0", eu_used=10000, us_used=10000)
        c = alerts.pool_counts(self.conn, self.cfg, self.clock.now())
        self.assertEqual((c["available"], c["stopped"]), (0, 1))
        self.assertEqual(alerts.alert_pool_counts(self.conn, self.cfg, self.clock.now()), (0, 0))

    def test_single_region_unchanged(self):
        self.drop_accounts("ok2", "ok3")
        db.update_account_usage(self.conn, "ok1", used=10000, quota_limit=10000, overage=0, reset_day=None,
                                read_at=self.clock.now(), region="us-east-1")
        c = alerts.pool_counts(self.conn, self.cfg, self.clock.now())
        self.assertEqual((c["available"], c["stopped"]), (1, 1))
        self.assertEqual(alerts.alert_pool_counts(self.conn, self.cfg, self.clock.now()), (1, 0))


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


class TokenInvalidCooldownTest(AlertCase):
    def test_recently_recovered_token_invalid_stays_quiet_for_six_hours(self):
        # 跨 UTC 日界：这里不会被“同一天最多一条”的既有规则掩盖。
        now = 2 * DAY + 23 * 3600
        self.conn.execute("INSERT INTO alerts(type, target, created_at, sent, handled, handled_at) VALUES (?,?,?,?,?,?)",
                          (alerts.TOKEN_INVALID, "ok0", now, 1, 1, now))
        self.assertFalse(alerts.open_alert(self.conn, alerts.TOKEN_INVALID, "ok0", now + 2 * 3600, dedup="day"))
        self.assertTrue(alerts.open_alert(self.conn, alerts.TOKEN_INVALID, "ok0", now + 6 * 3600 + 1, dedup="day"))

    def test_after_recovery_bypasses_six_hour_quiet(self):
        # 设备令牌模式冷却期内的标记不会再自动恢复：调用方传 after_recovery=True，恢复后 6 小时内也照开告警
        now = 2 * DAY + 23 * 3600
        self.conn.execute("INSERT INTO alerts(type, target, created_at, sent, handled, handled_at) VALUES (?,?,?,?,?,?)",
                          (alerts.TOKEN_INVALID, "ok0", now, 1, 1, now))
        self.assertTrue(alerts.open_alert(self.conn, alerts.TOKEN_INVALID, "ok0", now + 2 * 3600, dedup="hour",
                                          after_recovery=True))
        # 其余去重规则不变：同一小时内还有未处理的一条就不再开
        self.assertFalse(alerts.open_alert(self.conn, alerts.TOKEN_INVALID, "ok0", now + 2 * 3600 + 60, dedup="hour",
                                           after_recovery=True))

    def test_other_day_dedup_rules_are_unchanged(self):
        now = self.clock.now()
        self.assertTrue(alerts.open_alert(self.conn, alerts.POOL_LOW, "pool", now, dedup="open"))
        self.clock.advance(DAY)
        self.assertFalse(alerts.open_alert(self.conn, alerts.POOL_LOW, "pool", self.clock.now(), dedup="open"))
        self.assertTrue(alerts.open_alert(self.conn, alerts.ACCOUNT_STOP, "ok0", self.clock.now(), dedup="day"))
        self.assertFalse(alerts.open_alert(self.conn, alerts.ACCOUNT_STOP, "ok0", self.clock.now(), dedup="day"))


class AccountStopReloginTest(AlertCase):
    def test_stop_alert_stays_open_while_account_needs_relogin(self):
        now = self.clock.now()
        db.update_account_usage(self.conn, "ok0", used=10000, quota_limit=10000, overage=0,
                                reset_day=None, read_at=now)
        self.run_alerts()
        db.set_account_status(self.conn, "ok0", "relogin", now=now + 1)
        out = self.run_alerts()
        self.assertEqual(out["resolved"], 0)
        self.assertEqual(self.rows(alerts.ACCOUNT_STOP), [(alerts.ACCOUNT_STOP, "ok0", 1, 0)])

    def test_stop_alert_recovers_after_relogin_account_is_available_below_line(self):
        now = self.clock.now()
        db.update_account_usage(self.conn, "ok0", used=10000, quota_limit=10000, overage=0,
                                reset_day=None, read_at=now)
        self.run_alerts()
        db.set_account_status(self.conn, "ok0", "relogin", now=now + 1)
        self.run_alerts()
        db.set_account_status(self.conn, "ok0", "available", now=now + 2)
        db.update_account_usage(self.conn, "ok0", used=100, quota_limit=10000, overage=0,
                                reset_day=None, read_at=now + 2)
        out = self.run_alerts()
        self.assertGreaterEqual(out["resolved"], 1)
        self.assertEqual(self.rows(alerts.ACCOUNT_STOP), [(alerts.ACCOUNT_STOP, "ok0", 1, 1)])


if __name__ == "__main__":
    unittest.main()
