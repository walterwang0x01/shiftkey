"""install_client.sh 的 --replace 和 --restore：命令都用替身，HOME 指到临时目录，不碰真实账号、钥匙串和 kiro-cli 登录。"""
import glob
import os
import stat
import unittest

import _support  # noqa: F401  整进程防护
from test_install_client_script import ScriptCase, URL, CODE

MAC_DB = os.path.join("Library", "Application Support", "kiro-cli", "data.sqlite3")
LINUX_DB = os.path.join(".local", "share", "kiro-cli", "data.sqlite3")


class ReplaceCase(ScriptCase):
    def setUp(self):
        super().setUp()
        self.agents = os.path.join(self.tmp, "agents")
        self.ttyfile = os.path.join(self.tmp, "tty")

    def make_machine(self, n=3, db=LINUX_DB):
        for i in range(n):
            d = os.path.join(self.home, ".shiftkey", "accounts", "acc%d" % i)
            os.makedirs(d)
            with open(os.path.join(d, "data"), "w") as f:
                f.write("secret-%d" % i)
        with open(os.path.join(self.home, ".shiftkey", "settings.json"), "w") as f:
            f.write("{\"mine\": 1}")
        self.db = os.path.join(self.home, db)
        os.makedirs(os.path.dirname(self.db))
        with open(self.db, "w") as f:
            f.write("my-login")
        with open(self.db + "-wal", "w") as f:
            f.write("my-wal")
        self.snap = self.snapshot()

    def snapshot(self):
        out = {}
        for p in sorted(glob.glob(os.path.join(self.home, ".shiftkey", "**"), recursive=True)):
            out[p] = self.read(p) if os.path.isfile(p) else None
        for suf in ("", "-wal", "-shm"):
            q = self.db + suf
            out[q] = self.read(q) if os.path.isfile(q) else None
        return out

    def backups(self):
        return glob.glob(os.path.join(self.home, ".shiftkey-backup-*"))

    def replace(self, *extra, **env):
        return self.run_script("--url", URL, "--code", CODE, "--branch", "feat/x", "--replace", *extra, **env)

    def assert_nothing_changed(self):
        self.assertEqual(self.snapshot(), self.snap)
        self.assertEqual(self.backups(), [])
        bad = [c for c in self.calls() if c.startswith("sk ") or (c.startswith("sudo") and c != "sudo -n true") or " disable" in c or " enable" in c
               or "bootout" in c or "bootstrap" in c or " clone " in c]
        self.assertEqual(bad, [])
        self.assertEqual(os.listdir(self.unit_dir), [])


