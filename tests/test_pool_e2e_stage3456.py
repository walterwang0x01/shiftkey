"""账号池端到端验收（T29）：v8 第 14 节阶段 3（按人记账）、4（管理和审计）、5（网页）、6（防浪费和告警）。

和 test_pool_e2e_stage12.py 同一套公用件：真起的池服务加多台假设备。
"""
import datetime
import json
import os
from unittest import mock

import _support  # noqa: F401  整进程防护
import test_pool_e2e_harness as H
from test_pool_e2e_harness import E2ECase

import i18n
import pool_agent
import pool_client
import pool_cmd_admin
import pool_usage
from poolsvc import recon, relogin_guard


def _fmt(v):
    """和 sk pool list 一样的数字写法：整数不带小数点。"""
    return str(int(v)) if isinstance(v, (int, float)) and float(v).is_integer() else str(v)


class Stage3(E2ECase):
    """阶段 3：按人记账。"""

    def by_person(self, person_id):
        return self.server.sql("SELECT COALESCE(SUM(credit),0) FROM usage WHERE person_id=?", (person_id,))[0][0]

    def test_s3_1_server_per_person_total_equals_local_db_total(self):
        self.pool_account("a", used=100)
        carl = self.new_device("carl-mac", "carl")
        carl.tick()                                           # 借到 A，换号时间段从这里开始
        for i, credits in enumerate(([0.5, 0.25], [1.0], [2.0, 0.125])):
            self.clock.advance(300)
            carl.add_turn(credits, key="conv-%d" % i, cont="c%d" % i)
            self.clock.advance(300)
            carl.tick()
        # 同一轮后来又多花了 credit：只多报差额
        self.clock.advance(100)
        carl.add_turn([0.5, 0.25, 4.0], key="conv-0", cont="c0")
        self.clock.advance(500)
        carl.tick()
        self.assertAlmostEqual(carl.usage_total(), 7.875)
        self.assertAlmostEqual(self.by_person(carl.person_id), carl.usage_total(), places=6)
        devices = {r[0] for r in self.server.sql("SELECT device_id FROM usage")}
        self.assertEqual(devices, {carl.device_id})

    def test_s3_2_failed_report_is_resent_next_cycle_without_dup_or_loss(self):
        self.pool_account("a", used=100)
        carl = self.new_device("carl-mac", "carl")
        carl.tick()
        self.clock.advance(60)
        carl.add_turn([1.0], key="conv-1", cont="c1")
        self.server.stop()                                    # 上报时池服务不在
        self.clock.advance(600)
        lines = carl.tick()
        self.assertTrue(any("连不上号池" in x for x in lines), lines)
        cursor = os.path.join(carl.root, pool_agent.CURSOR_FILE)
        pending = pool_usage.load_cursor(cursor)["pending"]["report"]    # 游标没前移，包留着
        self.assertEqual(self.server.sql("SELECT COUNT(*) FROM usage")[0][0], 0)
        self.clock.advance(60)
        carl.add_turn([2.0], key="conv-2", cont="c2")        # 断线期间又有新用量
        self.server.start()
        self.clock.advance(600)
        carl.tick()                                           # 补发的是同一个包
        rows = self.server.sql("SELECT report_id, credit FROM usage ORDER BY report_id")
        self.assertEqual(len(rows), 1)
        self.assertIn(pending["report_id"], rows[0][0])
        self.clock.advance(600)
        carl.tick()                                           # 下个周期发新的
        self.assertAlmostEqual(self.by_person(carl.person_id), 3.0, places=6)
        self.assertEqual(self.server.sql("SELECT COUNT(*) FROM usage WHERE report_id LIKE ?",
                                         ("%" + pending["report_id"] + "%",))[0][0], 1)
        # 服务端收到了但回包丢了，设备又发一遍：不重复记
        again = carl.call(pool_client.usage_report, pending)
        self.assertTrue(again.ok)
        self.assertEqual((again.data["accepted"], again.data["recorded_credit"]), (False, 0))
        self.assertAlmostEqual(self.by_person(carl.person_id), carl.usage_total(), places=6)

    def test_s3_3_turns_before_and_after_switch_go_to_their_own_account(self):
        a = self.pool_account("a", used=100)
        carl = self.new_device("carl-mac", "carl")
        carl.tick()
        self.assertEqual(carl.current_email(), a.email)
        b = self.pool_account("b", used=100)
        self.clock.advance(60)
        carl.add_turn([3.0], key="t1", cont="c1")
        self.clock.advance(60)
        carl.add_turn([2.0], key="t2", cont="c2")
        self.clock.advance(60)
        self.set_reading(a, 9500)
        lines = carl.tick()                                   # 续租带旧号尾段用量，然后换到 B
        self.assertTrue(any("已换到号 " + b.alias in x for x in lines), lines)
        self.clock.advance(60)
        carl.add_turn([7.0], key="t3", cont="c3")
        self.clock.advance(60)
        carl.tick()
        got = dict(self.server.sql("SELECT account_id, SUM(credit) FROM usage WHERE person_id=? "
                                   "GROUP BY account_id", (carl.person_id,)))
        self.assertEqual(set(got), {a.id, b.id})
        self.assertAlmostEqual(got[a.id], 5.0)
        self.assertAlmostEqual(got[b.id], 7.0)

    def test_s3_4_diff_is_account_increase_minus_reported_sum(self):
        a = self.pool_account("a", used=100)
        carl = self.new_device("carl-mac", "carl")
        dan = self.new_device("dan-mac", "dan")
        carl.tick()
        dan.tick()
        used_before = self.server.sql("SELECT MAX(used) FROM account_slots WHERE account_id=?", (a.id,))[0][0]
        self.clock.advance(60)
        carl.add_turn([3.0], key="t1", cont="c1")
        dan.add_turn([2.0], key="t1", cont="c1")
        self.set_reading(a, 112)                              # 号涨了 12：设备记了 5，另外 7 是 IDE 里用的
        self.clock.advance(600)
        carl.tick()
        dan.tick()
        used_after = self.server.sql("SELECT MAX(used) FROM account_slots WHERE account_id=?", (a.id,))[0][0]
        delta = used_after - used_before
        day = datetime.datetime.fromtimestamp(self.clock.now(), datetime.timezone.utc).strftime("%Y-%m-%d")
        conn = self.server.conn()
        try:
            row = recon.reconcile_day(conn, day, {a.id: delta})[0]
        finally:
            conn.close()
        self.assertAlmostEqual(row["diff"], 7.0)
        self.assertAlmostEqual(row["reported_sum"], 5.0)
        # 每人的上报不被摊走：Carl 还是 3，Dan 还是 2
        self.assertAlmostEqual(self.by_person(carl.person_id), 3.0)
        self.assertAlmostEqual(self.by_person(dan.person_id), 2.0)
        # 报告页单列一行
        web = self.web_login("alice")
        st, rep = web.get("/api/v1/web/reports?month=2027-01")
        self.assertEqual(st, 200, rep)
        item = next(r for r in rep["recon"] if r["account_id"] == a.id)
        self.assertAlmostEqual(item["diff"], item["used_delta"] - item["reported_sum"])
        self.assertAlmostEqual(item["diff"], 7.0)


