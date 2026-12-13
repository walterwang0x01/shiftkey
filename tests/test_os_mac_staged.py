"""加账号用的单独目录（约定 4.2）：环境怎么造、库在哪、后台从选中的模块拿。

Mac 上的值和 58b488e 上写死的一模一样；换系统只换模块，调用处不动。
"""
from __future__ import annotations

import os
import types
import unittest
from unittest import mock

import _support  # noqa: F401  把 backend 加进 sys.path，并装好守门

import account_store
import i18n
import login_flow
import os_mac
import os_select

from test_login_flow import FlowCase

START_URL = "https://d-1.awsapps.com/start/"


class StagedEnvTests(unittest.TestCase):
    def test_staged_env_copies_the_env_and_points_home_at_the_staging_dir(self):
        base = {"PATH": "p", "HOME": "/real", "KEEP": "1"}
        before = dict(base)

        got = os_mac.staged_env("/s", env=base)

        self.assertEqual(got, {"PATH": "p", "HOME": "/s", "KEEP": "1"})
        self.assertEqual(base, before, "传进来的 env 不许改")

    def test_staged_env_without_env_starts_from_os_environ(self):
        with mock.patch.dict(os.environ, {"SK_PROBE": "1"}):
            got = os_mac.staged_env("/s")
            self.assertEqual(got["HOME"], "/s")
            self.assertEqual(got["SK_PROBE"], "1")
            self.assertNotEqual(os.environ["HOME"], "/s", "os.environ 不许改")

    def test_staged_db_path(self):
        self.assertEqual(os_mac.staged_db_path("/s"),
                         "/s/Library/Application Support/kiro-cli/data.sqlite3")


class StorePathTests(unittest.TestCase):
    def test_the_store_path_is_the_same_string_as_before(self):
        """钉住 58b488e 上写死的那条路径（os.path.join 算出来的那个字符串）。"""
        self.assertEqual(account_store.AccountStore.staged_db_path("/x/h"),
                         "/x/h/Library/Application Support/kiro-cli/data.sqlite3")

    def test_the_store_asks_the_selected_module(self):
        fake = mock.Mock()
        fake.staged_db_path.return_value = "/fake/db"

        with mock.patch.object(account_store.os_select, "current", return_value=fake):
            got = account_store.AccountStore.staged_db_path("/h")

        self.assertEqual(got, "/fake/db")
        fake.staged_db_path.assert_called_once_with("/h")


class SelectTests(unittest.TestCase):
    def test_current_falls_back_to_the_mac_module(self):
        with mock.patch.object(os_select, "load", return_value=(None, "unsupported")):
            self.assertIs(os_select.current(), os_mac)

    def test_current_uses_the_selected_module(self):
        fake = types.ModuleType("os_fake")
        with mock.patch.object(os_select, "load", return_value=(fake, "ok")):
            self.assertIs(os_select.current(), fake)


class LoginEnvTests(FlowCase):
    """login_flow 起 kiro-cli 时用的环境：整个 dict 都来自选中的模块。"""

    def start(self):
        ok, msg, session = self.flow.start(mode="add", region="us-east-1", start_url=START_URL)
        self.assertTrue(ok, msg)
        return session

    def test_the_spawn_env_points_home_at_the_staging_dir(self):
        session = self.start()

        env = self.spawn_envs[0]

        self.assertEqual(env["HOME"], self.staging(session["id"]))
        self.assertEqual(env["PATH"], os.environ["PATH"])

    def test_the_whole_env_comes_from_the_selected_module(self):
        marker = {"HOME": "/fake", "_MARKER": "1"}
        fake = mock.Mock()
        fake.staged_env.return_value = marker

        with mock.patch.object(login_flow.os_select, "current", return_value=fake):
            self.start()
            self.flow._staged_whoami({"_staging": "/whatever"})

        self.assertEqual(self.spawn_envs[0], marker)
        self.assertEqual(self.cli_calls[-1][1], marker, "单独 HOME 里的 whoami 也要这个 env")


class RegionPickTests(FlowCase):
    """选区域：Mac 在伪终端里接受默认项；别的系统不调 picker，走已有的失败路径。"""

    def start(self):
        ok, msg, session = self.flow.start(mode="add", region="us-east-1", start_url=START_URL)
        self.assertTrue(ok, msg)
        return self.flow._sessions[session["id"]]      # 里面那份才带 _proc

    def test_the_mac_accepts_the_default_in_a_pty(self):
        session = self.start()
        self.picker.result = (False, "no tty", None)      # 不真去写那个库，只看有没有被叫

        self.flow._pick_default_region(session)

        self.assertEqual(len(self.picker.calls), 1)

    def test_a_state_write_system_never_calls_the_picker(self):
        session = self.start()
        self.picker.result = (False, "no tty", None)      # 万一被叫到也不去写那个库
        fake = mock.Mock()
        fake.PICK_PTY = "pty"
        fake.profile_select_mode.return_value = "state_write"
        fake.staged_env = os_mac.staged_env

        with mock.patch.object(login_flow.os_select, "current", return_value=fake):
            self.flow._pick_default_region(session)

        self.assertEqual(self.picker.calls, [])
        self.assertEqual(session["status"], "failed")
        self.assertTrue(session["message"].startswith(
            i18n.t("login_flow.region_pick_failed", msg=i18n.t("login_flow.cli_did_not_pick"))))


if __name__ == "__main__":
    unittest.main()
