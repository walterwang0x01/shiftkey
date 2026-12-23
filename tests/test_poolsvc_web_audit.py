"""管理网页 B：审计页的数据接口 /api/v1/web/audit 和页面文件。"""
import os
import shutil
import subprocess
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_web_src as W_SRC
import test_poolsvc_web_people as P
from poolsvc import audit, db, http_app



class AuditDataTest(P.WebCase):
    def setUp(self):
        super().setUp()
        t = self.clock.now()
        self.ids = {}
        for key, ts, actor, action, target in (
                ("a1", t - 500, "pa", "device_revoke", "dev-1"),
                ("a2", t - 400, "pa", "config_update", "pool_stop_at"),
                ("a3", t - 300, "pv", "account_push", "acc1"),
                ("a4", t - 200, "pa", "device_revoke", "dev-2"),
                ("a5", t - 100, "pu", "account_keep", "acc2")):
            self.ids[key] = audit.write(self.conn, actor, action, target, before={"v": 1}, after={"v": 2}, now=ts)

    def rows(self, query=""):
        st, d, _ = self.get("/api/v1/web/audit" + query)
        self.assertEqual(st, 200)
        return [r["audit_id"] for r in d["items"]], d

    def test_all_rows_newest_first_with_names(self):
        ids, d = self.rows()
        self.assertEqual(ids, [self.ids[k] for k in ("a5", "a4", "a3", "a2", "a1")])
        top = d["items"][0]
        self.assertEqual((top["actor"], top["actor_name"], top["action"], top["target"]), ("pu", "成员丙", "account_keep", "acc2"))
        self.assertEqual((top["before"], top["after"]), ({"v": 1}, {"v": 2}))
        self.assertEqual(top["ts"], http_app.rfc3339(self.clock.now() - 100))

    def test_filter_by_actor_only_returns_that_actor(self):
        ids, d = self.rows("?actor=pa")
        self.assertEqual(ids, [self.ids[k] for k in ("a4", "a2", "a1")])
        self.assertTrue(all(r["actor"] == "pa" for r in d["items"]))

    def test_filter_by_action_and_target(self):
        ids, d = self.rows("?action=device_revoke")
        self.assertEqual(ids, [self.ids["a4"], self.ids["a1"]])
        self.assertTrue(all(r["action"] == "device_revoke" for r in d["items"]))
        self.assertEqual(self.rows("?action=device_revoke&target=dev-2")[0], [self.ids["a4"]])
        self.assertEqual(self.get("/api/v1/web/audit?action=nothing")[0], 400)   # 不在审计里出现过的动作

    def test_filter_by_time_range(self):
        t = self.clock.now()
        frm, to = http_app.rfc3339(t - 420), http_app.rfc3339(t - 280)
        self.assertEqual(self.rows("?from=%s&to=%s" % (frm, to))[0], [self.ids["a3"], self.ids["a2"]])
        self.assertEqual(self.rows("?from=" + http_app.rfc3339(t - 150))[0], [self.ids["a5"]])

    def test_filters_combine(self):
        t = self.clock.now()
        q = "?actor=pa&action=device_revoke&from=" + http_app.rfc3339(t - 250)
        self.assertEqual(self.rows(q)[0], [self.ids["a4"]])

    def test_paging_no_overlap_no_gap(self):
        seen, cursor = [], ""
        for _ in range(10):
            ids, d = self.rows("?limit=2" + ("&cursor=" + cursor if cursor else ""))
            seen += ids
            cursor = d["next_cursor"]
            if not cursor:
                break
        self.assertEqual(seen, [self.ids[k] for k in ("a5", "a4", "a3", "a2", "a1")])

    def test_same_timestamp_rows_still_page_correctly(self):
        t = self.clock.now()
        same = [audit.write(self.conn, "pa", "role_sync", "x%d" % i, now=t) for i in range(3)]
        seen, cursor = [], ""
        for _ in range(10):
            ids, d = self.rows("?action=role_sync&limit=2" + ("&cursor=" + cursor if cursor else ""))
            seen += ids
            cursor = d["next_cursor"]
            if not cursor:
                break
        self.assertEqual(seen, sorted(same, reverse=True))

    def test_bad_parameters(self):
        for q in ("?from=yesterday", "?to=2026-13-01T00:00:00Z", "?cursor=zzz", "?limit=0"):
            self.assertEqual(self.get("/api/v1/web/audit" + q)[0], 400, q)

    def test_no_token_or_email_even_if_a_row_was_written_raw(self):
        # 绕过 audit.write 直接塞一行带令牌和邮箱的脏数据，读出时仍要清掉
        self.conn.execute(
            "INSERT INTO audit(ts, actor, action, target, before, after) VALUES(?,?,?,?,?,?)",
            (self.clock.now(), "bob@corp.example", "config_update", "carol@corp.example",
             '{"device_token": "SECRET-TOKEN-1", "note": "mail dave@corp.example"}', '{"access_token": "SECRET-TOKEN-2"}'))
        _, _, resp = self.get("/api/v1/web/audit")
        text = resp.body.decode("utf-8")
        for bad in ("SECRET-TOKEN-1", "SECRET-TOKEN-2", "@corp.example"):
            self.assertNotIn(bad, text)

    def test_roles(self):
        self.assertEqual(self.get("/api/v1/web/audit", who="pv")[0], 200)
        self.assertEqual(self.get("/api/v1/web/audit", who="pu")[0], 403)
        self.assertEqual(self.get("/api/v1/web/audit", who=None)[0], 401)
        self.assertEqual(self.get("/api/v1/web/audit", method="POST")[0], 404)


