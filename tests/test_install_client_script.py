"""一键安装脚本（poolsvc/install_client.sh）：语法检查和关键步骤。命令都用替身，不联网、不装服务、不碰真实 HOME。"""
import os
import shutil
import stat
import subprocess
import sys
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S

SCRIPT = os.path.join(S.ROOT, "poolsvc", "install_client.sh")
URL = "https://pool.example.test"
CODE = "ABCDE-FGHJK-LMNPQ-RSTUV-W2345-6"


class ScriptSyntaxTests(unittest.TestCase):
    def test_posix_sh_syntax(self):
        for shell in ("sh", "dash"):
            if shutil.which(shell):
                subprocess.run([shell, "-n", SCRIPT], check=True)

    @unittest.skipUnless(shutil.which("shellcheck"), "shellcheck 没装")
    def test_shellcheck_clean(self):
        r = subprocess.run(["shellcheck", "-s", "sh", SCRIPT], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout)


class ScriptCase(unittest.TestCase):
    """bin 目录放替身命令，每次调用记进 calls.log。"""

    def setUp(self):
        self.tmp = S.make_tmp_dir()
        self.bin, self.home = os.path.join(self.tmp, "bin"), os.path.join(self.tmp, "home")
        os.makedirs(self.bin)
        os.makedirs(self.home)
        self.log = os.path.join(self.tmp, "calls.log")
        open(self.log, "w").close()
        self.dir = os.path.join(self.tmp, "client")
        self.stub = os.path.join(self.tmp, "cli_stub.py")
        with open(self.stub, "w") as f:
            f.write("import os, sys\nopen(os.environ['LOG'], 'a').write('sk ' + ' '.join(sys.argv[1:]) + '\\n')\n"
                    "if sys.argv[1:3] == ['pool', 'join']:\n"
                    "    open(os.environ['LOG'] + '.code', 'a').write(os.environ.get('SHIFTKEY_JOIN_CODE', '') + '\\n')\n"
                    "    if os.environ.get('MAKE_TOKEN'):\n"
                    "        os.makedirs(os.environ['HOME'] + '/.shiftkey', exist_ok=True)\n"
                    "        open(os.environ['HOME'] + '/.shiftkey/pool-device-token', 'w').write('dev-token')\n"
                    "if sys.argv[1:2] == ['settings'] and os.environ.get('PREV_SYNC'):\n    print('pool sync: on')\n"
                    "if sys.argv[1:3] == ['pool', 'contribute'] and os.environ.get('CONTRIBUTE_OUT'):\n    print(os.environ['CONTRIBUTE_OUT'])\n"
                    "sys.exit(1 if (os.environ.get('FAIL_JOIN') and sys.argv[1:3] == ['pool', 'join']) "
                    "or (os.environ.get('FAIL_CONTRIBUTE') and sys.argv[1:3] == ['pool', 'contribute']) "
                    "or (os.environ.get('FAIL_LEAVE') and sys.argv[1:3] == ['pool', 'leave']) "
                    "or (os.environ.get('FAIL_FILEKEY') and sys.argv[1] == 'file-key') "
                    "or (os.environ.get('FAIL_SYNC') and sys.argv[1:4] == ['set', 'pool-sync', 'on']) else 0)\n")
        self.fake("git", 'echo "git $*" >> "$LOG"\n'
                         'case "$*" in *"rev-parse HEAD"*) echo "${GIT_HEAD:-aaaa1111}";; *symbolic-ref*) echo "${GIT_BRANCH:-main}";; '
                         '*"status --porcelain"*) echo "${GIT_DIRTY:-}";; esac\n'
                         'if [ "$1" = clone ]; then for a; do d=$a; done; mkdir -p "$d/backend" "$d/.git"; '
                         'cp "%s" "$d/backend/cli.py"; fi\n' % self.stub)
        self.fake("systemctl", 'echo "systemctl $*" >> "$LOG"\ncase "$*" in *is-active*) exit "${ACTIVE:-1}";; *"show -p MainPID"*) echo "${MAINPID:-0}";; esac\n')
        self.fake("launchctl", 'echo "launchctl $*" >> "$LOG"\nif [ "$1" = list ]; then echo "${LAUNCH_LIST:-}"; fi\n')
        self.fake("sudo", 'echo "sudo $*" >> "$LOG"\nif [ "$1" = -n ]; then shift; fi\nexec "$@"\n')
        self.fake("kiro-cli", 'echo "kiro-cli $*" >> "$LOG"\n')
        self.fake("pgrep", 'echo "${PGREP_OUT:-}"\n[ -n "${PGREP_OUT:-}" ]\n')
        self.fake("uname", 'echo "${FAKE_OS:-Linux}"\n')
        self.fake("id", 'case "$1" in -u) echo "${FAKE_UID:-1000}";; -un) echo tester;; esac\n')
        self.unit_dir = os.path.join(self.tmp, "units")
        os.makedirs(self.unit_dir)

    def fake(self, name, body):
        path = os.path.join(self.bin, name)
        with open(path, "w") as f:
            f.write("#!/bin/sh\n" + body)
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)

    def run_script(self, *args, **env):
        e = {"PATH": self.bin + ":/usr/bin:/bin", "HOME": self.home, "LOG": self.log, "SHIFTKEY_DIR": self.dir,
             "SHIFTKEY_PYTHON": sys.executable, "SHIFTKEY_UNIT_DIR": self.unit_dir,
             "SHIFTKEY_USER_UNIT_DIR": os.path.join(self.tmp, "uunits"),
             "SHIFTKEY_LAUNCH_DIR": os.path.join(self.tmp, "agents"), "SHIFTKEY_WAIT": "0",
             "SHIFTKEY_TTY": os.path.join(self.tmp, "no-such-tty")}   # 默认读不到终端，测试不会卡在提问上
        e.update(env)
        return subprocess.run(["sh", SCRIPT, *args], capture_output=True, text=True, env=e, timeout=60)

    @staticmethod
    def read(path):
        with open(path) as f:
            return f.read()

    def calls(self):
        with open(self.log) as f:
            return f.read().splitlines()

    def good(self, **env):
        return self.run_script("--url", URL, "--code", CODE, "--branch", "feat/x", **env)


