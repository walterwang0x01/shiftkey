"""管理网页 A：账号页数据。字段和库里一致，谁在用哪台设备，分页，没有令牌，查看者改不了。"""
import json
import os
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
import _poolsvc_web_src as W_SRC
import test_poolsvc_web_overview as W
from poolsvc import auth, db, routes_web_a

DAY = 86400


class AccountsDataTest(W.WebBase):
    def items(self, who="pv", query=""):
        return self.get_json("/api/v1/web/accounts" + query, who)

    def test_fields_match_database(self):
        now = self.clock.now()
        self.add_account("a1", used=1234.5, limit=10000, overage=12.5, reset_day="2027-01-01",
                         tags=["team_a", "backup"], read_at=now - 60)
        S.claim_lease(self.conn, "a1", "pa", now=now - 300, ttl=7200)
        d = self.items()
        self.assertIsNone(d["next_cursor"])
        a = d["items"][0]
        self.assertEqual(a, {
            "account_id": "a1", "alias": "别名a1", "labels": ["team_a", "backup"], "status": "available", "removed": False,
            "used": 1234.5, "limit": 10000, "overage": 12.5, "reset_at": "2027-01-01",
            "reading_at": http_ts(now - 60), "reading_stale": False, "reading_state": "ok", "last_borrowed_at": http_ts(now - 300),
            "last_lease": {"state": "active", "ended_at": None, "device": None},
            "user_count": 1, "users": [{"person_id": "pa", "person_name": "名pa", "devices": []}],
            "device_count": 1, "allow_overage": False, "dedicated": False, "lendable": True, "why": None, "block_reason": None, "why_text": "", "switch_at": 9500.0, "stop_at": 10000.0, "max_devices": 3,
            "slots": [{"region": "", "region_known": False, "used": 1234.5, "limit": 10000, "overage": 12.5, "models": [], "models_at": None,
                       "reset_at": "2027-01-01", "reading_at": http_ts(now - 60), "reading_stale": False, "reading_state": "ok",
                       "device_count": 1, "lendable": True, "why": None, "block_reason": None, "why_text": "", "switch_at": 9500.0, "stop_at": 10000.0, "max_devices": 3,
                       "users": [{"person_id": "pa", "person_name": "名pa", "devices": []}]}],
            "in_review": False})

    def test_why_not_lent_matches_scheduler(self):
        """C：不借出的号和原因，页面字段与借号用的是同一个 lend_state。"""
        now = self.clock.now()
        self.add_account("a1", used=10012, limit=10000, overage=12, read_at=now)
        db.update_account_usage(self.conn, "a1", used=10012, quota_limit=10000, overage=5, reset_day=None,
                                read_at=now, region="us-east-1")
        self.add_account("a2", status="relogin")
        by = {a["account_id"]: a for a in self.items()["items"]}
        self.assertEqual((by["a1"]["lendable"], by["a1"]["why"], by["a1"]["why_text"]),
                         (False, "stop_line", "已用到停借线"))
        self.assertEqual(by["a1"]["slots"][0]["why"], "stop_line")
        self.assertEqual(by["a1"]["slots"][0]["block_reason"], "stop_line")
        self.assertEqual(by["a2"]["why"], "needs_relogin")

    def test_slots_one_row_per_region(self):
        """A2：带区域的读数各占一行，「区域未读到」那份在第一次带区域读数时被删掉（不改名）。"""
        now = self.clock.now()
        self.add_account("a1", used=50, read_at=now - 60)
        db.update_account_usage(self.conn, "a1", used=9600, quota_limit=10000, overage=0, reset_day=None,
                                read_at=now, region="us-east-1")
        db.update_account_usage(self.conn, "a1", used=100, quota_limit=10000, overage=0, reset_day=None,
                                read_at=now, region="eu-central-1")
        a = self.items()["items"][0]
        self.assertEqual([(s["region"], s["used"]) for s in a["slots"]],
                         [("eu-central-1", 100), ("us-east-1", 9600)])
        self.assertTrue(all(s["region_known"] for s in a["slots"]))
        self.assertEqual(a["used"], 9600)       # 顶层（sk list 用）取已用最多的槽

    def test_users_group_devices_per_person(self):
        now = self.clock.now()
        self.add_account("a1")
        db.add_device(self.conn, "dev-pa2", "pa", "tok-pa2", now=now, name="第二台")
        lid = S.claim_lease(self.conn, "a1", "pa", now=now, ttl=7200)
        db.link_lease_device(self.conn, lid, "dev-pa")
        lid_b = self.conn.execute("INSERT INTO leases(account_id, person_id, device_id, expires_at, created_at) "
                                  "VALUES ('a1','pa','dev-pa2',?,?)", (now + 7200, now)).lastrowid
        self.assertTrue(lid_b)
        lid2 = S.claim_lease(self.conn, "a1", "pv", now=now, ttl=7200)
        db.link_lease_device(self.conn, lid2, "dev-pv")
        a = self.items()["items"][0]
        self.assertEqual((a["user_count"], a["device_count"]), (2, 3))
        by = {u["person_id"]: u["devices"] for u in a["users"]}
        self.assertEqual(sorted(by["pa"]), sorted(["第二台", "机pa"]))
        self.assertEqual(by["pv"], ["机pv"])

    def test_revoked_and_expired_leases_not_counted(self):
        now = self.clock.now()
        self.add_account("a1")
        lid = S.claim_lease(self.conn, "a1", "pa", now=now, ttl=7200)
        S.claim_lease(self.conn, "a1", "pv", now=now, ttl=60)
        db.revoke_lease(self.conn, lid, now=now)
        self.clock.advance(120)
        a = self.items()["items"][0]
        self.assertEqual((a["user_count"], a["users"]), (0, []))

    def test_status_names_follow_contract(self):
        self.add_account("a1", status="available")
        self.add_account("a2", status="relogin")
        self.add_account("a3", status="disabled")
        self.assertEqual([a["status"] for a in self.items()["items"]], ["available", "needs_relogin", "disabled"])

    def test_reading_stale(self):
        now = self.clock.now()
        self.add_account("a1", read_at=now - 3600)
        self.add_account("a2", read_at=now - 3 * 3600)
        self.add_account("a3", read_at=None)
        self.conn.execute("UPDATE account_slots SET read_at=NULL WHERE account_id='a3'")
        s = {a["account_id"]: (a["reading_stale"], a["reading_at"]) for a in self.items()["items"]}
        self.assertFalse(s["a1"][0])
        self.assertTrue(s["a2"][0])
        self.assertEqual(s["a3"], (True, None))

    def test_in_review_after_idle_days(self):
        now = self.clock.now()
        self.add_account("a1")
        self.add_account("a2")
        self.add_account("a3", status="disabled")
        S.claim_lease(self.conn, "a2", "pa", now=now, ttl=7200)
        self.clock.advance(29 * DAY)
        self.assertEqual({a["account_id"]: a["in_review"] for a in self.items()["items"]},
                         {"a1": False, "a2": False, "a3": False})
        self.clock.advance(2 * DAY)
        self.assertEqual({a["account_id"]: a["in_review"] for a in self.items()["items"]},
                         {"a1": True, "a2": True, "a3": False})

    def test_kept_account_is_not_in_review(self):
        self.add_account("a1")
        self.clock.advance(31 * DAY)
        self.assertTrue(self.items()["items"][0]["in_review"])
        until = self.clock.now() + 30 * DAY             # 和 routes_accounts.keep 写的格式一样
        self.conn.execute("INSERT INTO config(key, value) VALUES(?,?)", ("review_until:a1", json.dumps(until)))
        self.assertFalse(self.items()["items"][0]["in_review"])

    def test_paging(self):
        for i in range(5):
            self.add_account("a%d" % i)
        first = self.items(query="?limit=2")
        self.assertEqual([a["account_id"] for a in first["items"]], ["a0", "a1"])
        self.assertEqual(first["next_cursor"], "a1")
        second = self.items(query="?limit=2&cursor=a1")
        self.assertEqual([a["account_id"] for a in second["items"]], ["a2", "a3"])
        last = self.items(query="?limit=2&cursor=a3")
        self.assertEqual(([a["account_id"] for a in last["items"]], last["next_cursor"]), (["a4"], None))
        self.assertEqual(len(self.items(query="?limit=5")["items"]), 5)

    def test_bad_limit_rejected(self):
        for q in ("?limit=0", "?limit=501", "?limit=abc", "?limit=-1"):
            st, raw, _ = self.call("GET", "/api/v1/web/accounts" + q, "pv")
            self.assertEqual((st, json.loads(raw)["code"]), (400, "invalid_request"), q)

    def test_roles_and_credentials(self):
        self.assertEqual(self.call("GET", "/api/v1/web/accounts")[0], 401)
        self.assertEqual(self.call("GET", "/api/v1/web/accounts", "pu")[0], 403)
        self.assertEqual(self.call("GET", "/api/v1/web/accounts", "pv")[0], 200)
        self.assertEqual(self.call("GET", "/api/v1/web/accounts", "pa", via="device")[0], 200)

    def test_no_token_in_response(self):
        now = self.clock.now()
        self.add_account("a1")
        lid = S.claim_lease(self.conn, "a1", "pa", now=now, ttl=7200)
        db.link_lease_device(self.conn, lid, "dev-pa")
        raw = self.call("GET", "/api/v1/web/accounts", "pa")[1].decode()
        for secret in (W.ACCT_TOKEN, self.sessions["pa"], self.tokens["pa"]):
            self.assertNotIn(secret, raw)
        body = json.loads(raw)
        allowed = {"account_id", "alias", "labels", "status", "used", "limit", "overage", "reset_at",
                   "reading_at", "reading_stale", "reading_state", "last_borrowed_at", "last_lease", "user_count", "users", "in_review", "slots",
                   "device_count", "allow_overage", "lendable", "why", "block_reason", "why_text", "switch_at", "stop_at",
                   "max_devices", "removed", "dedicated"}
        self.assertEqual(set(body["items"][0]), allowed)
        self.assertEqual(set(body), {"items", "next_cursor"})


