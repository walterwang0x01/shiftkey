"""install_client.sh：先检查再动手，和不碰原有账号的隔离目录接入。命令都用替身，不联网、不装服务、不碰真实 HOME。"""
import glob
import os
import unittest

import _support  # noqa: F401  整进程防护
from test_install_client_script import ScriptCase, URL, CODE


class PrecheckCase(ScriptCase):
    def make_accounts(self, n):
        for i in range(n):
            os.makedirs(os.path.join(self.home, ".shiftkey", "accounts", "acc%d" % i))
        self.before = sorted(glob.glob(os.path.join(self.home, "**"), recursive=True) + [self.home])

    def assert_untouched(self):
        self.assertEqual([c for c in self.calls() if c != "launchctl list"], [])   # 只许只读的 launchctl list，没调 git、sk 等
        self.assertEqual(sorted(glob.glob(os.path.join(self.home, "**"), recursive=True) + [self.home]), self.before)
        self.assertEqual(os.listdir(self.unit_dir), [])


class RefuseBeforeAnythingTests(PrecheckCase):
    def test_two_accounts_and_no_choice_exit_4_write_nothing_and_print_the_unattended_commands(self):
        self.make_accounts(2)
        r = self.good(FAKE_OS="Darwin")
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assert_untouched()
        self.assertNotIn("失败", r.stdout + r.stderr)
        self.assertIn("2 个", r.stdout)
        self.assertIn("--url %s --accounts=pool --yes" % URL, r.stdout)
        self.assertIn("--url %s --accounts=backup --yes" % URL, r.stdout)
        self.assertIn("一次性码", r.stdout)
        self.assertNotIn(CODE, r.stdout + r.stderr)

    def test_home_is_only_mentioned_as_test_use_not_recommended(self):
        self.make_accounts(2)
        r = self.good()
        self.assertIn("--home <目录> 是测试用", r.stdout)
        self.assertNotIn("用隔离目录", r.stdout)

    def test_one_account_also_asks_now(self):
        self.make_accounts(1)
        self.assertEqual(self.good().returncode, 4)

    def test_no_accounts_and_no_old_service_installs_without_asking(self):
        self.assertEqual(self.good().returncode, 0)

    def test_running_old_watch_alone_also_asks(self):
        r = self.good(ACTIVE="0")
        self.assertEqual(r.returncode, 4)
        self.assertIn("--accounts=pool", r.stdout)

    def test_macos_skips_file_key_quietly(self):
        r = self.good(FAKE_OS="Darwin")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("sk file-key enable", self.calls())
        self.assertNotIn("失败", r.stdout + r.stderr)
        self.assertNotIn("提示：本机密钥文件", r.stdout)

    def test_failed_file_key_on_linux_prints_nothing(self):
        r = self.good(FAIL_FILEKEY="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("密钥文件", r.stdout + r.stderr)


class IsolatedHomeTests(PrecheckCase):
    def setUp(self):
        super().setUp()
        self.iso = os.path.join(self.tmp, "iso")

    def run_iso(self, *extra, **env):
        return self.run_script("--url", URL, "--code", CODE, "--branch", "feat/x", "--home", self.iso, *extra, **env)

    def test_linux_with_accounts_and_old_watch_installs_a_separate_service(self):
        self.make_accounts(5)
        r = self.run_iso(ACTIVE="0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        units = os.listdir(self.unit_dir)
        self.assertEqual(len(units), 1)
        self.assertTrue(units[0].startswith("shiftkey-pool-watch-iso-"), units)
        unit = self.read(os.path.join(self.unit_dir, units[0]))
        self.assertIn("Environment=HOME=" + self.iso, unit)
        self.assertTrue(os.path.exists(os.path.join(self.iso, ".shiftkey-pool-iso")))
        self.assertEqual(len(os.listdir(os.path.join(self.home, ".shiftkey", "accounts"))), 5)
        self.assertEqual(os.listdir(self.home), [".shiftkey"])
        self.assertFalse(any(" stop " in c or "disable" in c for c in self.calls()))
        self.assertIn("--uninstall", r.stdout)

    def test_mac_plist_has_isolated_label_and_home(self):
        r = self.run_iso(FAKE_OS="Darwin")
        self.assertEqual(r.returncode, 0, r.stderr)
        plists = os.listdir(os.path.join(self.tmp, "agents"))
        self.assertEqual(len(plists), 1)
        self.assertTrue(plists[0].startswith("com.shiftkey.pool-watch.iso."), plists)
        plist = self.read(os.path.join(self.tmp, "agents", plists[0]))
        self.assertIn("<key>HOME</key><string>%s</string>" % self.iso, plist)

    def test_uninstall_removes_service_and_directory_only(self):
        self.make_accounts(2)
        self.assertEqual(self.run_iso().returncode, 0)
        r = self.run_script("--home", self.iso, "--uninstall")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(self.iso))
        self.assertEqual(os.listdir(self.unit_dir), [])
        self.assertTrue(any("disable --now shiftkey-pool-watch-iso-" in c for c in self.calls()))
        self.assertEqual(len(os.listdir(os.path.join(self.home, ".shiftkey", "accounts"))), 2)

    def test_uninstall_tells_the_pool_before_removing_the_service_and_files(self):
        self.assertEqual(self.run_iso().returncode, 0)
        r = self.run_script("--home", self.iso, "--uninstall")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = self.calls()
        leave = [i for i, c in enumerate(calls) if c == "sk pool leave"]
        stop = [i for i, c in enumerate(calls) if "disable --now shiftkey-pool-watch-iso-" in c]
        self.assertEqual(len(leave), 1, calls)
        self.assertTrue(stop and leave[0] < stop[0], calls)
        self.assertNotIn("号池没收到", r.stdout + r.stderr)
        self.assertFalse(os.path.exists(self.iso))

    def test_uninstall_still_succeeds_and_prints_a_hint_when_the_pool_did_not_get_it(self):
        self.assertEqual(self.run_iso().returncode, 0)
        r = self.run_script("--home", self.iso, "--uninstall", FAIL_LEAVE="1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("号池没收到，请到人员和设备页手动吊销", r.stdout)
        self.assertFalse(os.path.exists(self.iso))
        self.assertEqual(os.listdir(self.unit_dir), [])

    def test_uninstall_refusal_does_not_tell_the_pool(self):
        os.makedirs(self.iso)
        open(os.path.join(self.iso, "mine.txt"), "w").close()
        self.run_script("--home", self.iso, "--uninstall")
        self.assertNotIn("sk pool leave", self.calls())

    def test_uninstall_refuses_a_directory_without_the_marker(self):
        os.makedirs(self.iso)
        open(os.path.join(self.iso, "mine.txt"), "w").close()
        r = self.run_script("--home", self.iso, "--uninstall")
        self.assertEqual(r.returncode, 1)
        self.assertTrue(os.path.exists(os.path.join(self.iso, "mine.txt")))

    def test_existing_non_empty_directory_is_not_used(self):
        os.makedirs(self.iso)
        open(os.path.join(self.iso, "mine.txt"), "w").close()
        r = self.run_iso()
        self.assertEqual(r.returncode, 1)
        self.assertFalse(any(c.startswith(("git", "sk ")) for c in self.calls()))

    def test_bad_home_arguments_exit_2(self):
        for args in (["--home", "relative/dir"], ["--home", self.home], ["--uninstall"]):
            r = self.run_script("--url", URL, *args)
            self.assertEqual(r.returncode, 2, args)


if __name__ == "__main__":
    unittest.main()
