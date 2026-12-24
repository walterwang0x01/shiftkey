"""号被移出或删除：它的未处理告警静默收尾，不发恢复卡；恢复卡同一对象只出一行；号到线停借的告警带区域。"""
import unittest

import _support  # noqa: F401  整进程防护
import test_poolsvc_alerts as A
from poolsvc import alerts, db

DAY = A.DAY


class RemovedAccountTest(A.AlertCase):
    def stop_account(self, aid, alias, region="us-east-1", used=10000):
        db.upsert_account(self.conn, self.key, aid, alias, "T", now=self.clock.now())
        db.update_account_usage(self.conn, aid, used=used, quota_limit=10000, overage=0, reset_day=None,
                                read_at=self.clock.now(), region=region)

    def remove(self, aid):
        db.wipe_account_token(self.conn, aid, now=self.clock.now())

    def green_cards(self):
        return [t for t in self.sent if "已恢复" in t]

    def test_removed_account_alerts_close_without_recovery_card(self):
        self.stop_account("s1", "alpha-one")
        self.run_alerts()
        self.assertEqual(len(self.rows(alerts.ACCOUNT_STOP)), 1)
        self.sent.clear()
        self.remove("s1")
        self.run_alerts()
        self.assertEqual(self.green_cards(), [])
        self.assertEqual([r[3] for r in self.rows(alerts.ACCOUNT_STOP)], [1])

    def test_deleted_account_alerts_close_without_recovery_card_across_days(self):
        self.stop_account("s1", "alpha-one")
        self.stop_account("s2", "beta-two")
        self.run_alerts()
        for aid in ("s1", "s2"):                # 老的每天一行的重复行
            for d in (1, 2):
                self.conn.execute("INSERT INTO alerts(type, target, created_at) VALUES (?,?,?)",
                                  (alerts.ACCOUNT_STOP, aid + "|us-east-1", self.clock.now() - d * DAY))
        self.assertEqual(len(self.rows(alerts.ACCOUNT_STOP)), 6)
        self.sent.clear()
        self.drop_accounts("s1", "s2")          # 直接删掉号，告警行还留着
        self.run_alerts()
        self.assertEqual(self.green_cards(), [])
        self.assertEqual({r[3] for r in self.rows(alerts.ACCOUNT_STOP)}, {1})

    def test_close_account_alerts_writes_one_audit_row(self):
        self.stop_account("s1", "alpha-one")
        self.run_alerts()
        self.conn.execute("INSERT INTO alerts(type, target, created_at) VALUES (?,?,?)",
                          (alerts.ACCOUNT_STOP, "s1|us-east-1", self.clock.now() - DAY))      # 老的重复行
        n = alerts.close_account_alerts(self.conn, "s1", self.clock.now(), "pa")
        self.assertEqual(n, 2)
        rows = self.conn.execute("SELECT actor, action, target FROM audit WHERE action='alerts_close'").fetchall()
        self.assertEqual(rows, [("pa", "alerts_close", "s1")])
        self.assertEqual(alerts.close_account_alerts(self.conn, "s1", self.clock.now(), "pa"), 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM audit WHERE action='alerts_close'").fetchone()[0], 1)

    def test_real_recovery_of_a_live_account_still_sends_green_card_with_region(self):
        self.stop_account("s1", "alpha-one")
        self.run_alerts()
        db.update_account_usage(self.conn, "s1", used=10, quota_limit=10000, overage=0, reset_day=None,
                                read_at=self.clock.now(), region="us-east-1")
        self.sent.clear()
        self.run_alerts()
        self.assertEqual(len(self.green_cards()), 1)
        self.assertIn("号 alpha-one（us-east-1）", self.green_cards()[0])

    def test_recovery_card_lists_each_object_once(self):
        self.stop_account("s1", "alpha-one")
        for _ in range(3):
            self.run_alerts()
            self.clock.advance(DAY)
        db.update_account_usage(self.conn, "s1", used=10, quota_limit=10000, overage=0, reset_day=None,
                                read_at=self.clock.now(), region="us-east-1")
        self.sent.clear()
        self.run_alerts()
        self.assertEqual(len(self.green_cards()), 1)
        self.assertEqual(self.green_cards()[0].count("alpha-one"), 1)
        self.assertNotIn("项已恢复", self.green_cards()[0])           # 只有一个对象，不写「N 项」


class StopRegionTest(A.AlertCase):
    def test_two_regions_stop_as_two_alerts_with_region_in_text_and_recovery(self):
        now = self.clock.now()
        db.upsert_account(self.conn, self.key, "s1", "alpha-one", "T", now=now)
        for region in ("us-east-1", "eu-central-1"):
            db.update_account_usage(self.conn, "s1", used=10000, quota_limit=10000, overage=0, reset_day=None,
                                    read_at=now, region=region)
        self.run_alerts()
        self.assertEqual(sorted(r[1] for r in self.rows(alerts.ACCOUNT_STOP)), ["s1|eu-central-1", "s1|us-east-1"])
        self.assertTrue(any("us-east-1" in t and "eu-central-1" in t for t in self.sent))
        for region in ("us-east-1", "eu-central-1"):
            db.update_account_usage(self.conn, "s1", used=1, quota_limit=10000, overage=0, reset_day=None,
                                    read_at=now + 1, region=region)
        self.sent.clear()
        self.run_alerts()
        card = [t for t in self.sent if "已恢复" in t]
        self.assertEqual(len(card), 1)
        self.assertIn("号 alpha-one（us-east-1）", card[0])
        self.assertIn("号 alpha-one（eu-central-1）", card[0])

    def test_old_style_row_replaced_by_region_row_is_not_a_recovery(self):
        now = self.clock.now()
        db.upsert_account(self.conn, self.key, "s1", "alpha-one", "T", now=now)
        db.update_account_usage(self.conn, "s1", used=10000, quota_limit=10000, overage=0, reset_day=None,
                                read_at=now, region="us-east-1")
        self.conn.execute("INSERT INTO alerts(type, target, created_at, sent) VALUES (?,?,?,1)",
                          (alerts.ACCOUNT_STOP, "s1", now - 60))        # 升级前的老写法：目标只有号 id
        self.run_alerts()
        self.assertFalse(any("已恢复" in t for t in self.sent))
        self.assertEqual(self.sent, [])         # 老行改成新键接着用：不发新卡
        self.assertEqual([(r[1], r[3]) for r in self.rows(alerts.ACCOUNT_STOP)], [("s1|us-east-1", 0)])


class CollapseScopeTest(A.AlertCase):
    def test_collapse_only_covers_open_once_types_so_daily_token_rows_stay_separate(self):
        for d in range(3):
            self.conn.execute("INSERT INTO alerts(type, target, created_at) VALUES (?,?,?)",
                              (alerts.TOKEN_INVALID, "s1", 1000 + d * DAY))
        self.assertEqual(alerts.collapse_open_duplicates(self.conn), 0)
        self.assertEqual(len(self.rows(alerts.TOKEN_INVALID)), 3)


class RemoveRouteTest(A.AlertCase):
    """移出、彻底删除两个接口当场关掉这个号的告警，审计各记一条 alerts_close，下一轮不发恢复卡。"""

    def req(self, aid, body=None):
        from types import SimpleNamespace
        return SimpleNamespace(conn=self.conn, params={"account_id": aid}, now=self.clock.now(),
                               identity=SimpleNamespace(person_id="pa"), json=lambda: body or {},
                               body=b"{}" if body else b"")

    def test_remove_then_delete_close_alerts_and_stay_silent(self):
        from poolsvc import routes_accounts
        now = self.clock.now()
        db.upsert_account(self.conn, self.key, "s1", "alpha-one", "T", now=now)
        db.update_account_usage(self.conn, "s1", used=10000, quota_limit=10000, overage=0, reset_day=None,
                                read_at=now, region="us-east-1")
        self.run_alerts()
        self.sent.clear()
        routes_accounts.remove(self.req("s1"))
        self.assertEqual([r[3] for r in self.rows(alerts.ACCOUNT_STOP)], [1])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM audit WHERE action='alerts_close'").fetchone()[0], 1)
        self.run_alerts()
        routes_accounts.delete(self.req("s1", {"alias": "alpha-one"}))
        self.run_alerts()
        self.assertEqual([t for t in self.sent if "已恢复" in t], [])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM audit WHERE action='alerts_close'").fetchone()[0], 1)


class RevokedDeviceTest(A.AlertCase):
    def green_cards(self):
        return [t for t in self.sent if "已恢复" in t]

    def offline(self, did="dev1", renew_ago=3 * 3600):
        self.lease_device(did, "ok0", renew_ago=renew_ago)
        self.run_alerts()
        self.assertEqual(len(self.rows(alerts.DEVICE_OFFLINE)), 1)
        self.sent.clear()

    def test_revoked_device_closes_offline_alert_without_recovery_card_and_audits_once(self):
        self.offline()
        self.conn.execute("UPDATE devices SET revoked=1, revoked_at=? WHERE id='dev1'", (self.clock.now(),))
        self.run_alerts()
        self.run_alerts()
        self.assertEqual(self.green_cards(), [])
        self.assertEqual([r[3] for r in self.rows(alerts.DEVICE_OFFLINE)], [1])
        self.assertEqual(self.conn.execute("SELECT actor, target FROM audit WHERE action='alerts_close'").fetchall(),
                         [("system", "dev1")])

    def test_deleted_device_and_install_failed_alert_close_silently_too(self):
        self.offline()
        now = self.clock.now()
        self.conn.execute("UPDATE devices SET install_fail_count=9, install_fail_at=?, install_fail_reason='x' "
                          "WHERE id='dev1'", (now,))
        self.run_alerts()
        self.assertEqual(len(self.rows(alerts.DEVICE_INSTALL_FAILED)), 1)
        self.sent.clear()
        self.conn.execute("UPDATE devices SET deleted_at=?, revoked=1 WHERE id='dev1'", (now,))
        self.run_alerts()
        self.assertEqual(self.green_cards(), [])
        self.assertEqual({r[3] for r in self.rows()}, {1})

    def test_online_again_still_sends_recovery_card(self):
        self.offline()
        self.conn.execute("UPDATE devices SET last_renew_at=? WHERE id='dev1'", (self.clock.now(),))
        self.run_alerts()
        self.assertEqual(len(self.green_cards()), 1)

    def test_same_name_devices_are_told_apart_in_recovery_card(self):
        self.offline("dev-aaaa1111")
        db.add_device(self.conn, "dev-bbbb2222", "pa", "tok-b", now=self.clock.now(), name="本机")
        self.conn.execute("UPDATE devices SET last_renew_at=? WHERE id='dev-aaaa1111'", (self.clock.now(),))
        self.run_alerts()
        card = self.green_cards()[0]
        self.assertIn("本机（编号 1111）", card)


if __name__ == "__main__":
    unittest.main()