class AccountsPermissionTest(W.WebBase):
    """页面上的改动按钮调的是管理员接口。这里用替身路由证明：查看者的网页会话调它得 403。"""

    def setUp(self):
        super().setUp()
        calls = []
        self.calls = calls
        self.app.route("POST", "/api/v1/admin/accounts/{account_id}/remove",
                       lambda r: calls.append(r.params["account_id"]) or {"ok": True}, auth.ADMIN)
        self.app.route("PUT", "/api/v1/admin/accounts/{account_id}/labels",
                       lambda r: calls.append(r.params["account_id"]) or {"ok": True}, auth.ADMIN)

    def test_viewer_session_gets_403_on_write_paths(self):
        for method, path in (("POST", "/api/v1/admin/accounts/a1/remove"), ("PUT", "/api/v1/admin/accounts/a1/labels")):
            st, raw, _ = self.call(method, path, "pv", body={})
            self.assertEqual((st, json.loads(raw)["code"]), (403, "forbidden"))
        self.assertEqual(self.calls, [])

    def test_admin_session_needs_csrf_header(self):
        st, raw, _ = self.call("POST", "/api/v1/admin/accounts/a1/remove", "pa", csrf=False)
        self.assertEqual((st, json.loads(raw)["code"]), (403, "forbidden"))
        self.assertEqual(self.call("POST", "/api/v1/admin/accounts/a1/remove", "pa")[0], 200)
        self.assertEqual(self.calls, ["a1"])


