"""POOL_JOBS 备用实例开关与容器内自动备份/过期提醒测试。"""
from __future__ import annotations

import os
import sqlite3
import stat
import unittest

import _poolsvc_support as S

import _support  # noqa: F401  整进程防护
from poolsvc import config, jobs_backup, main


class FakeRunner:
    def __init__(self):
        self.started = 0

    def start(self):
        self.started += 1


class JobsSwitchTests(S.PoolCase):
    def test_pool_jobs_env_controls_start_default_on(self):
        for val, expect in ((None, True), ("on", True), ("1", True), ("off", False), ("0", False), ("false", False), ("no", False), ("OFF", False)):
            r = FakeRunner()
            env = {} if val is None else {"POOL_JOBS": val}
            got = main.start_jobs_if_enabled(r, env=env)
            self.assertEqual(got, expect, val)
            self.assertEqual(r.started, 1 if expect else 0)


class BackupJobTests(S.PoolCase):
    def setUp(self):
        super().setUp()
        self.db_path = os.path.join(self.tmp, "src.db")
        c = sqlite3.connect(self.db_path)
        c.execute("CREATE TABLE t(k TEXT PRIMARY KEY, v TEXT)")
        c.execute("INSERT INTO t VALUES('a','hello')")
        c.commit()
        c.close()

    def test_make_backup_atomic_0600_and_keeps_7_only_own_files(self):
        bdir = os.path.join(self.tmp, "backups")
        os.makedirs(bdir)
        # 放一个不相关的文件，确保不会被清理
        keep_unrelated = os.path.join(bdir, "important-other.db")
        with open(keep_unrelated, "w") as f:
            f.write("keep me")
        for i in range(10):
            jobs_backup.make_backup(self.db_path, bdir, now=1700000000 + i * 100)
        files = sorted(n for n in os.listdir(bdir) if n.startswith(jobs_backup.PREFIX))
        self.assertEqual(len(files), jobs_backup.KEEP)
        self.assertTrue(os.path.exists(keep_unrelated))
        self.assertFalse(any(n.startswith(".tmp-") for n in os.listdir(bdir)))
        newest = max((os.path.join(bdir, f) for f in files), key=os.path.getmtime)
        self.assertEqual(stat.S_IMODE(os.stat(newest).st_mode), 0o600)
        cc = sqlite3.connect(newest)
        self.assertEqual(cc.execute("SELECT v FROM t WHERE k='a'").fetchone()[0], "hello")
        cc.close()

    def test_run_job_interval_and_stale_notify_once_per_day(self):
        sent = []
        app = type("App", (), {"cfg": config.load(overrides={"data_dir": self.tmp, "db_path": self.db_path}),
                               "services": {"alert_sender": lambda t: sent.append(str(t))}})()
        ctx = lambda now: type("C", (), {"conn": self.conn, "app": app, "now": now})()
        t0 = 1700000000.0
        out1 = jobs_backup.run_job(ctx(t0))
        self.assertTrue(out1["ran"])
        self.assertEqual(sent, [])
        # 5 小时后还没到期不重复备份
        out2 = jobs_backup.run_job(ctx(t0 + 5 * 3600))
        self.assertFalse(out2["ran"])
        # 36 小时无成功备份（模拟备份文件被外部移走且备份目录不可写以阻止成功） -> 发一次提醒
        bdir = jobs_backup.backup_dir(app.cfg)
        for n in os.listdir(bdir):
            if n.startswith(jobs_backup.PREFIX):
                os.unlink(os.path.join(bdir, n))
        # 人为把 status 的 last_ok_at 改早，并临时让 make_backup 抛错模拟连续失败
        st = jobs_backup.read_status(bdir)
        st["last_ok_at"] = t0
        jobs_backup._write_status(bdir, st)
        orig = jobs_backup.make_backup
        jobs_backup.make_backup = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full"))
        try:
            jobs_backup.run_job(ctx(t0 + 37 * 3600))
            jobs_backup.run_job(ctx(t0 + 38 * 3600))
        finally:
            jobs_backup.make_backup = orig
        self.assertEqual(len(sent), 1, sent)
        self.assertIn("备份", sent[0])

    def test_cli_backup_command_writes_db_and_reports_key_separate(self):
        empty_dir = os.path.join(self.tmp, "empty-dir")
        os.makedirs(empty_dir)
        rc = main.run(["backup", "--data-dir", empty_dir, "--backup-dir", os.path.join(self.tmp, "cli-bak")])
        self.assertEqual(rc, 2)   # 没有 pool.db 时明确报错，不静默建空库
        import shutil
        shutil.copy(self.db_path, os.path.join(self.tmp, "pool.db"))
        rc = main.run(["backup", "--data-dir", self.tmp, "--backup-dir", os.path.join(self.tmp, "cli-bak")])
        self.assertEqual(rc, 0)
        out_files = os.listdir(os.path.join(self.tmp, "cli-bak"))
        self.assertEqual(len([f for f in out_files if f.endswith(".db")]), 1)
        self.assertFalse(any("pool.key" in f for f in out_files))


if __name__ == "__main__":
    unittest.main()