class AuditSearchTest(P.WebCase):
    """搜索、谁、动作、对象名：都在服务端。"""

    def setUp(self):
        super().setUp()
        t = self.clock.now()
        self.add_account("acc1", "kiro-01")
        self.add_account("acc2", "kiro_02")
        db.add_device(self.conn, "dev-x", "pu", "tok-x", now=t)
        self.conn.execute("UPDATE devices SET name='尚凯阔的Mac' WHERE id='dev-x'")
        self.conn.execute("INSERT INTO leases(id, account_id, person_id, expires_at, created_at, device_id) "
                          "VALUES (77,'acc1','pu',?,?,'dev-x')", (t + 100, t))
        self.ids = {}
        for key, ts, actor, action, target in (
                ("k1", t - 600, "pa", "account_remove", "acc1"),
                ("k2", t - 500, "pu", "device_rename", "dev-x"),
                ("k3", t - 400, "pa", "account_read_quota", ""),
                ("k4", t - 300, "pa", "lease_revoke", "77"),
                ("k5", t - 200, "pv", "account_keep", "acc2"),
                ("k6", t - 100, "pa", "person_revoke", "pu")):
            self.ids[key] = audit.write(self.conn, actor, action, target, now=ts)

    def rows(self, query):
        st, d, _ = self.get("/api/v1/web/audit" + query)
        self.assertEqual(st, 200, query)
        return [r["audit_id"] for r in d["items"]], d

    def test_target_name_for_account_device_person_lease_and_empty(self):
        _, d = self.rows("")
        by = {r["audit_id"]: r for r in d["items"]}
        self.assertEqual(by[self.ids["k1"]]["target_name"], "kiro-01")
        self.assertEqual(by[self.ids["k1"]]["target"], "acc1")
        self.assertEqual(by[self.ids["k2"]]["target_name"], "尚凯阔的Mac")
        self.assertEqual(by[self.ids["k4"]]["target_name"], "kiro-01")      # 租约 77 借的是 kiro-01
        self.assertEqual(by[self.ids["k6"]]["target_name"], "成员丙")
        self.assertIsNone(by[self.ids["k3"]]["target_name"])
        self.assertEqual(by[self.ids["k3"]]["target"], "")

    def test_search_by_target_name_actor_name_and_action(self):
        self.assertEqual(self.rows("?q=kiro-01")[0], [self.ids["k4"], self.ids["k1"]])
        self.assertEqual(self.rows("?q=%E5%B0%9A%E5%87%AF%E9%98%94")[0], [self.ids["k2"]])
        self.assertEqual(self.rows("?q=%E6%9F%A5%E7%9C%8B%E8%80%85")[0], [self.ids["k5"]])   # 查看者乙
        self.assertEqual(self.rows("?q=read_quota")[0], [self.ids["k3"]])

    def test_search_is_total_over_all_rows_not_one_page(self):
        ids, d = self.rows("?q=kiro&limit=1")
        self.assertEqual(len(ids), 1)
        self.assertEqual(d["total"], 3)
        self.assertIsNotNone(d["next_cursor"])

    def test_like_wildcards_are_literal(self):
        self.assertEqual(self.rows("?q=%25")[0], [])                  # 单个 % 不匹配全部
        self.assertEqual(self.rows("?q=kiro_02")[0], [self.ids["k5"]])  # _ 不当通配符：kiro-01 不会命中
        self.assertEqual(self.rows("?q=kiro%2D0_")[0], [])

    def test_injection_text_is_just_text(self):
        ids, d = self.rows("?q=%27%20OR%201%3D1%20--")
        self.assertEqual(ids, [])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM audit").fetchone()[0], 6)

    def test_q_length_limit(self):
        self.assertEqual(self.get("/api/v1/web/audit?q=" + "a" * 100)[0], 200)
        self.assertEqual(self.get("/api/v1/web/audit?q=" + "a" * 101)[0], 400)

    def test_control_chars_rejected(self):
        self.assertEqual(self.get("/api/v1/web/audit?q=a%00b")[0], 400)
        self.assertEqual(self.get("/api/v1/web/audit?action=a%0Ab")[0], 400)

    def test_actor_and_action_whitelist(self):
        self.assertEqual(self.get("/api/v1/web/audit?actor=nobody")[0], 400)
        self.assertEqual(self.get("/api/v1/web/audit?action=drop_table")[0], 400)
        self.assertEqual(self.rows("?actor=pv")[0], [self.ids["k5"]])
        self.assertEqual(self.rows("?action=lease_revoke")[0], [self.ids["k4"]])
        self.assertEqual(self.rows("?actor=pa&action=account_remove")[0], [self.ids["k1"]])

    def test_search_combines_with_filters_and_dates(self):
        t = self.clock.now()
        self.assertEqual(self.rows("?q=kiro&actor=pa")[0], [self.ids["k4"], self.ids["k1"]])
        self.assertEqual(self.rows("?q=kiro&from=" + http_app.rfc3339(t - 250))[0], [self.ids["k5"]])

    def test_empty_search_matches_everything(self):
        self.assertEqual(len(self.rows("?q=")[0]), 6)
        self.assertEqual(len(self.rows("?q=%20%20")[0]), 6)

    def test_options_lists_real_actors_and_actions(self):
        st, d, _ = self.get("/api/v1/web/audit/options")
        self.assertEqual(st, 200)
        self.assertEqual({a["actor"]: a["name"] for a in d["actors"]}, {"pa": "管理员甲", "pu": "成员丙", "pv": "查看者乙"})
        self.assertEqual(d["actions"], sorted(set(["account_remove", "device_rename", "account_read_quota", "lease_revoke",
                                                   "account_keep", "person_revoke"])))
        self.assertEqual(self.get("/api/v1/web/audit/options", who="pu")[0], 403)
        self.assertEqual(self.get("/api/v1/web/audit/options", who=None)[0], 401)

    def test_options_empty_audit(self):
        self.conn.execute("DELETE FROM audit")
        st, d, _ = self.get("/api/v1/web/audit/options")
        self.assertEqual((st, d["actors"], d["actions"]), (200, [], []))


