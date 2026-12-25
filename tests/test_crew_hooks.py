"""crew_hooks（Crew 网关生命周期钩子）与 crew_vault.run_daemon 的 stop_event / 锁释放。

只用假 run_daemon / 临时目录，绝不碰真 Crew vault。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import _support  # noqa: F401  整进程防护：HOME 指向临时目录

import crew_hooks
import crew_vault

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class CrewHooksTests(unittest.TestCase):
    def setUp(self):
        # 每个用例前后确保无残留线程引用
        crew_hooks.on_shutdown(None)
        self.addCleanup(crew_hooks.on_shutdown, None)

    def test_on_startup_starts_sync_thread_once_and_on_shutdown_stops_it(self):
        started = threading.Event()
        stopped = threading.Event()
        calls = []

        def fake_daemon(stop_event=None):
            calls.append(stop_event)
            started.set()
            stop_event.wait(5)
            stopped.set()

        with mock.patch.object(crew_hooks.sys, "platform", "darwin"), \
                mock.patch.object(crew_hooks.crew_vault, "run_daemon", fake_daemon):
            crew_hooks.on_startup(None)
            self.assertTrue(started.wait(2), "同步线程没启动")
            t1 = crew_hooks._thread
            crew_hooks.on_startup(None)          # 重复 on_startup 幂等，不开第二个线程
            self.assertIs(crew_hooks._thread, t1)
            self.assertEqual(len(calls), 1)
            crew_hooks.on_shutdown(None)
            self.assertTrue(stopped.wait(2), "on_shutdown 没停掉同步线程")
            self.assertIsNone(crew_hooks._thread)

    def test_on_shutdown_is_idempotent_and_on_startup_skips_non_mac(self):
        with mock.patch.object(crew_hooks.sys, "platform", "linux"), \
                mock.patch.object(crew_hooks.crew_vault, "run_daemon") as run:
            crew_hooks.on_startup(None)
            run.assert_not_called()
        crew_hooks.on_shutdown(None)
        crew_hooks.on_shutdown(None)

    def test_manifest_declares_valid_gateway_hooks(self):
        with open(os.path.join(ROOT, "app.json"), encoding="utf-8") as fh:
            manifest = json.load(fh)
        hooks = manifest["backend"]["hooks"]
        self.assertEqual(hooks["on_startup"], "backend.crew_hooks:on_startup")
        self.assertEqual(hooks["on_shutdown"], "backend.crew_hooks:on_shutdown")
        self.assertTrue(callable(crew_hooks.on_startup))
        self.assertTrue(callable(crew_hooks.on_shutdown))


class RunDaemonStopTests(unittest.TestCase):
    def test_stop_event_stops_loop_and_releases_flock(self):
        with tempfile.TemporaryDirectory() as tmp:
            ev = threading.Event()
            # 第一次跑：预置 stop_event 只验证拿锁、退出和释放锁
            ev.set()
            crew_vault.run_daemon(store=object(), token_store=object(), root=tmp, stop_event=ev)

            # 锁已释放：第二个实例能拿到锁并真正跑一轮同步，随后用 stop_event 停掉
            done = threading.Event()
            synced = []

            def fake_sync(*a, **kw):
                synced.append(1)
                return True, "ok"

            ev2 = threading.Event()
            with mock.patch.object(crew_vault, "sync_once", side_effect=fake_sync):
                t = threading.Thread(
                    target=lambda: (crew_vault.run_daemon(
                        store=object(), token_store=object(), root=tmp, stop_event=ev2),
                        done.set()),
                    daemon=True,
                )
                t.start()
                deadline = time.time() + 3
                while not synced and time.time() < deadline:
                    time.sleep(0.05)
                self.assertTrue(synced, "释放锁后新实例没有执行同步")
                ev2.set()
                self.assertTrue(done.wait(3), "stop_event 置位后 run_daemon 未及时退出")
            self.assertFalse(t.is_alive())


if __name__ == "__main__":
    unittest.main()
