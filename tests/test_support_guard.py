"""测试守门：后台线程吞掉异常时，真的系统通知和真的 security 也必须让用例失败。"""
from __future__ import annotations

import os
import subprocess
import sys
import unittest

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
            ["/usr/bin/security find-generic-password -s kirocli:odic:token -w"])
        _support.FORBIDDEN_SECURITY_CALLS.clear()   # 故意触发的这条不让 tearDown 再报


if __name__ == "__main__":
    unittest.main()
