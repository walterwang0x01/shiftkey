"""告警卡片：颜色、按钮、恢复卡片、没配公网地址不放按钮；告警阈值接口的权限和审计。发送用替身，不真发。"""
import json
import unittest

import _support  # noqa: F401  整进程防护
import test_poolsvc_admin as ADM
import test_poolsvc_alerts as A
from poolsvc import alerts, db, notify

URL = "https://pool.invalid"


class CardCase(A.AlertCase):
    def setUp(self):
        super().setUp()
        self.cfg.public_url = URL

    def card(self, i=-1):
        return self.sent[i].card

    def color(self, i=-1):
        return self.card(i)["header"]["template"]

    def button(self, i=-1):
        return [e for e in self.card(i)["elements"] if e["tag"] == "action"]


class ColorAndButtonTest(CardCase):
    def check(self, color, page, word):
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.color(), color)
        self.assertIn(word, self.sent[0])
        btn = self.button()
        self.assertEqual(btn[0]["actions"][0]["url"], "%s/#/%s" % (URL, page))
        self.assertEqual(btn[0]["actions"][0]["text"]["content"], "打开号池")
        self.assertIn("怎么处理", self.card()["elements"][0]["text"]["content"])

    def test_pool_low_orange(self):
        self.drop_accounts("ok2", "ok3")
        self.run_alerts()
        self.check("orange", "accounts", "池快空")

    def test_account_stopped_red(self):
        db.update_account_usage(self.conn, "ok0", used=10000, quota_limit=10000, overage=0,
                                reset_day=None, read_at=self.clock.now())
        self.run_alerts()
        self.check("red", "accounts", "停借")

    def test_token_invalid_red_with_fix_line(self):
        db.set_account_status(self.conn, "ok1", "relogin", now=self.clock.now())
        self.run_alerts()
        self.check("red", "accounts", "令牌失效")
        self.assertIn("重新登录这个号", self.card()["elements"][0]["text"]["content"])

    def test_device_offline_red(self):
        self.lease_device(renew_ago=9000)
        self.run_alerts()
        self.check("red", "people", "没续租")

    def test_recon_orange(self):
        day = time_day(self.clock.now())
        self.conn.execute("INSERT INTO recon(day, account_id, account_delta, reported_sum, diff) VALUES (?,?,?,?,?)",
                          (day, "ok0", 100, 40, 60))
        self.run_alerts()
        self.check("orange", "reports", "对账差额")

    def test_feishu_red_and_admin_group_orange(self):
        now = self.clock.now()
        self.conn.execute("INSERT INTO alerts(type, target, created_at) VALUES (?,?,?)",
                          (alerts.FEISHU_SYNC_FAILED, "sync", now))
        self.conn.execute("INSERT INTO alerts(type, target, created_at) VALUES (?,?,?)",
                          (alerts.ADMIN_GROUP_SMALL, "admins", now))
        self.run_alerts()
        self.assertEqual(len(self.sent), 2)
        by = {("飞书同步" in s): s.card["header"]["template"] for s in self.sent}
        self.assertEqual(by, {True: "red", False: "orange"})

    def test_no_public_url_no_button(self):
        self.cfg.public_url = ""
        db.set_account_status(self.conn, "ok1", "relogin", now=self.clock.now())
        self.run_alerts()
        self.assertEqual(self.button(), [])

    def test_text_form_and_dedupe_unchanged(self):
        db.set_account_status(self.conn, "ok1", "relogin", now=self.clock.now())
        self.run_alerts()
        self.run_alerts()
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(self.sent[0].startswith("[号池告警] "))
        self.assertNotIn("SECRET-WEBHOOK", json.dumps(self.card(), ensure_ascii=False))


def time_day(now):
    import time
    return time.strftime("%Y-%m-%d", time.gmtime(now))


class RecoveryTest(CardCase):
    def test_recovery_card_green_only_for_sent(self):
        db.set_account_status(self.conn, "ok1", "relogin", now=self.clock.now())
        self.run_alerts()
        self.assertEqual(len(self.sent), 1)
        db.set_account_status(self.conn, "ok1", "available", now=self.clock.now())
        self.run_alerts()
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.color(), "green")
        self.assertIn("已恢复", self.sent[-1])
        self.assertIn("好号1", self.sent[-1])
        self.assertEqual(self.rows("token_invalid"), [("token_invalid", "ok1", 1, 1)])

    def test_no_recovery_card_when_never_sent(self):
        def boom(text):
            raise RuntimeError("down")
        self.app.services["alert_sender"] = boom
        db.set_account_status(self.conn, "ok1", "relogin", now=self.clock.now())
        self.run_alerts()
        self.assertEqual(self.rows("token_invalid")[0][2], 0)
        self.app.services["alert_sender"] = self.sent.append
        db.set_account_status(self.conn, "ok1", "available", now=self.clock.now())
        self.run_alerts()
        self.assertEqual(self.sent, [])

    def test_recovery_send_failure_does_not_break_or_retry(self):
        db.set_account_status(self.conn, "ok1", "relogin", now=self.clock.now())
        self.run_alerts()
        calls = []

        def boom(text):
            calls.append(text)
            raise RuntimeError("down")
        self.app.services["alert_sender"] = boom
        db.set_account_status(self.conn, "ok1", "available", now=self.clock.now())
        res = self.run_alerts()
        self.assertEqual(res["resolved"], 1)
        self.run_alerts()
        self.assertEqual(len(calls), 1)