class Stage4(E2ECase):
    """阶段 4：管理和审计。"""

    def test_s4_1_revoked_device_cannot_borrow_and_loses_its_lease(self):
        a = self.pool_account("a", used=100)
        carl = self.new_device("carl-mac", "carl")
        dan = self.new_device("dan-mac", "dan")
        carl.tick()
        dan.tick()
        self.assertEqual(len(carl.borrowed()), 1)
        rc, out = self.admin.command("revoke", carl.device_id)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.server.sql("SELECT revoked FROM devices WHERE id=?", (carl.device_id,))[0][0], 1)
        self.assertEqual(self.server.sql("SELECT COUNT(*) FROM leases WHERE person_id=? AND revoked_at IS NULL",
                                         (carl.person_id,))[0][0], 0)                   # 已借的号被收回
        self.assertEqual(self.server.sql("SELECT status FROM accounts WHERE id=?", (a.id,))[0][0], "available")     # 设备只有短期令牌，号不用重新登录
        res = carl.call(pool_client.lease_acquire)                                      # 借不到号
        self.assertEqual((res.kind, res.code), (pool_client.NOT_YOURS, "device_revoked"))
        lines = carl.tick()                                                             # 设备端删借来的号
        self.assertTrue(any("不是你的" in x for x in lines), lines)
        self.assertEqual(carl.names(), ["mine"])
        self.assertEqual(carl.borrowed(), [])
        carl.tick()
        self.assertEqual(carl.names(), ["mine"])                                        # 之后也借不到
        self.assertEqual(self.server.sql("SELECT COUNT(*) FROM devices WHERE id=? AND revoked=0",
                                         (dan.device_id,))[0][0], 1)                    # 别人的设备不受影响

    def test_s4_2_every_change_is_audited(self):
        a = self.pool_account("a", used=100)                  # account_push
        carl = self.new_device("carl-mac", "carl", own_account=False)
        carl.call(pool_client.lease_acquire)
        admin, alice = self.admin, self.admin.person_id
        self.assertTrue(admin.call(pool_client.account_labels, a.id, ["team_a"]).ok)
        self.assertTrue(admin.call(pool_client.account_keep, a.id).ok)
        self.assertTrue(admin.call(pool_client.config_set, {"pool_switch_at": 9400}).ok)
        self.assertTrue(admin.call(pool_client.device_revoke, carl.device_id).ok)
        self.assertTrue(admin.call(pool_client.account_remove, a.id).ok)
        items = admin.call(pool_client.admin_audit, limit=200).data["items"]
        mine = {r["action"]: r for r in items if r["actor"] == alice}
        for action, target in (("account_push", a.id), ("account_labels_update", a.id), ("account_keep", a.id),
                               ("config_update", "pool_switch_at"), ("device_revoke", carl.device_id),
                               ("account_remove", a.id)):
            self.assertIn(action, mine, sorted(mine))
            self.assertEqual(mine[action]["target"], target)
        self.assertIn("lease_revoke", mine)
        self.assertEqual(mine["config_update"]["before"]["value"], 9500)
        self.assertEqual(mine["config_update"]["after"]["value"], 9400)
        self.assertEqual(mine["account_labels_update"]["after"]["labels"], ["team_a"])
        self.assertEqual(mine["account_remove"]["actor_name"], "Alice")
        # 令牌和邮箱不进审计，也不进 sk pool log 的输出
        text = json.dumps(items, ensure_ascii=False)
        rc, lines = admin.command("log", "--limit", "200")
        self.assertEqual(rc, 0, lines)
        for bad in ("TOKEN-", "@", pool_client.load_token(carl.root)):
            self.assertNotIn(bad, text)
            self.assertNotIn(bad, "\n".join(lines))
        for action in ("account_push", "account_remove", "device_revoke", "config_update"):
            self.assertTrue(any(action in ln for ln in lines), action)

    def test_s4_3_viewer_cannot_change_on_web_or_in_commands(self):
        a = self.pool_account("a", used=100)
        carl = self.new_device("carl-mac", "carl", own_account=False)
        carl.call(pool_client.lease_acquire)
        vera = self.new_device("vera-mac", "vera", own_account=False)
        cred = {"kind": "full", "version": 1, "data_b64": "eA=="}
        # 命令行：查看者的设备令牌调改动接口，一律 403 forbidden
        writes = (
            (pool_client.account_push, ("acct_x", "x", cred), {}),
            (pool_client.account_remove, (a.id,), {}),
            (pool_client.account_labels, (a.id, ["x"]), {}),
            (pool_client.account_keep, (a.id,), {}),
            (pool_client.config_set, ({"pool_switch_at": 9000},), {}),
            (pool_client.device_revoke, (carl.device_id,), {}),
        )
        for fn, args, kw in writes:
            res = vera.call(fn, *args, **kw)
            self.assertEqual((res.status, res.code), (403, "forbidden"), fn.__name__)
        rc, out = vera.command("revoke", carl.device_id)
        self.assertEqual(rc, 1, out)
        # 读都能读
        for sub in ("list", "devices", "log"):
            rc, out = vera.command(sub)
            self.assertEqual(rc, 0, (sub, out))
        for fn in (pool_client.admin_devices, pool_client.admin_people, pool_client.admin_audit,
                   pool_client.config_get, pool_client.role_check):
            self.assertTrue(vera.call(fn).ok, fn.__name__)
        # 网页：查看者能看，改动（带对的 CSRF）也是 403
        web = self.web_login("vera")
        self.assertEqual(web.get("/api/v1/web/overview")[0], 200)
        self.assertEqual(web.send("PUT", "/api/v1/admin/config", {"changes": {"pool_switch_at": 9000}})[0], 403)
        self.assertEqual(web.send("POST", "/api/v1/admin/devices/%s/revoke" % carl.device_id)[0], 403)
        self.assertEqual(web.send("POST", "/api/v1/admin/accounts/%s/remove" % a.id)[0], 403)
        # 管理员的网页会话不带 CSRF 头，改动也被拒
        boss = self.web_login("alice")
        st, js = boss.send("PUT", "/api/v1/admin/config", {"changes": {"pool_switch_at": 9000}}, csrf=False)
        self.assertEqual((st, js["code"]), (403, "forbidden"))
        # 普通人员连读都不行
        self.assertEqual(carl.call(pool_client.admin_devices).code, "forbidden")
        # 什么都没被改
        self.assertEqual(self.server.sql("SELECT revoked FROM devices WHERE id=?", (carl.device_id,))[0][0], 0)
        self.assertEqual(self.server.sql("SELECT status FROM accounts WHERE id=?", (a.id,))[0][0], "available")
        self.assertEqual(self.server.sql("SELECT COUNT(*) FROM config WHERE key='pool_switch_at'")[0][0], 0)
        self.assertEqual(self.server.sql("SELECT COUNT(*) FROM audit WHERE actor=? AND action NOT IN "
                                         "('device_register','role_sync')", (vera.person_id,))[0][0], 0)


