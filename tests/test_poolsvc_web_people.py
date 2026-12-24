"""管理网页 B：人员和设备页的数据接口 /api/v1/web/people 和页面文件。"""
import io
import json
import os
import shutil
import subprocess
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
import _poolsvc_web_src as W_SRC
from poolsvc import auth, config, db, http_app, routes_web_b

DEV_TOKEN = "dev-token-PLAINTEXT-abcdef123456"


class WebCase(S.PoolCase):
    """只挂 routes_web_b 的最小服务；用 App.handle 直接打请求，不起端口。"""

    def setUp(self):
        super().setUp()
        self.cfg = config.load(overrides={"data_dir": self.tmp})
        self.app = http_app.App(self.cfg, self.key, clock=self.clock.now)
        routes_web_b.register(self.app)
        now = self.clock.now()
        db.add_person(self.conn, "pa", "管理员甲", now=now, role="admin")
        db.add_person(self.conn, "pv", "查看者乙", now=now, role="viewer")
        db.add_person(self.conn, "pu", "成员丙", now=now, role="user")
        self.sessions = {}
        for pid in ("pa", "pv", "pu"):
            self.sessions[pid] = auth.create_web_session(self.conn, pid, now=now, ttl=10 * 365 * 86400)
        db.add_device(self.conn, "dev-pa", "pa", DEV_TOKEN, now=now)
        self.conn.execute("UPDATE devices SET name='笔记本', os='macOS' WHERE id='dev-pa'")

    def get(self, path, who="pa", method="GET"):
        headers = {"Cookie": "%s=%s" % (auth.SESSION_COOKIE, self.sessions[who])} if who else {}
        resp = self.app.handle(method, path, headers, 0, io.BytesIO(b""))
        return resp.status, json.loads(resp.body.decode("utf-8")), resp

    def add_usage(self, rid, person, device, account, credit, when=None):
        end = when if when is not None else self.clock.now() - 60
        self.conn.execute("INSERT INTO usage(report_id, period_start, period_end, person_id, device_id, account_id, credit) VALUES (?,?,?,?,?,?,?)",
                          (rid, end - 600, end, person, device, account, credit))

    def add_account(self, aid, alias, **kw):
        self.conn.execute(
            "INSERT INTO accounts(id, alias, token_cipher, created_at, updated_at, last_lease_at, status) "
            "VALUES(?,?,?,?,?,?,?)",
            (aid, alias, b"CIPHER-BYTES-SECRET", self.clock.now(), self.clock.now(),
             kw.get("last_lease_at"), kw.get("status", "available")))


