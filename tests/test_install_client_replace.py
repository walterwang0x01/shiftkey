"""install_client.sh：本机已经装了 ShiftKey 时原地升级（--accounts=pool|backup|cancel）和 --restore。
命令都用替身，HOME 指到临时目录，不碰真实账号、钥匙串和 kiro-cli 登录。"""
import glob
import os
import shutil
import stat
import time
import unittest

import _support  # noqa: F401  整进程防护
from test_install_client_script import ScriptCase, URL, CODE

MAC_DB = os.path.join("Library", "Application Support", "kiro-cli", "data.sqlite3")
LINUX_DB = os.path.join(".local", "share", "kiro-cli", "data.sqlite3")
REPO = "https://github.com/walterwang0x01/shiftkey.git"


class UpgradeCase(ScriptCase):
    def setUp(self):
        super().setUp()
        self.agents = os.path.join(self.tmp, "agents")
        self.ttyfile = os.path.join(self.tmp, "tty")
        self.prog = os.path.join(self.tmp, "oldprog")
        self.db = os.path.join(self.home, LINUX_DB)
        self.units0 = None

    # —— 造一台「已经装了 ShiftKey」的机器 ——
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

    def make_prog(self, where=None):
        """原来装的程序：有 backend/cli.py 和 .git 的目录。"""
        where = where or self.prog
        os.makedirs(os.path.join(where, "backend"))
        os.makedirs(os.path.join(where, ".git"))
        shutil.copy(self.stub, os.path.join(where, "backend", "cli.py"))
        return where

    def old_unit(self, prog=None):
        with open(os.path.join(self.unit_dir, "shiftkey-watch.service"), "w") as f:
            f.write("[Service]\nExecStart=/usr/bin/python3 %s/backend/cli.py watch\n" % (prog or self.prog))
        self.units0 = sorted(os.listdir(self.unit_dir))

    def old_plist(self, prog=None, label="com.shiftkey.watch"):
        os.makedirs(self.agents, exist_ok=True)
        with open(os.path.join(self.agents, label + ".plist"), "w") as f:
            f.write("<array><string>/usr/bin/python3</string><string>%s/backend/cli.py</string><string>watch</string></array>"
                    % (prog or self.prog))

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

    def upgrade(self, choice="pool", *extra, **env):
        args = ["--url", URL, "--code", CODE, "--branch", "feat/x"]
        if choice:
            args.append("--accounts=" + choice)
        return self.run_script(*args, *extra, **env)

    def go(self, choice="pool", **env):
        return self.upgrade(choice, "--yes", **env)

    def assert_nothing_changed(self):
        self.assertEqual(self.snapshot(), self.snap)
        self.assertEqual(self.backups(), [])
        bad = [c for c in self.calls() if c.startswith("sk ") or (c.startswith("sudo") and c != "sudo -n true")
               or " disable" in c or " enable" in c or "bootout" in c or "bootstrap" in c or " clone " in c
               or " fetch " in c or " checkout " in c]
        self.assertEqual(bad, [])
        self.assertEqual(sorted(os.listdir(self.unit_dir)), self.units0 or [])
        self.assertFalse(os.path.exists(self.dir))


