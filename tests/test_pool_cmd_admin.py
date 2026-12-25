"""sk pool 管理命令（T20）：push、import、list、devices、log、revoke。

对本机假池服务（自签证书只加进客户端信任）。list 的假响应和断言用同一份数据，数据按
api-contract.md 8.3 的字段写，保证命令读的字段和网页账号接口一致。令牌不进命令行参数和输出。
"""
from __future__ import annotations

import base64
import json
import os
import re
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import _support

import account_store
import export_import
import i18n
import pool_client
import pool_cmd
import pool_cmd_admin
import settings
import test_pool_client
from test_pool_client import FakePool

DEVICE_TOKEN = "dtok_Zk3Qx9aB7mN2pLw8"
PASSWORD = "export-pass-1"
ACCOUNT_TOKEN_TEXT = '{"token":"abc"}'          # push 测试写入库 auth_kv 的当前账号令牌（Mac 以库为准）
WEB_ACCOUNT_FIELDS = {"account_id", "alias", "labels", "status", "used", "limit", "overage", "reset_at",
                      "reading_at", "reading_stale", "last_borrowed_at", "user_count", "users", "in_review"}

# 8.3 GET /api/v1/web/accounts 的 items：list 的假响应和断言都用它
WEB_ACCOUNTS = [
    {"account_id": "acc_a1", "alias": "pool-a", "labels": ["team_a", "backup"], "status": "available",
     "used": 120.5, "limit": 1000, "overage": 0, "reset_at": "2027-01-01T00:00:00Z",
     "reading_at": "2026-12-16T09:30:00Z", "reading_stale": False, "last_borrowed_at": None,
     "user_count": 2, "users": [{"person_id": "p1", "person_name": "甲", "devices": ["mac1"]},
                                {"person_id": "p2", "person_name": "乙", "devices": ["mac2"]}],
     "in_review": False},
    {"account_id": "acc_b2", "alias": "pool-b", "labels": [], "status": "needs_relogin",
     "used": 1030, "limit": 1000, "overage": 30, "reset_at": None, "reading_at": None,
     "reading_stale": True, "last_borrowed_at": "2026-12-10T00:00:00Z", "user_count": 0, "users": [],
     "in_review": True},
]
DEVICES = [
    {"device_id": "dev_1", "name": "mac1", "os": "darwin", "person_id": "p1", "person_name": "甲",
     "revoked": False, "last_renew_at": "2026-12-16T09:00:00Z", "last_report_at": None,
     "lease_id": "l1", "account_id": "acc_a1", "alias": "pool-a"},
    {"device_id": "dev_2", "name": "old", "os": "linux", "person_id": "p2", "person_name": "乙",
     "revoked": True, "last_renew_at": None, "last_report_at": None,
     "lease_id": None, "account_id": None, "alias": None},
]
AUDIT = [
    {"audit_id": "a2", "ts": "2026-12-16T09:00:00Z", "actor": "p1", "actor_name": "甲",
     "action": "account_push", "target": "acc_a1", "before": None, "after": {"alias": "pool-a"}},
    {"audit_id": "a1", "ts": "2026-12-15T09:00:00Z", "actor": "p2", "actor_name": "乙",
     "action": "device_revoke", "target": "dev_2", "before": None, "after": None},
]


def setUpModule():
    test_pool_client.setUpModule()


def tearDownModule():
    test_pool_client.tearDownModule()


class SeqDict(dict):
    """响应表：值是列表时按次序取（最后一个一直重复），用来测翻页。"""

    def get(self, key, default=None):
        value = dict.get(self, key, default)
        if isinstance(value, list):
            return value.pop(0) if len(value) > 1 else value[0]
        return value


def err(status, code):
    return (status, {"code": code, "message": "x", "request_id": "r"}, {})


