"""账号刷新锁（account_lock）：同一账号线程间、进程间互斥；不同账号互不阻塞；等不到锁按时抛 LockTimeout；
奇怪的账号 ID 也只在 <data_dir>/locks 下建锁文件（目录 0700，文件 0600）；
等不到锁时 verify_account 回 unknown，refresh_due 把号记进 retry、这轮不刷新。全部用短超时。"""
import json
import multiprocessing
import os
import stat
import threading
import time
import unittest
from unittest import mock

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
import test_poolsvc_short_token as TS
from poolsvc import account_lock, config, db, http_app, jobs_runner, jobs_token_refresh, relogin_guard

HOLD = 0.3


def _hold_in_child(data_dir, aid, barrier, out_path, hold):
    """子进程里拿锁、记下拿到和放开的时间。必须放在模块顶层，spawn 才能找到它。"""
    barrier.wait(10)
    with account_lock.of(data_dir, aid, timeout=10):
        start = time.time()
        time.sleep(hold)
        end = time.time()
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump([start, end], f)


def _hold_until(data_dir, aid, held, release):
    """子进程里拿着锁，等父进程叫放才放。"""
    with account_lock.of(data_dir, aid, timeout=10):
        held.set()
        release.wait(10)


def _overlap(a, b):
    return a[0] < b[1] and b[0] < a[1]


class Holder:
    """另一个线程拿着某个号的锁，直到 stop()。"""

    def __init__(self, data_dir, aid):
        self.held, self.release = threading.Event(), threading.Event()
        self.t = threading.Thread(target=self._run, args=(data_dir, aid), daemon=True)
        self.t.start()
        assert self.held.wait(5)

    def _run(self, data_dir, aid):
        with account_lock.of(data_dir, aid, timeout=5):
            self.held.set()
            self.release.wait(10)

    def stop(self):
        self.release.set()
        self.t.join(5)


