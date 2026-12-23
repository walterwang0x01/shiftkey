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
        return [e for e in notify.walk(self.card(i)) if e["tag"] == "button"]

    def md(self, i=-1):
        """卡片里所有 markdown 文字（中文），一条一项。"""
        return [e["content"] for e in notify.walk(self.card(i)) if e["tag"] == "markdown"]

    def title(self, i=-1):
        return self.card(i)["header"]["title"]["content"]


class ColorAndButtonTest(CardCase):
    def check(self, color, page, word, button="去账号页"):
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.color(), color)
        self.assertIn(word, self.sent[0])
        btn = self.button()
        self.assertEqual(btn[0]["behaviors"][0]["default_url"], "%s/#/%s" % (URL, page))
        self.assertEqual(btn[0]["text"]["content"], button)
        self.assertIn("怎么处理", "\n".join(self.md()))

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
        self.assertIn("重新登录这个号", "\n".join(self.md()))

    def test_device_offline_red(self):
        self.lease_device(renew_ago=9000)
        self.run_alerts()
        self.check("red", "people", "没续租", "去人员和设备页")

    def test_recon_orange(self):
        day = time_day(self.clock.now())
        self.conn.execute("INSERT INTO recon(day, account_id, account_delta, reported_sum, diff) VALUES (?,?,?,?,?)",
                          (day, "ok0", 100, 40, 60))
        self.conn.execute("INSERT INTO usage(report_id, period_start, period_end, person_id, device_id, account_id, credit) "
                          "VALUES ('u1', ?, ?, 'pa', 'd1', 'ok1', 5)", (self.clock.now() - 100, self.clock.now() - 50))
        self.run_alerts()
        self.check("orange", "reports", "对账差额", "去报告页")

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
        rows = [e for e in notify.walk(self.card()) if e["tag"] == "column_set"]
        self.assertEqual((self.color(), len(rows)), ("red", 2))
        for r, name in zip(rows, ("好号1", "好号2")):
            self.assertIn(name, r["columns"][0]["elements"][0]["content"])
        self.assertEqual(sum("怎么处理" in m for m in self.md()), 1)      # 办法只写一次
        self.assertEqual(self.title(), "号池 2 项要处理")
        self.assertEqual(self.button()[0]["behaviors"][0]["default_url"], URL + "/#/accounts")
        self.assertEqual(len(self.rows("token_invalid")), 2)
        self.assertEqual({r[2] for r in self.rows("token_invalid")}, {1})

    def test_five_recoveries_make_one_green_card(self):
        self.relogin("ok0", "ok1", "ok2", "ok3")
        self.run_alerts()
        self.back("ok0", "ok1", "ok2", "ok3")
        self.run_alerts()
        greens = [s for s in self.sent if s.card["header"]["template"] == "green"]
        self.assertEqual(len(greens), 1)
        body = "\n".join(e["content"] for e in notify.walk(greens[0].card) if e["tag"] == "markdown")
        for name in ("好号0", "好号1", "好号2", "好号3"):
            self.assertIn(name, body)
        rows = [e for e in notify.walk(greens[0].card) if e["tag"] == "column_set"]
        self.assertEqual(len(rows), 4)                                    # 每个对象一行
        self.assertEqual(greens[0].card["header"]["title"]["content"], "号池 4 项已恢复")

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