class AuditPageFileTest(unittest.TestCase):
    def setUp(self):
        self.src = W_SRC.page("Audit")

    def test_contract_and_testids(self):
        self.assertIn("import('./pages/Audit.jsx')", W_SRC.src("App.jsx"))
        for tid in ("audit-filter-actor", "audit-filter-action", "audit-range", "audit-more-button", "audit-table"):
            self.assertIn(tid, self.src)

    def test_sends_all_filters(self):
        for param in ("p.set('actor'", "p.set('action'", "p.set('from'", "p.set('to'", "p.set('cursor'"):
            self.assertIn(param, self.src)
        self.assertIn("'/api/v1/web/audit?'", self.src)
        self.assertIn("p.set('q'", self.src)
        self.assertIn("/api/v1/web/audit/options", self.src)

    def test_target_shows_name_and_filters_are_dropdowns(self):
        self.assertIn("targetText(r, lang)", self.src)
        self.assertIn("<Select", self.src)
        self.assertNotIn("在已加载的记录里搜索", self.src)
        self.assertNotIn("Search the loaded rows", self.src)

    def test_time_column_is_sortable_newest_first(self):
        self.assertIn("sorter: (a, b) => Date.parse(a.ts) - Date.parse(b.ts), defaultSortOrder: 'descend'", self.src)

    def test_no_token_no_raw_html(self):
        self.assertEqual(W_SRC.hits(self.src, W_SRC.RAW_HTML), [])
        self.assertEqual(W_SRC.hits(self.src, W_SRC.TOKEN_FIELDS, ignore_case=True), [])
        self.assertNotIn("token", self.src.lower())


if __name__ == "__main__":
    unittest.main()
