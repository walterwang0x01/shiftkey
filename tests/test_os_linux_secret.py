"""os_linux 的测试：备份钥匙、登录令牌的读、旧副本的写。

钥匙环全是假的：往 sys.modules 里放一个假 secretstorage，不碰真 D-Bus。
"""
from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import unittest
from unittest import mock

import _support  # noqa: F401  把 backend 加进 sys.path，并装好守门

import os_linux


def real(name):
    """取没被守门换掉的原函数；没有守门时就是模块里的函数本身。"""
    saved = getattr(_support, "_REAL_OS_HELPERS", {}).get(("os_linux", name))
    fn = getattr(os_linux, name)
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
    if os.name == "nt":
        raise unittest.SkipTest("Linux system module tests run on POSIX hosts")
    subprocess.run = _no_process
    subprocess.Popen = _no_process


def tearDownModule():
    subprocess.run = _REAL_RUN
    subprocess.Popen = _REAL_POPEN


def never(args, timeout):
    """不许被调用的 runner。"""
    raise AssertionError("这里不该起进程")


ATTRS = {"service": "shiftkey-backup-key", "account": "shiftkey"}
KEY = "ab" * 32
SERVICE = "kirocli:odic:token"
RAW = b'{"t":1} \n'


class NotAvailable(Exception):
    """假的 SecretServiceNotAvailableException。"""


class ItemNotFound(Exception):
    """假的 ItemNotFoundException：默认钥匙环不存在。"""


class FakeExceptions:
    SecretServiceNotAvailableException = NotAvailable
    ItemNotFoundException = ItemNotFound


class FakeItem:
    def __init__(self, data):
        self.data = data

    def get_secret(self):
        return self.data


class FakeConn:
    def __init__(self, ss):
        self.ss = ss

    def close(self):
        self.ss.closed += 1


class FakeCollection:
    def __init__(self, ss):
        self.ss = ss

    def is_locked(self):
        seq = self.ss.locked
        return seq.pop(0) if len(seq) > 1 else seq[0]

    def unlock(self):
        self.ss.unlocks += 1

    def search_items(self, attrs):
        self.ss.searched.append(dict(attrs))
        return list(self.ss.items)

    def create_item(self, label, attrs, secret, replace=False):
        self.ss.created.append((label, dict(attrs), secret, replace))
        if self.ss.create_exc is not None:
            raise self.ss.create_exc
        return None


class FakeSS:
    """假的 secretstorage 模块：只做被测代码用到的那几件事。"""

    def __init__(self, dbus_exc=None, coll_exc=None, locked=(False,),
                 items=(), create_exc=None, has_default=True):
        self.dbus_exc = dbus_exc
        self.coll_exc = coll_exc
        self.locked = list(locked)
        self.items = [FakeItem(x) for x in items]
        self.create_exc = create_exc
        self.has_default = has_default
        self.closed = 0
        self.unlocks = 0
        self.searched = []
        self.created = []
        self.default_calls = 0
        self.exceptions = FakeExceptions

    def dbus_init(self):
        if self.dbus_exc is not None:
            raise self.dbus_exc
        return FakeConn(self)

    def Collection(self, conn):
        """拿默认钥匙环，不新建：没有就抛 ItemNotFoundException。"""
        if self.coll_exc is not None:
            raise self.coll_exc
        if not self.has_default:
            raise ItemNotFound("no default collection")
        return FakeCollection(self)

    def get_default_collection(self, conn):
        # 真 secretstorage 的这个函数没有默认钥匙环时会新建一个并弹框，所以记一笔
        self.default_calls += 1
        if self.coll_exc is not None:
            raise self.coll_exc
        self.has_default = True
        return FakeCollection(self)


