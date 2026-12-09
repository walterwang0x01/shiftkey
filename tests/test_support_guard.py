"""测试守门：后台线程吞掉异常时，真的系统通知和真的 security 也必须让用例失败。"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

import _support

HERE = os.path.dirname(os.path.abspath(__file__))
LEAK_SCRIPT = """
import threading
import unittest

import _support
import pool_state


class BackgroundLeak(_support.TempCase):
    def test_background_thread_calls_real_notify(self):
        thread = threading.Thread(target=lambda: pool_state.notify("background leak"))
        thread.start()
        thread.join()


if __name__ == "__main__":
    unittest.main(verbosity=2)
"""

SECURITY_LEAK_SCRIPT = """
import threading
import unittest

import _support
import keychain


class SecurityLeak(_support.TempCase):
    def test_background_thread_calls_real_security(self):
        thread = threading.Thread(target=lambda: keychain.read_secret("kirocli:odic:token"))
        thread.start()
        thread.join()


if __name__ == "__main__":
    unittest.main(verbosity=2)
"""


class GuardTests(unittest.TestCase):
    def test_background_calls_to_real_notify_fail_their_test(self):
        run = subprocess.run([sys.executable, "-c", LEAK_SCRIPT], cwd=HERE,
                             capture_output=True, text=True, timeout=30)
        output = run.stdout + run.stderr
        self.assertEqual(run.returncode, 1, output)
        self.assertIn("FAILED", output)
        self.assertIn("测试调到了真的系统通知", output)
        self.assertIn("background leak", output)

    def test_background_calls_to_real_security_fail_their_test(self):
        run = subprocess.run([sys.executable, "-c", SECURITY_LEAK_SCRIPT], cwd=HERE,
                             capture_output=True, text=True, timeout=30)
        output = run.stdout + run.stderr
        self.assertEqual(run.returncode, 1, output)
        self.assertIn("FAILED", output)
        self.assertIn("真的 /usr/bin/security", output)
        self.assertIn("find-generic-password", output)


LATE_AFTER_RUN_SCRIPT = """
import threading
import time
import unittest

import _support
import keychain

_support._JOIN_BUDGET = 0.05


class Late(unittest.TestCase):
    def test_thread_records_after_the_run(self):
        def work():
            time.sleep(0.5)
            keychain.read_secret("kirocli:odic:token")

        threading.Thread(target=work, daemon=True).start()


if __name__ == "__main__":
    unittest.main(verbosity=2)
