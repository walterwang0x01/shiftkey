"""号池接缝：pool_sync 关着时不走任何新代码，开着时才挂上 pool_agent；sk pool 入口和两项设置。"""
from __future__ import annotations

import json
import os
import sys
import types
import unittest
from unittest import mock

import _support  # noqa: F401

import cli
import server
import settings
import test_cli
import test_cli_watch

POOL_MODULES = ("pool_agent", "pool_client", "pool_cmd", "pool_cmd_join", "pool_cmd_admin",
                "pool_usage", "pool_guard", "pool_upgrade", "pool_build")


def forget_pool_modules(case):
    """测试前把号池模块从 sys.modules 摘掉，测试后原样放回，避免别的测试串味。"""
    saved = {n: sys.modules.pop(n) for n in POOL_MODULES if n in sys.modules}
    case.addCleanup(lambda: ([sys.modules.pop(n, None) for n in POOL_MODULES],
                             sys.modules.update(saved)))


def loaded_pool_modules():
    return [n for n in POOL_MODULES if n in sys.modules]


class WatchHookTests(test_cli_watch.WatchCase):
    def setUp(self):
        super().setUp()
        forget_pool_modules(self)

    def test_off_imports_no_pool_module(self):
        self.auto()
        for was_off in (False, True):
            self.tick(was_off)
        self.assertEqual(loaded_pool_modules(), [])

    def test_off_with_auto_switch_on_imports_no_pool_module(self):
        self.auto()
        settings.save({"auto_switch": True}, self.root)
        self.tick()
        self.assertEqual(loaded_pool_modules(), [])

    def test_on_calls_tick_once_and_skips_local_auto_switch(self):
        self.auto()
        settings.save({"pool_sync": True, "auto_switch": True}, self.root)
        fake = types.SimpleNamespace(calls=[])
        fake.tick = lambda out: (fake.calls.append(1), out("tick"))
        with mock.patch.dict(sys.modules, {"pool_agent": fake}):
            off, lines = self.tick()
        self.assertEqual(fake.calls, [1])
        self.assertEqual(lines, ["tick"])
        self.assertFalse(off)

    def test_real_tick_without_pool_url_says_not_ready_and_changes_nothing(self):
        self.auto()
        settings.save({"pool_sync": True}, self.root)
        allow = types.SimpleNamespace(check_single_account=lambda store: (True, ""))
        with mock.patch.dict(sys.modules, {"pool_guard": allow}):
            off, lines = self.tick()
            self.assertIn("pool_agent", sys.modules)
        self.assertIn("号池地址", "\n".join(lines))

    def test_real_tick_with_refusing_guard_prints_reason_and_stops(self):
        self.auto()
        settings.save({"pool_sync": True}, self.root)
        deny = types.SimpleNamespace(check_single_account=lambda store: (False, "本机有多个账号"))
        with mock.patch.dict(sys.modules, {"pool_guard": deny}):
            off, lines = self.tick()
        self.assertIn("本机有多个账号", "\n".join(lines))