class SecretServiceTests(unittest.TestCase):
    def test_no_secretstorage_raises_import_error(self):
        with mock.patch.dict(sys.modules, {"secretstorage": None}):
            exc = raised(real("_secret_service"), "get")
        self.assertIsInstance(exc, ImportError)

    def test_secret_service_branches(self):
        good = b"ab" * 32
        rows = [
            ("dbus_unavailable", dict(dbus_exc=NotAvailable("x")), "get", "SECRET-VALUE",
             ConnectionError),
            ("collection_unavailable", dict(coll_exc=NotAvailable("x")), "get", "SECRET-VALUE",
             ConnectionError),
            ("locked_then_unlocked", dict(locked=(True, False), items=[good]), "get", None,
             "ab" * 32),
            ("locked_still", dict(locked=(True, True)), "get", None, RuntimeError),
            ("not_locked", dict(items=[good]), "get", None, "ab" * 32),
            ("get_none", dict(items=[]), "get", None, None),
            ("get_item", dict(items=[good]), "get", None, "ab" * 32),
            ("get_two_items", dict(items=[b"aa" * 32, b"bb" * 32]), "get", None, "aa" * 32),
            ("get_non_ascii", dict(items=[b"\xff"]), "get", None, UnicodeDecodeError),
            ("set_non_ascii", dict(), "set", "\u00e9", UnicodeEncodeError),
            ("set_ok", dict(), "set", "SECRET-VALUE", None),
            ("bad_op", dict(), "del", None, ValueError),
        ]
        for name, opts, op, value, want in rows:
            with self.subTest(name):
                ss = FakeSS(**opts)
                fn = real("_secret_service")
                with mock.patch.dict(sys.modules,
                                     {"secretstorage": ss,
                                      "secretstorage.exceptions": ss.exceptions}):
                    if isinstance(want, type) and issubclass(want, Exception):
                        exc = raised(fn, op, value)
                        self.assertIsInstance(exc, want)
                        if name == "locked_still":
                            self.assertNotIsInstance(exc, ConnectionError)
                        if name in ("dbus_unavailable", "collection_unavailable"):
                            self.assertNotIn("SECRET-VALUE", str(exc))
                    else:
                        self.assertEqual(call(self, fn, op, value), want)
                if name == "dbus_unavailable":
                    self.assertEqual(ss.closed, 0)
                else:
                    self.assertEqual(ss.closed, 1, "conn.close() 要恰好一次")
                if name == "locked_then_unlocked":
                    self.assertEqual(ss.unlocks, 1)
                if name == "not_locked":
                    self.assertEqual(ss.unlocks, 0)
                if name == "set_ok":
                    self.assertEqual(ss.created,
                                     [("ShiftKey backup key", ATTRS, b"SECRET-VALUE", False)])
                if name == "set_non_ascii":
                    self.assertEqual(ss.created, [])
                if op == "get" and name not in ("dbus_unavailable", "collection_unavailable",
                                                "locked_still"):
                    self.assertEqual(ss.searched, [ATTRS])


class BackupKeyReadTests(unittest.TestCase):
    def test_backup_key_read_branches(self):
        rows = [
            ("ok", KEY, None, (KEY, os_linux.OK, None)),
            ("none", None, None, (None, os_linux.NOT_FOUND, None)),
            ("empty", "", None, (None, os_linux.UNAVAILABLE, None)),
            ("bytes", b"x", None, (None, os_linux.UNAVAILABLE, None)),
            ("trailing_newline", KEY + "\n", None, (KEY + "\n", os_linux.OK, None)),
            ("import_error", None, ImportError("x"), (None, os_linux.NO_KEYRING, None)),
            ("connection_error", None, ConnectionError("x"), (None, os_linux.NO_KEYRING, None)),
            ("runtime_error", None, RuntimeError("x"), (None, os_linux.UNAVAILABLE, None)),
            ("file_not_found", None, FileNotFoundError("x"), (None, os_linux.UNAVAILABLE, None)),
            ("unicode_error", None, UnicodeDecodeError("ascii", b"\xff", 0, 1, "x"),
             (None, os_linux.UNAVAILABLE, None)),
        ]
        for name, value, exc, want in rows:
            with self.subTest(name):
                calls = []

                def fake(*a, **k):
                    calls.append((a, k))
                    if exc is not None:
                        raise exc
                    return value

                with mock.patch.object(os_linux, "_secret_service", fake):
                    got = call(self, os_linux.backup_key_read)
                self.assertEqual(got, want)
                self.assertEqual(calls, [(("get",), {})])


class BackupKeyWriteTests(unittest.TestCase):
    def test_backup_key_write_branches(self):
        rows = [
            # 名字, get 的返回或异常, set 的异常, 期望, set 该不该被调
            ("ok", None, None, (os_linux.OK, None), True),
            ("exists", KEY, None, (os_linux.EXISTS, None), False),
            ("exists_empty", "", None, (os_linux.EXISTS, None), False),
            ("get_import", ImportError("x"), None, (os_linux.NO_KEYRING, None), False),
            ("get_connection", ConnectionError("x"), None, (os_linux.NO_KEYRING, None), False),
            ("get_runtime", RuntimeError("x"), None, (os_linux.UNAVAILABLE, None), False),
            ("set_import", None, ImportError("x"), (os_linux.NO_KEYRING, None), True),
            ("set_connection", None, ConnectionError("x"), (os_linux.NO_KEYRING, None), True),
            ("set_runtime", None, RuntimeError("x"), (os_linux.UNAVAILABLE, None), True),
            ("set_unicode", None, UnicodeEncodeError("ascii", "\u00e9", 0, 1, "x"),
             (os_linux.UNAVAILABLE, None), True),
        ]
        for name, get_ret, set_exc, want, sets in rows:
            with self.subTest(name):
                calls = []

                def fake(op, value=None, _g=get_ret, _s=set_exc):
                    calls.append((op, value))
                    if op == "get":
                        if isinstance(_g, Exception):
                            raise _g
                        return _g
                    if isinstance(_s, Exception):
                        raise _s
                    return None

                with mock.patch.object(os_linux, "_secret_service", fake):
                    got = call(self, os_linux.backup_key_write, KEY)
                self.assertEqual(got, want)
                if sets:
                    self.assertEqual(calls, [("get", None), ("set", KEY)])
                else:
                    self.assertEqual(calls, [("get", None)])
                if want[0] == os_linux.NO_KEYRING:
                    self.assertNotEqual(got[0], os_linux.OK)


