"""os_windows 的 DPAPI：用假 windll 测加解密、内存释放和源码规矩。"""
from __future__ import annotations

import ast
import ctypes
import os
import subprocess
import sys
import unittest
from unittest import mock

import _support  # noqa: F401  把 backend 加进 sys.path，并装好守门
import os_windows


def real(name):
    """取没被守门换掉的原函数；没有守门时就是模块里的函数本身。"""
    saved = getattr(_support, "_REAL_OS_HELPERS", {}).get(("os_windows", name))
    fn = getattr(os_windows, name)
    return saved or getattr(fn, "__wrapped__", fn)


def call(test, fn, *a, **k):
    """调被测函数；意外抛异常就记为失败（FAIL），不是 ERROR。"""
    try:
        return fn(*a, **k)
    except AssertionError:
        raise
    except Exception as e:
        test.fail("意外异常 " + type(e).__name__)


def raised(fn, *a, **k):
    """返回抛出的异常对象，没抛就返回 None。"""
    try:
        fn(*a, **k)
    except Exception as e:
        return e
    return None


_REAL_RUN, _REAL_POPEN = subprocess.run, subprocess.Popen


def _no_process(*a, **k):
    raise AssertionError("真的起进程了")


def setUpModule():
    subprocess.run = _no_process
    subprocess.Popen = _no_process


def tearDownModule():
    subprocess.run = _REAL_RUN
    subprocess.Popen = _REAL_POPEN


class _Crypt32:
    """假的 crypt32：两个入口的签名和真的一样，七个位置参数。"""

    def __init__(self, owner):
        self.owner = owner

    def CryptProtectData(self, src, desc, entropy, reserved, prompt, flags, out):
        return self.owner.handle("protect", (src, desc, entropy, reserved, prompt, flags, out))

    def CryptUnprotectData(self, src, desc, entropy, reserved, prompt, flags, out):
        return self.owner.handle("unprotect", (src, desc, entropy, reserved, prompt, flags, out))


class _Kernel32:
    """假的 kernel32：LocalFree 把输出缓冲区清零，再记下释放的地址。"""

    def __init__(self, owner):
        self.owner = owner

    def LocalFree(self, pointer):
        address = ctypes.cast(pointer, ctypes.c_void_p).value
        ctypes.memset(pointer, 0, self.owner.sizes.get(address, 0))
        self.owner.freed.append(address)
        return 0


class FakeWindll:
    """假的 ctypes.windll。ok=0 时两个入口都返回 0，而且不写输出。"""

    def __init__(self, ok=1):
        self.ok = ok
        self.calls = []
        self.keep = []
        self.outs = []
        self.sizes = {}
        self.freed = []
        self.crypt32 = _Crypt32(self)
        self.kernel32 = _Kernel32(self)

    def handle(self, kind, args):
        src = args[0]._obj
        data = ctypes.string_at(src.pbData, src.cbData)
        self.calls.append({"kind": kind, "data": data, "desc": args[1], "entropy": args[2],
                           "reserved": args[3], "prompt": args[4], "flags": args[5]})
        if not self.ok:
            return 0
        payload = b"ENC:" + data if kind == "protect" else data[4:]
        buf = (ctypes.c_ubyte * len(payload)).from_buffer_copy(payload)
        self.keep.append(buf)
        address = ctypes.addressof(buf)
        self.outs.append(address)
        self.sizes[address] = len(payload)
        out = args[6]._obj
        out.pbData = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
        out.cbData = len(payload)
        return 1