class PeopleDataTest(WebCase):
    def setUp(self):
        super().setUp()
        now = self.clock.now()
        db.add_device(self.conn, "dev-pu1", "pu", "tok-pu1", now=now)
        db.add_device(self.conn, "dev-pu2", "pu", "tok-pu2", now=now)
        self.conn.execute("UPDATE devices SET name='台式机', os='Linux', revoked=1 WHERE id='dev-pu2'")
        self.add_account("acc1", "号一")
        self.add_account("acc2", "号二")
        self.add_usage("r1", "pu", "dev-pu1", "acc1", 10.5)
        self.add_usage("r2", "pu", "dev-pu1", "acc1", 4.5)
        self.add_usage("r3", "pu", "dev-pu1", "acc2", 7)
        self.add_usage("r4", "pa", "dev-pa", "acc1", 3)
        self.add_usage("old", "pu", "dev-pu1", "acc1", 999, when=self.clock.now() - 90 * 86400)  # 不是本月

    def test_rows_match_database(self):
        st, d, _ = self.get("/api/v1/web/people")
        self.assertEqual(st, 200)
        self.assertIsNone(d["next_cursor"])
        by = {p["person_id"]: p for p in d["items"]}
        self.assertEqual(sorted(by), ["pa", "pu", "pv"])
        self.assertEqual(by["pu"]["name"], "成员丙")
        self.assertEqual(by["pu"]["role"], "member")      # 库里叫 user，接口叫 member
        self.assertEqual(by["pa"]["role"], "admin")
        self.assertEqual(by["pu"]["status"], "active")
        self.assertEqual(by["pu"]["month_usage"], [{"account_id": "acc1", "alias": "号一", "credit": 15.0},
                                                    {"account_id": "acc2", "alias": "号二", "credit": 7}])
        self.assertEqual(by["pa"]["month_usage"], [{"account_id": "acc1", "alias": "号一", "credit": 3}])
        self.assertEqual(by["pv"]["devices"], [])
        self.assertEqual(by["pv"]["month_usage"], [])
        devs = {x["device_id"]: x for x in by["pu"]["devices"]}
        self.assertEqual(sorted(devs), ["dev-pu1", "dev-pu2"])
        self.assertTrue(devs["dev-pu2"]["revoked"])
        self.assertFalse(devs["dev-pu1"]["revoked"])
        self.assertEqual(devs["dev-pu2"]["os"], "Linux")
        self.assertEqual(by["pa"]["devices"][0]["name"], "笔记本")

    def test_device_month_credit_is_its_own_not_the_person_total(self):
        self.add_usage("r5", "pu", "dev-pu2", "acc1", 2)
        self.add_usage("old2", "pu", "dev-pu2", "acc1", 50, when=self.clock.now() - 90 * 86400)
        _, d, _ = self.get("/api/v1/web/people")
        dev = {x["device_id"]: x for p in d["items"] for x in p["devices"]}
        self.assertEqual(dev["dev-pu1"]["month_credit"], 22)
        self.assertEqual(dev["dev-pu2"]["month_credit"], 2)
        self.assertEqual(dev["dev-pa"]["month_credit"], 3)

    def test_device_without_month_report_has_no_credit_not_zero(self):
        db.add_device(self.conn, "dev-none", "pu", "tok-none", now=self.clock.now())
        self.add_usage("old3", "pu", "dev-none", "acc1", 9, when=self.clock.now() - 90 * 86400)
        _, d, _ = self.get("/api/v1/web/people")
        dev = {x["device_id"]: x for p in d["items"] for x in p["devices"]}
        self.assertIsNone(dev["dev-none"]["month_credit"])

    def test_last_report_time_is_latest_usage_end(self):
        _, d, _ = self.get("/api/v1/web/people")
        dev = {x["device_id"]: x for p in d["items"] for x in p["devices"]}
        self.assertEqual(dev["dev-pu1"]["last_report_at"], http_app.rfc3339(self.clock.now() - 60))
        self.assertIsNone(dev["dev-pu2"]["last_report_at"])      # 从没上报

    def test_response_has_no_token_hash_cipher_or_email(self):
        self.conn.execute("UPDATE people SET feishu_id='ou_secret_id' WHERE id='pa'")
        _, _, resp = self.get("/api/v1/web/people")
        text = resp.body.decode("utf-8")
        for bad in (DEV_TOKEN, "tok-pu1", "CIPHER", "token", "feishu", "ou_secret_id", "@"):
            self.assertNotIn(bad, text)
        h = self.conn.execute("SELECT token_hash FROM devices WHERE id='dev-pa'").fetchone()[0]
        self.assertNotIn(h, text)

    def test_paging(self):
        _, d1, _ = self.get("/api/v1/web/people?limit=2")
        self.assertEqual([p["person_id"] for p in d1["items"]], ["pa", "pu"])
        self.assertEqual(d1["next_cursor"], "pu")
        _, d2, _ = self.get("/api/v1/web/people?limit=2&cursor=pu")
        self.assertEqual([p["person_id"] for p in d2["items"]], ["pv"])
        self.assertIsNone(d2["next_cursor"])
        self.assertEqual(self.get("/api/v1/web/people?limit=0")[0], 400)
        self.assertEqual(self.get("/api/v1/web/people?limit=abc")[0], 400)

    def test_roles(self):
        self.assertEqual(self.get("/api/v1/web/people", who="pv")[0], 200)     # 查看者能看
        st, d, _ = self.get("/api/v1/web/people", who="pu")                    # 普通成员不能看
        self.assertEqual((st, d["code"]), (403, "forbidden"))
        st, d, _ = self.get("/api/v1/web/people", who=None)
        self.assertEqual((st, d["code"]), (401, "token_missing"))

    def test_device_token_also_works_and_page_is_read_only(self):
        resp = self.app.handle("GET", "/api/v1/web/people", {"Authorization": "Bearer " + DEV_TOKEN}, 0, io.BytesIO())
        self.assertEqual(resp.status, 200)
        for method in ("POST", "PUT", "DELETE"):       # 本页数据接口不提供任何改动
            st, _, _ = self.get("/api/v1/web/people", method=method)
            self.assertEqual(st, 404)


class PeoplePageFileTest(unittest.TestCase):
    def setUp(self):
        self.src = W_SRC.page("People")

    def test_page_contract_and_testids(self):
        self.assertIn("import('./pages/People.jsx')", W_SRC.src("App.jsx"))
        self.assertIn("'/api/v1/web/people'", self.src)
        self.assertIn("'people-row-' + d.device_id", self.src)
        self.assertIn("'people-menu-' + d.device_id", self.src)

    def test_revoke_only_for_admin_and_calls_revoke_api(self):
        self.assertIn("...(isAdmin ? [{ title: '', key: 'op'", self.src)
        self.assertIn("/api/v1/admin/devices/", self.src)
        self.assertIn("method: 'POST'", self.src)
        self.assertIn("!d.revoked", self.src)

    def test_page_has_no_token_and_no_raw_html_insertion(self):
        self.assertEqual(W_SRC.hits(self.src, W_SRC.RAW_HTML), [])
        self.assertEqual(W_SRC.hits(self.src, W_SRC.TOKEN_FIELDS, ignore_case=True), [])

    def test_features_without_a_backend_are_disabled_not_faked(self):
        self.assertGreaterEqual(self.src.count("<Pending"), 2)
        self.assertIn("disabled: true", self.src)       # 菜单里的「强制收回」是灰的


if __name__ == "__main__":
    unittest.main()