class ReplaceFlowTests(ReplaceCase):
    def test_linux_backs_up_stops_old_services_clears_accounts_then_joins(self):
        self.make_machine(3)
        r = self.replace("--yes", ACTIVE="0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        bk = self.backups()
        self.assertEqual(len(bk), 1)
        bk = bk[0]
        self.assertEqual(stat.S_IMODE(os.stat(bk).st_mode), 0o700)
        self.assertEqual(sorted(os.listdir(os.path.join(bk, "shiftkey", "accounts"))), ["acc0", "acc1", "acc2"])
        self.assertEqual(self.read(os.path.join(bk, "shiftkey", "accounts", "acc1", "data")), "secret-1")
        self.assertEqual(self.read(os.path.join(bk, "kiro-cli", "data.sqlite3")), "my-login")
        self.assertEqual(self.read(os.path.join(bk, "kiro-cli", "data.sqlite3-wal")), "my-wal")
        self.assertEqual(os.listdir(os.path.join(self.home, ".shiftkey", "accounts")), [])
        calls = self.calls()
        self.assertIn("systemctl disable --now shiftkey-watch.service", calls)
        self.assertIn("systemctl --user disable --now shiftkey-watch.service", calls)
        self.assertLess(calls.index("systemctl disable --now shiftkey-watch.service"), calls.index("sk pool join"))
        touched = [c for c in calls if ("disable" in c or "stop" in c)]
        self.assertTrue(all("shiftkey-watch.service" in c for c in touched), touched)
        self.assertIn("sk set pool-sync on", calls)
        self.assertTrue(os.path.exists(os.path.join(self.unit_dir, "shiftkey-pool-watch.service")))
        self.assertIn("--restore " + bk, r.stdout)
        self.assertNotIn(CODE, r.stdout + r.stderr)

    def test_no_old_service_and_one_account_still_works(self):
        self.make_machine(1)
        r = self.replace("--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(any("disable" in c for c in self.calls()))
        self.assertEqual(os.listdir(os.path.join(self.home, ".shiftkey", "accounts")), [])

    def test_mac_stops_only_the_watch_label(self):
        self.make_machine(2, db=MAC_DB)
        os.makedirs(self.agents)
        open(os.path.join(self.agents, "com.shiftkey.watch.plist"), "w").close()
        lst = "1\t0\tcom.shiftkey.watch\n2\t0\tcom.other.thing\n3\t0\tcom.shiftkey.pool-watch\n4\t0\tcom.shiftkey.app"
        r = self.replace("--yes", FAKE_OS="Darwin", LAUNCH_LIST=lst)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = self.calls()
        self.assertIn("launchctl bootout gui/1000/com.shiftkey.watch", calls)
        self.assertIn("launchctl disable gui/1000/com.shiftkey.watch", calls)
        self.assertFalse(any("com.other.thing" in c or "com.shiftkey.app" in c for c in calls))
        self.assertFalse(any(c.startswith("launchctl disable") and "pool-watch" in c for c in calls))
        bk = self.backups()[0]
        self.assertEqual(self.read(os.path.join(bk, "kiro-cli", "data.sqlite3")), "my-login")
        self.assertEqual(os.listdir(os.path.join(self.home, ".shiftkey", "accounts")), [])

    def test_failed_join_after_clearing_keeps_backup_and_prints_restore_command(self):
        self.make_machine(2)
        r = self.replace("--yes", FAIL_JOIN="1")
        self.assertNotEqual(r.returncode, 0)
        bk = self.backups()
        self.assertEqual(len(bk), 1)
        self.assertIn("--restore " + bk[0], r.stderr)
        self.assertEqual(sorted(os.listdir(os.path.join(bk[0], "shiftkey", "accounts"))), ["acc0", "acc1"])


class UnbufferedOutputTests(ReplaceCase):
    def test_system_and_user_units_and_plist_set_pythonunbuffered(self):
        self.assertEqual(self.good().returncode, 0)
        self.assertIn("Environment=PYTHONUNBUFFERED=1", self.read(os.path.join(self.unit_dir, "shiftkey-pool-watch.service")))
        self.fake("sudo", "exit 1\n")
        self.assertEqual(self.good().returncode, 0)
        self.assertIn("Environment=PYTHONUNBUFFERED=1", self.read(os.path.join(self.tmp, "uunits", "shiftkey-pool-watch.service")))
        self.assertEqual(self.good(FAKE_OS="Darwin").returncode, 0)
        plist = self.read(os.path.join(self.agents, "com.shiftkey.pool-watch.plist"))
        self.assertIn("<key>PYTHONUNBUFFERED</key><string>1</string>", plist)


class ReplaceConfirmTests(ReplaceCase):
    def test_no_tty_and_no_yes_exits_without_changing_anything(self):
        self.make_machine(3)
        r = self.replace(ACTIVE="0", SHIFTKEY_TTY=os.path.join(self.tmp, "no-such-tty"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("读不到终端", r.stdout)
        self.assert_nothing_changed()

    def test_answer_other_than_yes_cancels(self):
        self.make_machine(3)
        for ans in ("no\n", "y\n", "\n", ""):
            with open(self.ttyfile, "w") as f:
                f.write(ans)
            r = self.replace(ACTIVE="0", SHIFTKEY_TTY=self.ttyfile)
            self.assertEqual(r.returncode, 1, ans)
            self.assert_nothing_changed()

    def test_yes_from_terminal_lists_what_it_will_do_then_proceeds(self):
        self.make_machine(2)
        with open(self.ttyfile, "w") as f:
            f.write("yes\n")
        r = self.replace(ACTIVE="0", SHIFTKEY_TTY=self.ttyfile)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("acc0", r.stdout)
        self.assertIn("system shiftkey-watch.service", r.stdout)
        self.assertEqual(len(self.backups()), 1)


class ReplaceChecksTests(ReplaceCase):
    def test_unreachable_repo_changes_nothing_even_with_yes(self):
        self.make_machine(3)
        self.fake("git", 'echo "git $*" >> "$LOG"\n[ "$1" != ls-remote ] || exit 2\n')
        r = self.replace("--yes", ACTIVE="0")
        self.assertEqual(r.returncode, 1)
        self.assert_nothing_changed()

    def test_system_watch_running_without_root_or_sudo_exits_3_untouched(self):
        self.make_machine(3)
        self.fake("sudo", "exit 1\n")
        r = self.replace("--yes", ACTIVE="0")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assert_nothing_changed()

    def test_manually_started_watch_process_exits_3_untouched(self):
        self.make_machine(3)
        r = self.replace("--yes", PGREP_OUT="123 python cli.py watch")
        self.assertEqual(r.returncode, 3)
        self.assert_nothing_changed()

    def test_mac_watch_without_its_plist_exits_3_untouched(self):
        self.make_machine(2, db=MAC_DB)
        r = self.replace("--yes", FAKE_OS="Darwin", LAUNCH_LIST="1\t0\tcom.shiftkey.watch")
        self.assertEqual(r.returncode, 3)
        self.assert_nothing_changed()

    def test_no_python_changes_nothing(self):
        self.make_machine(3)
        r = self.replace("--yes", ACTIVE="0", SHIFTKEY_PYTHON="/nonexistent/python3")
        self.assertNotEqual(r.returncode, 0)
        self.assert_nothing_changed()

    def test_arguments_that_cannot_go_together_exit_2_untouched(self):
        self.make_machine(2)
        iso = os.path.join(self.tmp, "iso")
        for args in (["--replace", "--home", iso], ["--yes"], ["--restore", self.tmp + "/x", "--replace"],
                     ["--restore", self.tmp + "/x", "--home", iso], ["--restore", "relative"]):
            r = self.run_script("--url", URL, "--code", CODE, *args)
            self.assertEqual(r.returncode, 2, args)
        self.assert_nothing_changed()
        self.assertFalse(os.path.exists(iso))


class BlockedMessageTests(ReplaceCase):
    def test_two_accounts_message_keeps_options_1_and_2_and_adds_3(self):
        self.make_machine(2)
        r = self.good()
        self.assertEqual(r.returncode, 4)
        out = r.stdout
        self.assertIn("  1. 换一台没有自己账号的机器接入。", out)
        self.assertIn("  2. 用隔离目录，借来的号放在单独目录里，不碰你的 2 个账号。重新运行：", out)
        self.assertIn("  3. ", out)
        self.assertIn("--url %s --replace" % URL, out)
        self.assertNotIn(CODE, out)

    def test_old_watch_message_keeps_options_1_and_2_and_adds_3(self):
        r = self.good(ACTIVE="0")
        self.assertEqual(r.returncode, 3)
        self.assertIn("  1. 先停掉它（systemctl stop shiftkey-watch；", r.stdout)
        self.assertIn("  2. 用隔离目录，不碰它和你的账号。重新运行：", r.stdout)
        self.assertIn("--url %s --replace" % URL, r.stdout)


class RestoreTests(ReplaceCase):
    def test_restore_puts_everything_back_and_turns_old_service_on(self):
        self.make_machine(3)
        self.assertEqual(self.replace("--yes", ACTIVE="0").returncode, 0)
        with open(self.db, "w") as f:
            f.write("borrowed-login")
        os.remove(self.db + "-wal")
        open(self.log, "w").close()
        bk = self.backups()[0]
        r = self.run_script("--restore", bk)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.snapshot(), self.snap)                 # ~/.shiftkey 和登录逐字节回来
        self.assertEqual(os.listdir(self.unit_dir), [])               # 号池服务卸掉
        calls = self.calls()
        self.assertIn("systemctl disable --now shiftkey-pool-watch.service", calls)
        self.assertIn("systemctl enable --now shiftkey-watch.service", calls)
        self.assertIn("systemctl --user enable --now shiftkey-watch.service", calls)
        self.assertEqual(len(glob.glob(os.path.join(self.home, ".shiftkey-pool-after-*"))), 1)   # 号池期间的目录挪开不删
        aside = [x for x in os.listdir(os.path.dirname(self.db)) if x.startswith("data.sqlite3.pool-after-")]
        self.assertEqual(len(aside), 1)
        self.assertEqual(self.read(os.path.join(os.path.dirname(self.db), aside[0])), "borrowed-login")
        self.assertTrue(os.path.isdir(bk))                            # 备份本身不删

    def test_restore_on_mac_enables_and_bootstraps_the_old_label(self):
        self.make_machine(2, db=MAC_DB)
        os.makedirs(self.agents)
        open(os.path.join(self.agents, "com.shiftkey.watch.plist"), "w").close()
        self.assertEqual(self.replace("--yes", FAKE_OS="Darwin", LAUNCH_LIST="1\t0\tcom.shiftkey.watch").returncode, 0)
        open(self.log, "w").close()
        r = self.run_script("--restore", self.backups()[0], FAKE_OS="Darwin")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = self.calls()
        self.assertIn("launchctl enable gui/1000/com.shiftkey.watch", calls)
        self.assertIn("launchctl bootstrap gui/1000 %s/com.shiftkey.watch.plist" % self.agents, calls)
        self.assertFalse(os.path.exists(os.path.join(self.agents, "com.shiftkey.pool-watch.plist")))
        self.assertEqual(self.snapshot(), self.snap)

    def test_restore_refuses_a_directory_without_the_marker(self):
        self.make_machine(2)
        other = os.path.join(self.tmp, "other")
        os.makedirs(os.path.join(other, "shiftkey"))
        r = self.run_script("--restore", other)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.snapshot(), self.snap)
        self.assertEqual(self.calls(), [])

    def test_restore_reports_failure_when_old_system_service_cannot_be_enabled(self):
        self.make_machine(2)
        self.assertEqual(self.replace("--yes", ACTIVE="0").returncode, 0)
        self.fake("sudo", "exit 1\n")
        r = self.run_script("--restore", self.backups()[0])
        self.assertEqual(r.returncode, 1)
        self.assertIn("systemctl enable --now shiftkey-watch.service", r.stdout)
        self.assertEqual(self.snapshot(), self.snap)                 # 文件已经放回，只有服务没开


if __name__ == "__main__":
    unittest.main()
