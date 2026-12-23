"""T98 告警修复：差额不含已移出的号、停借和差额只记一次、全池没上报时不发差额、标题数等于行数。"""
import unittest

import _support  # noqa: F401  整进程防护
import test_poolsvc_alerts as A
from poolsvc import alerts, db, notify

DAY = A.DAY
RECON = "INSERT INTO recon(day, account_id, account_delta, reported_sum, diff) VALUES (?,?,?,?,?)"


class T98Case(A.AlertCase):
    def day(self):
        return self.clock.now() // DAY * DAY

    def report_usage(self, account="ok1", credit=5.0, tag="r1"):
        now = self.clock.now()
        self.conn.execute("INSERT INTO usage(report_id, period_start, period_end, person_id, device_id, account_id, credit) "
                          "VALUES (?,?,?,?,?,?,?)", (tag, now - 100, now - 50, "pa", "d1", account, credit))

    def bad_recon(self, account="ok0"):
        from datetime import datetime, timezone
        d = datetime.fromtimestamp(self.clock.now(), timezone.utc).strftime("%Y-%m-%d")
        self.conn.execute(RECON, (d, account, 1000, 0, 1000))

    def green(self):
        return [t for t in self.sent if "已恢复" in t]


class ReconRemovedTest(T98Case):
    def test_removed_account_gives_no_recon_alert(self):
        self.report_usage()
        self.bad_recon("ok0")
        db.wipe_account_token(self.conn, "ok0", now=self.clock.now())
        self.run_alerts()
        self.assertEqual(self.rows(alerts.RECON_DIFF), [])

    def test_existing_open_recon_alert_of_removed_account_closes_silently(self):
        self.report_usage()
        self.bad_recon("ok0")
        self.run_alerts()
        self.assertEqual(self.rows(alerts.RECON_DIFF), [(alerts.RECON_DIFF, "ok0", 1, 0)])
        self.sent.clear()
        db.wipe_account_token(self.conn, "ok0", now=self.clock.now())
        self.run_alerts()
        self.assertEqual(self.rows(alerts.RECON_DIFF), [(alerts.RECON_DIFF, "ok0", 1, 1)])
        self.assertEqual(self.green(), [])


class OpenOnceTest(T98Case):
    def test_recon_diff_not_repeated_next_day(self):
        self.report_usage()
        self.bad_recon()
        self.run_alerts()
        self.clock.advance(DAY)
        self.report_usage(tag="r2")
        self.run_alerts()
        self.assertEqual(self.rows(alerts.RECON_DIFF), [(alerts.RECON_DIFF, "ok0", 1, 0)])
        self.assertEqual(len(self.sent), 1)

    def test_stop_not_repeated_next_day_but_reported_again_after_it_clears(self):
        db.update_account_usage(self.conn, "ok0", used=10000, quota_limit=10000, overage=0, reset_day=None,
                                read_at=self.clock.now(), region="us-east-1")
        self.run_alerts()
        self.clock.advance(DAY)
        db.update_account_usage(self.conn, "ok0", used=10000, quota_limit=10000, overage=0, reset_day=None,
                                read_at=self.clock.now(), region="us-east-1")
        self.run_alerts()
        self.assertEqual(len(self.rows(alerts.ACCOUNT_STOP)), 1)
        self.assertEqual(len(self.sent), 1)
        db.update_account_usage(self.conn, "ok0", used=100, quota_limit=10000, overage=0, reset_day=None,
                                read_at=self.clock.now(), region="us-east-1")
        self.run_alerts()
        db.update_account_usage(self.conn, "ok0", used=10000, quota_limit=10000, overage=0, reset_day=None,
                                read_at=self.clock.now(), region="us-east-1")
        self.run_alerts()
        self.assertEqual([r[3] for r in self.rows(alerts.ACCOUNT_STOP)], [1, 0])

    def test_old_duplicate_open_rows_are_collapsed(self):
        for t in (1, 2, 3):
            self.conn.execute("INSERT INTO alerts(type, target, created_at, sent) VALUES (?,?,?,1)",
                              (alerts.ACCOUNT_STOP, "ok0|us-east-1", self.clock.now() - t * DAY))
            self.conn.execute("INSERT INTO alerts(type, target, created_at, sent) VALUES (?,?,?,1)",
                              (alerts.RECON_DIFF, "ok1", self.clock.now() - t * DAY))
        alerts.collapse_open_duplicates(self.conn)
        for typ in (alerts.ACCOUNT_STOP, alerts.RECON_DIFF):
            self.assertEqual(sorted(r[3] for r in self.rows(typ)), [0, 1, 1])