class NoDefaultKeyringTests(unittest.TestCase):
    """没有默认钥匙环时：读不建钥匙环，写才建。"""

    def _fake(self, ss):
        # main 的守门把 _secret_service 换成会抛错的版本；这里要走真函数体，
        # 所以换回原函数，外部只有被假掉的 secretstorage。
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.dict(
            sys.modules, {"secretstorage": ss, "secretstorage.exceptions": ss.exceptions}))
        stack.enter_context(mock.patch.object(
            os_linux, "_secret_service", real("_secret_service")))
        return stack

    def test_read_does_not_create_keyring(self):
        ss = FakeSS(has_default=False)
        with self._fake(ss):
            got = call(self, os_linux.backup_key_read)
        self.assertEqual(got, (None, os_linux.NOT_FOUND, None))
        self.assertEqual(ss.default_calls, 0, "读的时候不许调 get_default_collection")
        self.assertFalse(ss.has_default, "读的时候不许建出钥匙环")
        self.assertEqual(ss.searched, [], "没有钥匙环，没有东西可搜")
        self.assertEqual(ss.closed, 1, "conn.close() 要恰好一次")

    def test_write_creates_keyring(self):
        ss = FakeSS(has_default=False)
        with self._fake(ss):
            got = call(self, os_linux.backup_key_write, KEY)
        self.assertEqual(got, (os_linux.OK, None))
        self.assertEqual(ss.default_calls, 1, "写的时候才调 get_default_collection")
        self.assertTrue(ss.has_default, "写的时候钥匙环建出来了")
        self.assertEqual(ss.created,
                         [("ShiftKey backup key", ATTRS, KEY.encode("ascii"), False)])

    def test_read_secret_service_not_available_is_no_keyring(self):
        ss = FakeSS(coll_exc=NotAvailable("x"))
        with self._fake(ss):
            got = call(self, os_linux.backup_key_read)
        self.assertEqual(got, (None, os_linux.NO_KEYRING, None))
        self.assertEqual(ss.default_calls, 0)
        self.assertEqual(ss.closed, 1, "conn.close() 要恰好一次")


class LoginSecretTests(unittest.TestCase):
    def test_login_secret_read_branches(self):
        rows = [
            ("upper_hex", [(SERVICE, RAW.hex().upper())], (RAW, os_linux.OK)),
            ("lower_hex", [(SERVICE, RAW.hex())], (RAW, os_linux.OK)),
            ("key_missing", [("other", "00")], (b"", os_linux.NOT_FOUND)),
            ("none", None, (b"", os_linux.NOT_FOUND)),
            ("empty_list", [], (b"", os_linux.NOT_FOUND)),
            ("bad_hex", [(SERVICE, "xyz")], (b"", os_linux.NOT_FOUND)),
            ("odd_hex", [(SERVICE, "abc")], (b"", os_linux.NOT_FOUND)),
            ("none_value", [(SERVICE, None)], (b"", os_linux.NOT_FOUND)),
            ("first_good_second_bad", [(SERVICE, RAW.hex()), (SERVICE, "xyz")],
             (RAW, os_linux.OK)),
            ("first_bad_second_good", [(SERVICE, "xyz"), (SERVICE, RAW.hex())],
             (b"", os_linux.NOT_FOUND)),
            ("short_row_before_good", [(SERVICE,), (SERVICE, RAW.hex())], (RAW, os_linux.OK)),
            ("empty_value", [(SERVICE, "")], (b"", os_linux.NOT_FOUND)),
        ]
        for name, rows_in, want in rows:
            with self.subTest(name):
                got = call(self, os_linux.login_secret_read, SERVICE,
                           kv_rows=rows_in, runner=never)
                self.assertEqual(got, want)

    def test_legacy_copy_write_is_noop(self):
        rows = [("content", RAW), ("empty", b"")]
        for name, raw in rows:
            with self.subTest(name):
                self.assertEqual(call(self, os_linux.legacy_copy_write, SERVICE, raw,
                                      runner=never), os_linux.OK)


if __name__ == "__main__":
    unittest.main()
