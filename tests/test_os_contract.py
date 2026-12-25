"""系统模块一致性测试：把 os-contract.md 的约定写成能跑的检查。

os_mac、os_linux、os_windows 三个模块，哪个文件存在就查哪个，不存在就跳过。
只用注入的 runner、which、isfile 和临时目录：不起真进程，不碰真钥匙串，不联网。
"""
from __future__ import annotations

import ast
import importlib
import inspect
import ntpath
import os
import posixpath
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import _support  # noqa: F401  把 backend 加进 sys.path，并装好守门

MODULES = ("os_mac", "os_linux", "os_windows")
PLATFORM = {"os_mac": "darwin", "os_linux": "linux", "os_windows": "win32"}
JOIN = {"os_mac": posixpath.join, "os_linux": posixpath.join, "os_windows": ntpath.join}

CONSTS = {
    "OK": "ok", "NOT_FOUND": "not_found", "UNAVAILABLE": "unavailable", "EXISTS": "exists",
    "NO_KEYRING": "no_keyring", "NO_TOOL": "no_tool", "FAILED": "failed", "TIMEOUT": "timeout",
    "EXIT_CODE": "exit_code", "UNSUPPORTED": "unsupported",
    "PICK_PTY": "pty", "PICK_STATE": "state_write",
}

# B1a 做的函数
PHASE_A = {
    "find_kiro_cli": ["env=None", "home=None", "which=None", "isfile=None"],
    "kiro_data_dir": ["env=None", "home=None"],
    "kiro_db_path": ["env=None", "home=None"],
}
# B1b 以后做的函数
PHASE_B = {
    "staged_env": ["staging_home", "env=None"],
    "staged_db_path": ["staging_home"],
    "backup_key_read": ["runner=None", "env=None", "home=None"],
    "backup_key_write": ["key_hex", "runner=None", "env=None", "home=None"],
    "login_secret_read": ["service", "kv_rows=None", "runner=None"],
    "legacy_copy_write": ["service", "raw", "runner=None"],
    "notify_send": ["title", "text", "runner=None", "env=None", "which=None"],
    "list_processes": ["runner=None"],
    "open_private_window": ["url", "runner=None", "env=None", "which=None", "isfile=None"],
    "close_private_window": ["handle", "runner=None"],
    "profile_select_mode": [],
    "replace_file": ["src", "dst", "sleep=None"],
    "chmod_private": ["path", "mode"],
    "mode_check_applies": [],
}
ALL = dict(PHASE_A, **PHASE_B)
# 碰系统库的私有函数：测试里用 mock.patch.object 换掉，守门也会把它们换成「记一笔再抛错」。
PRIVATE = {
    "os_linux": {"_secret_service": ["op", "value=None"]},
    "os_windows": {"_dpapi_protect": ["data"], "_dpapi_unprotect": ["blob"]},
}
# 内部帮手：所有起进程的地方只许走这两个，守门靠换掉它们。_spawn 只有 Linux、Windows 必须有。
HELPERS = {"_run": ["args", "runner", "timeout"], "_spawn": ["args", "runner"]}
NEEDS_SPAWN = {"os_mac": False, "os_linux": True, "os_windows": True}
# 提交进 main 的版本只允许 os_mac 缺 PHASE_B（B1b 做完就改成 ALL）。
REQUIRED = {"os_mac": ALL, "os_linux": ALL, "os_windows": ALL}

CJK = re.compile("[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]")
BANNED_TOP = {"fcntl", "msvcrt", "termios", "pty", "winreg", "ctypes", "secretstorage",
              "resource", "pwd", "grp"}
EXTRA_IMPORTS = {"secretstorage"}   # 标准库以外只许这一个，而且只许在函数里 import
BUILTIN_TYPES = {"str", "int", "bytes", "float", "bool", "dict", "list", "tuple", "set"}


def present():
    """存在的系统模块：[(名字, 模块)]。文件在才算存在。"""
    out = []
    for name in MODULES:
        if os.path.isfile(os.path.join(_support.BACKEND, name + ".py")):
            out.append((name, importlib.import_module(name)))
    return out


def parse(name):
    """按 Python 3.9 的语法解析模块源码。"""
    path = os.path.join(_support.BACKEND, name + ".py")
    with open(path, encoding="utf-8") as f:
        return ast.parse(f.read(), filename=path, feature_version=(3, 9))


