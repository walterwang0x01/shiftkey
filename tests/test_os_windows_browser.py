"""os_windows 开无痕浏览器窗口。"""
from __future__ import annotations

import ntpath
import os
import subprocess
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


URL = "https://example.com/"
CHROME = ntpath.join("Google", "Chrome", "Application", "chrome.exe")
EDGE = ntpath.join("Microsoft", "Edge", "Application", "msedge.exe")
PF, PF86, L = r"C:\PF", r"C:\PF86", r"C:\L"
ENV = {"ProgramFiles": PF, "ProgramFiles(x86)": PF86, "LOCALAPPDATA": L}


def never(args, timeout):
    """不许被调用的 runner。"""
    raise AssertionError("这里不该起进程")


def spawn(args, timeout):
    """记下参数的假 runner。"""
    spawn.calls.append((list(args), timeout))
    return "P"


spawn.calls = []


def record():
    """清空并返回记录用的假 runner。"""
    spawn.calls = []
    return spawn


class BrowserCandidateTests(unittest.TestCase):
    def test_each_candidate_row(self):
        rows = [
            ("chrome in ProgramFiles", ntpath.join(PF, CHROME), "--incognito"),
            ("chrome in ProgramFiles x86", ntpath.join(PF86, CHROME), "--incognito"),
            ("chrome in LOCALAPPDATA", ntpath.join(L, CHROME), "--incognito"),
            ("edge in ProgramFiles", ntpath.join(PF, EDGE), "--inprivate"),
            ("edge in ProgramFiles x86", ntpath.join(PF86, EDGE), "--inprivate"),
            ("edge in LOCALAPPDATA", ntpath.join(L, EDGE), "--inprivate"),
        ]
        for name, path, flag in rows:
            with self.subTest(name):
                runner = record()
                got = call(self, os_windows.open_private_window, URL, runner=runner, env=ENV,
                           which=lambda n: None, isfile=lambda p, path=path: p == path)
                self.assertEqual(got, (os_windows.OK, ""))
                self.assertEqual(spawn.calls, [([path, flag, URL], 0)])

    def test_handle_is_empty_string_everywhere(self):
        runner = record()
        got = call(self, os_windows.open_private_window, URL, runner=runner, env=ENV,
                   which=lambda n: None, isfile=lambda p: True)
        self.assertEqual(got[1], "")
        self.assertIsInstance(got[1], str)


class BrowserOrderTests(unittest.TestCase):
    def test_chrome_wins_over_edge(self):
        asked = []
        call(self, os_windows.open_private_window, URL, runner=record(), env=ENV,
             which=lambda n: None,
             isfile=lambda p: asked.append(p) or p.endswith("chrome.exe"))
        self.assertEqual(asked, [ntpath.join(PF, CHROME)])

    def test_chrome_in_program_files_wins(self):
        runner = record()
        got = call(self, os_windows.open_private_window, URL, runner=runner, env=ENV,
                   which=lambda n: None, isfile=lambda p: p.endswith("chrome.exe"))
        self.assertEqual(got, (os_windows.OK, ""))
        self.assertEqual(spawn.calls[0][0][0], ntpath.join(PF, CHROME))

    def test_only_edge_asks_three_chrome_paths_first(self):
        asked = []
        call(self, os_windows.open_private_window, URL, runner=record(), env=ENV,
             which=lambda n: None,
             isfile=lambda p: asked.append(p) or p.endswith("msedge.exe"))
        self.assertEqual(asked, [ntpath.join(PF, CHROME), ntpath.join(PF86, CHROME),
                                 ntpath.join(L, CHROME), ntpath.join(PF, EDGE)])

    def test_nothing_found(self):
        asked = []
        got = call(self, os_windows.open_private_window, URL, runner=never, env=ENV,
                   which=lambda n: None, isfile=lambda p: asked.append(p) or False)
        self.assertEqual(got, (os_windows.NO_TOOL, ""))
        self.assertEqual(len(asked), 6)