class StepsTests(ScriptCase):
    def test_linux_runs_every_step_in_order_and_installs_system_service(self):
        r = self.good()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("已加入并在后台运行", r.stdout)
        sk = [c for c in self.calls() if c.startswith("sk ")]
        self.assertEqual(sk, ["sk file-key enable", "sk set pool-url " + URL, "sk settings",
                              "sk set pool-sync on", "sk pool join"])
        self.assertIn("git clone --quiet --depth 1 --branch feat/x https://github.com/walterwang0x01/shiftkey.git "
                      + self.dir, self.calls())
        unit = self.read(os.path.join(self.unit_dir, "shiftkey-pool-watch.service"))
        self.assertIn("ExecStart=%s %s/backend/cli.py watch" % (sys.executable, self.dir), unit)
        self.assertIn("User=tester", unit)
        self.assertIn("WantedBy=multi-user.target", unit)
        self.assertIn("systemctl enable --now shiftkey-pool-watch.service", self.calls())
        self.assertIn("systemctl restart shiftkey-pool-watch.service", self.calls())
        self.assertNotIn("shiftkey-watch", "".join(c for c in self.calls() if "stop" in c or "disable" in c))
        self.assertEqual(os.listdir(self.home), [])             # 不动 HOME（~/.shiftkey 由客户端自己管）
        self.assertNotIn(CODE, r.stdout + r.stderr)             # 码不回显

    def test_unit_carries_the_path_the_script_found_kiro_cli_with(self):
        r = self.good()
        self.assertEqual(r.returncode, 0, r.stderr)
        unit = self.read(os.path.join(self.unit_dir, "shiftkey-pool-watch.service"))
        self.assertIn('Environment="PATH=%s:/usr/bin:/bin"' % self.bin, unit)

    def test_mac_installs_launch_agent(self):
        r = self.good(FAKE_OS="Darwin")
        self.assertEqual(r.returncode, 0, r.stderr)
        plist = self.read(os.path.join(self.tmp, "agents", "com.shiftkey.pool-watch.plist"))
        self.assertIn("<key>RunAtLoad</key><true/>", plist)
        self.assertIn("<key>KeepAlive</key><true/>", plist)
        self.assertIn("%s/backend/cli.py</string><string>watch" % self.dir, plist)
        self.assertTrue(any(c.startswith("launchctl bootstrap gui/") for c in self.calls()))
        self.assertFalse(any(c.startswith("systemctl") for c in self.calls()))

    def test_existing_checkout_is_updated_not_recloned(self):
        os.makedirs(os.path.join(self.dir, ".git"))
        os.makedirs(os.path.join(self.dir, "backend"))
        with open(os.path.join(self.dir, "backend", "cli.py"), "w") as f:
            f.write("import sys\n")
        self.assertEqual(self.good().returncode, 0)
        self.assertTrue(any(c.startswith("git -C") and "fetch" in c for c in self.calls()))
        self.assertFalse(any(" clone " in c for c in self.calls()))

    def test_non_root_without_sudo_falls_back_to_user_service(self):
        self.fake("sudo", "exit 1\n")
        r = self.good()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "uunits", "shiftkey-pool-watch.service")))
        self.assertIn("systemctl --user enable --now shiftkey-pool-watch.service", self.calls())
        self.assertIn("linger", r.stdout)
        self.assertEqual(os.listdir(self.unit_dir), [])