class LockTest(unittest.TestCase):
    def setUp(self):
        self.tmp = S.make_tmp_dir()
        self.addCleanup(__import__("shutil").rmtree, self.tmp, True)

    def test_same_account_threads_are_exclusive(self):
        spans, barrier = [], threading.Barrier(2)

        def run():
            barrier.wait(5)
            with account_lock.of(self.tmp, "acc-1", timeout=5):
                start = time.time()
                time.sleep(HOLD)
                spans.append((start, time.time()))

        ts = [threading.Thread(target=run) for _ in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(10)
        self.assertEqual(len(spans), 2)
        self.assertFalse(_overlap(*spans), spans)

    def test_same_account_processes_are_exclusive(self):
        ctx = multiprocessing.get_context("spawn")
        barrier = ctx.Barrier(2)
        outs = [os.path.join(self.tmp, "span%d.json" % i) for i in range(2)]
        procs = [ctx.Process(target=_hold_in_child, args=(self.tmp, "acc-1", barrier, out, HOLD)) for out in outs]
        for p in procs:
            p.start()
        for p in procs:
            p.join(30)
        self.assertEqual([p.exitcode for p in procs], [0, 0])
        spans = []
        for out in outs:
            with open(out, encoding="utf-8") as f:
                spans.append(json.load(f))
        self.assertFalse(_overlap(*spans), spans)

    def test_other_process_holding_lock_times_out_here(self):
        ctx = multiprocessing.get_context("spawn")
        held, release = ctx.Event(), ctx.Event()
        p = ctx.Process(target=_hold_until, args=(self.tmp, "acc-1", held, release))
        p.start()
        try:
            self.assertTrue(held.wait(30))
            t0 = time.monotonic()
            with self.assertRaises(account_lock.LockTimeout):
                with account_lock.of(self.tmp, "acc-1", timeout=0.2):
                    pass
            self.assertLess(time.monotonic() - t0, 2)
        finally:
            release.set()
            p.join(30)
        with account_lock.of(self.tmp, "acc-1", timeout=1):      # 放了以后能拿到
            pass

    def test_different_accounts_do_not_block(self):
        h = Holder(self.tmp, "acc-1")
        try:
            t0 = time.monotonic()
            with account_lock.of(self.tmp, "acc-2", timeout=0.2):
                pass
            self.assertLess(time.monotonic() - t0, 0.2)
        finally:
            h.stop()

    def test_short_timeout_raises_lock_timeout(self):
        h = Holder(self.tmp, "acc-1")
        try:
            t0 = time.monotonic()
            with self.assertRaises(account_lock.LockTimeout):
                with account_lock.of(self.tmp, "acc-1", timeout=0.1):
                    pass
            self.assertLess(time.monotonic() - t0, 1)
        finally:
            h.stop()
        with account_lock.of(self.tmp, "acc-1", timeout=0.5):      # 超时不留下拿着的锁
            pass

    def test_odd_account_ids_stay_under_locks_dir(self):
        root = os.path.realpath(os.path.join(self.tmp, "locks"))
        for aid in ("../evil", "../../etc/passwd", "a/b", "..", "/abs", ""):
            lock = account_lock.of(self.tmp, aid, timeout=1)
            self.assertEqual(os.path.dirname(os.path.realpath(lock.path)), root, aid)
            with lock:
                pass
            self.assertEqual(stat.S_IMODE(os.stat(lock.path).st_mode), 0o600, aid)
        self.assertEqual(stat.S_IMODE(os.stat(root).st_mode), 0o700)
        self.assertEqual(sorted(os.listdir(self.tmp)), ["locks"])      # 锁目录外面什么都没建
        self.assertEqual(os.listdir(os.path.dirname(self.tmp)).count("evil.lock"), 0)


def _short_of(real):
    """把调用方的 60 秒默认超时换成 0.1 秒，锁本身照旧是真的。"""
    return lambda data_dir, aid, timeout=60: real(data_dir, aid, timeout=0.1)


class LockTimeoutCallersTest(TS.ShortCase):
    def setUp(self):
        super().setUp()
        self.japp = http_app.App(config.load(overrides={"data_dir": self.tmp}), self.key, clock=self.clock.now)
        self.posts = []
        self.japp.services["oidc_post"] = self.oidc_post
        self.account("a1", expires_in=1800)       # 快过期，refresh_due 本来要刷
        self.before = db.read_account_token(self.conn, self.key, "a1")
        patcher = mock.patch.object(account_lock, "of", _short_of(account_lock.of))
        patcher.start()
        self.addCleanup(patcher.stop)

    def oidc_post(self, url, headers, raw):
        self.posts.append(url)
        return 200, json.dumps({"accessToken": "ACCESS-NEW", "expiresIn": 3600})

    def test_verify_account_returns_unknown_on_lock_timeout(self):
        h = Holder(self.tmp, "a1")
        try:
            got = relogin_guard.verify_account(self.japp, self.conn, "a1", self.clock.now(), require_refresh=True)
        finally:
            h.stop()
        self.assertEqual(got, ("unknown", "号正在刷新"))
        self.assertEqual(self.posts, [])
        self.assertEqual(db.read_account_token(self.conn, self.key, "a1"), self.before)

    def test_refresh_due_records_retry_and_skips(self):
        h = Holder(self.tmp, "a1")
        try:
            out = jobs_token_refresh.refresh_due(jobs_runner.JobContext(self.japp, self.conn, self.clock.now()))
        finally:
            h.stop()
        self.assertEqual((out["retry"], out["refreshed"]), (["a1"], []))
        self.assertEqual(self.posts, [])
        self.assertEqual(db.read_account_token(self.conn, self.key, "a1"), self.before)
        out = jobs_token_refresh.refresh_due(jobs_runner.JobContext(self.japp, self.conn, self.clock.now()))
        self.assertEqual(out["refreshed"], ["a1"])        # 锁放了，下一轮照常刷


if __name__ == "__main__":
    unittest.main()