class DpapiTests(unittest.TestCase):
    @unittest.skipIf(sys.platform == "win32", "Windows 上有真的 windll，会真的加密成功")
    def test_no_windll_raises_os_error(self):
        self.assertFalse(hasattr(ctypes, "windll"))
        for name in ("_dpapi_protect", "_dpapi_unprotect"):
            with self.subTest(name):
                self.assertIsInstance(raised(real(name), b"x"), OSError)

    def test_protect_returns_ciphertext_and_frees_output(self):
        fake = FakeWindll()
        with mock.patch.object(ctypes, "windll", fake, create=True):
            got = call(self, real("_dpapi_protect"), b"abc")
        self.assertIsInstance(got, bytes)
        self.assertEqual(got, b"ENC:abc")
        self.assertEqual(len(fake.calls), 1)
        entry = fake.calls[0]
        self.assertEqual(entry["kind"], "protect")
        self.assertEqual(entry["data"], b"abc")
        self.assertIsNone(entry["desc"])
        self.assertIsNone(entry["entropy"])
        self.assertIsNone(entry["reserved"])
        self.assertIsNone(entry["prompt"])
        self.assertEqual(entry["flags"], 0x1)
        self.assertEqual(fake.freed, [fake.outs[-1]])

    def test_unprotect_returns_plaintext_and_frees_output(self):
        fake = FakeWindll()
        with mock.patch.object(ctypes, "windll", fake, create=True):
            got = call(self, real("_dpapi_unprotect"), b"ENC:abc")
        self.assertEqual(got, b"abc")
        self.assertEqual(len(fake.calls), 1)
        entry = fake.calls[0]
        self.assertEqual(entry["kind"], "unprotect")
        self.assertEqual(entry["data"], b"ENC:abc")
        self.assertIsNone(entry["desc"])
        self.assertIsNone(entry["entropy"])
        self.assertIsNone(entry["reserved"])
        self.assertIsNone(entry["prompt"])
        self.assertEqual(entry["flags"], 0x1)
        self.assertEqual(fake.freed, [fake.outs[-1]])

    def test_roundtrip(self):
        fake = FakeWindll()
        with mock.patch.object(ctypes, "windll", fake, create=True):
            blob = call(self, real("_dpapi_protect"), b"hello key")
            self.assertEqual(blob, b"ENC:hello key")
            self.assertEqual(call(self, real("_dpapi_unprotect"), blob), b"hello key")
        self.assertEqual(len(fake.calls), 2)

    def test_failure_raises_os_error_without_data(self):
        fake = FakeWindll(ok=0)
        with mock.patch.object(ctypes, "windll", fake, create=True):
            for name in ("_dpapi_protect", "_dpapi_unprotect"):
                with self.subTest(name):
                    exc = raised(real(name), b"SECRET-xyz")
                    self.assertIsInstance(exc, OSError)
                    self.assertNotIn("SECRET", str(exc))
                    self.assertNotIn("xyz", str(exc))
        self.assertEqual(fake.freed, [])

    def test_empty_data_and_missing_windll_attribute(self):
        fake = FakeWindll()
        with mock.patch.object(ctypes, "windll", fake, create=True):
            self.assertEqual(call(self, real("_dpapi_protect"), b""), b"ENC:")
        with mock.patch.object(ctypes, "windll", object(), create=True):
            for name in ("_dpapi_protect", "_dpapi_unprotect"):
                with self.subTest(name):
                    exc = raised(real(name), b"x")
                    self.assertIsInstance(exc, OSError)
                    self.assertNotIsInstance(exc, AttributeError)

    def test_source_imports_only_in_dpapi_functions(self):
        path = os.path.join(_support.BACKEND, "os_windows.py")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        tree = ast.parse(text, filename=path)
        found = []

        def walk(node, func):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    walk(child, child.name)
                    continue
                if isinstance(child, ast.Import):
                    if any(a.name.split(".")[0] == "ctypes" for a in child.names):
                        found.append((func, "import"))
                elif isinstance(child, ast.ImportFrom):
                    if (child.module or "").split(".")[0] == "ctypes":
                        found.append((func, "from"))
                walk(child, func)

        walk(tree, None)
        self.assertEqual(len(found), 2)
        for func, kind in found:
            with self.subTest(func=func, kind=kind):
                self.assertIn(func, ("_dpapi_protect", "_dpapi_unprotect"))
        self.assertNotIn("winreg", text)
        self.assertNotIn("msvcrt", text)

    def test_module_guard_installed(self):
        self.assertIs(subprocess.run, _no_process)
        self.assertIs(subprocess.Popen, _no_process)
        self.assertIsInstance(raised(_no_process, ["/nonexistent/sk-x"]), AssertionError)


if __name__ == "__main__":
    unittest.main()
