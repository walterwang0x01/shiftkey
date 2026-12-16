"""管理网页 B：审计页的数据接口 /api/v1/web/audit 和页面文件。"""
import os
import shutil
import subprocess
import unittest

import _support  # noqa: F401  整进程防护
import test_poolsvc_web_people as P
from poolsvc import audit, http_app

PAGES = P.PAGES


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
        self.assertEqual(self.rows("?action=nothing")[0], [])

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


class AuditPageFileTest(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(PAGES, "audit.js"), encoding="utf-8") as f:
            self.src = f.read()

    def test_contract_and_testids(self):
        self.assertIn("export const title", self.src)
        self.assertIn("export async function render(root, ctx)", self.src)
        for tid in ("'data-testid': 'audit-filter-' + id", "field('actor'", "field('action'", "field('from'",
                    "field('to'", "audit-search-button", "audit-more-button"):
            self.assertIn(tid, self.src)

    def test_sends_all_filters(self):
        self.assertIn("['actor', 'action', 'from', 'to']", self.src)

    def test_no_token_no_raw_html(self):
        low = self.src.lower()
        for bad in ("token", "authorization", "innerhtml", "document.write", "eval("):
            self.assertNotIn(bad, low)

    @unittest.skipUnless(shutil.which("node"), "没有 node")
    def test_syntax(self):
        r = subprocess.run(["node", "--check", os.path.join(PAGES, "audit.js")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
