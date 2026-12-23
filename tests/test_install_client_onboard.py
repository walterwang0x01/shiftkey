"""一条命令接入：个人电脑模式、venv、kiro-cli 检查、守卫提示、重复运行。命令都用替身，不联网、不装服务。"""
import os
import shutil
import sys
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from test_install_client_script import URL, ScriptCase


class PersonalModeTests(ScriptCase):
    def already_in_pool(self):
        """已经加入过号池的机器：有设备令牌，目录里的号是之前借的，重跑不当作「本机已有自己的号」。"""
        os.makedirs(os.path.join(self.home, ".shiftkey", "accounts", "mine"))
        with open(os.path.join(self.home, ".shiftkey", "pool-device-token"), "w") as f:
            f.write("x")

    def personal(self, **env):
        return self.run_script("--url", URL, **env)

    def test_only_url_is_enough_and_join_has_no_code(self):
        r = self.personal()
        self.assertEqual(r.returncode, 0, r.stderr)
        sk = [c for c in self.calls() if c.startswith("sk ")]
        self.assertEqual(sk, ["sk file-key enable", "sk set pool-url " + URL, "sk settings",
                              "sk set pool-sync on", "sk pool join --if-new"])
        self.assertIn("已加入并在后台运行", r.stdout)
        self.assertIn(URL + "/#/people", r.stdout)

    def test_kiro_cli_database_is_created_by_the_script(self):
        self.assertEqual(self.personal().returncode, 0)
        self.assertIn("kiro-cli whoami", self.calls())

    def test_kiro_cli_missing_prints_install_line_and_stops_before_download(self):
        os.remove(os.path.join(self.bin, "kiro-cli"))
        r = self.personal(PATH=self.bin + ":/usr/bin:/bin")
        self.assertEqual(r.returncode, 1)
        self.assertIn("curl -fsSL https://cli.kiro.dev/install | bash", r.stdout)
        self.assertFalse(any(c.startswith(("git", "sk ")) for c in self.calls()))

    def test_service_is_restarted_on_rerun(self):
        self.assertEqual(self.personal().returncode, 0)
        self.assertEqual(self.personal().returncode, 0)
        self.assertEqual(self.calls().count("systemctl restart shiftkey-pool-watch.service"), 2)

    def test_reports_the_borrowed_account(self):
        # 桩 sk 不会真借号：安装后目录里多出来的才算借到的，装前就有的不算
        self.already_in_pool()
        self.fake("systemctl", 'echo "systemctl $*" >> "$LOG"\ncase "$*" in *is-active*) exit "${ACTIVE:-1}";; esac\n'
                  'case "$*" in *restart*) mkdir -p "$HOME/.shiftkey/accounts/kiro-01";; esac\n')
        r = self.personal()
        self.assertIn("借到了号 kiro-01", r.stdout)

    def test_own_account_present_before_install_is_not_reported_as_borrowed(self):
        self.already_in_pool()
        r = self.personal()
        self.assertNotIn("借到了号", r.stdout)
        self.assertIn("暂时还没借到号", r.stdout)

    def test_refused_pool_sync_leaves_everything_alone_and_does_not_join(self):
        self.fake("kiro-cli", 'echo "kiro-cli $*" >> "$LOG"\n')
        with open(self.stub, "a") as f:
            f.write("")
        r = self.personal(FAIL_SYNC="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(any("pool join" in c for c in self.calls()))
        self.assertEqual(os.listdir(self.unit_dir), [])

    def test_old_watch_without_a_choice_names_the_commands_to_run(self):
        r = self.personal(ACTIVE="0")
        self.assertEqual(r.returncode, 4)
        self.assertIn("--accounts=pool --yes", r.stdout)
        self.assertIn("--accounts=backup --yes", r.stdout)


class PythonTests(ScriptCase):
    """没有 cryptography 时在自己的目录建 venv；没有 python3 就说怎么装。"""

    def setUp(self):
        super().setUp()
        self.venv = os.path.join(self.tmp, "venv")
        self.fake_py = os.path.join(self.bin, "py")
        with open(self.fake_py, "w") as f:
            f.write('#!/bin/sh\ncase "$*" in\n'
                    '"-c import cryptography") case "$0" in */venv/bin/python) exit 0;; esac; exit 1;;\n'
                    '"-m venv "*) mkdir -p "$3/bin"; cp "$0" "$3/bin/python"; echo "venv $3" >> "$LOG"; exit 0;;\n'
                    '"-m pip"*) echo "pip $*" >> "$LOG"; exit 0;;\nesac\nexec "%s" "$@"\n' % sys.executable)
        os.chmod(self.fake_py, 0o755)

    def test_venv_is_built_once_with_pinned_cryptography_and_used_by_the_service(self):
        for _ in range(2):
            r = self.run_script("--url", URL, SHIFTKEY_PYTHON=self.fake_py, SHIFTKEY_VENV=self.venv)
            self.assertEqual(r.returncode, 0, r.stderr)
        calls = self.calls()
        self.assertEqual(calls.count("venv " + self.venv), 1)                    # 第二遍不再建
        self.assertEqual([c for c in calls if c.startswith("pip")],
                         ["pip -m pip install --quiet --disable-pip-version-check cryptography==48.0.1"])
        unit = self.read(os.path.join(self.unit_dir, "shiftkey-pool-watch.service"))
        self.assertIn("ExecStart=%s/bin/python %s/backend/cli.py watch" % (self.venv, self.dir), unit)

    def test_no_python3_prints_how_to_install(self):
        for tool in ("sh", "grep", "find", "wc", "tr"):                     # PATH 里只留替身目录和这两个，没有 python3
            os.symlink(shutil.which(tool), os.path.join(self.bin, tool))
        r = self.run_script("--url", URL, SHIFTKEY_PYTHON="", PATH=self.bin)
        self.assertEqual(r.returncode, 1)
        self.assertIn("没有 python3", r.stderr)
        self.assertIn("xcode-select --install", r.stderr)
        self.assertFalse(any(c.startswith(("git", "sk ")) for c in self.calls()))


if __name__ == "__main__":
    unittest.main()