class NoReportTest(T98Case):
    def test_no_alert_when_pool_reported_nothing_in_7_days(self):
        self.bad_recon()
        self.run_alerts()
        self.assertEqual(self.rows(alerts.RECON_DIFF), [])

    def test_old_report_does_not_count_and_new_report_turns_it_on(self):
        self.bad_recon()
        self.conn.execute("INSERT INTO usage(report_id, period_start, period_end, person_id, device_id, account_id, credit) "
                          "VALUES ('old', 1, 2, 'pa', 'd1', 'ok1', 9)")
        self.run_alerts()
        self.assertEqual(self.rows(alerts.RECON_DIFF), [])
        self.report_usage()
        self.run_alerts()
        self.assertEqual(len(self.rows(alerts.RECON_DIFF)), 1)


class PausedRecoveryTest(T98Case):
    """差额告警因为「全池没上报」而关掉时，恢复卡写「暂停检查」，不写「已恢复」。告警的触发和只发一次不变。"""

    def open_sent_recon_alert(self):
        self.report_usage()
        self.bad_recon()
        self.run_alerts()
        self.assertEqual(self.rows(alerts.RECON_DIFF), [(alerts.RECON_DIFF, "ok0", 1, 0)])
        self.sent.clear()

    def card_text(self):
        card = self.sent[-1].card
        zh = card["header"]["title"]["content"]
        en = card.get("i18n_elements") or card.get("i18n_header") or {}
        return zh + "\n" + str(card) + str(en)

    def test_silent_pool_closes_with_paused_card_not_recovered(self):
        self.open_sent_recon_alert()
        self.conn.execute("DELETE FROM usage")          # 7 天内一条上报都没有了
        self.run_alerts()
        self.assertEqual(self.rows(alerts.RECON_DIFF), [(alerts.RECON_DIFF, "ok0", 1, 1)])
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[-1].card["header"]["title"]["content"], "好号0 暂停检查：机器没上报用量")
        text = self.card_text()
        self.assertIn("暂停检查：机器没上报用量", text)
        self.assertIn("Check paused: devices reported no usage", text)
        self.assertNotIn("已恢复", text)
        self.assertNotIn("Recovered", text)

    def test_real_recovery_still_says_recovered(self):
        self.open_sent_recon_alert()
        self.conn.execute("UPDATE recon SET diff=0")     # 差额真的消了，上报还在
        self.run_alerts()
        self.assertEqual(len(self.sent), 1)
        self.assertIn("已恢复", self.sent[-1].card["header"]["title"]["content"])
        self.assertNotIn("暂停检查", self.card_text())

    def test_other_alert_recovering_in_a_silent_pool_still_says_recovered(self):
        self.open_sent_recon_alert()
        db.update_account_usage(self.conn, "ok1", used=10000, quota_limit=10000, overage=0, reset_day=None,
                                read_at=self.clock.now(), region="us-east-1")
        self.run_alerts()
        self.sent.clear()
        self.conn.execute("DELETE FROM usage")
        db.update_account_usage(self.conn, "ok1", used=100, quota_limit=10000, overage=0, reset_day=None,
                                read_at=self.clock.now(), region="us-east-1")
        self.run_alerts()
        self.assertEqual(self.sent[-1].card["header"]["title"]["content"], "号池 2 项已恢复或暂停检查")
        text = self.card_text()
        self.assertIn("暂停检查：机器没上报用量", text)
        self.assertIn("已恢复", text)


class TitleTest(T98Case):
    def test_title_counts_rows_not_accounts(self):
        for aid in ("ok0", "ok1"):
            db.update_account_usage(self.conn, aid, used=10000, quota_limit=10000, overage=0, reset_day=None,
                                    read_at=self.clock.now(), region="us-east-1")
        db.update_account_usage(self.conn, "ok0", used=10000, quota_limit=10000, overage=0, reset_day=None,
                                read_at=self.clock.now(), region="eu-central-1")
        self.run_alerts()
        card = self.sent[-1].card
        self.assertEqual(len([e for e in notify.walk(card) if e["tag"] == "column_set"]), 3)
        self.assertEqual(card["header"]["title"]["content"], "号池 3 项要处理")
        self.assertEqual(card["header"]["title"]["i18n"]["en_us"], "3 items need attention in the pool")


if __name__ == "__main__":
    unittest.main()