class Stage5(E2ECase):
    """阶段 5：网页。"""

    def test_s5_1_page_data_matches_command_output(self):
        a = self.pool_account("a", used=1200.5)
        self.pool_account("b", used=9600, limit=5000)
        self.pool_account("c", used=15110)
        carl = self.new_device("carl-mac", "carl")
        dan = self.new_device("dan-mac", "dan")
        carl.tick()
        dan.tick()
        self.clock.advance(3 * 3600)                          # 读数过了 2 小时：页面标「读数偏旧」
        web = self.web_login("alice")
        st, page = web.get("/api/v1/web/accounts")
        self.assertEqual(st, 200)
        items = page["items"]
        self.assertEqual(len(items), 3)
        rc, lines = self.admin.command("list")
        self.assertEqual(rc, 0, lines)
        self.assertEqual(lines[0], i18n.t("pool.admin_list_header", count=3))
        for it in items:
            expect = i18n.t("pool.admin_list_row", alias=it["alias"], status=it["status"], used=_fmt(it["used"]),
                            limit=_fmt(it["limit"]), overage=_fmt(it["overage"]), users=_fmt(it["user_count"]),
                            labels=",".join(it["labels"]) or i18n.t("pool.admin_no_labels"),
                            stale=i18n.t("pool.admin_stale") if it["reading_stale"] else "",
                            lend=pool_cmd_admin.lend_text(it), account_id=it["account_id"])
            self.assertIn(expect, lines)
        # 页面数字就是库里的数字，不是另算的
        truth = {a: (0.0, 0.0) for (a,) in self.server.sql("SELECT id FROM accounts")}
        for aid, used, limit in self.server.sql("SELECT account_id, used, quota_limit FROM account_slots "
                                                "ORDER BY account_id, used"):
            truth[aid] = (used, limit)          # 顶层是已用最多的槽（账号级）
        for it in items:
            self.assertEqual((it["used"], it["limit"]), truth[it["account_id"]])
        self.assertEqual(next(i for i in items if i["account_id"] == a.id)["user_count"],
                         len(self.holders(a.id)))
        # 总览的数和账号页同口径
        st, ov = web.get("/api/v1/web/overview")
        self.assertEqual(st, 200)
        stopped = [i for i in items if i["why"] == "stop_line"]        # 页面字段和借号同一份规则
        usable = [i for i in items if i["lendable"]]
        self.assertEqual(len(stopped), 2)                               # b 超套餐上限、c 超停借线
        self.assertEqual((ov["stopped_accounts"], ov["available_accounts"]), (len(stopped), len(usable)))
        # 人员和设备页的设备，和 sk pool devices 一致
        st, ppl = web.get("/api/v1/web/people")
        self.assertEqual(st, 200)
        page_devices = {d["device_id"] for p in ppl["items"] for d in p["devices"]}
        rc, out = self.admin.command("devices")
        self.assertEqual(rc, 0, out)
        self.assertEqual(page_devices, {carl.device_id, dan.device_id, self.admin.device_id})
        for dev in (carl, dan, self.admin):
            self.assertTrue(any(dev.device_id in ln and dev.name in ln for ln in out), (dev.name, out))
        self.assertEqual(out[0], i18n.t("pool.admin_devices_header", count=len(page_devices)))


