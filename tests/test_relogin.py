"""登录过期识别、备份重新登录与事务式覆盖；全部使用临时目录和假 CLI。"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import _support
import test_api_login as _api_login
from _support import EU_ARN, START_URL, US_ARN, WHOAMI, ServerCase, fake_cli
from test_auto_switch import FakePicker, FakeStore, US
from test_login_flow import NEW_EMAIL, ORIGINAL_EMAIL, FlowCase, whoami_for

import account_store
import auto_switch
import login_flow
import pool_credits
import server

OLD = "old.person@example.com"


def files_of(store, name):
    """读取一份备份的全部文件字节，用来确认失败时旧备份完好。"""
    d = store.acct_dir(name)
    out = {}
    for fn in sorted(os.listdir(d)):
        with open(os.path.join(d, fn), "rb") as handle:
            out[fn] = handle.read()
    return out


class ReloginFlowTests(FlowCase):
    def setUp(self):
        super().setUp()
        self.refreshed = []
        self.flow.on_relogin = self.refreshed.append

    def old_backup(self, name="expired", email=OLD, text=None):
        """用当前假登录的文件格式创建一份旧备份，whoami 身份由参数指定。"""
        ok, msg = self.store.save_account(name, whoami_text=text or whoami_for(email))
        self.assertTrue(ok, msg)
        return self.store.acct_dir(name)

    def start_relogin(self, name="expired"):
        """按目标备份开始重新登录，返回会话。"""
        ok, msg, session = self.flow.start(mode="relogin", name=name)
        self.assertTrue(ok, msg)
        return session

    def current_state(self):
        """记录真实登录的数据库与钥匙串，用来证明重新登录没有碰它们。"""
        return _support.read_kv(self.db), dict(self.kc.items), list(self.kc.writes)

    def test_start_uses_backup_region_and_start_url_in_a_separate_home(self):
        self.old_backup()
        session = self.start_relogin()
        args, _ = self.spawned[0]
        self.assertEqual(session["mode"], "relogin")
        self.assertEqual(args[args.index("--region") + 1], "us-east-1")
        self.assertEqual(args[args.index("--identity-provider") + 1], START_URL)
        self.assertEqual(self.spawn_envs[0]["HOME"], self.staging(session["id"]))

    def test_success_replaces_backup_keeps_name_and_refreshes_pool(self):
        self.old_backup()
        before = files_of(self.store, "expired")
        current = self.current_state()
        session = self.start_relogin()
        home = self.staging(session["id"])
        self.stage_login(session["id"], OLD, token="FRESH-TOKEN", devreg="FRESH-DEVREG")
        result = self.flow.poll(session["id"])
        self.assertEqual(result["status"], "added", result["message"])
        self.assertEqual(result["saved_as"], "expired")
        self.assertEqual(self.store.names(), ["expired"])
        self.assertEqual(self.store.read_token_bytes("expired"), b"FRESH-TOKEN")
        self.assertEqual(self.store.read_devreg_bytes("expired"), b"FRESH-DEVREG")
        self.assertEqual(self.store.backup_profile("expired")["arn"], EU_ARN)
        self.assertNotEqual(files_of(self.store, "expired"), before)
        self.assertFalse(os.path.exists(home))
        self.assertEqual(self.refreshed, ["expired"])
        self.assertEqual(self.current_state(), current)

    def test_email_comparison_ignores_case(self):
        self.old_backup()
        session = self.start_relogin()
        self.stage_login(session["id"], OLD.upper(), token="CASE-TOKEN")
        result = self.flow.poll(session["id"])
        self.assertEqual(result["status"], "added", result["message"])
        self.assertEqual(self.store.backup_email("expired").lower(), OLD)
        self.assertEqual(self.refreshed, ["expired"])

    def test_relogin_rejects_another_email(self):
        self.old_backup()
        before = files_of(self.store, "expired")
        session = self.start_relogin()
        self.stage_login(session["id"], NEW_EMAIL)
        result = self.flow.poll(session["id"])
        self.assertEqual(result["status"], "failed")
        self.assertIn(NEW_EMAIL, result["message"])
        self.assertIn("没有更新", result["message"])
        self.assertEqual(files_of(self.store, "expired"), before)
        self.assertEqual(self.refreshed, [])

    def test_new_login_without_original_region_is_rejected(self):
        self.old_backup()
        before = files_of(self.store, "expired")
        session = self.start_relogin()
        self.stage_login(session["id"], OLD)
        self.staged_who[0] = _support.whoami_text(OLD, US_ARN)
        result = self.flow.poll(session["id"])
        self.assertEqual(result["status"], "failed")
        self.assertIn("没有这份备份原来的 Kiro 区域", result["message"])
        self.assertEqual(files_of(self.store, "expired"), before)

    def test_backup_without_original_region_cannot_start(self):
        self.old_backup(name="no-region", text=_support.whoami_text(OLD))
        with open(os.path.join(self.store.acct_dir("no-region"), "state.tsv"), "w", encoding="utf-8") as f:
            f.write("")
        ok, msg, session = self.flow.start(mode="relogin", name="no-region")
        self.assertFalse(ok)
        self.assertIn("原来没有选 Kiro 区域", msg)
        self.assertIsNone(session)
        self.assertEqual(self.spawned, [])

    def test_unknown_or_current_backup_cannot_start(self):
        ok, _, _ = self.flow.start(mode="relogin", name="missing")
        self.assertFalse(ok)
        self.old_backup(name="current", email=ORIGINAL_EMAIL)
        ok, msg, _ = self.flow.start(mode="relogin", name="current")
        self.assertFalse(ok)
        self.assertIn("正在使用", msg)
        self.assertEqual(self.spawned, [])

    def test_failed_save_preserves_old_backup(self):
        self.old_backup()
        before = files_of(self.store, "expired")
        session = self.start_relogin()
        self.stage_login(session["id"], OLD, token="")
        result = self.flow.poll(session["id"])
        self.assertEqual(result["status"], "failed")
        self.assertEqual(files_of(self.store, "expired"), before)
        self.assertEqual(self.store.names(), ["expired"])
        self.assertEqual(self.refreshed, [])

    def test_failed_directory_swap_restores_old_backup(self):
        self.old_backup()
        before = files_of(self.store, "expired")
        session = self.start_relogin()
        home = self.staging(session["id"])
        self.stage_login(session["id"], OLD, token="SWAP-TOKEN")
        real_rename = account_store.os.rename
        calls = []

        def rename(src, dst):
            calls.append((src, dst))
            if len(calls) == 2:
                raise OSError("simulated swap failure")
            return real_rename(src, dst)

        with mock.patch.object(account_store.os, "rename", side_effect=rename):
            ok, msg = self.store.replace_from_home(
                "expired", home, self.staged_who[0], OLD, EU_ARN)
        self.assertFalse(ok, msg)
        self.assertEqual(files_of(self.store, "expired"), before)
        self.assertEqual(self.store.names(), ["expired"])
        self.assertFalse([n for n in os.listdir(self.store.root) if n.startswith(".relogin-")])

    def test_swap_uses_a_hidden_intermediate_directory(self):
        self.old_backup()
        session = self.start_relogin()
        home = self.staging(session["id"])
        self.stage_login(session["id"], OLD, token="SWAP-TOKEN")
        real_rename = account_store.os.rename
        seen = []

        def rename(src, dst):
            seen.append((src, dst))
            return real_rename(src, dst)

        with mock.patch.object(account_store.os, "rename", side_effect=rename):
            ok, msg = self.store.replace_from_home(
                "expired", home, self.staged_who[0], OLD, EU_ARN)
        self.assertTrue(ok, msg)
        moved = [dst for src, dst in seen if src == self.store.acct_dir("expired")]
        self.assertTrue(moved)
        intermediate = os.path.basename(moved[0])
        self.assertTrue(intermediate.startswith(".relogin-old-"), intermediate)
        # 进程在两步之间被杀也不该多出一个假账号：点开头的目录不算备份。
        leftover = os.path.join(self.store.root, ".relogin-old-expired-deadbeef")
        os.makedirs(leftover)
        self.assertEqual(self.store.names(), ["expired"])

    def test_cancel_preserves_old_backup_and_current_login(self):
        self.old_backup()
        before = files_of(self.store, "expired")
        current = self.current_state()
        session = self.start_relogin()
        home = self.staging(session["id"])
        result = self.flow.cancel(session["id"])
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(files_of(self.store, "expired"), before)
        self.assertFalse(os.path.exists(home))
        self.assertEqual(self.current_state(), current)

    def test_add_mode_existing_backup_suggests_relogin(self):
        self.old_backup(email=NEW_EMAIL)
        session = self.flow.start(mode="add")[-1]
        self.stage_login(session["id"], NEW_EMAIL)
        result = self.flow.poll(session["id"])
        self.assertEqual(result["status"], "failed")
        self.assertIn(login_flow.RELOGIN_HINT, result["message"])


class ErrorKindTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kirofather-error-kind-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = FakeStore()
        self.auto = auto_switch.AutoSwitch(
            self.store, "kiro-cli", FakePicker(self.store), self.read,
            busy=lambda: "", root=self.tmp, clock=lambda: 1000, today="2026-11-25",
            notifier=lambda text: None)
        self.read_error = pool_credits.ErrorText("登录已过期", "auth")

    def read(self):
        return False, self.read_error, None

    def test_current_read_error_keeps_kind(self):
        data = self.auto.check_once(force=True)
        key = auto_switch.slot_key("a@example.com", US)
        self.assertEqual(data["errors"][key]["text"], "登录已过期")
        self.assertEqual(data["errors"][key]["kind"], "auth")

    def test_pool_errors_keep_kind_and_accept_legacy_text(self):
        self.auto.record_pool([{
            "email": "a@example.com", "profiles": [US, "arn:legacy"],
            "readings": {},
            "errors": {US: pool_credits.ErrorText("网络断了", "network"),
                       "arn:legacy": "旧版错误"},
        }], now=1000)
        data = auto_switch.load(self.tmp)
        self.assertEqual(data["errors"][auto_switch.slot_key("a@example.com", US)]["kind"], "network")
        self.assertEqual(data["errors"][auto_switch.slot_key("a@example.com", "arn:legacy")]["kind"], "")
        self.assertEqual(data["errors"][auto_switch.slot_key("a@example.com", "arn:legacy")]["text"],
                         "旧版错误")


class ExpiredListTests(ServerCase):
    def setUp(self):
        super().setUp()
        self.store.cli_runner = fake_cli(WHOAMI)

    def get(self, path):
        status, raw = self.request("GET", path, headers=self.signed("GET", path))
        return status, json.loads(raw)

    def seed(self, kind=None, include_kind=True):
        self.store.save_account("expired", whoami_text=whoami_for(OLD))
        data = auto_switch.load(self.tmp)
        error = {"at": 1000, "text": "读不到额度"}
        if include_kind:
            error["kind"] = kind
        data["errors"][auto_switch.slot_key(OLD, EU_ARN)] = error
        auto_switch.save(data, self.tmp)

    def test_auth_kind_marks_the_backup_as_expired(self):
        self.seed("auth")
        status, body = self.get("/api/list")
        self.assertEqual(status, 200)
        self.assertTrue(next(a for a in body["accounts"] if a["name"] == "expired")["login_expired"])

    def test_network_kind_does_not_mark_the_backup(self):
        self.seed("network")
        _, body = self.get("/api/list")
        self.assertFalse(next(a for a in body["accounts"] if a["name"] == "expired")["login_expired"])

    def test_legacy_error_without_kind_still_works(self):
        self.seed(None, include_kind=False)
        _, body = self.get("/api/list")
        self.assertFalse(next(a for a in body["accounts"] if a["name"] == "expired")["login_expired"])

    def test_unsigned_list_is_refused(self):
        status, _ = self.request("GET", "/api/list")
        self.assertEqual(status, 401)


class ReloginApiTests(ServerCase):
    patch_running = _api_login.LoginApiTests.patch_running
    start = _api_login.LoginApiTests.start

    def setUp(self):
        super().setUp()
        self.store.cli_runner = fake_cli(WHOAMI)
        self.spawned = []
        self.cli_calls = []

        def spawn(args, env=None):
            proc = _support.FakeProc("https://device.sso.us-east-1.amazonaws.com/\nCode: ABCD-EFGH\n")
            self.spawned.append((args, proc))
            return proc

        def runner(args, inp=None, env=None):
            self.cli_calls.append(list(args))
            if env is not None:
                return _support.Proc(0, '{"account":null}\n')
            return _support.Proc(0, WHOAMI)

        self.flow = login_flow.LoginFlow(self.store, "/fake/kiro-cli",
                                         spawn=spawn, runner=runner)
        patcher = mock.patch.object(server, "LOGIN_FLOW", self.flow)
        patcher.start()
        self.addCleanup(patcher.stop)

    def backup(self, name="expired", email=OLD):
        ok, msg = self.store.save_account(name, whoami_text=whoami_for(email))
        self.assertTrue(ok, msg)

    def test_relogin_mode_starts_with_backup_identity(self):
        self.patch_running(_api_login.IDLE)
        self.backup()
        status, body = self.start(mode="relogin", name="expired")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["session"]["mode"], "relogin")
        args = self.spawned[0][0]
        self.assertEqual(args[args.index("--identity-provider") + 1], START_URL)
        self.assertEqual(args[args.index("--region") + 1], "us-east-1")

    def test_unknown_backup_is_400(self):
        self.patch_running(_api_login.IDLE)
        status, body = self.start(mode="relogin", name="missing")
        self.assertEqual(status, 400)
        self.assertEqual(self.spawned, [])

    def test_current_account_is_400(self):
        self.patch_running(_api_login.IDLE)
        self.backup(name="current", email=ORIGINAL_EMAIL)
        status, body = self.start(mode="relogin", name="current")
        self.assertEqual(status, 400)
        self.assertEqual(self.spawned, [])

    def test_unsigned_relogin_is_401(self):
        self.backup()
        status, _ = self.request("POST", "/api/login/start",
                                 b'{"mode":"relogin","name":"expired"}')
        self.assertEqual(status, 401)
        self.assertEqual(self.spawned, [])


if __name__ == "__main__":
    unittest.main()