"""


class AfterTheRunTests(unittest.TestCase):
    """整次测试收尾时再查一次：最后一个测试起的线程晚到的那一笔也不能丢。"""

    def test_a_late_record_in_the_last_test_fails_the_whole_run(self):
        run = subprocess.run([sys.executable, "-c", LATE_AFTER_RUN_SCRIPT], cwd=HERE,
                             capture_output=True, text=True, timeout=30)
        output = run.stdout + run.stderr
        self.assertEqual(run.returncode, 1, output)
        self.assertIn("结束以后才记到", output)
        self.assertIn("test_thread_records_after_the_run", output)
        self.assertIn("整次收尾检查", output)


class LateRecordTests(unittest.TestCase):
    """后台线程在测试结束以后才记到的违禁调用，算在起它的那个测试头上。"""

    def test_a_late_background_record_is_attributed_to_its_test(self):
        import keychain

        class Late(unittest.TestCase):
            def test_starts_a_thread_that_records_after_it_returns(self):
                def work():
                    time.sleep(0.2)
                    keychain.read_secret("kirocli:odic:token")

                threading.Thread(target=work, daemon=True).start()

        class Next(unittest.TestCase):
            def test_unaffected(self):
                pass

        first = unittest.TestResult()
        Late("test_starts_a_thread_that_records_after_it_returns").run(first)
        self.assertFalse(first.wasSuccessful())
        self.assertEqual(len(first.errors), 1)
        self.assertIn("真的 /usr/bin/security", first.errors[0][1])
        # 下一笔不受影响：那一笔记在起它的测试头上，已经随它结束了
        second = unittest.TestResult()
        Next("test_unaffected").run(second)
        self.assertTrue(second.wasSuccessful())
        self.assertEqual(_support.FORBIDDEN_SECURITY_CALLS, [])

    def test_a_record_after_its_test_ends_fails_the_next_one(self):
        import keychain

        gate, done = threading.Event(), threading.Event()

        class Late(unittest.TestCase):
            def test_starts_a_thread_that_waits_for_the_next_test(self):
                def work():
                    gate.wait(5)
                    keychain.read_secret("kirocli:odic:token")
                    done.set()

                threading.Thread(target=work, daemon=True).start()

        class Next(unittest.TestCase):
            def test_ends_first(self):
                gate.set()
                done.wait(5)
                time.sleep(0.05)      # 让那一笔先落下来，再收尾

        with mock.patch.object(_support, "_JOIN_BUDGET", 0.05):
            first = unittest.TestResult()
            Late("test_starts_a_thread_that_waits_for_the_next_test").run(first)
            self.assertTrue(first.wasSuccessful(), first.errors)
            second = unittest.TestResult()
            Next("test_ends_first").run(second)
        self.assertFalse(second.wasSuccessful())
        self.assertIn("结束以后才记到", second.errors[0][1])
        self.assertIn("test_starts_a_thread_that_waits_for_the_next_test",
                      second.errors[0][1])
        self.assertEqual(_support.FORBIDDEN_SECURITY_CALLS, [])

    def test_a_thread_started_inside_a_thread_belongs_to_the_outer_test(self):
        import keychain

        gate, done = threading.Event(), threading.Event()

        class Late(unittest.TestCase):
            def test_starts_an_outer_thread(self):
                def outer():
                    gate.wait(5)

                    def inner():
                        keychain.read_secret("kirocli:odic:token")

                    second = threading.Thread(target=inner, daemon=True)
                    second.start()
                    second.join()
                    done.set()

                threading.Thread(target=outer, daemon=True).start()

        class Next(unittest.TestCase):
            def test_ends_first(self):
                gate.set()
                done.wait(5)
                time.sleep(0.05)

        with mock.patch.object(_support, "_JOIN_BUDGET", 0.05):
            first = unittest.TestResult()
            Late("test_starts_an_outer_thread").run(first)
            self.assertTrue(first.wasSuccessful(), first.errors)
            second = unittest.TestResult()
            Next("test_ends_first").run(second)
        self.assertFalse(second.wasSuccessful())
        self.assertIn("结束以后才记到", second.errors[0][1])
        self.assertIn("test_starts_an_outer_thread", second.errors[0][1])
        self.assertEqual(_support.FORBIDDEN_SECURITY_CALLS, [])


class DataPathGuardTests(_support.TempCase):
    """每个测试（不只 ServerCase）的数据路径都必须落在临时目录里。

    1.1.0 时 ServerCase 才有 ROOT 守门，一条没传 root 的测试把假数据写进了
    这台电脑真实的 ~/.shiftkey/settings.json。"""

    def test_every_data_path_points_into_the_temp_dir(self):
        from unittest import mock
        import export_import
        import login_settings
        import pool_state
        import settings
        import update_check
        paths = {
            "settings.ROOT": settings.ROOT,
            "pool_state.ROOT": pool_state.ROOT,
            "update_check.ROOT": update_check.ROOT,
            "login_settings._path()": login_settings._path(),
            "export_import.default_export_dir()": export_import.default_export_dir(),
            "HOME": os.environ.get("HOME", ""),
        }
        root = os.path.realpath(self.tmp)
        for name, path in paths.items():
            real = os.path.realpath(path)
            self.assertTrue(real == root or real.startswith(root + os.sep),
                            f"{name} 不在临时目录里：{path}")
        # 钥匙串守门已装好：漏传 runner 的调用被拦下（read_secret 会吞掉守门抛的
        # AssertionError 返回空串），调用记录兜底。
        import keychain
        self.assertEqual(keychain.read_secret(keychain.SERVICE_TOKEN), b"")
        self.assertEqual(
            _support.FORBIDDEN_SECURITY_CALLS,
            [f"{keychain.SECURITY} find-generic-password -s {keychain.SERVICE_TOKEN}"])
        _support.FORBIDDEN_SECURITY_CALLS.clear()   # 故意触发的这条不让 TestCase.run 再报


class ProcessGuardTests(unittest.TestCase):
    """不继承 TempCase、直接继承 unittest.TestCase 的类也受进程级守门保护。

    import 时用 os.path.expanduser 定死的那些路径，必须落在 _support 建的进程
    专用临时 HOME 里；keychain.SECURITY 必须不是真的 /usr/bin/security。"""

    def test_import_time_paths_point_into_the_process_tmp_home(self):
        import export_import
        import login_settings
        import pool_state
        import private_browser
        import server
        import settings
        import update_check
        import usage
        # 进程 HOME 已经换掉，且确实在进程临时目录里
        self.assertNotEqual(os.path.expanduser("~"), _support.ORIGINAL_HOME)
        root = os.path.realpath(_support.PROCESS_TMP_HOME)
        home_real = os.path.realpath(os.path.expanduser("~"))
        self.assertTrue(home_real == root or home_real.startswith(root + os.sep),
                        f"进程 HOME 不在临时目录里：{os.path.expanduser('~')}")
        paths = {
            "pool_state.ROOT": pool_state.ROOT,
            "settings.ROOT": settings.ROOT,
            "update_check.ROOT": update_check.ROOT,
            "server.HOME": server.HOME,
            "server.STORE": server.STORE,
            "private_browser.HOME": private_browser.HOME,
            "usage.HOME": usage.HOME,
            "login_settings._path()": login_settings._path(),
            "export_import.default_export_dir()": export_import.default_export_dir(),
        }
        for name, path in paths.items():
            real = os.path.realpath(path)
            self.assertTrue(real == root or real.startswith(root + os.sep),
                            f"{name} 不在进程临时 HOME 里：{path}")

    def test_keychain_security_is_a_missing_path(self):
        import keychain
        self.assertNotEqual(keychain.SECURITY, "/usr/bin/security")
        self.assertFalse(os.path.exists(keychain.SECURITY))

    def test_swallowed_security_call_fails_its_test_without_tempcase(self):
        """read_secret 吞掉守门抛的异常，但这个测试类仍要被记成失败。"""
        import keychain

        class Swallower(unittest.TestCase):
            def test_calls_real_security(self):
                keychain.read_secret(keychain.SERVICE_TOKEN)

        result = unittest.TestResult()
        Swallower("test_calls_real_security").run(result)
        self.assertFalse(result.wasSuccessful())
        self.assertEqual(len(result.errors), 1)
        self.assertIn("真的 /usr/bin/security", result.errors[0][1])
        self.assertIn("find-generic-password", result.errors[0][1])
        # 收尾已清空，不串到别的用例
        self.assertEqual(_support.FORBIDDEN_SECURITY_CALLS, [])
        self.assertEqual(_support.FORBIDDEN_NOTIFY_CALLS, [])

    def test_every_test_module_imports_support(self):
        for name in sorted(os.listdir(HERE)):
            if not (name.startswith("test_") and name.endswith(".py")):
                continue
            with open(os.path.join(HERE, name), encoding="utf-8") as f:
                src = f.read()
            self.assertIn("import _support", src, f"{name} 没有 import _support")


if __name__ == "__main__":
    unittest.main()