class Stage6(E2ECase):
    """阶段 6：防浪费和告警。"""

    @mock.patch.object(relogin_guard, "USE_AS_IS_SECS", 10 ** 12)   # 令牌没快过期也要走刷新这条路
    def test_s6_1_five_alert_types_each_fire_once_into_the_alert_group(self):
        a = self.pool_account("a", used=100)
        self.pool_account("b", used=10500)                    # 已用到停借线
        carl = self.new_device("carl-mac", "carl")
        dan = self.new_device("dan-mac", "dan", own_account=False)
        self.assertTrue(self.admin.call(pool_client.config_set, {"alert_offline_secs": 3600}).ok)
        carl.tick()                                           # Carl 持有租约，之后不再续租
        lease = dan.call(pool_client.lease_acquire)
        self.assertTrue(lease.ok)
        res = dan.call(pool_client.lease_renew, lease.data["lease"]["lease_id"], None,
                       login_error={"kind": "login_failed"})  # Dan 报登录失败：号标需重新登录
        self.assertTrue(res.ok, res)
        self.assertEqual(self.server.sql("SELECT status FROM accounts WHERE id=?", (a.id,))[0][0], "relogin")
        self.clock.advance(3700)                              # 超过 3600 秒没续租
        day = datetime.datetime.fromtimestamp(self.clock.now(), datetime.timezone.utc).strftime("%Y-%m-%d")
        conn = self.server.conn()
        try:
            now = self.clock.now()                            # 池里别的号有上报（全池没上报时不发差额告警）
            conn.execute("INSERT INTO usage(report_id, period_start, period_end, person_id, device_id, account_id, credit) "
                         "VALUES ('x1', ?, ?, 'p', 'd', 'other', 5)", (now - 100, now - 50))
            recon.reconcile_day(conn, day, {a.id: 100.0})     # 号涨了 100，这个号设备一点没报：差额 100%
        finally:
            conn.close()
        self.server.runner.run_now("alerts")
        types = {r[0] for r in self.server.sql("SELECT type FROM alerts WHERE handled=0")}
        self.assertEqual(types, {"pool_low", "account_stopped", "device_offline", "token_invalid", "recon_diff_high"})
        msgs = [m for m in self.server.sent if m.startswith("[号池告警]")]
        # 同一轮按颜色合并：红一张（停借、掉线两台、令牌失效）、橙一张（池快空、对账）；每个对象一行
        self.assertEqual(len(msgs), 2, msgs)
        for word, count in (("池快空", 1), ("已停借", 1), ("没续租", 2), ("令牌失效", 1), ("对账差额", 1)):
            self.assertEqual(sum(m.count(word) for m in msgs), count, (word, msgs))
        self.assertFalse(any("TOKEN-" in m or "@" in m for m in msgs))
        # 同一对象同一类型一天只发一次
        sent = len(self.server.sent)
        self.clock.advance(300)
        self.server.runner.run_now("alerts")
        self.assertEqual(len(self.server.sent), sent)

    def test_s6_2_monthly_report_equals_usage_ledger_total(self):
        self.pool_account("a", used=100)
        self.pool_account("b", used=100)
        carl = self.new_device("carl-mac", "carl")
        dan = self.new_device("dan-mac", "dan")
        carl.tick()
        dan.tick()
        for i, (c, d) in enumerate((([1.5, 2.0], [3.0]), ([0.5], [0.5, 0.5]))):
            self.clock.advance(600)
            carl.add_turn(c, key="t%d" % i, cont="c%d" % i)
            dan.add_turn(d, key="t%d" % i, cont="c%d" % i)
            self.clock.advance(60)
            carl.tick()
            dan.tick()
        ledger = self.server.sql("SELECT SUM(credit) FROM usage")[0][0]
        self.assertAlmostEqual(ledger, carl.usage_total() + dan.usage_total())
        self.assertAlmostEqual(ledger, 8.0)
        web = self.web_login("alice")
        st, rep = web.get("/api/v1/web/reports?month=2027-01")
        self.assertEqual(st, 200, rep)
        self.assertAlmostEqual(rep["pool_usage_total"], ledger)
        self.assertAlmostEqual(sum(r["credit"] for r in rep["per_person"]), ledger)
        self.assertAlmostEqual(sum(r["credit"] for r in rep["per_account"]), ledger)
        # 每月 1 日的月报任务：推送到告警群的数字和流水合计一致
        self.clock.set(H.START + 17 * 86400)                  # 2027-02-01 08:00 UTC
        self.assertIn("monthly_report", self.server.runner.run_due())
        report = [m for m in self.server.sent if m.startswith("[号池月报 2027-01]")]
        self.assertEqual(len(report), 1, self.server.sent)
        self.assertIn("全池用量 %g" % ledger, report[0])


if __name__ == "__main__":
    import unittest
    unittest.main()