class UpgradeFlowTests(UpgradeCase):
    def test_pool_choice_replaces_the_old_program_in_place_and_only_clears_after_everything_went_in(self):
        self.make_machine(3)
        self.make_prog()
        self.old_unit()
        r = self.go("pool", ACTIVE="0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = self.calls()
        self.assertIn("git -C %s fetch --quiet %s feat/x" % (self.prog, REPO), calls)
        self.assertIn("git -C %s checkout --quiet -B feat/x FETCH_HEAD" % self.prog, calls)
        self.assertFalse(any(" clone " in c for c in calls))                     # 不另外装一份
        self.assertFalse(os.path.exists(self.dir))
        order = [calls.index(x) for x in ("sk pool join", "sk pool contribute",
                                          "systemctl disable --now shiftkey-watch.service", "sk set pool-sync on")]
        self.assertEqual(order, sorted(order))
        unit = self.read(os.path.join(self.unit_dir, "shiftkey-pool-watch.service"))
        self.assertIn("ExecStart=%s %s/backend/cli.py watch" % (os.sys.executable, self.prog), unit)
        self.assertEqual(os.listdir(os.path.join(self.home, ".shiftkey", "accounts")), [])
        bk = self.backups()
        self.assertEqual(len(bk), 1)
        self.assertEqual(stat.S_IMODE(os.stat(bk[0]).st_mode), 0o700)
        self.assertEqual(self.read(os.path.join(bk[0], "kiro-cli", "data.sqlite3")), "my-login")
        self.assertEqual(self.read(os.path.join(bk[0], "kiro-cli", "data.sqlite3-wal")), "my-wal")
        self.assertEqual(sorted(os.listdir(os.path.join(bk[0], "shiftkey", "accounts"))), ["acc0", "acc1", "acc2"])
        self.assertIn("head=aaaa1111", self.read(os.path.join(bk[0], "program")))
        self.assertIn("branch=main", self.read(os.path.join(bk[0], "program")))
        self.assertTrue(os.path.exists(os.path.join(bk[0], "contributed")))
        touched = [c for c in calls if "disable" in c or " stop " in c]
        self.assertTrue(all("shiftkey-watch.service" in c for c in touched), touched)
        self.assertIn(self.prog, r.stdout)
        self.assertIn("--restore " + bk[0], r.stdout)
        self.assertNotIn(CODE, r.stdout + r.stderr)

    def test_backup_choice_does_not_put_anything_into_the_pool(self):
        self.make_machine(2)
        r = self.go("backup")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("sk pool contribute", self.calls())
        self.assertFalse(os.path.exists(os.path.join(self.backups()[0], "contributed")))
        self.assertEqual(os.listdir(os.path.join(self.home, ".shiftkey", "accounts")), [])
        self.assertNotIn("放进号池的号", r.stdout)

    def test_one_account_failing_to_go_in_clears_nothing_and_stops_nothing(self):
        self.make_machine(3)
        self.old_unit()
        r = self.go("pool", ACTIVE="0", FAIL_CONTRIBUTE="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.snapshot(), self.snap)                              # 号和登录一个没动
        calls = self.calls()
        self.assertFalse(any("disable" in c or " stop " in c for c in calls))     # 旧服务没停
        self.assertNotIn("sk set pool-sync on", calls)
        self.assertEqual(sorted(os.listdir(self.unit_dir)), self.units0)           # 没装号池服务
        self.assertIn("一个都没清", r.stderr)
        self.assertIn("--restore", r.stderr)
        self.assertIn("重新运行同一条命令", r.stderr)
        self.assertNotIn("已加入号池，但常驻服务没装上", r.stderr)    # S7：号没清、旧服务还在，不能说这句
        self.assertNotIn("sk watch", r.stderr)
        self.assertEqual(len(self.backups()), 1)

    def test_removed_in_pool_gives_two_ways_out_and_still_clears_nothing(self):
        self.make_machine(3)
        self.old_unit()
        out = ("放进号池：本机共 3 个号，新放入 0 个，号池里已有 1 个，失败 1 个\n"
               "  失败：demo-user（removed_in_pool）：这个号已在号池里被移出，不会再放回去。")
        r = self.go("pool", ACTIVE="0", FAIL_CONTRIBUTE="1", CONTRIBUTE_OUT=out)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.snapshot(), self.snap)
        calls = self.calls()
        self.assertFalse(any("disable" in c or " stop " in c for c in calls))
        self.assertNotIn("sk set pool-sync on", calls)
        both = r.stdout + r.stderr
        self.assertIn("已在号池里被移出", both)
        self.assertIn("--accounts=backup --yes", both)
        self.assertIn("「账号」页", both)
        self.assertIn("一个都没清", r.stderr)
        self.assertNotIn("可以重新运行同一条命令", both)

    def test_rerun_after_failed_contribute_stays_in_the_upgrade_flow_and_skips_join(self):
        self.make_machine(3)
        self.old_unit()
        r = self.go("pool", ACTIVE="0", FAIL_CONTRIBUTE="1", MAKE_TOKEN="1")      # join 成功、设备令牌已写下、contribute 失败
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(os.path.exists(os.path.join(self.home, ".shiftkey", "pool-device-token")))
        self.assertEqual(sorted(os.listdir(os.path.join(self.home, ".shiftkey", "accounts"))), ["acc0", "acc1", "acc2"])
        open(self.log, "w").close()
        time.sleep(1.1)                                                           # 备份目录名按秒，不能撞
        r = self.go("pool", ACTIVE="0")                                           # 同一条命令再来一次
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = self.calls()
        self.assertNotIn("sk pool join", calls)                                   # 不再加入
        self.assertIn("sk pool contribute", calls)                                # 从 contribute 重试
        self.assertIn("systemctl disable --now shiftkey-watch.service", calls)    # 走升级流程：旧服务停掉
        self.assertEqual(os.listdir(os.path.join(self.home, ".shiftkey", "accounts")), [])
        self.assertFalse(os.path.exists(os.path.join(self.home, ".shiftkey", "pool-upgrade-pending")))

    def test_machine_already_joined_and_only_borrowing_is_not_an_upgrade(self):
        os.makedirs(os.path.join(self.home, ".shiftkey", "accounts", "borrowed"))
        with open(os.path.join(self.home, ".shiftkey", "pool-device-token"), "w") as f:
            f.write("dev-token")
        r = self.go("pool")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("sk pool contribute", self.calls())
        self.assertEqual(self.backups(), [])

    def test_failed_join_clears_nothing_and_stops_nothing(self):
        self.make_machine(3)
        self.old_unit()
        r = self.go("pool", ACTIVE="0", FAIL_JOIN="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.snapshot(), self.snap)
        self.assertNotIn("sk pool contribute", self.calls())
        self.assertFalse(any("disable" in c for c in self.calls()))

    def test_program_not_found_installs_to_the_default_directory_and_says_so(self):
        self.make_machine(2)
        self.old_unit()
        os.remove(os.path.join(self.unit_dir, "shiftkey-watch.service"))
        r = self.go("backup", ACTIVE="0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(any(" clone " in c for c in self.calls()))
        self.assertIn("没找到原来的程序", r.stdout)
        self.assertIn(self.dir, r.stdout)

    def test_dirty_old_program_is_left_alone(self):
        self.make_machine(2)
        self.make_prog()
        self.old_unit()
        r = self.go("backup", ACTIVE="0", GIT_DIRTY="M backend/cli.py")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(any(c.startswith("git -C %s fetch" % self.prog) for c in self.calls()))
        self.assertTrue(any(" clone " in c for c in self.calls()))
        self.assertIn("没提交的改动", r.stdout)

    def test_kiro_crew_app_is_not_replaced_and_the_report_says_so(self):
        self.make_machine(2)
        app = self.make_prog(os.path.join(self.home, ".kiro", "crew", "apps", "shiftkey"))
        self.old_unit(app)
        r = self.go("backup", ACTIVE="0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(any(c.startswith("git -C %s" % app) for c in self.calls()))
        self.assertTrue(any(" clone " in c for c in self.calls()))
        self.assertIn("Kiro Crew 自带的 ShiftKey", r.stdout)

    def test_kiro_crew_app_alone_is_reported_even_without_any_service(self):
        self.make_machine(2, db=MAC_DB)
        app = self.make_prog(os.path.join(self.home, ".kiro", "crew", "apps", "shiftkey"))
        r = self.go("backup", FAKE_OS="Darwin")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Kiro Crew 自带的 ShiftKey", r.stdout)
        self.assertFalse(any(c.startswith("git -C %s" % app) for c in self.calls()))

    def test_mac_finds_the_program_in_the_plist_and_stops_only_that_label(self):
        self.make_machine(2, db=MAC_DB)
        self.make_prog()
        self.old_plist()
        lst = "1\t0\tcom.shiftkey.watch\n2\t0\tcom.other.thing\n3\t0\tcom.shiftkey.pool-watch\n4\t0\tcom.shiftkey.app"
        r = self.go("pool", FAKE_OS="Darwin", LAUNCH_LIST=lst)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = self.calls()
        self.assertIn("git -C %s fetch --quiet %s feat/x" % (self.prog, REPO), calls)
        self.assertIn("launchctl bootout gui/1000/com.shiftkey.watch", calls)
        self.assertIn("launchctl disable gui/1000/com.shiftkey.watch", calls)
        self.assertFalse(any("com.other.thing" in c or "com.shiftkey.app" in c for c in calls))
        self.assertFalse(any(c.startswith("launchctl disable") and "pool-watch" in c for c in calls))
        plist = self.read(os.path.join(self.agents, "com.shiftkey.pool-watch.plist"))
        self.assertIn("%s/backend/cli.py</string><string>watch" % self.prog, plist)
        self.assertIn("<key>PYTHONUNBUFFERED</key>", plist)

    def test_machine_with_nothing_installed_behaves_as_before(self):
        r = self.go("pool")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("sk pool contribute", self.calls())
        self.assertEqual(self.backups(), [])
        self.assertNotIn("已经装了 ShiftKey", r.stdout)


class ChoiceTests(UpgradeCase):
    def answer(self, text):
        with open(self.ttyfile, "w") as f:
            f.write(text)

    def test_the_question_lists_accounts_and_old_services(self):
        self.make_machine(2)
        self.old_unit()
        self.answer("3\n")
        r = self.upgrade("", ACTIVE="0", SHIFTKEY_TTY=self.ttyfile)
        self.assertEqual(r.returncode, 4)
        for want in ("acc0", "acc1", "system shiftkey-watch.service", "[1] 放进号池", "[2] 只备份", "[3] 取消"):
            self.assertIn(want, r.stdout)

    def test_1_goes_into_the_pool_and_2_only_backs_up(self):
        self.make_machine(2)
        self.answer("1\n")
        self.assertEqual(self.upgrade("", SHIFTKEY_TTY=self.ttyfile).returncode, 0)
        self.assertIn("sk pool contribute", self.calls())
        open(self.log, "w").close()
        shutil.rmtree(self.home)
        os.makedirs(self.home)
        self.make_machine(2)
        shutil.rmtree(self.dir, ignore_errors=True)
        self.answer("2\n")
        self.assertEqual(self.upgrade("", SHIFTKEY_TTY=self.ttyfile).returncode, 0)
        self.assertNotIn("sk pool contribute", self.calls())

    def test_enter_alone_means_1_and_a_closed_terminal_does_not(self):
        self.make_machine(2)
        self.answer("\n")
        self.assertEqual(self.upgrade("", SHIFTKEY_TTY=self.ttyfile).returncode, 0)
        self.assertIn("sk pool contribute", self.calls())

    def test_yes_without_accounts_means_pool(self):
        self.make_machine(2)
        r = self.upgrade("", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("sk pool contribute", self.calls())
        self.assertEqual(self.read(os.path.join(self.backups()[0], "choice")).strip(), "pool")

    def test_3_and_anything_else_cancel_with_exit_4_and_change_nothing(self):
        self.make_machine(3)
        self.old_unit()
        for text in ("3\n", "x\n", "yes\n", "", "0\n"):
            self.answer(text)
            r = self.upgrade("", ACTIVE="0", SHIFTKEY_TTY=self.ttyfile)
            self.assertEqual(r.returncode, 4, text)
            self.assert_nothing_changed()

    def test_no_terminal_and_no_argument_is_a_cancel(self):
        self.make_machine(3)
        self.old_unit()
        r = self.upgrade("", ACTIVE="0")
        self.assertEqual(r.returncode, 4)
        self.assertIn("读不到终端", r.stdout)
        self.assert_nothing_changed()

    def test_argument_without_yes_asks_for_yes_and_cancels_on_no_or_without_terminal(self):
        self.make_machine(3)
        self.assertEqual(self.upgrade("pool").returncode, 4)                       # 没终端：取消
        self.assert_nothing_changed()
        self.answer("no\n")
        self.assertEqual(self.upgrade("pool", SHIFTKEY_TTY=self.ttyfile).returncode, 4)
        self.assert_nothing_changed()
        self.answer("yes\n")
        self.assertEqual(self.upgrade("pool", SHIFTKEY_TTY=self.ttyfile).returncode, 0)

    def test_cancel_argument_exits_4_even_with_yes(self):
        self.make_machine(3)
        self.assertEqual(self.go("cancel").returncode, 4)
        self.assert_nothing_changed()


class ChecksTests(UpgradeCase):
    def test_unreachable_repo_changes_nothing_even_with_yes(self):
        self.make_machine(3)
        self.old_unit()
        self.fake("git", 'echo "git $*" >> "$LOG"\n[ "$1" != ls-remote ] || exit 2\n')
        r = self.go("pool", ACTIVE="0")
        self.assertEqual(r.returncode, 1)
        self.assert_nothing_changed()

    def test_system_watch_running_without_root_or_sudo_exits_3_untouched(self):
        self.make_machine(3)
        self.old_unit()
        self.fake("sudo", "exit 1\n")
        r = self.go("pool", ACTIVE="0")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assert_nothing_changed()

    def test_manually_started_watch_process_exits_3_untouched(self):
        self.make_machine(3)
        r = self.go("pool", PGREP_OUT="123 python cli.py watch")
        self.assertEqual(r.returncode, 3)
        self.assert_nothing_changed()

    def test_mac_watch_without_its_plist_exits_3_untouched(self):
        self.make_machine(2, db=MAC_DB)
        r = self.go("pool", FAKE_OS="Darwin", LAUNCH_LIST="1\t0\tcom.shiftkey.watch")
        self.assertEqual(r.returncode, 3)
        self.assert_nothing_changed()

    def test_no_python_changes_nothing(self):
        self.make_machine(3)
        self.old_unit()
        r = self.go("pool", ACTIVE="0", SHIFTKEY_PYTHON="/nonexistent/python3")
        self.assertNotEqual(r.returncode, 0)
        self.assert_nothing_changed()

    def test_arguments_that_cannot_go_together_exit_2_untouched(self):
        self.make_machine(2)
        iso = os.path.join(self.tmp, "iso")
        for args in (["--accounts=pool", "--yes", "--home", iso], ["--yes", "--home", iso], ["--accounts=bad", "--yes"],
                     ["--restore", self.tmp + "/x", "--accounts=pool"], ["--restore", "relative"],
                     ["--replace"], ["--uninstall", "--home", iso, "--accounts=pool"]):
            r = self.run_script("--url", URL, "--code", CODE, *args)
            self.assertEqual(r.returncode, 2, args)
        self.assert_nothing_changed()
        self.assertFalse(os.path.exists(iso))


class UnbufferedOutputTests(UpgradeCase):
    def test_system_and_user_units_and_plist_set_pythonunbuffered(self):
        self.assertEqual(self.good().returncode, 0)
        self.assertIn("Environment=PYTHONUNBUFFERED=1", self.read(os.path.join(self.unit_dir, "shiftkey-pool-watch.service")))
        self.fake("sudo", "exit 1\n")
        self.assertEqual(self.good().returncode, 0)
        self.assertIn("Environment=PYTHONUNBUFFERED=1", self.read(os.path.join(self.tmp, "uunits", "shiftkey-pool-watch.service")))
        self.assertEqual(self.good(FAKE_OS="Darwin").returncode, 0)
        plist = self.read(os.path.join(self.agents, "com.shiftkey.pool-watch.plist"))
        self.assertIn("<key>PYTHONUNBUFFERED</key><string>1</string>", plist)


class RestoreTests(UpgradeCase):
    def test_restore_puts_everything_back_including_the_old_program_version_and_turns_old_service_on(self):
        self.make_machine(3)
        self.make_prog()
        self.old_unit()
        self.assertEqual(self.go("pool", ACTIVE="0").returncode, 0)
        with open(self.db, "w") as f:
            f.write("borrowed-login")
        os.remove(self.db + "-wal")
        open(self.log, "w").close()
        bk = self.backups()[0]
        r = self.run_script("--restore", bk)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.snapshot(), self.snap)
        self.assertEqual(sorted(os.listdir(self.unit_dir)), self.units0)           # 号池服务卸掉，旧 unit 还在
        calls = self.calls()
        self.assertIn("git -C %s checkout --quiet -f -B main aaaa1111" % self.prog, calls)
        self.assertIn("systemctl disable --now shiftkey-pool-watch.service", calls)
        self.assertIn("systemctl enable --now shiftkey-watch.service", calls)
        self.assertEqual(len(glob.glob(os.path.join(self.home, ".shiftkey-pool-after-*"))), 1)
        aside = [x for x in os.listdir(os.path.dirname(self.db)) if x.startswith("data.sqlite3.pool-after-")]
        self.assertEqual(self.read(os.path.join(os.path.dirname(self.db), aside[0])), "borrowed-login")
        self.assertIn("还在号池里", r.stdout)
        self.assertTrue(os.path.isdir(bk))

    def test_restore_after_backup_choice_does_not_mention_pool_accounts(self):
        self.make_machine(2)
        self.assertEqual(self.go("backup").returncode, 0)
        r = self.run_script("--restore", self.backups()[0])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("还在号池里", r.stdout)
        self.assertEqual(self.snapshot(), self.snap)

    def test_restore_on_mac_enables_and_bootstraps_the_old_label(self):
        self.make_machine(2, db=MAC_DB)
        self.make_prog()
        self.old_plist()
        self.assertEqual(self.go("backup", FAKE_OS="Darwin", LAUNCH_LIST="1\t0\tcom.shiftkey.watch").returncode, 0)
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

    def test_restore_tells_the_pool_leave_first_and_still_restores_when_it_cannot(self):
        """--restore 和 --uninstall 一样：卸号池服务前先用本机设备凭证告诉号池「我走了」；没送达也照常恢复。"""
        for fail in ("", "1"):
            with self.subTest(fail=fail):
                self.setUp()
                self.make_machine(2)
                self.make_prog()
                self.old_unit()
                self.assertEqual(self.go("pool", ACTIVE="0").returncode, 0)
                open(self.log, "w").close()
                r = self.run_script("--restore", self.backups()[0], FAIL_LEAVE=fail)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                calls = self.calls()
                self.assertIn("sk pool leave", calls)
                self.assertLess(calls.index("sk pool leave"), calls.index("systemctl disable --now shiftkey-pool-watch.service"))
                self.assertEqual("手动吊销" in r.stdout, bool(fail))
                self.assertEqual(self.snapshot(), self.snap)

    def test_b_root_enables_the_old_system_service_without_sudo(self):
        """B：root 没有 sudo 也能开回旧系统服务，不能报「没有权限」。"""
        self.make_machine(2)
        self.old_unit()
        self.assertEqual(self.go("backup", ACTIVE="0").returncode, 0)
        self.fake("sudo", "exit 1\n")
        open(self.log, "w").close()
        r = self.run_script("--restore", self.backups()[0], FAKE_UID="0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("没有权限", r.stdout)
        self.assertIn("systemctl enable --now shiftkey-watch.service", self.calls())
        self.assertFalse(any(c.startswith("sudo") for c in self.calls()))

    def test_restore_reports_failure_when_old_system_service_cannot_be_enabled(self):
        self.make_machine(2)
        self.old_unit()
        self.assertEqual(self.go("backup", ACTIVE="0").returncode, 0)
        self.fake("sudo", "exit 1\n")
        r = self.run_script("--restore", self.backups()[0])
        self.assertEqual(r.returncode, 1)
        self.assertIn("systemctl enable --now shiftkey-watch.service", r.stdout)
        self.assertEqual(self.snapshot(), self.snap)


if __name__ == "__main__":
    unittest.main()