class NewCardFormatTest(CardCase):
    """卡片 2.0 新格式：标题说事、数字带千分位、区域写中文名、办法合并、备注写时间、中英文两套。"""

    def stop(self, aid, region, used):
        db.update_account_usage(self.conn, aid, used=used, quota_limit=10000, overage=0,
                                reset_day=None, read_at=self.clock.now(), region=region)

    def test_title_says_what_happened_and_rows_use_region_names_and_formatted_numbers(self):
        self.stop("ok0", "us-east-1", 15110.85)
        self.stop("ok0", "eu-central-1", 10000)
        self.run_alerts()
        c = self.card()
        self.assertEqual(c["schema"], "2.0")
        self.assertEqual(self.title(), "好号0 两个区都停借了")
        self.assertEqual(c["header"]["title"]["i18n"]["en_us"], "好号0: both regions stopped")
        rows = [e for e in notify.walk(c) if e["tag"] == "column_set"]
        cells = [[col["elements"][0]["content"] for col in r["columns"]] for r in rows]
        flat = json.dumps(cells, ensure_ascii=False)
        self.assertIn("美国", flat)
        self.assertIn("欧洲", flat)
        self.assertNotIn("15110.85", flat)
        self.assertIn("15,110.9 / 10,000", flat)
        self.assertIn("超 51%", flat)
        self.assertIn("10,000 / 10,000", flat)
        self.assertEqual(sum("怎么处理" in m for m in self.md()), 1)

    def test_note_has_beijing_time_and_english_text_is_present(self):
        self.stop("ok0", "us-east-1", 10000)
        self.run_alerts()
        notes = [e for e in notify.walk(self.card()) if e["tag"] == "markdown" and e.get("text_size") == "notation"]
        self.assertEqual(len(notes), 1)
        self.assertIn("北京时间", notes[0]["content"])
        self.assertIn("Beijing time", notes[0]["i18n_content"]["en_us"])
        self.assertEqual(self.button()[0]["text"]["i18n_content"]["en_us"], "Go to Accounts")

    def test_quota_forecast_card_has_three_columns_and_a_sentence(self):
        fc = {"will_run_out": True, "enough_data": True, "used_so_far": 38705.8, "daily_avg": 1791.09,
              "predicted_month_total": 55523.8, "quota_total": 45000, "exhaust_date": "2026-12-26"}
        orig = alerts.report_trend.forecast
        alerts.report_trend.forecast = lambda conn, now: fc
        self.addCleanup(setattr, alerts.report_trend, "forecast", orig)
        self.run_alerts()
        self.assertEqual((self.color(), self.title()), ("orange", "号池预计 12-26 用完"))
        rows = [e for e in notify.walk(self.card()) if e["tag"] == "column_set"]
        self.assertEqual(len(rows[0]["columns"]), 3)
        text = "\n".join(self.md())
        for want in ("本月已用", "38,706", "1,791", "55,524 / 45,000", "按现在速度约 **12-26** 用完", "按日均直线估算"):
            self.assertIn(want, text)
        self.assertEqual(self.button()[0]["behaviors"][0]["default_url"], URL + "/#/reports")

    def test_button_goes_to_the_page_of_the_alert_type(self):
        """停借去账号页，设备掉线去人员和设备页；不同页面混在一张卡里去总览。"""
        self.lease_device(renew_ago=9000)
        db.set_account_status(self.conn, "ok1", "relogin", now=self.clock.now())
        self.run_alerts()
        self.assertEqual(self.button()[0]["behaviors"][0]["default_url"], URL + "/#/overview")
        self.assertEqual(self.button()[0]["text"]["content"], "去总览页")

    def test_feishu_alert_button_goes_to_secrets_page(self):
        self.conn.execute("INSERT INTO alerts(type, target, created_at) VALUES (?,?,?)",
                          (alerts.FEISHU_SYNC_FAILED, "sync", self.clock.now()))
        self.run_alerts()
        self.assertEqual(self.button()[0]["behaviors"][0]["default_url"], URL + "/#/sensitive")

    def test_client_upgrade_failed_card_names_device_and_goes_to_people_page(self):
        db.add_device(self.conn, "dev9", "pa", "tok-dev9", now=self.clock.now(), name="本机9")
        self.conn.execute("UPDATE devices SET upgrade_fail_at=?, upgrade_fail_reason=? WHERE id=?",
                          (self.clock.now(), "签名不对", "dev9"))
        self.run_alerts()
        self.assertEqual((self.color(), self.title()), ("orange", "设备 本机9 升级失败，还在用旧程序"))
        self.assertIn("签名不对", json.dumps(self.card(), ensure_ascii=False))
        self.assertEqual(self.button()[0]["behaviors"][0]["default_url"], URL + "/#/people")

    def test_recovery_row_names_the_account_and_region(self):
        self.stop("ok0", "us-east-1", 10000)
        self.run_alerts()
        self.stop("ok0", "us-east-1", 100)
        self.run_alerts()
        self.assertEqual(self.color(), "green")
        self.assertEqual(self.title(), "好号0 · 美国 已恢复")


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