class BrowserEnvTests(unittest.TestCase):
    def test_only_localappdata_root(self):
        asked = []
        got = call(self, os_windows.open_private_window, URL, runner=record(),
                   env={"LOCALAPPDATA": L}, which=lambda n: None,
                   isfile=lambda p: asked.append(p) or False)
        self.assertEqual(got, (os_windows.NO_TOOL, ""))
        self.assertEqual(asked, [ntpath.join(L, CHROME), ntpath.join(L, EDGE)])

    def test_empty_program_files_root_skipped(self):
        asked = []
        call(self, os_windows.open_private_window, URL, runner=record(),
             env={"ProgramFiles": "", "LOCALAPPDATA": L}, which=lambda n: None,
             isfile=lambda p: asked.append(p) or False)
        self.assertEqual(asked, [ntpath.join(L, CHROME), ntpath.join(L, EDGE)])
        self.assertFalse([p for p in asked if p.startswith(CHROME)])

    def test_empty_env_asks_nothing(self):
        asked = []
        got = call(self, os_windows.open_private_window, URL, runner=never, env={},
                   which=lambda n: None, isfile=lambda p: asked.append(p) or True)
        self.assertEqual(got, (os_windows.NO_TOOL, ""))
        self.assertEqual(asked, [])

    def test_env_none_reads_environ(self):
        runner = record()
        path = ntpath.join(PF, CHROME)
        with mock.patch.dict(os.environ, {"ProgramFiles": PF}, clear=True):
            got = call(self, os_windows.open_private_window, URL, runner=runner, env=None,
                       which=lambda n: None, isfile=lambda p: p == path)
        self.assertEqual(got, (os_windows.OK, ""))
        self.assertEqual(spawn.calls, [([path, "--incognito", URL], 0)])

    def test_env_given_does_not_fall_back_to_environ(self):
        with mock.patch.dict(os.environ, {"ProgramFiles": PF}, clear=True):
            got = call(self, os_windows.open_private_window, URL, runner=never, env={},
                       which=lambda n: None, isfile=lambda p: True)
        self.assertEqual(got, (os_windows.NO_TOOL, ""))

    def test_env_keys_are_case_insensitive(self):
        rows = [
            ("upper ProgramFiles", {"PROGRAMFILES": PF}, ntpath.join(PF, CHROME)),
            ("upper ProgramFiles x86", {"PROGRAMFILES(X86)": PF86}, ntpath.join(PF86, CHROME)),
            ("mixed LocalAppData", {"LocalAppData": L}, ntpath.join(L, CHROME)),
        ]
        for name, env, path in rows:
            with self.subTest(name):
                runner = record()
                got = call(self, os_windows.open_private_window, URL, runner=runner, env=env,
                           which=lambda n: None, isfile=lambda p, path=path: p == path)
                self.assertEqual(got, (os_windows.OK, ""))
                self.assertEqual(spawn.calls[0][0][0], path)

    def test_env_none_upper_case_key(self):
        runner = record()
        path = ntpath.join(PF, CHROME)
        with mock.patch.dict(os.environ, {"PROGRAMFILES": PF}, clear=True):
            got = call(self, os_windows.open_private_window, URL, runner=runner, env=None,
                       which=lambda n: None, isfile=lambda p: p == path)
        self.assertEqual(got, (os_windows.OK, ""))
        self.assertEqual(spawn.calls[0][0][0], path)


class BrowserUrlTests(unittest.TestCase):
    def test_url_kept_as_one_item(self):
        urls = [
            "https://example.com/a b",
            "https://example.com/?a=1&b=2",
            'https://example.com/"q"',
            "https://example.com/;x",
        ]
        for url in urls:
            with self.subTest(url):
                runner = record()
                got = call(self, os_windows.open_private_window, url, runner=runner, env=ENV,
                           which=lambda n: None, isfile=lambda p: p.endswith("chrome.exe"))
                self.assertEqual(got, (os_windows.OK, ""))
                args = spawn.calls[0][0]
                self.assertEqual(len(args), 3)
                self.assertEqual(args[2], url)
                self.assertEqual(args[1], "--incognito")


class BrowserFailureTests(unittest.TestCase):
    def test_runner_errors(self):
        rows = [
            ("file not found", FileNotFoundError("gone"), os_windows.NO_TOOL),
            ("runtime error", RuntimeError("x"), os_windows.FAILED),
        ]
        for name, error, want in rows:
            with self.subTest(name):
                def runner(args, timeout, error=error):
                    raise error

                got = call(self, os_windows.open_private_window, URL, runner=runner, env=ENV,
                           which=lambda n: None, isfile=lambda p: p.endswith("chrome.exe"))
                self.assertEqual(got, (want, ""))

    def test_isfile_none_uses_module_helper(self):
        runner = record()
        with mock.patch.object(os_windows, "_is_file", return_value=True):
            got = call(self, os_windows.open_private_window, URL, runner=runner, env=ENV,
                       which=lambda n: None)
        self.assertEqual(got, (os_windows.OK, ""))
        self.assertEqual(spawn.calls[0][0][0], ntpath.join(PF, CHROME))


class GuardTests(unittest.TestCase):
    def test_module_guard_installed(self):
        self.assertIs(subprocess.run, _no_process)
        self.assertIs(subprocess.Popen, _no_process)
        self.assertIsInstance(raised(_no_process, ["/nonexistent/sk-x"]), AssertionError)


if __name__ == "__main__":
    unittest.main()
