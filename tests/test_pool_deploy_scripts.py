"""池服务部署脚本：在临时目录真跑 backup.sh 和 restore.sh。"""
from __future__ import annotations

import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import unittest

import _support  # noqa: F401  先把 HOME 指到临时目录

DEPLOY = os.path.join(_support.ROOT, "deploy", "pool")
KEY_BYTES = b"SECRET-KEY-BYTES-0123456789abcdef"
HAVE_SQLITE3 = shutil.which("sqlite3") is not None


def _run(script, env_extra, *args):
    env = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ["HOME"]}
    env.update(env_extra)
    return subprocess.run(["bash", os.path.join(DEPLOY, script), *args], env=env,
                          capture_output=True, text=True, timeout=60)


@unittest.skipUnless(HAVE_SQLITE3, "需要 sqlite3 命令")
class PoolDeployScriptsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="shiftkey-pooldeploy-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.data = os.path.join(self.tmp, "data")
        os.makedirs(self.data)
        self.db = os.path.join(self.data, "pool.db")
        self.key = os.path.join(self.data, "pool.key")
        with open(self.key, "wb") as f:
            f.write(KEY_BYTES)
        os.chmod(self.key, 0o600)
        con = sqlite3.connect(self.db)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
        con.executemany("INSERT INTO t (v) VALUES (?)", [("a%d" % i,) for i in range(50)])
        con.commit()
        con.close()
        self.bdir = os.path.join(self.tmp, "backups")

    def backup(self, stamp, **extra):
        env = {"POOL_DATA_DIR": self.data, "BACKUP_DIR": self.bdir, "BACKUP_STAMP": stamp}
        env.update(extra)
        return _run("backup.sh", env)

    def names(self):
        return sorted(os.listdir(self.bdir))

    def test_scripts_pass_bash_n(self):
        for s in ("backup.sh", "restore.sh"):
            r = subprocess.run(["bash", "-n", os.path.join(DEPLOY, s)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_backup_opens_and_matches(self):
        r = self.backup("20260101T000000Z")
        self.assertEqual(r.returncode, 0, r.stderr)
        path = os.path.join(self.bdir, "pool-20260101T000000Z.db")
        con = sqlite3.connect(path)
        try:
            rows = con.execute("SELECT id, v FROM t ORDER BY id").fetchall()
        finally:
            con.close()
        self.assertEqual(len(rows), 50)
        self.assertEqual(rows[0], (1, "a0"))

    def test_backup_dir_has_no_key_file(self):
        self.backup("20260101T000000Z")
        files = self.names()
        self.assertEqual(files, ["pool-20260101T000000Z.db"])
        for name in files:
            with open(os.path.join(self.bdir, name), "rb") as f:
                self.assertNotIn(KEY_BYTES, f.read())

    def test_31st_backup_removes_oldest(self):
        for i in range(30):
            self.assertEqual(self.backup("20260101T0000%02dZ" % i).returncode, 0)
        self.assertEqual(len(self.names()), 30)
        self.assertEqual(self.backup("20260102T000000Z").returncode, 0)
        names = self.names()
        self.assertEqual(len(names), 30)
        self.assertNotIn("pool-20260101T000000Z.db", names)
        self.assertIn("pool-20260102T000000Z.db", names)
        self.assertIn("pool-20260101T000001Z.db", names)

    def test_backup_missing_db_fails(self):
        os.remove(self.db)
        r = self.backup("20260101T000000Z")
        self.assertNotEqual(r.returncode, 0)

    def _restore_env(self, new_data, unit_dir, bdir=None):
        return {"POOL_DATA_DIR": new_data, "BACKUP_DIR": bdir or self.bdir,
                "UNIT_DIR": unit_dir, "SKIP_SYSTEMCTL": "1"}

    def test_restore_runs_in_temp_dir(self):
        self.backup("20260101T000000Z")
        con = sqlite3.connect(self.db)
        con.execute("INSERT INTO t (v) VALUES ('newer')")
        con.commit()
        con.close()
        self.backup("20260102T000000Z")
        new_data = os.path.join(self.tmp, "restored")
        units = os.path.join(self.tmp, "units")
        r = _run("restore.sh", self._restore_env(new_data, units), self.key)
        self.assertEqual(r.returncode, 0, r.stderr)
        con = sqlite3.connect(os.path.join(new_data, "pool.db"))
        try:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM t").fetchone()[0], 51)
        finally:
            con.close()
        with open(os.path.join(new_data, "pool.key"), "rb") as f:
            self.assertEqual(f.read(), KEY_BYTES)
        self.assertEqual(os.stat(os.path.join(new_data, "pool.key")).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(new_data).st_mode & 0o777, 0o700)
        self.assertTrue(os.path.exists(os.path.join(units, "shiftkey-pool.service")))

    def test_restore_refuses_different_existing_key(self):
        self.backup("20260101T000000Z")
        new_data = os.path.join(self.tmp, "restored")
        os.makedirs(new_data)
        with open(os.path.join(new_data, "pool.key"), "wb") as f:
            f.write(b"other")
        r = _run("restore.sh", self._restore_env(new_data, os.path.join(self.tmp, "u")), self.key)
        self.assertEqual(r.returncode, 4)
        self.assertFalse(os.path.exists(os.path.join(new_data, "pool.db")))

    def test_restore_rejects_corrupt_backup(self):
        os.makedirs(self.bdir)
        with open(os.path.join(self.bdir, "pool-20260101T000000Z.db"), "wb") as f:
            f.write(b"not a database" * 100)
        new_data = os.path.join(self.tmp, "restored")
        r = _run("restore.sh", self._restore_env(new_data, os.path.join(self.tmp, "u")), self.key)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(new_data, "pool.db")))


class PoolDeployFilesTest(unittest.TestCase):
    def test_service_uses_env_file_and_no_hardcoded_data_paths(self):
        with open(os.path.join(DEPLOY, "shiftkey-pool.service"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("EnvironmentFile=/etc/shiftkey-pool/pool.env", text)
        self.assertIn("${POOL_DATA_DIR}", text)
        self.assertNotIn("/var/lib/shiftkey-pool", re.sub(r"(?m)^#.*$", "", text))

    def test_s4_service_umask_and_key_not_in_data_dir(self):
        with open(os.path.join(DEPLOY, "shiftkey-pool.service"), encoding="utf-8") as f:
            self.assertIn("UMask=0077", f.read())
        with open(os.path.join(DEPLOY, "pool.env.example"), encoding="utf-8") as f:
            env = dict(line.split("=", 1) for line in f.read().splitlines() if "=" in line)
        self.assertEqual(env["POOL_KEY_PATH"], "/etc/shiftkey-pool/pool.key")
        self.assertFalse(env["POOL_KEY_PATH"].startswith(env["POOL_DATA_DIR"]))
        with open(os.path.join(DEPLOY, "DEPLOY.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("/etc/shiftkey-pool/pool.key", text)
        self.assertNotIn("/var/lib/shiftkey-pool/pool.key", text)

    def test_deploy_md_has_no_trailing_comments_or_secret_args(self):
        with open(os.path.join(DEPLOY, "DEPLOY.md"), encoding="utf-8") as f:
            text = f.read()
        for block in re.findall(r"```bash\n(.*?)```", text, re.S):
            for line in block.splitlines():
                self.assertFalse(re.search(r"\s#\s", line), line)
                self.assertNotRegex(line, r"(?i)(password|secret|token)=")


if __name__ == "__main__":
    unittest.main()