class AdminCase(_support.TempCase):
    def setUp(self):
        super().setUp()
        self.pool = FakePool()
        self.pool.responses = SeqDict()
        self.addCleanup(self.pool.close)
        with open(settings._path(), "w", encoding="utf-8") as f:
            json.dump({"pool_url": self.pool.url}, f)
        pool_client.save_token(DEVICE_TOKEN)
        for target, name, value in ((pool_cmd_admin, "_CONTEXT", test_pool_client.trusting_context()),
                                    (pool_cmd_admin, "_store", lambda: self.store),
                                    (pool_cmd_admin, "_passphrase", lambda: PASSWORD)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.lines = []

    def out(self, text):
        self.lines.append(text)

    def run_cmd(self, sub, *args):
        return pool_cmd_admin.run(sub, list(args), self.out)

    @property
    def text(self):
        return "\n".join(self.lines)

    def last(self):
        return self.pool.requests[-1]

    def save_two(self):
        """本机存两个账号（同一套假登录存两个名字）。返回 .skex 文件路径。"""
        text2 = _support.WHOAMI.replace("@", "2@", 1) if "@" in _support.WHOAMI else _support.WHOAMI
        ok1, _ = self.store.save_account("one")
        ok2, _ = _support.save_backup(self.store, self.db, "two", "tok2", text2)
        self.assertTrue(ok1 and ok2)
        path = os.path.join(self.tmp, "a.skex")
        with open(path, "wb") as f:
            f.write(export_import.ExportImport(self.store).export_bytes(PASSWORD))
        return path

    def assert_no_secret_in_output(self):
        self.assertNotIn(DEVICE_TOKEN, self.text)
        self.assertNotIn("Bearer", self.text)
        self.assertNotIn("data_b64", self.text)
        self.assertNotIn(ACCOUNT_TOKEN_TEXT.encode().hex(), self.text)


class ContractFixtureTests(unittest.TestCase):
    def test_fixture_follows_contract_8_3_fields(self):
        for item in WEB_ACCOUNTS:
            self.assertEqual(set(item), WEB_ACCOUNT_FIELDS)


class ListTests(AdminCase):
    def test_numbers_match_the_web_accounts_response(self):
        self.pool.responses[("GET", "/api/v1/web/accounts")] = (200, {"items": WEB_ACCOUNTS, "next_cursor": None}, {})
        self.assertEqual(self.run_cmd("list"), 0)
        self.assertEqual(self.last()["path"], "/api/v1/web/accounts")
        self.assertEqual(self.lines[0], "池里共 2 个账号")
        for line, item in zip(self.lines[1:], WEB_ACCOUNTS):
            shown = lambda v: str(int(v)) if isinstance(v, float) and v == int(v) else str(v)
            self.assertIn(f"已用 {shown(item['used'])}/{shown(item['limit'])}", line)
            self.assertIn(f"超额 {shown(item['overage'])}", line)
            self.assertIn(f"在用 {item['user_count']} 人", line)
            self.assertIn(item["status"], line)
            self.assertIn(item["alias"], line)
            self.assertIn(item["account_id"], line)
            self.assertEqual(("读数过期" in line), item["reading_stale"])
            for label in item["labels"]:
                self.assertIn(label, line)
        self.assert_no_secret_in_output()

    def test_follows_next_cursor_and_sends_limit(self):
        self.pool.responses[("GET", "/api/v1/web/accounts")] = [
            (200, {"items": WEB_ACCOUNTS[:1], "next_cursor": "c2"}, {}),
            (200, {"items": WEB_ACCOUNTS[1:], "next_cursor": None}, {})]
        self.assertEqual(self.run_cmd("list", "--limit", "1"), 0)
        queries = [parse_qs(urlsplit(r["target"]).query) for r in self.pool.requests]
        self.assertEqual(queries[0]["limit"], ["1"])
        self.assertEqual(queries[1]["cursor"], ["c2"])
        self.assertEqual(self.lines[0], "池里共 2 个账号")

    def test_viewer_can_list(self):
        # 查看者读网页账号接口不会被拒；服务端回 200 就照常显示
        self.pool.responses[("GET", "/api/v1/web/accounts")] = (200, {"items": [], "next_cursor": None}, {})
        self.assertEqual(self.run_cmd("list"), 0)

    def test_list_shows_why_not_lent_like_the_page(self):
        """不借出的号，sk list 写出和网页同一个原因（接口的 lendable、why）；老服务不带这两个字段时不写。"""
        items = [{"account_id": "a1", "alias": "x", "status": "available", "used": 10012, "limit": 10000,
                  "overage": 5, "user_count": 0, "labels": [], "reading_stale": False,
                  "lendable": False, "why": "stop_line", "why_text": "已用到停借线"},
                 {"account_id": "a2", "alias": "y", "status": "available", "used": 1, "limit": 10000,
                  "overage": 0, "user_count": 3, "labels": [], "reading_stale": False,
                  "lendable": False, "why": "devices_full", "max_devices": 3},
                 {"account_id": "a3", "alias": "z", "status": "available", "used": 1, "limit": 10000,
                  "overage": 0, "user_count": 0, "labels": [], "reading_stale": False}]
        self.pool.responses[("GET", "/api/v1/web/accounts")] = (200, {"items": items, "next_cursor": None}, {})
        lines = []
        self.assertEqual(pool_cmd_admin.run("list", [], out=lines.append), 0)
        text = "\n".join(lines)
        self.assertIn(i18n.t("pool.admin_not_lent", why=i18n.t("pool.admin_why_stop_line")), lines[1])
        self.assertIn(i18n.t("pool.admin_why_devices_full", max=3), lines[2])
        self.assertNotIn(i18n.t("pool.admin_not_lent", why="").strip(), lines[3])
        self.assertIn("a3", text)

    def test_bad_limit_and_unknown_option_make_no_request(self):
        self.assertEqual(self.run_cmd("list", "--limit", "0"), 1)
        self.assertEqual(self.run_cmd("list", "--limit", "9999"), 1)
        self.assertEqual(self.run_cmd("list", "--nope"), 2)
        self.assertEqual(self.pool.requests, [])


class PushTests(AdminCase):
    def test_push_sends_current_login_with_labels(self):
        _support.set_token(self.db, ACCOUNT_TOKEN_TEXT)   # kiro-cli 3.14 活跃令牌在库 auth_kv
        self.pool.responses[("POST", "/api/v1/admin/accounts/push")] = (
            200, {"account_id": "x", "result": "created", "status": "available"}, {})
        code = self.run_cmd("push", "--alias", "pool-a", "--label", "team_a,backup", "--label", "x")
        self.assertEqual(code, 0, self.text)
        req = self.last()
        body = json.loads(req["body"])
        self.assertRegex(body["account_id"], r"^acc_[0-9a-f]{16}$")
        self.assertEqual(body["alias"], "pool-a")
        self.assertEqual(body["labels"], ["team_a", "backup", "x"])
        self.assertEqual(body["credential"]["kind"], "full")
        files = json.loads(base64.b64decode(body["credential"]["data_b64"]))["accounts"]["pool-a"]
        self.assertEqual(sorted(files), ["auth_kv.tsv", "devreg.hex", "state.tsv", "token.hex", "whoami.json"])
        token_hex = base64.b64decode(files["token.hex"]).decode()
        self.assertEqual(bytes.fromhex(token_hex).decode().strip(), ACCOUNT_TOKEN_TEXT)
        self.assertIn("已入池：pool-a", self.text)
        self.assertIn("新建", self.text)
        self.assert_no_secret_in_output()

    def test_same_login_gives_same_account_id_and_default_alias_is_not_an_email(self):
        self.pool.responses[("POST", "/api/v1/admin/accounts/push")] = (
            200, {"account_id": "x", "result": "updated", "status": "available"}, {})
        self.run_cmd("push")
        self.run_cmd("push")
        first, second = (json.loads(r["body"]) for r in self.pool.requests)
        self.assertEqual(first["account_id"], second["account_id"])
        self.assertNotIn("@", first["alias"])
        self.assertIn("更新", self.text)

    def test_default_alias_is_email_local_part(self):
        self.pool.responses[("POST", "/api/v1/admin/accounts/push")] = (
            200, {"account_id": "x", "result": "created", "status": "available"}, {})
        self.run_cmd("push")
        self.assertEqual(json.loads(self.last()["body"])["alias"], "test.user")

    def test_default_alias_falls_back_when_email_is_missing_or_unusable(self):
        aid = "acc_0123456789abcdef"
        self.assertEqual(pool_cmd_admin._default_alias(aid, {"email": ""}), "acct-012345")
        self.assertEqual(pool_cmd_admin._default_alias(aid), "acct-012345")
        self.assertEqual(pool_cmd_admin._default_alias(aid, {"email": "@example.com"}), "acct-012345")
        self.assertEqual(pool_cmd_admin._default_alias(aid, {"email": "x" * 65 + "@example.com"}), "acct-012345")
        self.assertEqual(pool_cmd_admin._default_alias(aid, {"email": "kiro-01@example.com"}), "kiro-01")

    def test_device_token_only_in_header_not_in_target_or_body(self):
        self.pool.responses[("POST", "/api/v1/admin/accounts/push")] = (
            200, {"account_id": "x", "result": "created", "status": "available"}, {})
        self.run_cmd("push")
        req = self.last()
        self.assertEqual(req["headers"]["Authorization"], "Bearer " + DEVICE_TOKEN)
        self.assertNotIn(DEVICE_TOKEN, req["target"])
        self.assertNotIn(DEVICE_TOKEN.encode(), req["body"])

    def test_viewer_gets_no_permission(self):
        self.pool.responses[("POST", "/api/v1/admin/accounts/push")] = err(403, "forbidden")
        self.assertEqual(self.run_cmd("push"), 1)
        self.assertIn("无权限", self.text)
        self.assert_no_secret_in_output()

    def test_bad_alias_or_label_make_no_request(self):
        self.assertEqual(self.run_cmd("push", "--alias", "me@example.com"), 1)
        self.assertEqual(self.run_cmd("push", "--label", "bad label"), 1)
        self.assertEqual(self.run_cmd("push", "--alias"), 2)
        self.assertEqual(self.pool.requests, [])

    def test_not_logged_in_makes_no_request(self):
        self.store.cli_runner = _support.fake_cli(output="")
        self.assertEqual(self.run_cmd("push"), 1)
        self.assertEqual(self.pool.requests, [])

    def test_unreachable_is_reported_as_connection_problem(self):
        self.pool.responses[("POST", "/api/v1/admin/accounts/push")] = err(503, "service_unavailable")
        self.assertEqual(self.run_cmd("push"), 1)
        self.assertIn("连不上", self.text)

    def test_no_pool_url_asks_to_set_it(self):
        with open(settings._path(), "w", encoding="utf-8") as f:
            json.dump({"pool_url": ""}, f)
        self.assertEqual(self.run_cmd("push"), 1)
        self.assertIn("号池地址", self.text)
        self.assertEqual(self.pool.requests, [])


class LeaveTests(AdminCase):
    """sk pool leave：卸载前用设备令牌告诉号池「我走了」。送达或本来就已吊销返回 0，没送达返回 1，没加入过返回 0 且不发请求。"""
    PATH = ("POST", "/api/v1/device/leave")

    def test_sends_the_leave_call_with_the_device_token(self):
        self.pool.responses[self.PATH] = (200, {"device_id": "d", "revoked_leases": 1}, {})
        self.assertEqual(self.run_cmd("leave"), 0)
        self.assertEqual(self.last()["path"], "/api/v1/device/leave")
        self.assertEqual(self.last()["headers"]["Authorization"], "Bearer " + DEVICE_TOKEN)
        self.assertIn("已吊销", self.text)
        self.assert_no_secret_in_output()

    def test_already_revoked_counts_as_done(self):
        self.pool.responses[self.PATH] = err(401, "device_revoked")
        self.assertEqual(self.run_cmd("leave"), 0)

    def test_unreachable_and_rejected_return_1(self):
        for resp in (err(503, "service_unavailable"), err(500, "internal")):
            self.pool.responses[self.PATH] = resp
            self.assertEqual(self.run_cmd("leave"), 1)

    def test_not_joined_sends_nothing_and_returns_0(self):
        os.remove(pool_client.token_path())
        self.assertEqual(self.run_cmd("leave"), 0)
        self.assertEqual(self.pool.requests, [])

    def test_extra_arguments_are_a_usage_error(self):
        self.assertEqual(self.run_cmd("leave", "x"), 2)
        self.assertEqual(self.pool.requests, [])


class ContributeTests(AdminCase):
    """sk pool contribute：本机的号放进号池，设备令牌就够；有一个没成功就返回 1（安装脚本据此什么都不清）。"""
    PATH = ("POST", "/api/v1/device/accounts/contribute")

    def test_sends_every_saved_account_to_the_device_endpoint_without_secrets_in_output(self):
        self.save_two()
        self.pool.responses[self.PATH] = (200, {"results": [
            {"account_id": "a", "result": "created", "error_code": None},
            {"account_id": "b", "result": "exists", "error_code": None}]}, {})
        self.assertEqual(self.run_cmd("contribute"), 0)
        self.assertEqual(self.last()["path"], "/api/v1/device/accounts/contribute")
        body = json.loads(self.last()["body"])
        self.assertEqual(len(body["items"]), 2)
        for item in body["items"]:
            self.assertRegex(item["account_id"], r"^acc_[0-9a-f]{16}$")
            self.assertEqual(item["credential"]["kind"], "full")
        self.assertIn("新放入 1 个，号池里已有 1 个，失败 0 个", self.text)
        self.assert_no_secret_in_output()

    def test_current_login_not_saved_is_named_from_email_and_marked_auto(self):
        self.pool.responses[self.PATH] = (200, {"results": [
            {"account_id": "a", "result": "created", "error_code": None}]}, {})
        items, _ = pool_cmd_admin._contribute_items(self.store)
        cur = [i for i in items if i["alias"] == "test.user"]
        self.assertEqual(len(cur), 1, items)
        self.assertIs(cur[0].get("alias_auto"), True)

    def test_one_failed_account_makes_the_command_fail_and_names_it(self):
        self.save_two()
        self.pool.responses[self.PATH] = (200, {"results": [
            {"account_id": "a", "result": "created", "error_code": None},
            {"account_id": "b", "result": "failed", "error_code": "no_refresh_token"}]}, {})
        self.assertEqual(self.run_cmd("contribute"), 1)
        self.assertIn("失败：b（no_refresh_token）", self.text)

    def test_exists_with_a_dead_pool_copy_fails_and_tells_to_log_in_again(self):
        self.save_two()
        self.pool.responses[self.PATH] = (200, {"results": [
            {"account_id": "a", "result": "created", "error_code": None},
            {"account_id": "b", "result": "exists", "error_code": None, "status": "relogin"}]}, {})
        self.assertEqual(self.run_cmd("contribute"), 1)                       # 失败：调用方据此不清本机的号
        self.assertIn("pool_relogin", self.text)
        self.assertIn("池里这个号已失效，请在页面重新登录", self.text)

    def test_exists_with_a_healthy_or_unreported_pool_copy_still_succeeds(self):
        self.save_two()
        for extra in ({"status": "available"}, {}):                           # 老服务端不带 status
            self.pool.responses[self.PATH] = (200, {"results": [
                {"account_id": "a", "result": "exists", "error_code": None, **extra},
                {"account_id": "b", "result": "exists", "error_code": None, **extra}]}, {})
            self.assertEqual(self.run_cmd("contribute"), 0)

    def test_failure_line_names_the_local_account_not_a_hash(self):
        self.save_two()
        def reply(body):
            ids = [i["account_id"] for i in json.loads(body)["items"]]
            return {"results": [{"account_id": ids[0], "result": "created"},
                                {"account_id": ids[1], "result": "failed", "error_code": "removed_in_pool"}]}
        self.pool.responses[self.PATH] = (200, reply(json.dumps({"items": [
            {"account_id": a["account_id"], "alias": a["alias"]} for a in pool_cmd_admin._contribute_items(self.store)[0]]})), {})
        self.assertEqual(self.run_cmd("contribute"), 1)
        failed = [l for l in self.lines if "失败：" in l and "removed_in_pool" in l]
        self.assertEqual(len(failed), 1)
        self.assertNotIn("acc_", failed[0])
        self.assertIn("已在号池里被移出", failed[0])

    def test_server_refusal_unreachable_and_short_reply_all_fail(self):
        self.save_two()
        for resp in (err(403, "forbidden"), err(503, "service_unavailable"),
                     (200, {"results": [{"account_id": "a", "result": "created"}]}, {})):
            self.pool.responses[self.PATH] = resp
            self.assertEqual(self.run_cmd("contribute"), 1, resp)

    def test_account_with_unreadable_identity_stops_before_any_request(self):
        self.save_two()
        os.remove(os.path.join(self.store.acct_dir("two"), "whoami.json"))
        self.assertEqual(self.run_cmd("contribute"), 1)
        self.assertEqual(self.pool.requests, [])

    def test_current_login_is_included_when_not_saved_and_not_duplicated_when_saved(self):
        self.pool.responses[self.PATH] = (200, {"results": [{"account_id": "a", "result": "created"}]}, {})
        self.assertEqual(self.run_cmd("contribute"), 0)                       # 只有当前登录，没保存
        self.assertEqual(len(json.loads(self.last()["body"])["items"]), 1)
        self.store.save_account("one")
        self.assertEqual(self.run_cmd("contribute"), 0)                       # 保存后同一个号只算一个
        self.assertEqual(len(json.loads(self.last()["body"])["items"]), 1)

    def test_no_accounts_means_no_request_and_success(self):
        with mock.patch.object(pool_cmd_admin, "_current_files", lambda s: (None, None, "x")):
            self.assertEqual(self.run_cmd("contribute"), 0)
        self.assertEqual(self.pool.requests, [])

    def test_extra_arguments_are_a_usage_error(self):
        self.assertEqual(self.run_cmd("contribute", "--nope"), 2)
        self.assertEqual(self.pool.requests, [])

    def test_does_not_change_local_accounts(self):
        self.save_two()
        before = sorted(self.store.names())
        self.pool.responses[self.PATH] = (200, {"results": [{"account_id": "a", "result": "created"}] * 2}, {})
        self.run_cmd("contribute")
        self.assertEqual(sorted(self.store.names()), before)


class ImportTests(AdminCase):
    def test_import_sends_each_account_and_counts_results(self):
        path = self.save_two()
        self.pool.responses[("POST", "/api/v1/admin/accounts/import")] = (200, {"results": [
            {"account_id": "a", "result": "created", "error_code": None},
            {"account_id": "b", "result": "failed", "error_code": "invalid_request"}]}, {})
        code = self.run_cmd("import", path)
        body = json.loads(self.last()["body"])
        self.assertEqual(len(body["items"]), 2)
        for item in body["items"]:
            self.assertRegex(item["account_id"], r"^acc_[0-9a-f]{16}$")
            self.assertEqual(item["credential"]["kind"], "full")
        self.assertEqual(code, 1)
        self.assertIn("新建 1 个，更新 0 个，失败 1 个", self.text)
        self.assert_no_secret_in_output()

    def test_import_splits_into_batches(self):
        path = self.save_two()
        self.pool.responses[("POST", "/api/v1/admin/accounts/import")] = (200, {"results": []}, {})
        with mock.patch.object(pool_cmd_admin, "BATCH", 1):
            self.run_cmd("import", path)
        self.assertEqual([len(json.loads(r["body"])["items"]) for r in self.pool.requests], [1, 1])

    def test_wrong_password_and_missing_file_make_no_request(self):
        path = self.save_two()
        with mock.patch.object(pool_cmd_admin, "_passphrase", lambda: "wrong"):
            self.assertEqual(self.run_cmd("import", path), 1)
        self.assertEqual(self.run_cmd("import", os.path.join(self.tmp, "none.skex")), 1)
        self.assertEqual(self.run_cmd("import"), 2)
        self.assertEqual(self.pool.requests, [])

    def test_viewer_gets_no_permission(self):
        path = self.save_two()
        self.pool.responses[("POST", "/api/v1/admin/accounts/import")] = err(403, "forbidden")
        self.assertEqual(self.run_cmd("import", path), 1)
        self.assertIn("无权限", self.text)

    def test_import_does_not_change_local_accounts(self):
        path = self.save_two()
        before = sorted(self.store.names())
        self.pool.responses[("POST", "/api/v1/admin/accounts/import")] = (200, {"results": []}, {})
        self.run_cmd("import", path)
        self.assertEqual(sorted(self.store.names()), before)


class DevicesLogRevokeTests(AdminCase):
    def test_devices_shows_rows_and_passes_filters(self):
        self.pool.responses[("GET", "/api/v1/admin/devices")] = (200, {"items": DEVICES, "next_cursor": None}, {})
        self.assertEqual(self.run_cmd("devices", "--person", "p1", "--all"), 0)
        query = parse_qs(urlsplit(self.last()["target"]).query)
        self.assertEqual(query["person_id"], ["p1"])
        self.assertEqual(query["include_revoked"], ["true"])
        self.assertEqual(self.lines[0], "共 2 台设备")
        self.assertIn("dev_1", self.lines[1])
        self.assertIn("pool-a", self.lines[1])
        self.assertIn("已吊销", self.lines[2])
        self.assert_no_secret_in_output()

    def test_log_shows_rows_and_passes_filters(self):
        self.pool.responses[("GET", "/api/v1/admin/audit")] = (200, {"items": AUDIT, "next_cursor": None}, {})
        self.assertEqual(self.run_cmd("log", "--actor", "p1", "--action", "account_push", "--target", "acc_a1",
                                      "--from", "2026-12-01T00:00:00Z", "--to", "2026-12-17T00:00:00Z",
                                      "--limit", "10"), 0)
        query = parse_qs(urlsplit(self.last()["target"]).query)
        self.assertEqual((query["actor"], query["action"], query["target"], query["limit"]),
                         (["p1"], ["account_push"], ["acc_a1"], ["10"]))
        self.assertEqual((query["from"], query["to"]), (["2026-12-01T00:00:00Z"], ["2026-12-17T00:00:00Z"]))
        self.assertEqual(self.lines[0], "共 2 条记录")
        self.assertIn("account_push", self.lines[1])
        self.assertIn("甲", self.lines[1])
        self.assertNotIn("before", self.text)

    def test_revoke_reports_counts(self):
        self.pool.responses[("POST", "/api/v1/admin/devices/dev_1/revoke")] = (
            200, {"device_id": "dev_1", "revoked_leases": 1, "accounts_marked_relogin": ["acc_a1"]}, {})
        self.assertEqual(self.run_cmd("revoke", "dev_1"), 0)
        self.assertIn("已吊销设备 dev_1：收回 1 个租约。在线设备 1 分钟内收回；关机的设备最晚 1 小时", self.text)

    def test_viewer_revoke_gets_no_permission(self):
        self.pool.responses[("POST", "/api/v1/admin/devices/dev_1/revoke")] = err(403, "forbidden")
        self.assertEqual(self.run_cmd("revoke", "dev_1"), 1)
        self.assertIn("无权限", self.text)

    def test_revoke_not_found_and_bad_id(self):
        self.pool.responses[("POST", "/api/v1/admin/devices/dev_9/revoke")] = err(404, "not_found")
        self.assertEqual(self.run_cmd("revoke", "dev_9"), 1)
        self.assertIn("没有这一项", self.text)
        self.assertEqual(self.run_cmd("revoke", "a/b"), 1)       # 路径里不许带斜杠
        self.assertEqual(self.run_cmd("revoke"), 2)

    def test_revoked_device_token_tells_user_to_join_again(self):
        self.pool.responses[("GET", "/api/v1/admin/devices")] = err(401, "token_invalid")
        self.assertEqual(self.run_cmd("devices"), 1)
        self.assertIn("pool join", self.text)


class RoutingTests(AdminCase):
    def test_sk_pool_entry_routes_to_admin_module(self):
        self.pool.responses[("GET", "/api/v1/web/accounts")] = (200, {"items": WEB_ACCOUNTS, "next_cursor": None}, {})
        self.assertEqual(pool_cmd.run(["list"], self.out), 0)
        self.assertEqual(self.lines[0], "池里共 2 个账号")

    def test_unknown_sub_returns_usage_error(self):
        self.assertEqual(self.run_cmd("nope"), 2)
        self.assertIn("用法", self.text)

    def test_english_text_exists(self):
        import i18n
        try:
            i18n.set_ui_lang("en")
            self.assertEqual(self.run_cmd("list", "--nope"), 2)
            self.assertIn("Usage", self.text)
        finally:
            i18n.set_ui_lang("zh")


if __name__ == "__main__":
    unittest.main()