class PoolCliTests(test_cli.CliCase):
    def setUp(self):
        super().setUp()
        forget_pool_modules(self)

    def run_cli(self, *argv):
        lines = []
        return cli.run(list(argv), out=lines.append), lines

    def test_unknown_or_missing_pool_subcommand_is_usage_2(self):
        for argv in (("pool",), ("pool", "xxx")):
            code, lines = self.run_cli(*argv)
            self.assertEqual(code, 2, lines)
            self.assertIn("pool join", "\n".join(lines))

    def test_known_subcommands_reach_real_code(self):
        # 没设号池地址时：要连服务的子命令一律报「还没设号池地址」；缺参数的子命令报用法（2）
        need_url = ("join", "push", "list", "devices", "log")
        need_arg = ("import", "revoke")
        for sub in need_url:
            code, lines = self.run_cli("pool", sub)
            self.assertEqual(code, 1, (sub, lines))
            self.assertIn("号池地址", lines[-1], sub)
        for sub in need_arg:
            code, lines = self.run_cli("pool", sub)
            self.assertEqual(code, 2, (sub, lines))
            self.assertIn("pool import", lines[-1], sub)

    def test_ordinary_commands_do_not_import_pool_modules(self):
        for argv in (("settings",), ("set", "threshold", "80"), ("boom",)):
            self.run_cli(*argv)
        self.assertEqual(loaded_pool_modules(), [])

    def test_usage_gets_one_extra_pool_line_and_stays_2(self):
        code, lines = self.run_cli("boom")
        self.assertEqual(code, 2)
        self.assertEqual(len(lines), 2, lines)
        self.assertIn("pool", lines[1])

    @staticmethod
    def guard_allows():
        """换掉守卫：本组用例要验的不是守卫，测试环境默认有多个账号会被真守卫拒绝。"""
        guard = types.SimpleNamespace(check_single_account=lambda store: (True, ""))
        return mock.patch.dict(sys.modules, {"pool_guard": guard})

    def test_set_pool_sync_and_url_round_trip(self):
        with self.guard_allows():
            for argv in (("pool-url", "https://pool.example.com"), ("pool-sync", "on")):
                code, lines = self.run_cli("set", *argv)
                self.assertEqual(code, 0, lines)
        self.assertEqual(settings.pool_load(self.pool.root),
                         {"pool_sync": True, "pool_url": "https://pool.example.com"})
        code, _ = self.run_cli("set", "pool-sync", "off")
        self.assertEqual(code, 0)
        self.assertFalse(settings.pool_load(self.pool.root)["pool_sync"])

    def test_refused_guard_fails_set_and_writes_nothing(self):
        guard = types.SimpleNamespace(check_single_account=lambda store: (False, "本机有多个账号"))
        with mock.patch.dict(sys.modules, {"pool_guard": guard}):
            code, lines = self.run_cli("set", "pool-sync", "on")
        self.assertEqual(code, 1, lines)
        self.assertIn("本机有多个账号", lines[-1])
        self.assertEqual(settings.pool_load(self.pool.root), settings.POOL_DEFAULTS)

    def test_real_guard_refuses_when_machine_has_several_accounts(self):
        self.assertGreater(len(self.store.names()), 1)
        code, lines = self.run_cli("set", "pool-sync", "on")
        self.assertEqual(code, 1, lines)
        self.assertIn("sk export", lines[-1])
        self.assertFalse(settings.pool_load(self.pool.root)["pool_sync"])

    def test_bad_pool_values_fail_and_change_nothing(self):
        for argv in (("pool-sync", "yes"), ("pool-url", "http://x.example.com"),
                     ("pool-url", "https://a b"), ("pool-url", "https://" + "a" * 300)):
            code, lines = self.run_cli("set", *argv)
            self.assertEqual(code, 1, (argv, lines))
        self.assertEqual(settings.pool_load(self.pool.root), settings.POOL_DEFAULTS)

    def test_turning_sync_on_asks_the_guard(self):
        guard = types.SimpleNamespace(check_single_account=lambda store: (False, "本机有多个账号"))
        with mock.patch.dict(sys.modules, {"pool_guard": guard}):
            code, lines = self.run_cli("set", "pool-sync", "on")
        self.assertEqual(code, 1, lines)
        self.assertIn("本机有多个账号", lines[-1])
        self.assertFalse(settings.pool_load(self.pool.root)["pool_sync"])

    def test_settings_shows_pool_lines_only_when_on(self):
        _, off_lines = self.run_cli("settings")
        self.assertNotIn("号池", "\n".join(off_lines))
        with self.guard_allows():
            self.run_cli("set", "pool-sync", "on")
        _, on_lines = self.run_cli("settings")
        self.assertEqual(len(on_lines), len(off_lines) + 2, on_lines)
        self.assertIn("号池同步：开", "\n".join(on_lines))


class SettingsFileTests(test_cli.CliCase):
    def path(self):
        return os.path.join(self.pool.root, "settings.json")

    def test_pool_keys_are_not_in_defaults_load_or_the_page_view(self):
        self.assertNotIn("pool_sync", settings.defaults())
        self.assertNotIn("pool_url", settings.load(self.pool.root))
        with mock.patch.object(server, "pool_state_instance", lambda: self.pool):
            view = server.settings_view()
        self.assertFalse([k for k in view if k.startswith("pool")])

    def test_off_never_writes_pool_keys_to_the_file(self):
        settings.save({"threshold": 80}, self.pool.root)
        with open(self.path(), encoding="utf-8") as f:
            self.assertFalse([k for k in json.load(f) if k.startswith("pool")])

    def test_saving_other_settings_keeps_pool_keys(self):
        settings.save({"pool_sync": True, "pool_url": "https://p.example.com"}, self.pool.root)
        settings.save({"threshold": 70}, self.pool.root)
        self.assertEqual(settings.pool_load(self.pool.root),
                         {"pool_sync": True, "pool_url": "https://p.example.com"})

    def test_broken_pool_value_falls_back_to_default(self):
        settings.save({"pool_sync": "yes", "pool_url": "ftp://x"}, self.pool.root)
        self.assertEqual(settings.pool_load(self.pool.root), settings.POOL_DEFAULTS)


if __name__ == "__main__":
    unittest.main()