class MergedCardsTest(CardCase):
    """同一轮同一颜色只发一张卡；只有一条时和以前一样。"""
    def setUp(self):
        super().setUp()
        now = self.clock.now()
        for i in range(4, 8):                                 # 再放 4 个健康号：这几条用例里池不会快空
            db.upsert_account(self.conn, self.key, "ok%d" % i, "好号%d" % i, "T", now=now)
            db.update_account_usage(self.conn, "ok%d" % i, used=100, quota_limit=10000, overage=0,
                                    reset_day=None, read_at=now)

    def relogin(self, *ids):
        for i in ids:
            db.set_account_status(self.conn, i, "relogin", now=self.clock.now())

    def back(self, *ids):
        for i in ids:
            db.set_account_status(self.conn, i, "available", now=self.clock.now())

    def test_two_red_in_one_pass_make_one_card_with_a_line_each(self):
        self.relogin("ok1", "ok2")
        self.run_alerts()
        self.assertEqual(len(self.sent), 1)
        c = self.card()["elements"][0]["text"]["content"].split("\n")
        self.assertEqual((self.color(), len(c)), ("red", 2))
        for line, name in zip(c, ("好号1", "好号2")):
            self.assertIn(name, line)
            self.assertIn("怎么处理", line)
        self.assertEqual(self.button()[0]["actions"][0]["url"], URL + "/#/accounts")
        self.assertEqual(len(self.rows("token_invalid")), 2)
        self.assertEqual({r[2] for r in self.rows("token_invalid")}, {1})

    def test_five_recoveries_make_one_green_card(self):
        self.relogin("ok0", "ok1", "ok2", "ok3")
        self.run_alerts()
        self.back("ok0", "ok1", "ok2", "ok3")
        self.run_alerts()
        greens = [s for s in self.sent if s.card["header"]["template"] == "green"]
        self.assertEqual(len(greens), 1)
        body = greens[0].card["elements"][0]["text"]["content"]
        for name in ("好号0", "好号1", "好号2", "好号3"):
            self.assertIn(name, body)

    def test_red_and_orange_in_one_pass_make_two_cards(self):
        self.relogin("ok1")
        self.drop_accounts("ok2", "ok3", "ok4", "ok5", "ok6", "ok7")           # 池快空（橙）
        self.run_alerts()
        self.assertEqual(sorted(s.card["header"]["template"] for s in self.sent), ["orange", "red"])

    def test_failed_merged_send_keeps_all_rows_unsent_then_resends_one_card(self):
        calls = []

        def flaky(text):
            calls.append(text)
            if len(calls) == 1:
                raise OSError("down")
            self.sent.append(text)
        self.app.services["alert_sender"] = flaky
        self.relogin("ok1", "ok2")
        self.run_alerts()
        self.assertEqual({r[2] for r in self.rows("token_invalid")}, {0})
        self.run_alerts()
        self.assertEqual(({r[2] for r in self.rows("token_invalid")}, len(self.sent), len(self.rows())), ({1}, 1, 2))


class ThresholdApiTest(ADM.AdminCase):
    def test_viewer_can_read_member_and_viewer_cannot_write(self):
        st, js, _ = self.call("view1-d1", "GET", "/api/v1/admin/config")
        self.assertEqual(st, 200)
        keys = {i["key"] for i in js["items"]}
        self.assertTrue({"alert_pool_low_threshold", "alert_offline_secs", "alert_recon_ratio"} <= keys)
        for dev in ("view1-d1", "u1-d1"):
            st, _, _ = self.call(dev, "PUT", "/api/v1/admin/config", {"changes": {"alert_pool_low_threshold": 5}})
            self.assertEqual(st, 403)

    def test_admin_change_is_audited(self):
        st, js, _ = self.call("adm1-d1", "PUT", "/api/v1/admin/config",
                              {"changes": {"alert_pool_low_threshold": 5, "alert_offline_secs": 3600,
                                           "alert_recon_ratio": 0.5}})
        self.assertEqual(st, 200, js)
        self.assertEqual({r["key"] for r in js["changed"]},
                         {"alert_pool_low_threshold", "alert_offline_secs", "alert_recon_ratio"})
        self.assertEqual({r[2] for r in self.audits("config_update")},
                         {"alert_pool_low_threshold", "alert_offline_secs", "alert_recon_ratio"})
        st, js, _ = self.call("adm1-d1", "GET", "/api/v1/admin/config")
        vals = {i["key"]: i["value"] for i in js["items"]}
        self.assertEqual((vals["alert_pool_low_threshold"], vals["alert_offline_secs"]), (5, 3600))


if __name__ == "__main__":
    unittest.main()
