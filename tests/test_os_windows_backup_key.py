"""os_windows 的备份钥匙文件：读写、状态分支、调用顺序和「不碰真钥匙串」。"""
from __future__ import annotations

import ntpath
import os
import subprocess
import sys
import tempfile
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


KEY = "a1" * 32
KEY2 = "b2" * 32
HOME = r"C:\Users\u"
READ_STATES = (os_windows.OK, os_windows.NOT_FOUND, os_windows.UNAVAILABLE)
WRITE_STATES = (os_windows.OK, os_windows.EXISTS, os_windows.UNAVAILABLE)


def never(args, timeout):
    """不许被调用的 runner。"""
    raise AssertionError("这里不该起进程")


def fake_protect(data):
    return b"ENC:" + data


def fake_unprotect(blob):
    if not blob.startswith(b"ENC:"):
        raise OSError("bad blob")
    return blob[4:]


def raising(exc):
    def fake(blob):
        raise exc
    return fake


def returns_str(blob):
    return KEY


class KeyPathTests(unittest.TestCase):
    def test_key_path_builds_windows_path(self):
        self.assertEqual(os_windows._key_path(r"C:\Users\u"),
                         r"C:\Users\u\.shiftkey\backup-key.dpapi")

    def test_key_path_defaults_to_home(self):
        with mock.patch.dict(os.environ, {"HOME": r"C:\Users\h2",
                                          "USERPROFILE": r"C:\Users\h2"}, clear=True):
            want = ntpath.join(os.path.expanduser("~"), ".shiftkey", "backup-key.dpapi")
            self.assertEqual(os_windows._key_path(), want)


class ReadTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name

    def test_read_table(self):
        rows = [
            ("file missing", "missing", None, None, (None, os_windows.NOT_FOUND, None)),
            ("ok", "file", b"ENC:" + KEY.encode(), None, (KEY, os_windows.OK, None)),
            ("path is a directory", "dir", None, None,
             (None, os_windows.UNAVAILABLE, None)),
            ("unprotect raises oserror", "file", b"ENC:" + KEY.encode(),
             raising(OSError("x")), (None, os_windows.UNAVAILABLE, None)),
            ("unprotect raises runtimeerror", "file", b"ENC:" + KEY.encode(),
             raising(RuntimeError("x")), (None, os_windows.UNAVAILABLE, None)),
            ("63 chars", "file", b"ENC:" + b"a" * 63, None,
             (None, os_windows.UNAVAILABLE, None)),
            ("65 chars", "file", b"ENC:" + b"a" * 65, None,
             (None, os_windows.UNAVAILABLE, None)),
            ("empty", "file", b"ENC:", None, (None, os_windows.UNAVAILABLE, None)),
            ("uppercase hex", "file", b"ENC:" + b"A1" * 32, None,
             (None, os_windows.UNAVAILABLE, None)),
            ("non hex", "file", b"ENC:" + b"g" * 64, None,
             (None, os_windows.UNAVAILABLE, None)),
            ("trailing newline", "file", b"ENC:" + (KEY + "\n").encode(), None,
             (None, os_windows.UNAVAILABLE, None)),
            ("non ascii", "file", b"ENC:" + b"\xff" * 64, None,
             (None, os_windows.UNAVAILABLE, None)),
            ("unprotect returns str", "file", b"ENC:" + KEY.encode(), returns_str,
             (None, os_windows.UNAVAILABLE, None)),
        ]
        for index, (name, kind, payload, unprotect, want) in enumerate(rows):
            with self.subTest(name):
                path = os.path.join(self.root, "d%d" % index, "k.dpapi")
                os.makedirs(os.path.dirname(path))
                if kind == "file":
                    with open(path, "wb") as f:
                        f.write(payload)
                elif kind == "dir":
                    os.makedirs(path)
                un = mock.Mock(side_effect=unprotect or fake_unprotect)
                with mock.patch.object(os_windows, "_key_path", return_value=path), \
                        mock.patch.object(os_windows, "_dpapi_unprotect", un):
                    got = call(self, os_windows.backup_key_read, runner=never, env={},
                               home=HOME)
                self.assertEqual(got, want)
                self.assertIn(got[1], READ_STATES)
                self.assertIsNone(got[2])
                if kind == "missing":
                    un.assert_not_called()
                elif want[1] == os_windows.OK:
                    self.assertIs(type(got[0]), str)
                    un.assert_called_once_with(payload)


class WriteTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        self.path = os.path.join(self.root, "sub", "k.dpapi")
        self.stack = mock.patch.object(os_windows, "_key_path", return_value=self.path)
        self.stack.start()
        self.addCleanup(self.stack.stop)
        self.protect = mock.Mock(side_effect=fake_protect)
        patch = mock.patch.object(os_windows, "_dpapi_protect", self.protect)
        patch.start()
        self.addCleanup(patch.stop)

    def _write(self, key=KEY):
        return call(self, os_windows.backup_key_write, key, runner=never, env={}, home=HOME)

    def test_create_new_file(self):
        old = os.umask(0)
        self.addCleanup(os.umask, old)
        opened, closed = [], []
        real_open, real_close = os.open, os.close

        def spy_open(path, flags, mode=0o777):
            fd = real_open(path, flags, mode)
            opened.append(fd)
            return fd

        def spy_close(fd):
            closed.append(fd)
            real_close(fd)

        with mock.patch.object(os_windows.os, "open", spy_open), \
                mock.patch.object(os_windows.os, "close", spy_close):
            self.assertEqual(self._write(), (os_windows.OK, None))
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), b"ENC:" + KEY.encode())
        self.protect.assert_called_once_with(KEY.encode("ascii"))
        self.assertTrue(os.path.isdir(os.path.dirname(self.path)))
        self.assertEqual(closed, opened)
        if sys.platform != "win32":
            self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

    def test_existing_file_is_not_overwritten(self):
        self.assertEqual(self._write(), (os_windows.OK, None))
        with open(self.path, "rb") as f:
            first = f.read()
        self.assertEqual(self._write(KEY2), (os_windows.EXISTS, None))
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), first)

    def test_does_not_check_key_format(self):
        self.assertEqual(self._write("not-hex"), (os_windows.OK, None))
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), b"ENC:not-hex")

    def test_protect_failure_leaves_nothing(self):
        rows = [("oserror", OSError("x")), ("runtimeerror", RuntimeError("x"))]
        for name, exc in rows:
            with self.subTest(name):
                with mock.patch.object(os_windows, "_dpapi_protect", side_effect=exc):
                    self.assertEqual(self._write(), (os_windows.UNAVAILABLE, None))
                self.assertFalse(os.path.exists(self.path))
                self.assertFalse(os.path.exists(os.path.dirname(self.path)))

    def test_non_ascii_key_is_unavailable(self):
        with mock.patch.object(os_windows, "_dpapi_protect", side_effect=fake_protect) as fake:
            self.assertEqual(self._write("é" * 64), (os_windows.UNAVAILABLE, None))
        fake.assert_not_called()
        self.assertFalse(os.path.exists(self.path))

    def test_makedirs_errors_are_unavailable(self):
        rows = [("oserror", OSError("x")), ("fileexists", FileExistsError("x"))]
        for name, exc in rows:
            with self.subTest(name):
                with mock.patch.object(os_windows.os, "makedirs", side_effect=exc):
                    self.assertEqual(self._write(), (os_windows.UNAVAILABLE, None))
                self.assertFalse(os.path.exists(self.path))

    def test_regular_file_blocking_directory(self):
        os.makedirs(self.root, exist_ok=True)
        blocker = os.path.join(self.root, "sub")
        with open(blocker, "wb") as f:
            f.write(b"keep")
        self.assertEqual(self._write(), (os_windows.UNAVAILABLE, None))
        self.assertFalse(os.path.exists(self.path))
        with open(blocker, "rb") as f:
            self.assertEqual(f.read(), b"keep")

    def test_open_permission_error_is_unavailable(self):
        with mock.patch.object(os_windows.os, "open", side_effect=PermissionError("x")):
            self.assertEqual(self._write(), (os_windows.UNAVAILABLE, None))

    def test_path_is_a_directory(self):
        os.makedirs(self.path)
        self.assertEqual(self._write(), (os_windows.UNAVAILABLE, None))
        self.assertTrue(os.path.isdir(self.path))

    def test_write_failures_remove_own_file(self):
        rows = [("write raises", {"side_effect": OSError("x")}),
                ("short write", {"return_value": 1})]
        for name, kwargs in rows:
            with self.subTest(name):
                with mock.patch.object(os_windows.os, "write", **kwargs):
                    self.assertEqual(self._write(), (os_windows.UNAVAILABLE, None))
                self.assertFalse(os.path.exists(self.path))

    def test_close_then_remove_order(self):
        rows = [("write raises", {"side_effect": OSError("x")}),
                ("short write", {"return_value": 1})]
        real_open, real_close, real_remove = os.open, os.close, os.remove
        for name, kwargs in rows:
            with self.subTest(name):
                log = []

                def spy_open(path, flags, mode=0o777):
                    fd = real_open(path, flags, mode)
                    log.append(("open", fd))
                    return fd

                def spy_close(fd):
                    log.append(("close", fd))
                    real_close(fd)

                def spy_remove(path):
                    log.append(("remove", path))
                    real_remove(path)

                with mock.patch.object(os_windows.os, "open", spy_open), \
                        mock.patch.object(os_windows.os, "close", spy_close), \
                        mock.patch.object(os_windows.os, "remove", spy_remove), \
                        mock.patch.object(os_windows.os, "write", **kwargs):
                    self.assertEqual(self._write(), (os_windows.UNAVAILABLE, None))
                kinds = [item[0] for item in log]
                self.assertEqual(kinds, ["open", "close", "remove"])
                self.assertEqual(log[0][1], log[1][1])
                self.assertEqual(log[2][1], self.path)

    def test_close_error_removes_file(self):
        real_close = os.close

        def close_then_raise(fd):
            real_close(fd)
            raise OSError("close failed")

        with mock.patch.object(os_windows.os, "close", close_then_raise):
            self.assertEqual(self._write(), (os_windows.UNAVAILABLE, None))
        self.assertFalse(os.path.exists(self.path))

    def test_open_flags(self):
        calls = []
        real_open = os.open

        def spy_open(path, flags, mode=0o777):
            calls.append((flags, mode))
            return real_open(path, flags, mode)

        with mock.patch.object(os_windows.os, "open", spy_open):
            self.assertEqual(self._write(), (os_windows.OK, None))
        flags, mode = calls[0]
        self.assertTrue(flags & os.O_WRONLY)
        self.assertTrue(flags & os.O_CREAT)
        self.assertTrue(flags & os.O_EXCL)
        self.assertEqual(mode, 0o600)
        if not hasattr(os, "O_BINARY"):
            self.assertFalse(flags & 0x8000)

    def test_open_flags_include_binary(self):
        calls = []
        real_open = os.open

        def spy_open(path, flags, mode=0o777):
            calls.append(flags)
            return real_open(path, flags, mode)

        with mock.patch.object(os_windows.os, "open", spy_open), \
                mock.patch.object(os, "O_BINARY", 0x8000, create=True):
            self.assertEqual(self._write(), (os_windows.OK, None))
        self.assertTrue(calls[0] & 0x8000)

    def test_statuses_are_within_contract_sets(self):
        self.assertIn(self._write()[0], WRITE_STATES)
        self.assertIn(self._write()[0], WRITE_STATES)


class RoundTripTests(unittest.TestCase):
    def test_write_then_read(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "sub", "k.dpapi")
            with mock.patch.object(os_windows, "_key_path", return_value=path), \
                    mock.patch.object(os_windows, "_dpapi_protect", side_effect=fake_protect), \
                    mock.patch.object(os_windows, "_dpapi_unprotect",
                                      side_effect=fake_unprotect):
                wrote = call(self, os_windows.backup_key_write, KEY, runner=never, env={},
                             home=HOME)
                read = call(self, os_windows.backup_key_read, runner=never, env={}, home=HOME)
        self.assertEqual(wrote, (os_windows.OK, None))
        self.assertEqual(read, (KEY, os_windows.OK, None))


class GuardTests(unittest.TestCase):
    def test_module_guard_installed(self):
        self.assertIs(subprocess.run, _no_process)
        self.assertIs(subprocess.Popen, _no_process)
        self.assertIsInstance(raised(_no_process, ["/nonexistent/sk-x"]), AssertionError)


if __name__ == "__main__":
    unittest.main()
