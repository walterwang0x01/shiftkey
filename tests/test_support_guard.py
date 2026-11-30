"""测试守门：后台线程吞掉异常时，真的系统通知调用也必须让用例失败。"""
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
import auto_switch


class BackgroundLeak(_support.TempCase):
    def test_background_thread_calls_real_notify(self):
        thread = threading.Thread(target=lambda: auto_switch.notify("background leak"))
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


if __name__ == "__main__":
    unittest.main()