class FileKeyAndCleanupTests(ScriptCase):
    def test_failing_file_key_step_does_not_stop_the_install(self):
        """macOS、有钥匙环、重跑时 sk file-key enable 都会返回失败，脚本要继续往下走。"""
        r = self.good(FAIL_FILEKEY="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        sk = [c for c in self.calls() if c.startswith("sk ")]
        self.assertEqual(sk[0], "sk file-key enable")
        self.assertIn("sk pool join", sk)
        self.assertIn("已加入并在后台运行", r.stdout)

    def test_rerun_with_the_real_cli_in_the_same_home_succeeds_twice(self):
        """用真 backend/cli.py（不是替身）：同一个 HOME 连跑两次这一步，脚本都不退出。
        Linux 第二次、macOS、有钥匙环都会让 sk file-key enable 返回失败。"""
        cmd = ". '%s'; PY='%s'; DIR='%s'; enable_file_key; echo first=$?; enable_file_key; echo second=$?" % (
            SCRIPT, sys.executable, S.ROOT)
        e = {"PATH": "/usr/bin:/bin", "HOME": self.home, "SHIFTKEY_INSTALL_NO_MAIN": "1"}
        r = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True, env=e, timeout=60)
        self.assertIn("first=0", r.stdout, r.stdout + r.stderr)
        self.assertIn("second=0", r.stdout, r.stdout + r.stderr)

    def test_temp_unit_file_is_removed_and_hint_says_start_by_hand_without_new_code(self):
        tmpdir = os.path.join(self.tmp, "tmpdir")
        os.makedirs(tmpdir)
        self.fake("install", "exit 1\n")                       # 装服务文件这一步失败（加入已经成功）
        r = self.good(TMPDIR=tmpdir)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(os.listdir(tmpdir), [])               # 临时文件被清掉
        self.assertIn("sk pool join", self.calls())
        self.assertIn("不用重新要码", r.stderr)
        self.assertIn("sk watch", r.stderr)
        self.assertNotIn(CODE, r.stdout + r.stderr)

    def test_failure_before_join_has_no_hint(self):
        r = self.good(FAIL_JOIN="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("不用重新要码", r.stderr)


class CodeAndSyncTests(ScriptCase):
    def test_code_from_env_reaches_join_without_showing_in_arguments(self):
        r = self.run_script("--url", URL, "--branch", "feat/x", SHIFTKEY_JOIN_CODE=CODE)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read(self.log + ".code").split(), [CODE])
        self.assertNotIn(CODE, self.read(self.log))            # sk 的参数里没有码

    def test_old_code_argument_still_works_and_is_passed_by_env(self):
        self.assertEqual(self.good().returncode, 0)
        self.assertEqual(self.read(self.log + ".code").split(), [CODE])
        self.assertNotIn(CODE, self.read(self.log))

    def test_failed_join_keeps_a_sync_switch_that_was_already_on(self):
        r = self.good(FAIL_JOIN="1", PREV_SYNC="1")
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("sk set pool-sync off", self.calls())

    def test_failed_join_still_turns_off_a_switch_this_run_turned_on(self):
        r = self.good(FAIL_JOIN="1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("sk set pool-sync off", self.calls())


class RefusalTests(ScriptCase):
    def assert_nothing_installed(self):
        self.assertFalse(any(c.startswith(("git", "sk ")) for c in self.calls()), self.calls())
        self.assertEqual(os.listdir(self.unit_dir), [])

    def test_old_systemd_watch_running_and_no_choice_exits_4_and_does_not_stop_it(self):
        r = self.good(ACTIVE="0")
        self.assertEqual(r.returncode, 4)
        self.assertIn("shiftkey-watch", r.stdout)
        self.assert_nothing_installed()
        self.assertFalse(any(" stop " in c or "disable" in c for c in self.calls()))

    def test_old_launchd_watch_or_process_running(self):
        r = self.good(FAKE_OS="Darwin", LAUNCH_LIST="123\t0\tcom.shiftkey.watch")
        self.assertEqual(r.returncode, 3)
        r = self.good(PGREP_OUT="999 /usr/bin/python3 /home/u/shiftkey/backend/cli.py watch")
        self.assertEqual(r.returncode, 3)
        self.assert_nothing_installed()

    def test_own_running_service_does_not_block_reinstall(self):
        r = self.good(PGREP_OUT="999 python3 %s/backend/cli.py watch" % self.dir)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_c_pool_service_process_started_from_another_dir_is_not_a_manual_watch(self):
        """C：号池自己的系统服务（原地升级后跑的是旧程序目录里的 cli.py）不能被当成手动启动的 watch。"""
        other = "4242 /usr/bin/python3 /root/old/shiftkey/backend/cli.py watch"
        r = self.good(PGREP_OUT=other, MAINPID="4242")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("手动启动", r.stdout)
        r = self.good(PGREP_OUT=other, MAINPID="4243")         # 主进程号对不上：还是手动启动的
        self.assertEqual(r.returncode, 3)
        self.assertIn("手动启动", r.stdout)

    def test_missing_cryptography_stops_before_download(self):
        fake_py = os.path.join(self.bin, "py")
        with open(fake_py, "w") as f:
            f.write("#!/bin/sh\nexit 1\n")
        os.chmod(fake_py, 0o755)
        r = self.good(SHIFTKEY_PYTHON=fake_py)
        self.assertEqual(r.returncode, 1)
        self.assertIn("cryptography", r.stderr)
        self.assert_nothing_installed()

    def test_bad_arguments_exit_2_without_side_effects(self):
        for args in ([], ["--code", CODE], ["--url", "http://pool.example.test", "--code", CODE],
                     ["--url", URL + "; rm -rf /", "--code", CODE], ["--url", URL, "--code", "bad code"],
                     ["--url", URL, "--code", CODE, "--branch", "a b"], ["--url", URL, "--code", CODE, "--oops", "1"],
                     ["--url", URL, "--code"]):
            r = self.run_script(*args)
            self.assertEqual(r.returncode, 2, args)
        self.assert_nothing_installed()

    def test_join_failure_stops_before_service_and_turns_sync_back_off(self):
        r = self.good(FAIL_JOIN="1")
        self.assertEqual(r.returncode, 1)
        self.assertEqual([c for c in self.calls() if "pool-sync" in c], ["sk set pool-sync on", "sk set pool-sync off"])
        self.assertEqual(os.listdir(self.unit_dir), [])
        self.assertNotIn("已加入并在后台运行", r.stdout)


if __name__ == "__main__":
    unittest.main()
