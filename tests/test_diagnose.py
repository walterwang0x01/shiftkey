"""一键自检：十项只读检查、独立限时、网关拒绝提示和签名接口。"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

import _support
from _support import WHOAMI, ServerCase
from test_pool_state import FakeStore

import account_store
import pool_state
import diagnose
import running_check
import server


class FakeResponse:
    """支持 with 的假网关回包，不连真实服务。"""

    def __init__(self, payload, status=200):
        self.payload = payload
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class FakeGateway:
    """假的换令牌和读额度网关；可模拟 401/403。"""

    def __init__(self, token_status=200, usage_status=200):
        self.token_status = token_status
        self.usage_status = usage_status
        self.calls = []

    def __call__(self, request, timeout=None):
        self.calls.append((request, timeout))
        if isinstance(request, urllib.request.Request):
            if self.token_status != 200:
                raise urllib.error.HTTPError("http://127.0.0.1", self.token_status,
                                             "denied", {}, None)
            return FakeResponse({"token": "FAKE-GATEWAY-TOKEN"})
        return FakeResponse({"usage": {"available": True, "credits_used": 1,
                                       "credits_plan": 10, "email": "test.user@example.com"}},
                            self.usage_status)


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="shiftkey-diagnose-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        os.chmod(self.tmp, 0o700)
        self.store = FakeStore()
        # 「备份加密」这项需要的接口：可读的假钥匙串、账号目录和账号列表
        self.kc = _support.FakeKeychain()
        self.kc.backup_key_fail = 0
        self.store.keychain_runner = self.kc
        self.store.root = self.tmp
        self.store.acct_dir = lambda name: os.path.join(self.tmp, name)
        self.store.names = lambda: []
        self.cli_calls = []

        def cli(*args):
            self.cli_calls.append(args)
            if args == ("--version",):
                return "kiro-cli 9.9.9\n"
            if args == ("whoami", "-f", "json"):
                return WHOAMI
            return ""

        self.cli = cli
        self.origin = "http://127.0.0.1:1"
        self.secret = "unit-test-secret"
        proof = hmac.new(self.secret.encode(), self.origin.encode(), hashlib.sha256).hexdigest()
        self.env = {"KIROCREW_GATEWAY_ORIGIN": self.origin,
                    "KIROCREW_PROXY_SECRET": self.secret,
                    "KIROCREW_GATEWAY_ORIGIN_PROOF": proof}
        self.gateway = FakeGateway()
        self.connects = []

        def connector(host, timeout):
            self.connects.append((host, timeout))
            return True, 0.1

        self.connector = connector
        # 「Kiro Crew 对话」这一项的假结果：默认看得到 3 个对话、都空着
        self.crew_state = {"busy": False, "kind": "", "reason": "", "sessions": [],
                           "running": 0, "chats": 3}

    def crew_checker(self):
        """假的运行检查，测试里不连真的 Kiro Crew 网关。"""
        return dict(self.crew_state)

    def pgrep(self, code=0, out="", raises=None):
        """假的 pgrep：记下参数，按给定退出码和输出回话。"""
        calls = []

        def runner(args, timeout):
            calls.append(list(args))
            if raises is not None:
                raise raises
            return _support.Proc(code, out)

        runner.calls = calls
        return runner

    def good_file(self):
        """在临时配置目录里放一个 0600 文件，使权限检查为正常。"""
        path = os.path.join(self.tmp, "pool.json")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("{}")
        os.chmod(path, 0o600)

    def run_all(self, **kwargs):
        """用全部假依赖运行十项自检。"""
        options = dict(store=self.store, root=self.tmp, cli_runner=self.cli,
                       connector=self.connector, gateway_env=self.env,
                       gateway_opener=self.gateway, process_runner=self.pgrep(),
                       crew_checker=self.crew_checker, total_limit=1)
        options.update(kwargs)
        return diagnose.run(**options)

    def test_version_login_and_region_are_normal(self):
        self.assertEqual(diagnose.check_cli_version(self.cli)["status"], "ok")
        self.assertEqual(diagnose.check_login(WHOAMI)["status"], "ok")
        self.assertEqual(diagnose.check_region(self.store)["status"], "ok")
        self.assertIn("kiro-cli 9.9.9", diagnose.check_cli_version(self.cli)["detail"])

    def test_missing_version_login_and_region_are_problems(self):
        self.assertEqual(diagnose.check_cli_version(lambda *args: "")["status"], "problem")
        no_login = diagnose.check_login('{"error":"expired"}\n')
        self.assertEqual(no_login["status"], "problem")
        self.assertEqual(no_login["advice"], diagnose.login_advice())
        self.assertEqual(diagnose.check_region(type("Blank", (), {
            "current_profile": staticmethod(lambda: {"arn": ""})})())["status"], "problem")

    def test_network_all_partial_and_none(self):
        good = self.connector
        all_ok = diagnose.check_network(connector=good)
        self.assertEqual(all_ok["status"], "ok")
        self.assertIn("3 次通 3 次", all_ok["detail"])

        calls = [0]

        def partial(host, timeout):
            calls[0] += 1
            return (calls[0] % 3 != 0), 0.1

        some = diagnose.check_network(connector=partial)
        self.assertEqual(some["status"], "unstable")
        self.assertIn("3 次通 2 次", some["detail"])
        none = diagnose.check_network(connector=lambda host, timeout: (False, 0.1))
        self.assertEqual(none["status"], "problem")

    def test_all_addresses_are_connected_at_the_same_time(self):
        def slow(host, timeout):
            time.sleep(timeout)
            return False, timeout

        targets = diagnose.connection_targets()
        self.assertGreaterEqual(len(targets), 2)
        started = time.monotonic()
        result = diagnose.check_network(connector=slow, timeout=0.15, attempts=3)
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 0.3, "每个地址都卡到超时时，所有地址也要同时连")
        self.assertEqual(result["status"], "problem")
        for label, _host in targets:
            self.assertIn(f"{label}：3 次通 0 次", result["detail"])
        self.assertEqual(result["detail"].count("；"), len(targets) - 1)

    def test_slow_region_read_still_reports_a_line_for_every_network_target(self):
        # 按 1/5 缩放：代表登录区域读 3 秒、每次连接卡 6 秒。旧 8 秒时限会只剩「超时」，
        # 新 12 秒时限还能把所有地址的结果收齐。
        scale = 0.2

        def slow_region():
            time.sleep(3.0 * scale)
            return "eu-central-1"

        def slow_connect(host, timeout):
            time.sleep(6.0 * scale)
            return False, timeout

        self.store.current_login_region = slow_region
        self.good_file()
        with mock.patch.object(diagnose, "NETWORK_LIMIT", diagnose.NETWORK_LIMIT * scale):
            result = self.run_all(connector=slow_connect, total_limit=3.0)
        network = next(item for item in result["items"] if item["key"] == "network")
        targets = diagnose.connection_targets("eu-central-1")
        self.assertEqual(network["status"], "problem")
        self.assertEqual(len(network["detail"].split("；")), len(targets))
        for label, _host in targets:
            self.assertIn(f"{label}：3 次通 0 次", network["detail"])
        self.assertEqual(diagnose.NETWORK_LIMIT, 12.0)
        self.assertEqual(diagnose.TOTAL_LIMIT, 20.0)

    def test_partial_connect_is_unstable_with_a_line_per_address(self):
        def partial(host, timeout):
            return (host != "management.us-east-1.kiro.dev"), 0.05

        targets = diagnose.connection_targets()
        result = diagnose.check_network(connector=partial)
        self.assertEqual(result["status"], "unstable")
        lines = result["detail"].split("；")
        self.assertEqual(len(lines), len(targets))
        self.assertTrue(any("3 次通 0 次" in line for line in lines))
        self.assertTrue(any("3 次通 3 次" in line for line in lines))

    def test_connection_attempts_use_five_second_timeout_and_no_http(self):
        self.good_file()
        with mock.patch.object(diagnose.socket, "create_connection") as real_socket:
            self.run_all(connector=diagnose.socket_connect)
        self.assertTrue(real_socket.called)
        for call in real_socket.call_args_list:
            self.assertEqual(call.kwargs.get("timeout", call.args[1] if len(call.args) > 1 else None),
                             diagnose.CONNECTION_TIMEOUT)

    def test_crew_gateway_401_and_403_show_exact_key_expiry_advice(self):
        for status in (401, 403):
            gateway = FakeGateway(token_status=status)
            denied = diagnose.check_crew_gateway(env=self.env, opener=gateway)
            self.assertEqual(denied["status"], "problem")
            self.assertEqual(denied["advice"], diagnose.crew_key_expired())
        gateway = FakeGateway(usage_status=403)
        denied = diagnose.check_crew_gateway(env=self.env, opener=gateway)
        self.assertEqual(denied["advice"], diagnose.crew_key_expired())

    def test_crew_gateway_normal_and_boundary(self):
        self.assertEqual(diagnose.check_crew_gateway(env=self.env, opener=self.gateway)["status"], "ok")
        missing = diagnose.check_crew_gateway(env={}, opener=self.gateway)
        self.assertEqual(missing["status"], "problem")
        bad_proof = diagnose.check_crew_gateway(
            env=dict(self.env, KIROCREW_GATEWAY_ORIGIN_PROOF="wrong"), opener=self.gateway)
        self.assertEqual(bad_proof["status"], "problem")

    @unittest.skipIf(os.name == "nt", "POSIX mode-bit check")
    def test_permissions_are_checked_without_changing_them(self):
        self.good_file()
        with mock.patch.object(diagnose.os, "chmod") as chmod:
            good = diagnose.check_permissions(self.tmp)
        self.assertEqual(good["status"], "ok")
        chmod.assert_not_called()
        os.chmod(os.path.join(self.tmp, "pool.json"), 0o644)
        with mock.patch.object(diagnose.os, "chmod") as chmod:
            bad = diagnose.check_permissions(self.tmp)
        self.assertEqual(bad["status"], "problem")
        chmod.assert_not_called()

    def test_expired_backups_are_counted_and_point_to_relogin(self):
        data = pool_state.load(self.tmp)
        data["errors"][pool_state.slot_key("a@example.com", "arn:test")] = {
            "at": 1, "text": "登录过期", "kind": "auth"}
        pool_state.save(data, self.tmp)
        result = diagnose.check_expired_backups(self.store, self.tmp)
        self.assertEqual(result["status"], "problem")
        self.assertIn("1 个备份登录过期", result["detail"])
        self.assertIn("在那一行用「重新登录」", result["advice"])

    def test_processes_are_counted_from_pgrep_output(self):
        out = ("101 /Users/test/.local/bin/kiro-cli acp --agent-engine v2\n"
               "102 /Users/test/.local/bin/kiro-cli acp --agent-engine v3\n"
               "103 /Users/test/.local/bin/kiro-cli chat\n"
               "104 grep kiro-cli chat\n")
        item = diagnose.check_processes(self.pgrep(0, out))
        self.assertEqual(item["key"], "processes")
        self.assertEqual(item["status"], "ok")
        self.assertIn("2 个", item["detail"])
        self.assertIn("1 个", item["detail"])
        self.assertEqual(item["advice"], "不用处理。")

    def test_exit_one_is_normal_with_zero_counts(self):
        item = diagnose.check_processes(self.pgrep(1, ""))
        self.assertEqual(item["status"], "ok")
        self.assertIn("0 个", item["detail"])

    def test_unseen_processes_are_a_problem_with_the_reason(self):
        for runner in (self.pgrep(3, ""), self.pgrep(raises=OSError("no pgrep"))):
            item = diagnose.check_processes(runner)
            self.assertEqual(item["status"], "problem")
            self.assertIn("看不到正在跑的程序", item["detail"])
        self.assertIn("3", diagnose.check_processes(self.pgrep(3, ""))["detail"])
        self.assertIn("跑不起来", diagnose.check_processes(self.pgrep(raises=OSError("x")))["detail"])

    def test_processes_advice_names_the_force_line(self):
        item = diagnose.check_processes(self.pgrep(3, ""))
        self.assertIn("98%", item["advice"])

    def test_run_is_read_only_and_uses_only_allowed_cli_commands(self):
        self.good_file()
        with mock.patch.object(diagnose.os, "chmod") as chmod, \
             mock.patch.object(diagnose.socket, "create_connection") as real_socket, \
             mock.patch.object(diagnose, "check_permissions", return_value=diagnose._item("permissions", "p", "ok", "ok", "")):
            result = self.run_all()
        chmod.assert_not_called()
        real_socket.assert_not_called()
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["items"]), 10)
        self.assertLessEqual(result["total_seconds"], diagnose.TOTAL_LIMIT)
        for args in self.cli_calls:
            self.assertTrue(args == ("--version",) or args == ("whoami", "-f", "json"), args)
        # 「正在跑的程序」这一项不跑 kiro-cli，只跑 pgrep
        self.assertEqual(len(self.cli_calls), 2)

    def test_hanging_whoami_times_out_without_holding_other_checks(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def cli(*args):
            self.cli_calls.append(args)
            if args == ("whoami", "-f", "json"):
                release.wait(3)
                return WHOAMI
            return "kiro-cli 9.9.9\n"

        self.good_file()
        # 网络项要用的登录区域来自数据库；whoami 一直不回，它也必须照常出结果。
        self.store.current_login_region = lambda: "eu-central-1"
        started = time.monotonic()
        result = self.run_all(cli_runner=cli, total_limit=1.0)
        elapsed = time.monotonic() - started
        release.set()
        by_key = {item["key"]: item for item in result["items"]}
        self.assertLess(elapsed, 1.8, "whoami 卡住时 run() 也要在总时限内返回")
        self.assertEqual(by_key["login"]["status"], "problem")
        self.assertEqual(by_key["login"]["detail"], "这项检查超时")
        self.assertEqual(by_key["cli"]["status"], "ok")
        self.assertEqual(by_key["region"]["status"], "ok")
        self.assertEqual(by_key["network"]["status"], "ok")
        self.assertIn("oidc.eu-central-1.amazonaws.com",
                      [host for host, _ in self.connects])

    def test_quoted_database_region_picks_the_right_login_server(self):
        db = os.path.join(self.tmp, "region.sqlite3")
        _support.make_db(db, state_rows=[
            (key, '"ap-southeast-1"' if key == "auth.idc.region" else value)
            for key, value in _support.STATE_ROWS])
        store = account_store.AccountStore(
            root=os.path.join(self.tmp, "accounts"), db_path=db,
            cli_path="/fake/kiro-cli", cli_runner=self.cli,
            keychain_runner=self.kc)
        self.good_file()
        self.run_all(store=store)
        self.assertIn("oidc.ap-southeast-1.amazonaws.com",
                      [host for host, _ in self.connects])

    def test_hanging_check_does_not_hold_total_time(self):
        release = threading.Event()

        def hanging():
            """模拟永久卡住，直到测试结束后才释放守护线程。"""
            release.wait(2)
            return diagnose._item("hang", "卡住的检查", "ok", "晚到", "不该等它")

        specs = [
            {"key": "hang", "label": "卡住的检查", "limit": 0.05, "fn": hanging},
            {"key": "fast", "label": "很快的检查", "limit": 0.05,
             "fn": lambda: diagnose._item("fast", "很快的检查", "ok", "完成", "不用处理。")},
        ]
        started = time.monotonic()
        result = diagnose.run_checks(specs, total_limit=0.2, clock=time.monotonic)
        elapsed = time.monotonic() - started
        release.set()
        self.assertLess(elapsed, 0.6)
        self.assertEqual(result["items"][0]["status"], "problem")
        self.assertEqual(result["items"][1]["status"], "ok")
        self.assertLessEqual(diagnose.TOTAL_LIMIT, 20.0)


class EndpointTests(ServerCase):
    """GET /api/diagnose：正常、问题项、查询串边界和签名。"""

    def get(self, path):
        status, raw = self.request("GET", path, headers=self.signed("GET", path))
        return status, json.loads(raw)

    def state(self, status="ok"):
        """构造一份不触发真实检查的接口结果。"""
        item = {"key": "cli", "label": "kiro-cli 命令", "status": status,
                "detail": "测试用", "advice": "不用处理。"}
        return {"ok": status == "ok", "total_seconds": diagnose.TOTAL_LIMIT, "items": [item]}

    def test_signed_request_returns_all_items(self):
        expected = self.state()
        with mock.patch.object(server, "diagnose_state", return_value=expected):
            status, body = self.get("/api/diagnose")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["items"], expected["items"])

    def test_problem_item_is_returned_as_a_result(self):
        expected = self.state("problem")
        with mock.patch.object(server, "diagnose_state", return_value=expected):
            status, body = self.get("/api/diagnose")
        self.assertEqual(status, 200)
        self.assertFalse(body["ok"])
        self.assertEqual(body["items"][0]["status"], "problem")

    def test_query_string_boundary_and_total_limit(self):
        path = "/api/diagnose?from=ui"
        expected = self.state()
        with mock.patch.object(server, "diagnose_state", return_value=expected):
            status, body = self.get(path)
        self.assertEqual(status, 200)
        self.assertLessEqual(body["total_seconds"], 20)

    def test_real_diagnose_state_wires_low_level_dependencies(self):
        connects = []

        def connector(host, timeout):
            connects.append((host, timeout))
            return True, 0.01

        with mock.patch.object(server, "store", return_value=self.store), \
             mock.patch.object(diagnose, "socket_connect", side_effect=connector), \
             mock.patch.object(diagnose.process_check, "scan",
                               return_value=diagnose.process_check.Scan("ok")), \
             mock.patch.object(running_check, "_default_open",
                               side_effect=AssertionError("测试里不该联网")):
            status, body = self.get("/api/diagnose")

        self.assertEqual(status, 200)
        self.assertEqual([item["key"] for item in body["items"]],
                         ["cli", "login", "region", "network", "crew", "crew_chats",
                          "permissions", "expired", "backup", "processes"])
        network = next(item for item in body["items"] if item["key"] == "network")
        self.assertEqual(network["status"], "ok")
        self.assertIn("登录服务器：3 次通 3 次", network["detail"])
        self.assertTrue(connects)
        self.assertLessEqual(body["total_seconds"], diagnose.TOTAL_LIMIT)

    def test_unsigned_request_is_refused(self):
        status, _ = self.request("GET", "/api/diagnose")
        self.assertEqual(status, 401)


class CrewChatTests(Case):
    """「Kiro Crew 对话」这一项：五种 kind 各一条，结果里不写标题，也不调 kiro-cli。"""

    def item(self, state):
        return diagnose.check_crew_chats(lambda: state)

    def test_visible_chats_are_ok(self):
        for kind in ("", "running", "subagents"):
            item = self.item({"busy": kind != "", "kind": kind, "chats": 4, "running": 1})
            self.assertEqual(item["status"], "ok", kind)
            self.assertIn("4", item["detail"])
            self.assertIn("1", item["detail"])

    def test_unseen_is_unstable_with_the_approval_advice(self):
        item = self.item({"busy": True, "kind": "unseen", "chats": 0})
        self.assertEqual(item["status"], "unstable")
        self.assertEqual(item["detail"], "一个对话都看不到")
        self.assertIn("批准新权限", item["advice"])
        self.assertIn("98%", item["advice"])

    def test_unreadable_is_a_problem_with_the_reason(self):
        item = self.item({"busy": True, "kind": "unreadable",
                          "reason": "读不到运行状态：会话接口返回 500",
                          "why": "会话接口返回 500"})
        self.assertEqual(item["status"], "problem")
        self.assertIn("500", item["detail"])
        self.assertIn("批准新权限", item["advice"])

    def test_a_raising_checker_is_a_problem(self):
        def boom():
            raise RuntimeError("boom")
        item = diagnose.check_crew_chats(boom)
        self.assertEqual(item["status"], "problem")
        self.assertEqual(item["key"], "crew_chats")

    def test_no_titles_are_written_into_the_result(self):
        item = self.item({"busy": True, "kind": "running", "chats": 1, "running": 1,
                          "sessions": [{"key": "k1", "title": "SK-TITLE-MARK"}]})
        self.assertNotIn("SK-TITLE-MARK", json.dumps(item, ensure_ascii=False))
        self.assertEqual(item["key"], "crew_chats")
        self.assertEqual(item["label"], "Kiro Crew 对话")

    def test_the_item_does_not_run_kiro_cli(self):
        self.good_file()
        result = self.run_all()
        self.assertEqual(len(result["items"]), 10)
        self.assertEqual(self.cli_calls, [("--version",), ("whoami", "-f", "json")])
        by_key = {item["key"]: item for item in result["items"]}
        self.assertEqual(by_key["crew_chats"]["status"], "ok")


if __name__ == "__main__":
    unittest.main()