class AccountsPageSourceTest(unittest.TestCase):
    def setUp(self):
        self.src = W_SRC.page("Accounts")

    def test_write_buttons_only_for_admin(self):
        self.assertIn("{isAdmin && <Button type=\"primary\" icon={<PlusOutlined />}", self.src)      # 入池按钮
        self.assertIn("...(isAdmin ? [{ title: '', key: 'op'", self.src)                              # 每行的操作菜单

    def test_write_calls_only_hit_admin_account_paths(self):
        self.assertIn("const BASE = '/api/v1/admin/accounts/'", self.src)
        self.assertEqual(self.src.count("'/api/v1/"), 2)      # 读账号页数据 + BASE
        self.assertIn("method: 'PUT'", self.src)
        self.assertIn("'/remove', { method: 'POST', body: { immediate: removeImmediate } }", self.src)
        self.assertIn("'/overage', { method: 'POST'", self.src)

    def test_slot_cell_shows_model_count(self):
        # 账号页的槽格里显示号池自动探测到的模型数（数据来自 /api/v1/web/accounts 的 slots[].models，不额外发请求）
        self.assertIn("s.models", self.src)
        self.assertIn("models.length", self.src)

    def test_summary_line_names_every_over_quota_slot_with_the_real_percent(self):
        # 原来的两张大卡（用得最多、超额最多）合成顶部一行摘要；超额点名来自 summarize（有单测：号 kiro-02 用了 151%）
        self.assertIn("summarize(items)", self.src)
        self.assertIn("sum.over.slice(0, 3)", self.src)
        self.assertNotIn("bigCard", self.src)

    def test_remove_needs_the_typed_alias(self):
        self.assertIn("disabled: !removeFor || confirmText !== removeFor.alias", self.src)

    def test_labels_rule_matches_the_server(self):
        from poolsvc import routes_accounts
        self.assertEqual(routes_accounts._LABEL_RE.pattern, "^[A-Za-z0-9_-]{1,32}$")
        self.assertIn("const LABEL_RE = /^[A-Za-z0-9_-]{1,32}$/", W_SRC.src("lib/format.js"))

    def test_features_without_a_backend_are_disabled_not_faked(self):
        # 强制收回单台设备、导出 CSV、批量操作、每日曲线：按钮是灰的并标「待后端」，没有对应的接口调用
        self.assertGreaterEqual(self.src.count("<Pending"), 4)
        self.assertNotIn("/reclaim", self.src)
        self.assertNotIn("/export", self.src)


def http_ts(ts):
    from poolsvc.http_app import rfc3339
    return rfc3339(ts)


class ReloginReadingStateTest(AccountsDataTest):
    def test_relogin_reading_is_always_stale_and_tagged(self):
        now = self.clock.now()
        self.add_account("a1", status="relogin", used=321, limit=1000, read_at=now)
        item = self.items()["items"][0]
        self.assertEqual((item["reading_state"], item["reading_stale"]), ("relogin_stale", True))
        self.assertEqual((item["slots"][0]["reading_state"], item["slots"][0]["reading_stale"]), ("relogin_stale", True))


class ReloginReadingPageTest(AccountsPageSourceTest):
    def test_relogin_stale_uses_bilingual_unavailable_reading_text(self):
        # 文字在 lib/accounts.js 的 reloginReadingText 里（accounts.test.js 断言中英文）；页面先走这句再看有没有读数
        self.assertIn("const relogin = reloginReadingText(s);", self.src)
        self.assertLess(self.src.index("reloginReadingText(s)"), self.src.index("if (!s.reading_at)"))


if __name__ == "__main__":
    unittest.main()