def params_of(func):
    """函数的参数写成约定里的样子：name 或 name=None。"""
    out = []
    for p in inspect.signature(func).parameters.values():
        if p.kind is not p.POSITIONAL_OR_KEYWORD:
            out.append("!" + p.name)
        elif p.default is p.empty:
            out.append(p.name)
        else:
            out.append(p.name + "=" + repr(p.default))
    return out


def docstring_ids(tree):
    """所有 docstring 的节点编号：docstring 里允许有中文。"""
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            first = node.body[0] if node.body else None
            if (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                    and isinstance(first.value.value, str)):
                ids.add(id(first.value))
    return ids


def annotation_ids(tree):
    """所有类型标注里的节点编号：开了 from __future__ import annotations 就不会运行。"""
    ids = set()
    for node in ast.walk(tree):
        notes = []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            notes.append(node.returns)
            args = node.args
            for a in args.posonlyargs + args.args + args.kwonlyargs + [args.vararg, args.kwarg]:
                if a is not None:
                    notes.append(a.annotation)
        elif isinstance(node, ast.AnnAssign):
            notes.append(node.annotation)
        for note in notes:
            if note is not None:
                ids.update(id(n) for n in ast.walk(note))
    return ids


class Res:
    """假的进程结果。"""

    def __init__(self, returncode=0, stdout=b""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = b""


def raising(exc):
    """一个一调用就抛 exc 的假 runner。"""
    def runner(args, timeout):
        raise exc
    return runner


def never(args, timeout):
    """不许被调用的 runner。"""
    raise AssertionError("这里不该起进程：" + " ".join(map(str, args)))


class OsContractTests(unittest.TestCase):
    def each(self, func_name):
        """存在而且有这个函数的模块：[(名字, 模块)]。"""
        return [(n, m) for n, m in present() if hasattr(m, func_name)]

    # ---------- 形状 ----------
    def test_required_functions_and_signatures(self):
        for name, mod in present():
            for func, want in REQUIRED[name].items():
                self.assertTrue(hasattr(mod, func), f"{name} 缺函数 {func}")
            for func, want in ALL.items():
                if hasattr(mod, func):
                    self.assertEqual(params_of(getattr(mod, func)), want, f"{name}.{func} 的参数")
            for func, want in PRIVATE.get(name, {}).items():
                self.assertTrue(hasattr(mod, func), f"{name} 缺私有函数 {func}")
                self.assertEqual(params_of(getattr(mod, func)), want, f"{name}.{func}")
            for helper, want in HELPERS.items():
                if helper == "_spawn" and not NEEDS_SPAWN[name] and not hasattr(mod, helper):
                    continue
                self.assertTrue(hasattr(mod, helper), f"{name} 缺 {helper}")
                self.assertEqual(params_of(getattr(mod, helper)), want, f"{name}.{helper}")

    def test_constants(self):
        for name, mod in present():
            self.assertEqual(mod.PLATFORM, PLATFORM[name])
            for key, value in CONSTS.items():
                self.assertEqual(getattr(mod, key, None), value, f"{name}.{key}")

    def test_run_helper_passes_runner_through(self):
        for name, mod in present():
            calls = []

            def fake(args, timeout):
                calls.append((list(args), timeout))
                return "RESULT"

            self.assertEqual(mod._run(["a", "b"], fake, 7), "RESULT", name)
            self.assertEqual(calls, [(["a", "b"], 7)], name)

    # ---------- 源码规矩 ----------
    def test_top_level_is_quiet(self):
        for name, _mod in present():
            tree = parse(name)
            body = list(tree.body)
            if body and isinstance(body[0], ast.Expr):
                body = body[1:]       # 模块 docstring
            self.assertTrue(body and isinstance(body[0], ast.ImportFrom)
                            and body[0].module == "__future__"
                            and [a.name for a in body[0].names] == ["annotations"],
                            f"{name} 要以 from __future__ import annotations 开头")
            for node in body:
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                             else [node.module or ""])
                    for n in names:
                        self.assertNotIn(n.split(".")[0], BANNED_TOP, f"{name} 顶层 import {n}")
                elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                    continue
                elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                    value = node.value
                    calls = [n for n in ast.walk(value) if isinstance(n, ast.Call)] if value else []
                    self.assertEqual(calls, [], f"{name} 顶层赋值里有函数调用（import 时不许做事）")
                else:
                    self.fail(f"{name} 顶层有 {type(node).__name__}：import 时不许做事")

    def test_only_standard_library(self):
        # 注意：sys.stdlib_module_names 从 Python 3.10 才有，这一条只在 3.10 以上跑，3.9 上会 skip。
        stdlib = getattr(sys, "stdlib_module_names", None)
        if stdlib is None:
            self.skipTest("Python 3.9 没有 sys.stdlib_module_names")
        for name, _mod in present():
            for node in ast.walk(parse(name)):
                if isinstance(node, ast.Import):
                    tops = [a.name.split(".")[0] for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    tops = [(node.module or "").split(".")[0]]
                else:
                    continue
                for top in tops:
                    self.assertTrue(top in stdlib or top in EXTRA_IMPORTS,
                                    f"{name} import 了 {top}：只许标准库和 secretstorage")

    def test_no_human_text_no_print_no_crew_env(self):
        for name, _mod in present():
            tree = parse(name)
            docs = docstring_ids(tree)
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    if id(node) in docs:
                        continue
                    self.assertIsNone(CJK.search(node.value), f"{name} 有给人看的中文：{node.value}")
                    self.assertFalse(node.value.startswith("KIROCREW_"), f"{name} 读了 KIROCREW_*")
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                    self.assertNotEqual(node.func.id, "print", f"{name} 不许 print")

    def test_python39_runtime_syntax(self):
        for name, _mod in present():
            tree = parse(name)          # feature_version=(3, 9) 已经拦住 match 等新语法
            skip = annotation_ids(tree)
            for node in ast.walk(tree):
                if id(node) in skip:
                    continue
                if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
                    for side in (node.left, node.right):
                        bad = ((isinstance(side, ast.Constant) and side.value is None)
                               or isinstance(side, ast.Subscript)
                               or (isinstance(side, ast.Name) and side.id in BUILTIN_TYPES))
                        self.assertFalse(bad, f"{name} 运行时写了 X | Y 类型")
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                        and node.func.id == "zip":
                    self.assertNotIn("strict", [k.arg for k in node.keywords], f"{name} zip(strict=)")

    # ---------- 行为：路径和 kiro-cli 位置 ----------
    def test_paths(self):
        for name, mod in self.each("kiro_data_dir"):
            join = JOIN[name]
            if name == "os_mac":
                want = join("/h", "Library", "Application Support", "kiro-cli")
                self.assertEqual(mod.kiro_data_dir(env={}, home="/h"), want)
            elif name == "os_linux":
                default = join("/h", ".local", "share", "kiro-cli")
                self.assertEqual(mod.kiro_data_dir(env={}, home="/h"), default)
                self.assertEqual(mod.kiro_data_dir(env={"XDG_DATA_HOME": "/x"}, home="/h"),
                                 "/x/kiro-cli")
                for bad in ("", "relative/dir"):   # 空的和相对路径都不认
                    self.assertEqual(mod.kiro_data_dir(env={"XDG_DATA_HOME": bad}, home="/h"),
                                     default)
            else:
                home = "C:\\Users\\u"
                self.assertEqual(mod.kiro_data_dir(env={"LOCALAPPDATA": "D:\\L"}, home=home),
                                 "D:\\L\\kiro-cli")
                self.assertEqual(mod.kiro_data_dir(env={}, home=home),
                                 "C:\\Users\\u\\AppData\\Local\\kiro-cli")
            data = mod.kiro_data_dir(env={}, home="/h" if name != "os_windows" else "C:\\Users\\u")
            db = mod.kiro_db_path(env={}, home="/h" if name != "os_windows" else "C:\\Users\\u")
            self.assertEqual(db, join(data, "data.sqlite3"))

    def test_find_kiro_cli(self):
        for name, mod in self.each("find_kiro_cli"):
            join = JOIN[name]
            if name == "os_windows":
                home, env = "C:\\Users\\u", {"LOCALAPPDATA": "D:\\L"}
                cands = ["D:\\L\\Kiro-Cli\\kiro-cli.exe", "C:\\Program Files\\Kiro-Cli\\kiro-cli.exe"]
            else:
                home, env = "/h", {}
                cands = [join(home, ".local", "bin", "kiro-cli"), "/usr/local/bin/kiro-cli"]
                if name == "os_mac":
                    cands.append("/opt/homebrew/bin/kiro-cli")
            seen = []

            def which(n):
                seen.append(n)
                return "/w/kiro-cli"

            got = mod.find_kiro_cli(env=env, home=home, which=which, isfile=lambda p: False)
            self.assertEqual((got, seen), ("/w/kiro-cli", ["kiro-cli"]), name)
            none = lambda n: None   # noqa: E731
            for want in cands:
                got = mod.find_kiro_cli(env=env, home=home, which=none,
                                        isfile=lambda p, want=want: p == want)
                self.assertEqual(got, want, f"{name} 候选 {want}")
            for i in range(len(cands)):    # 第 i 个以及后面的都存在时，第 i 个先赢
                got = mod.find_kiro_cli(env=env, home=home, which=none,
                                        isfile=lambda p, i=i: p in cands[i:])
                self.assertEqual(got, cands[i], f"{name} 第 {i} 个候选先赢")
            self.assertIsNone(mod.find_kiro_cli(env=env, home=home, which=none,
                                                isfile=lambda p: False), name)

    def test_staged_env_and_db(self):
        for name, mod in self.each("staged_env"):
            base = {"PATH": "p", "HOME": "/real", "KEEP": "1"}
            if name == "os_windows":
                s = "C:\\s"
                base.update(USERPROFILE="C:\\real", LOCALAPPDATA="C:\\real\\L", APPDATA="C:\\real\\R")
                want = {"HOME": s, "USERPROFILE": s, "LOCALAPPDATA": s + "\\AppData\\Local",
                        "APPDATA": s + "\\AppData\\Roaming"}
                db = s + "\\AppData\\Local\\kiro-cli\\data.sqlite3"
            elif name == "os_linux":
                s = "/s"
                base["XDG_DATA_HOME"] = "/real/x"
                want = {"HOME": s, "XDG_DATA_HOME": "/s/.local/share"}
                db = "/s/.local/share/kiro-cli/data.sqlite3"
            else:
                s = "/s"
                want = {"HOME": s}
                db = "/s/Library/Application Support/kiro-cli/data.sqlite3"
            before = dict(base)
            got = mod.staged_env(s, env=base)
            self.assertEqual(base, before, f"{name} 不许改传进来的 env")
            self.assertEqual({k: got[k] for k in want}, want, name)
            self.assertEqual((got["PATH"], got["KEEP"]), ("p", "1"), f"{name} 其余的键照旧")
            self.assertEqual(mod.staged_db_path(s), db, name)

    # ---------- 行为：钥匙和令牌 ----------
    def test_login_secret_read_and_legacy_copy(self):
        key = "kirocli:odic:token"
        raw = b'{"t":1} \n'
        for name, mod in self.each("login_secret_read"):
            if name == "os_mac":
                ok = mod.login_secret_read(key, runner=lambda a, t: Res(0, raw))
                self.assertEqual(ok, (raw, mod.OK))
                self.assertEqual(mod.login_secret_read(key, runner=lambda a, t: Res(44)),
                                 (b"", mod.NOT_FOUND))
                self.assertEqual(mod.login_secret_read(key, runner=lambda a, t: Res(36)),
                                 (b"", mod.UNAVAILABLE))
                # Mac 给了库里的行也以库为准，不起 security 进程
                self.assertEqual(mod.login_secret_read(key, kv_rows=[(key, raw.hex())], runner=never),
                                 (raw, mod.OK))
                self.assertEqual(mod.login_secret_read(key, kv_rows=[("other", "00")], runner=never),
                                 (b"", mod.NOT_FOUND))
                self.assertEqual(mod.login_secret_read(key, kv_rows=[], runner=lambda a, t: Res(0, raw)),
                                 (raw, mod.OK))
                continue
            rows = [("other", "00"), (key, raw.hex().upper())]
            self.assertEqual(mod.login_secret_read(key, kv_rows=rows, runner=never),
                             (raw, mod.OK), f"{name} 令牌字节不 strip")
            self.assertEqual(mod.login_secret_read(key, kv_rows=[("other", "00")], runner=never),
                             (b"", mod.NOT_FOUND))
            self.assertEqual(mod.login_secret_read(key, kv_rows=[(key, "xyz")], runner=never),
                             (b"", mod.NOT_FOUND), f"{name} 坏十六进制当没有")
            self.assertEqual(mod.login_secret_read(key, kv_rows=None, runner=never),
                             (b"", mod.NOT_FOUND))
            self.assertEqual(mod.legacy_copy_write(key, raw, runner=never), mod.OK,
                             f"{name} 旧副本直接返回成功，不起进程")

    def test_backup_key_states(self):
        text = ("a1" * 32)
        for name, mod in self.each("backup_key_read"):
            if name == "os_mac":
                out = (text.encode() + b"\n")
                self.assertEqual(mod.backup_key_read(runner=lambda a, t: Res(0, out)),
                                 (text, mod.OK, 0))
                self.assertEqual(mod.backup_key_read(runner=lambda a, t: Res(44)),
                                 (None, mod.NOT_FOUND, 44))
                self.assertEqual(mod.backup_key_read(runner=lambda a, t: Res(36)),
                                 (None, mod.UNAVAILABLE, 36))
                self.assertEqual(mod.backup_key_read(runner=lambda a, t: Res(0, b"\n")),
                                 (None, mod.UNAVAILABLE, 0))
                self.assertEqual(mod.backup_key_write(text, runner=lambda a, t: Res(0)),
                                 (mod.OK, 0))
                self.assertEqual(mod.backup_key_write(text, runner=lambda a, t: Res(45)),
                                 (mod.EXISTS, 45))
                self.assertEqual(mod.backup_key_write(text, runner=lambda a, t: Res(1)),
                                 (mod.UNAVAILABLE, 1))
                continue
            private = PRIVATE[name]
            for exc, want_status in ((ImportError("x"), "NO_KEYRING"), (ConnectionError("x"), "NO_KEYRING"),
                                     (RuntimeError("x"), "UNAVAILABLE")):
                with tempfile.TemporaryDirectory(prefix="sk-os-") as home:
                    patches = [mock.patch.object(mod, f, side_effect=exc) for f in private]
                    for p in patches:
                        p.start()
                    try:
                        got = mod.backup_key_read(runner=raising(RuntimeError("x")), env={}, home=home)
                        wrote = mod.backup_key_write(text, runner=raising(RuntimeError("x")), env={},
                                                     home=home)
                    finally:
                        for p in patches:
                            p.stop()
                self.assertEqual(len(got), 3)
                self.assertIn(got[1], (mod.OK, mod.NOT_FOUND, mod.UNAVAILABLE, mod.NO_KEYRING,
                                       mod.UNSUPPORTED), name)
                self.assertIn(wrote[0], (mod.OK, mod.EXISTS, mod.UNAVAILABLE, mod.NO_KEYRING,
                                         mod.UNSUPPORTED), name)
                if name == "os_linux":      # 没有钥匙环：只返回 NO_KEYRING，写绝不许返回 OK
                    self.assertEqual(got[1], getattr(mod, want_status))
                    self.assertEqual(wrote[0], getattr(mod, want_status))
                    self.assertNotEqual(wrote[0], mod.OK)

    # ---------- 行为：进程、通知、浏览器 ----------
    def test_list_processes(self):
        for name, mod in self.each("list_processes"):
            self.assertEqual(mod.list_processes(runner=raising(RuntimeError("x"))),
                             (mod.FAILED, [], None), name)
            self.assertEqual(
                mod.list_processes(runner=raising(subprocess.TimeoutExpired("x", 1))),
                (mod.TIMEOUT, [], None), name)
            if name in ("os_mac", "os_linux"):        # 两个都是 pgrep：0 有、1 没有、别的算看不到
                self.assertEqual(mod.list_processes(runner=lambda a, t: Res(1)),
                                 (mod.OK, [], None), name)
                self.assertEqual(mod.list_processes(runner=lambda a, t: Res(2)),
                                 (mod.EXIT_CODE, [], 2), name)
            if name == "os_linux":
                out = b"123 /usr/bin/kiro-cli chat\n456 /opt/x/kiro-cli-chat acp --a\n"
                self.assertEqual(mod.list_processes(runner=lambda a, t: Res(0, out)),
                                 (mod.OK, [(123, "kiro-cli", ["chat"]),
                                           (456, "kiro-cli-chat", ["acp", "--a"])], None))

    def test_notify_and_browser_never_raise(self):
        for name, mod in self.each("notify_send"):
            got = mod.notify_send("t", "x", runner=raising(RuntimeError("x")), env={},
                                  which=lambda n: "/bin/" + n)
            self.assertIn(got, (mod.FAILED, mod.NO_TOOL, mod.TIMEOUT), name)
            if name != "os_mac":
                self.assertEqual(mod.notify_send("t", "x", runner=never, env={},
                                                 which=lambda n: None), mod.NO_TOOL, name)
        for name, mod in self.each("open_private_window"):
            got = mod.open_private_window("https://example.com/", runner=raising(RuntimeError("x")),
                                          env={}, which=lambda n: "/bin/" + n,
                                          isfile=lambda p: True)
            self.assertEqual(len(got), 2)
            self.assertNotEqual(got[0], mod.OK, name)
            self.assertEqual(got[1], "", name)
            if name != "os_mac":
                self.assertEqual(mod.open_private_window("https://example.com/", runner=never,
                                                         env={}, which=lambda n: None,
                                                         isfile=lambda p: False),
                                 (mod.NO_TOOL, ""), name)
            self.assertIn(mod.close_private_window("", runner=raising(RuntimeError("x"))),
                          (mod.OK, mod.FAILED, mod.NO_TOOL, mod.UNSUPPORTED), name)

    # ---------- 行为：文件 ----------
    def test_replace_file_retries(self):
        for name, mod in self.each("replace_file"):
            real = os.replace
            with tempfile.TemporaryDirectory(prefix="sk-os-") as d:
                src, dst = os.path.join(d, "a"), os.path.join(d, "b")

                def prepare():
                    with open(src, "w") as f:
                        f.write("new")
                    with open(dst, "w") as f:
                        f.write("old")

                def failing(times):
                    left = [times]

                    def fake(a, b):
                        if left[0] > 0:
                            left[0] -= 1
                            raise PermissionError("busy")
                        return real(a, b)
                    return fake

                prepare()
                naps = []
                with mock.patch.object(mod.os, "replace", failing(0)):
                    mod.replace_file(src, dst, sleep=naps.append)
                with open(dst) as f:
                    self.assertEqual(f.read(), "new", name)
                self.assertEqual(naps, [], name)
                if name == "os_windows":                  # 最多试 5 次，次与次之间睡一下
                    prepare()
                    naps = []
                    with mock.patch.object(mod.os, "replace", failing(4)):
                        mod.replace_file(src, dst, sleep=naps.append)
                    self.assertEqual(len(naps), 4)
                    self.assertTrue(all(0 < n <= 1 for n in naps))
                    prepare()
                    naps = []
                    with mock.patch.object(mod.os, "replace", failing(5)):
                        with self.assertRaises(PermissionError):
                            mod.replace_file(src, dst, sleep=naps.append)
                    self.assertEqual(len(naps), 4)
                else:                                     # 别的系统只试 1 次
                    prepare()
                    naps = []
                    with mock.patch.object(mod.os, "replace", failing(1)):
                        with self.assertRaises(PermissionError):
                            mod.replace_file(src, dst, sleep=naps.append)
                    self.assertEqual(naps, [], name)

    def test_chmod_private_and_mode_check(self):
        for name, mod in self.each("chmod_private"):
            self.assertEqual(mod.mode_check_applies(), name != "os_windows", name)
            self.assertEqual(mod.profile_select_mode(),
                             mod.PICK_PTY if name == "os_mac" else mod.PICK_STATE, name)
            with tempfile.TemporaryDirectory(prefix="sk-os-") as d:
                path = os.path.join(d, "f")
                with open(path, "w") as f:
                    f.write("x")
                mod.chmod_private(path, 0o600)
                if name != "os_windows" and os.name != "nt":
                    self.assertEqual(os.stat(path).st_mode & 0o777, 0o600, name)
                mod.chmod_private(os.path.join(d, "missing"), 0o600)   # 不存在也不抛


if __name__ == "__main__":
    unittest.main()
