"""系统模块的守门：测试里没给 runner 就调会起进程的函数，跑不了真的，还让用例失败。"""
from __future__ import annotations

import inspect
import os
import subprocess
import sys
import threading
import types
import unittest

import _support

import os_mac

HERE = os.path.dirname(os.path.abspath(__file__))

OS_LEAK_SCRIPT = """
import threading
import unittest

import _support
import os_mac


class OsLeak(_support.TempCase):
    def test_background_thread_starts_a_real_process(self):
        thread = threading.Thread(target=lambda: os_mac._run(["/bin/echo", "x"], None, 1))
        thread.start()
        thread.join()


if __name__ == "__main__":
    unittest.main(verbosity=2)
"""


class GuardTests(unittest.TestCase):
    def test_a_swallowed_call_still_fails_its_test(self):
        """_run 抛的错被测试吞掉，这个测试类照样要被记成失败，而且记录里没有参数。"""

        class Swallower(unittest.TestCase):
            def test_calls_real_process(self):
                try:
                    os_mac._run(["/bin/echo", "SECRET-ARG-123"], None, 1)
                except AssertionError:
                    pass

        result = unittest.TestResult()
        Swallower("test_calls_real_process").run(result)
        self.assertFalse(result.wasSuccessful())
        self.assertEqual(len(result.errors), 1)
        text = result.errors[0][1]
        self.assertIn("os_mac: echo", text)
        self.assertNotIn("SECRET-ARG-123", text)
        # 收尾已清空，不串到别的用例
        self.assertEqual(_support.FORBIDDEN_OS_CALLS, [])

    def test_a_runner_is_let_through(self):
        def fake(args, timeout):
            return (args, timeout)

        got = os_mac._run(["/bin/echo", "x"], fake, 7)
        self.assertEqual(got, (["/bin/echo", "x"], 7))
        self.assertEqual(_support.FORBIDDEN_OS_CALLS, [])

    def test_the_guard_is_installed_and_the_real_one_is_kept(self):
        real = _support._REAL_OS_HELPERS[("os_mac", "_run")]
        self.assertIsNot(os_mac._run, real)
        self.assertTrue(callable(real))

    def test_a_background_call_fails_its_test(self):
        run = subprocess.run([sys.executable, "-c", OS_LEAK_SCRIPT], cwd=HERE,
                             capture_output=True, text=True, timeout=30)
        output = run.stdout + run.stderr
        self.assertEqual(run.returncode, 1, output)
        self.assertIn("FAILED", output)
        self.assertIn("真的系统模块起进程", output)

    def test_the_private_functions_are_guarded_too(self):
        mod = types.ModuleType("os_fake")

        def _secret_service(op, value=None):
            return op

        def _dpapi_protect(data):
            return data

        def _dpapi_unprotect(blob):
            return blob

        mod._secret_service = _secret_service
        mod._dpapi_protect = _dpapi_protect
        mod._dpapi_unprotect = _dpapi_unprotect
        originals = {"_secret_service": _secret_service, "_dpapi_protect": _dpapi_protect,
                     "_dpapi_unprotect": _dpapi_unprotect}
        _support.guard_os_module(mod, "os_fake")
        try:
            for name, args in (("_secret_service", ("store", "SECRET-ARG-123")),
                               ("_dpapi_protect", ("SECRET-ARG-123",)),
                               ("_dpapi_unprotect", ("SECRET-ARG-123",))):
                with self.assertRaises(AssertionError):
                    getattr(mod, name)(*args)
                self.assertIn("os_fake: " + name, _support.FORBIDDEN_OS_CALLS)
                self.assertNotIn("SECRET-ARG-123", "".join(_support.FORBIDDEN_OS_CALLS))
                # 参数名和原函数一样（一致性测试靠 inspect.signature 核对）
                self.assertEqual(list(inspect.signature(getattr(mod, name)).parameters),
                                 list(inspect.signature(originals[name]).parameters))
                self.assertIs(_support._REAL_OS_HELPERS[("os_fake", name)], originals[name])
            _support.FORBIDDEN_OS_CALLS.clear()
        finally:
            for name in originals:
                _support._REAL_OS_HELPERS.pop(("os_fake", name), None)


if __name__ == "__main__":
    unittest.main()