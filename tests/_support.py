"""测试公用件：import 路径、假进程、假钥匙串、临时数据库。

所有测试都不碰真钥匙串、真 data.sqlite3、真网关。
"""
from __future__ import annotations

import atexit
import functools
import hashlib
import hmac
import http.client
import importlib
import io
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BACKEND = os.path.join(ROOT, "backend")
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

# —— 进程级 HOME 改向（必须在 import 任何后台模块之前）——
# pool_state.ROOT、settings.ROOT、update_check.ROOT、server.HOME、server.STORE、
# private_browser.HOME、usage.HOME 都在 import 时用 os.path.expanduser 定死。
# 只靠 TempCase 的守门管不住直接继承 unittest.TestCase 的 63 个类，所以把整个
# 测试进程的 HOME 指到一个进程专用临时目录：import 时定死的路径全落在那里，
# 就算漏传 root 也不会写进真的 ~/.shiftkey。进程退出时删掉。
ORIGINAL_HOME = os.path.expanduser("~")
PROCESS_TMP_HOME = tempfile.mkdtemp(prefix="shiftkey-test-home-")
os.environ["HOME"] = PROCESS_TMP_HOME
if sys.platform == "win32":
    # Windows 的 ntpath.expanduser("~") 只认 USERPROFILE，不认测试里改的 HOME；
    # 让测试进程里 HOME 优先，所有临时目录守门和测试里的 HOME 改向才一致。
    import ntpath
    _REAL_EXPANDUSER = ntpath.expanduser

    def _expanduser(path):
        text = os.fspath(path)
        home = os.environ.get("HOME")
        if home and (text == "~" or text.startswith("~/") or text.startswith("~\\")):
            return home if text == "~" else os.path.join(home, text[2:])
        return _REAL_EXPANDUSER(path)

    ntpath.expanduser = _expanduser
    # 测试只许用假 CLI 和临时目录：把 PATH 收到临时目录和真的 sqlite3 命令所在目录，
    # 既碰不到这台电脑上的真 kiro-cli，也不会因为 PATH 里有慢目录拖慢导入。
    _path_dirs = [PROCESS_TMP_HOME]
    for _tool in ("sqlite3", "node", "git"):
        _found = shutil.which(_tool)
        if _found:
            _dir = os.path.dirname(_found)
            if _dir not in _path_dirs:
                _path_dirs.append(_dir)
    os.environ["PATH"] = os.pathsep.join(_path_dirs)
    # 测试在后台/无终端里跑：stdin 不能是终端，免得交互确认卡在 input()。
    try:
        if sys.stdin is not None and sys.stdin.isatty():
            sys.stdin = io.StringIO("")
    except Exception:
        pass
atexit.register(shutil.rmtree, PROCESS_TMP_HOME, True)

import account_store  # noqa: E402
import backup_crypto  # noqa: E402
import pool_state  # noqa: E402
import process_check  # noqa: E402
import settings  # noqa: E402
import update_check  # noqa: E402
import keychain  # noqa: E402
import _proxy_auth_stub  # noqa: E402
_proxy_auth_stub.install()
import proxy_guard  # noqa: E402
import server  # noqa: E402


FORBIDDEN_NOTIFY_CALLS = []
FORBIDDEN_SECURITY_CALLS = []
FORBIDDEN_PROCESS_CALLS = []
FORBIDDEN_OS_CALLS = []

# —— 每一笔违禁调用是哪个测试、哪个线程记的 ——
# 后台线程可能在测试结束以后才记到。线程在 start 的时候就把当时在跑的测试记在
# 线程自己身上，守门记一笔时连测试一起记；收尾时按测试归类，不串到下一个测试头上。
_ACTIVE_TEST = None
_THREADS_BY_TEST = {}
_OWNERS = {"notify": [], "security": [], "process": [], "os": []}

_original_thread_start = threading.Thread.start


def _all_thread_start(self, *args, **kwargs):
    """记下起这个线程时正在跑哪个测试，再照常 start。

    线程里再起的线程算在起外层线程的那个测试头上：外层线程身上有 _sk_owner 就用它，
    没有才用现在正在跑的测试。"""
    self._sk_owner = _owner_test()
    if self._sk_owner is not None:
        _THREADS_BY_TEST.setdefault(self._sk_owner, []).append(self)
    return _original_thread_start(self, *args, **kwargs)


threading.Thread.start = _all_thread_start


def _owner_test():
    """这笔违禁调用算在哪个测试头上：线程启动时记下的那个，没有就是现在跑的。"""
    return getattr(threading.current_thread(), "_sk_owner", None) or _ACTIVE_TEST


def _record(kind, text):
    """记一笔违禁调用，连同一个测试一起记。"""
    _OWNERS[kind].append(_owner_test())


def _take(kind):
    """取走这一类的新记录，返回 [(文字, 测试)]，并清空。"""
    calls = {"notify": FORBIDDEN_NOTIFY_CALLS, "security": FORBIDDEN_SECURITY_CALLS,
             "process": FORBIDDEN_PROCESS_CALLS, "os": FORBIDDEN_OS_CALLS}[kind]
    owners = _OWNERS[kind]
    if len(owners) < len(calls):
        owners.extend([None] * (len(calls) - len(owners)))
    pairs = list(zip(calls[:len(calls)], owners[:len(calls)]))
    del calls[:]
    del owners[:]
    return pairs


def _forbidden_notify(text):
    """真的系统通知在测试里一次都不许弹：记一笔再抛错，临时线程吞掉异常也能查到。"""
    FORBIDDEN_NOTIFY_CALLS.append(str(text)[:100])
    _record("notify", str(text)[:100])
    raise AssertionError("测试里调到了真的系统通知（osascript）：" + str(text)[:100])


# 模块级替换：PoolState 在构造时才取 pool_state.notify，所以这里换掉就生效。
# 之前 notifier=notify 是默认参数，定义时就绑死了，只换模块里的名字挡不住。
_REAL_POOL_NOTIFY = pool_state.notify
pool_state.notify = _forbidden_notify

# 测试里不连真的 Kiro Crew 网关：清掉网关地址后，默认的推送会立刻失败，
# 通知照常走假 notifier。要测推送的用例自己传 env 和假 opener。
for _name in ("KIROCREW_GATEWAY_ORIGIN", "KIROCREW_GATEWAY_ORIGIN_PROOF"):
    os.environ.pop(_name, None)


# —— 进程级钥匙串守门（TempCase 之外的 63 个类也要管住）——

# a) SECURITY 指到进程临时 HOME 里一个不存在的路径：就算有代码绕开 _run 直接
#    起 subprocess，也跑不到真的 /usr/bin/security。没有测试改过这个值。
keychain.SECURITY = os.path.join(PROCESS_TMP_HOME, "no-such-security")


# b) 真的起 security 由下面的系统模块守门管（keychain 现在只是转给 os_mac）：没传
#    runner 就记一笔 `os_mac: security` 再抛错。read_secret / write_secret 会吞掉这个
#    异常，没关系——TestCase.run 的包装会在测试收尾时查到这笔记录，把那个测试记成失败。


# c) 真的起 pgrep 由系统模块守门管（process_check 现在只是转给 os_mac）：没传 runner
#    就记一笔 `os_mac: pgrep` 再抛错。scan() 会把这个异常当成看不到，所以照 keychain
#    的办法由 TestCase.run 收尾时查记录。


# d) 系统模块（os_mac、以后的 os_linux / os_windows）的守门：会起进程的 _run、_spawn
#    换成「没给 runner 就记一笔再抛错」，备份钥匙用的三个私有函数一律记一笔再抛错。
#    原函数先存进 _REAL_OS_HELPERS，C、D 的测试要靠它核对真函数体。
#    记录只留模块名和程序名：参数里可能有令牌，一个都不落进日志。
_REAL_OS_HELPERS = {}


def _os_program_name(argv):
    """argv 里的程序名（最后一段），其余参数一个都不进记录。"""
    try:
        first = str(argv[0]) if argv else ""
    except (TypeError, IndexError, KeyError):
        first = ""
    return first.replace("\\", "/").rsplit("/", 1)[-1]


def _os_runner_of(args, kwargs):
    """这次调用传的 runner：位置参数第二个，或者关键字 runner。"""
    if "runner" in kwargs:
        return kwargs["runner"]
    return args[1] if len(args) > 1 else None


def _make_os_process_guard(name, func_name, real):
    """守门版 _run / _spawn：runner 给了就原样转给真函数，没给就记一笔再抛错。"""
    @functools.wraps(real)      # inspect.signature 跟到原函数，一致性测试要用
    def guarded(*args, **kwargs):
        if _os_runner_of(args, kwargs) is not None:
            return real(*args, **kwargs)
        argv = args[0] if args else kwargs.get("args") or ()
        summary = name + ": " + _os_program_name(argv)
        FORBIDDEN_OS_CALLS.append(summary)
        _record("os", summary)
        raise AssertionError("测试里调到了" + _KIND_TEXT["os"] + "：" + summary)
    guarded.__name__ = func_name
    return guarded


def _make_os_private_guard(name, func_name, real):
    """守门版私有函数：一律记一笔（只有模块名和函数名）再抛错。"""
    @functools.wraps(real)
    def guarded(*args, **kwargs):
        summary = name + ": " + func_name
        FORBIDDEN_OS_CALLS.append(summary)
        _record("os", summary)
        raise AssertionError("测试里调到了" + _KIND_TEXT["os"] + "：" + summary)
    guarded.__name__ = func_name
    return guarded


def guard_os_module(mod, name):
    """把一个系统模块里会起进程的函数换成守门版，原函数存进 _REAL_OS_HELPERS。

    只换模块里真的有那几个函数；测试也可以拿一个假模块直接调它。
    """
    for func_name in ("_run", "_spawn"):
        real = getattr(mod, func_name, None)
        if real is None:
            continue
        _REAL_OS_HELPERS[(name, func_name)] = real
        setattr(mod, func_name, _make_os_process_guard(name, func_name, real))
    for func_name in ("_secret_service", "_dpapi_protect", "_dpapi_unprotect"):
        real = getattr(mod, func_name, None)
        if real is None:
            continue
        _REAL_OS_HELPERS[(name, func_name)] = real
        setattr(mod, func_name, _make_os_private_guard(name, func_name, real))


# 文件真的存在的系统模块才上守门：这一段只有 os_mac。server 早就 import 过它们，
# 这里换的是同一个模块对象上的函数，所以 server 里拿到的也已经换成守门版了。
for _os_name in ("os_mac", "os_linux", "os_windows"):
    if os.path.isfile(os.path.join(BACKEND, _os_name + ".py")):
        guard_os_module(importlib.import_module(_os_name), _os_name)


# 这套测试的假现场（假钥匙串、假 security）是 Mac 的形状。不在 Mac 上跑时，
# 把 os_select.load() 不带参数时选的系统钉成 darwin（os_mac），测试才和 Mac 上走同一条路；不然 Linux 上
# 后台会去碰真的钥匙环（_secret_service）。test_os_linux_* 等直接 import 系统模块的
# 测试不受影响，自己 patch os_select.current 的测试照旧。
if sys.platform != "darwin":
    import os_select
    _real_load = os_select.load
    os_select.load = lambda platform=None: _real_load("darwin" if platform is None else platform)


# —— unittest.TestCase.run 的包装 ——
# 原来只有 TempCase.tearDown 做这笔兜底检查；现在挂在 run 上，不管测试类继承
# 的是 TempCase 还是 unittest.TestCase、异常有没有被吞、是不是发生在后台线程，
# 收尾时都能查到 FORBIDDEN_* 的新增并把它记成那个测试的失败。
_original_test_case_run = unittest.TestCase.run


_KIND_TEXT = {"notify": "真的系统通知（osascript）",
              "security": "真的 /usr/bin/security",
              "process": "真的 /usr/bin/pgrep",
              "os": "真的系统模块起进程（os_mac 等）"}
_JOIN_BUDGET = 3.0
# 整次测试收尾时，等上一个测试没等到的线程，最多等这么久（不和 _JOIN_BUDGET 共用）
_LATE_CHECK_BUDGET = 10.0
_PENDING_THREADS = []


class _WholeRunCheck(unittest.TestCase):
    """整次测试收尾检查用的占位测试：晚到的记录挂在它身上报出来。"""

    def runTest(self):
        pass

    def __str__(self):
        return "整次收尾检查（late guard records）"


def _join_started_threads(test):
    """等这个测试起过的线程收尾，最多等几秒；等不到的先记下来，整次收尾再等。"""
    threads = _THREADS_BY_TEST.pop(test, [])
    deadline = time.monotonic() + _JOIN_BUDGET
    for thread in threads:
        if thread is threading.current_thread() or not thread.is_alive():
            continue
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        thread.join(remaining)
        if thread.is_alive():
            _PENDING_THREADS.append(thread)


def _guarded_test_case_run(self, result=None):
    """每个测试跑完，先等它起的线程收尾，再查 FORBIDDEN_*。

    违禁调用算在起那个线程的测试头上：本测试记的就记失败；更早的测试结束以后才
    记到的，也记一笔失败，不能悄悄丢掉。"""
    global _ACTIVE_TEST
    if result is None:
        result = unittest.TestResult()
    previous = _ACTIVE_TEST
    _ACTIVE_TEST = self
    try:
        _original_test_case_run(self, result)
    finally:
        _ACTIVE_TEST = previous
        _join_started_threads(self)
        mine, others = [], []
        for kind in ("notify", "security", "process", "os"):
            for text, owner in _take(kind):
                if owner is None or owner is self:
                    mine.append((kind, text))
                else:
                    others.append((kind, text, owner))
        if mine or others:
            parts = []
            for kind in ("notify", "security", "process", "os"):
                picked = [text for k, text in mine if k == kind]
                if picked:
                    parts.append("测试调到了" + _KIND_TEXT[kind]
                                 + "，即使异常被后台线程吞掉也算失败：" + "；".join(picked))
            for kind, text, owner in others:
                parts.append("后台线程在 " + str(owner) + " 结束以后才记到" + _KIND_TEXT[kind]
                             + "，不能算到别的测试头上：" + text)
            result.addError(self, (AssertionError, AssertionError("；".join(parts)), None))


unittest.TestCase.run = _guarded_test_case_run

_original_stop_test_run = unittest.TestResult.stopTestRun


def _late_records_text(leftovers):
    """把整次收尾时还剩下的记录拼成报错文字，写明是哪个测试起的线程。"""
    parts = []
    for kind, text, owner in leftovers:
        parts.append("后台线程在 " + str(owner) + " 结束以后才记到" + _KIND_TEXT[kind]
                     + "，不能算到别的测试头上：" + text)
    return "；".join(parts)


def _guarded_stop_test_run(self):
    """整次测试收尾：先等上个测试没等到的线程（最多 _LATE_CHECK_BUDGET），再取走
    剩下的记录；有就记一笔失败，让整次测试以失败结束，不能悄悄丢掉。"""
    deadline = time.monotonic() + _LATE_CHECK_BUDGET
    for thread in list(_PENDING_THREADS):
        if thread is threading.current_thread() or not thread.is_alive():
            continue
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        thread.join(remaining)
    _PENDING_THREADS.clear()
    leftovers = []
    for kind in ("notify", "security", "process", "os"):
        leftovers.extend((kind, text, owner) for text, owner in _take(kind))
    if leftovers:
        holder = _WholeRunCheck()
        message = _late_records_text(leftovers)
        self.addError(holder, (AssertionError, AssertionError(message), None))
    return _original_stop_test_run(self)


unittest.TestResult.stopTestRun = _guarded_stop_test_run

WHOAMI = (
    '{"accountType":"IamIdentityCenter",'
    '"startUrl":"https://d-1234567890.awsapps.com/start/",'
    '"region":"us-east-1","email":"test.user@example.com"}\n'
    "\n"
    "Profile:\n"
    "KiroProfile-eu-central-1\n"
    "arn:aws:codewhisperer:eu-central-1:123456789012:profile/ABCDEF123456\n"
)

AUTH_KV_ROWS = [
    ("kirocli:odic:token", "TOKEN-IN-DB"),
    ("kirocli:odic:device-registration", "DEVREG-IN-DB"),
    ("kirocli:auth:last-forced-refresh-at", "1700000000"),
]

STATE_ROWS = [
    # 真实 kiro-cli 把登录区域存成 JSON 字符串：值是带双引号的 "us-east-1"。
    ("auth.idc.region", '"us-east-1"'),
    ("auth.idc.start-url", "https://d-1234567890.awsapps.com/start/"),
    ("api.codewhisperer.profile",
     "arn:aws:codewhisperer:eu-central-1:123456789012:profile/ABCDEF123456"),
    ("desktop.auth-watcher.logged-in", "true"),
]


class Proc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class FakeProc:
    """假的 Popen：输出固定文本，是否“还活着”由 alive 控制。"""

    def __init__(self, output="", alive=True):
        self.stdout = io.StringIO(output)
        self.alive = alive
        self.terminated = False
        self.killed = False

    def poll(self):
        if self.terminated or not self.alive:
            return 0
        return None

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True
        self.terminated = True

    def wait(self, timeout=None):
        return 0



class FakeKeychain:
    """假的 `security`：read 返回原样字节（不 strip），write 记录十六进制。

    ShiftKey 备份钥匙（shiftkey-backup-key）单独管：默认「暂时读不到」
    （backup_key_fail=52），备份照旧写明文；备份加密的测试把它设成 None
    （走生成流程）或一段十六进制（钥匙已经在钥匙串里）。
    """

    def __init__(self, initial=None):
        self.items = dict(initial or {})
        self.writes = []
        self.fail_write = False
        self.backup_key = None        # shiftkey-backup-key 的十六进制
        self.backup_key_fail = 52     # 非 0 = find 一直用这个退出码失败

    def __call__(self, args, timeout=20):
        if "find-generic-password" in args:
            svc = args[args.index("-s") + 1]
            if svc == backup_crypto.KEY_SERVICE:
                if self.backup_key_fail:
                    return Proc(self.backup_key_fail, b"")
                if self.backup_key:
                    return Proc(0, self.backup_key.encode("utf-8"))
                return Proc(backup_crypto.NOT_FOUND, b"")
            if svc in self.items:
                return Proc(0, self.items[svc])
            return Proc(44, b"")
        if "add-generic-password" in args:
            if self.fail_write:
                return Proc(1, b"")
            assert "-a" in args, "写钥匙串必须带 -a"
            svc = args[args.index("-s") + 1]
            if svc == backup_crypto.KEY_SERVICE:
                hexval = args[args.index("-w") + 1]
                self.writes.append((svc, hexval))
                self.backup_key = hexval
                return Proc(0, b"")
            hexval = args[args.index("-X") + 1]
            self.writes.append((svc, hexval))
            self.items[svc] = bytes.fromhex(hexval)
            return Proc(0, b"")
        return Proc(1, b"")


def fake_cli(output=WHOAMI, returncode=0):
    calls = []

    def runner(args, inp=None):
        calls.append(list(args))
        return Proc(returncode, output)

    runner.calls = calls
    return runner


def _sql_exec(path, sql):
    """在当前进程里用标准库 sqlite3 跑 SQL（不依赖系统的 sqlite3 命令）。"""
    import sqlite3
    conn = sqlite3.connect(path)
    try:
        conn.executescript(sql)
        conn.commit()
    finally:
        conn.close()


def _sql_rows(path, sql):
    """在当前进程里用标准库 sqlite3 读行。"""
    import sqlite3
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def set_token(db, text):
    """把数据库里登录令牌那一行改成 text（和真 kiro-cli 一样存文字）。"""
    value = str(text).replace("'", "''")
    sql = ("INSERT INTO auth_kv(key, value) VALUES('" + keychain.SERVICE_TOKEN + "', '" + value
           + "') ON CONFLICT(key) DO UPDATE SET value=excluded.value;")
    _sql_exec(db, sql)


def cli_from_db(db, mapping, default=None):
    """假的 kiro-cli：whoami 按数据库里现在那一行登录令牌回，换了号就跟过去。

    mapping 是 {令牌原文: whoami 输出}；认不出来的令牌回 default（不给就用 WHOAMI）。
    """
    calls = []

    def runner(args, inp=None):
        calls.append(list(args))
        names = [str(a) for a in (args or [])]
        if "whoami" not in names[:2]:      # args[0] 是 kiro-cli 的路径
            return Proc(0, "")
        try:
            token = bytes.fromhex(read_kv(db).get(keychain.SERVICE_TOKEN, "")).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            token = ""
        return Proc(0, mapping.get(token, default if default is not None else WHOAMI))

    runner.calls = calls
    return runner


def save_backup(store, db, name, token, text):
    """用指定的登录令牌存一份备份，存完把数据库里的登录还回原样。

    备份里的 auth_kv 就带着这个令牌；配上 cli_from_db，切过去以后 whoami 就回这个账号。
    """
    before = read_kv(db).get(keychain.SERVICE_TOKEN, "")
    set_token(db, token)
    try:
        return store.save_account(name, text)
    finally:
        set_token(db, bytes.fromhex(before).decode("utf-8", "replace"))


def make_db(path, auth_rows=None, state_rows=None):
    """建一个最小可用的 data.sqlite3（只有 auth_kv 与 state）。"""
    stmts = [
        "CREATE TABLE auth_kv (key TEXT PRIMARY KEY, value TEXT);",
        "CREATE TABLE state (key TEXT PRIMARY KEY, value BLOB);",
    ]
    for k, v in (AUTH_KV_ROWS if auth_rows is None else auth_rows):
        stmts.append(f"INSERT INTO auth_kv VALUES ('{k}', '{v}');")
    for k, v in (STATE_ROWS if state_rows is None else state_rows):
        stmts.append(f"INSERT INTO state VALUES ('{k}', '{v}');")
    _sql_exec(path, "\n".join(stmts))


def read_kv(path):
    rows = _sql_rows(path, "SELECT key, hex(value) FROM auth_kv ORDER BY key;")
    return {("" if k is None else str(k)): ("" if v is None else str(v)) for k, v in rows}


def read_state(path):
    rows = _sql_rows(path, "SELECT key, hex(value) FROM state ORDER BY key;")
    return {("" if k is None else str(k)): ("" if v is None else str(v)) for k, v in rows}


# 同一个账号的两个 Kiro 区域（假的 ARN）
EU_ARN = "arn:aws:codewhisperer:eu-central-1:123456789012:profile/ABCDEF123456"
US_ARN = "arn:aws:codewhisperer:us-east-1:123456789012:profile/USPROFILE01"
START_URL = "https://d-1234567890.awsapps.com/start/"


def whoami_text(email, arn="", start_url=START_URL):
    """造一段 whoami -f json 的输出。arn 为空就是「登上了、还没选 Kiro 区域」。"""
    head = json.dumps({"accountType": "IamIdentityCenter", "startUrl": start_url,
                       "region": "us-east-1", "email": email}, separators=(",", ":"))
    if not arn:
        return head + "\n"
    name = "KiroProfile-" + arn.split(":")[3]
    return f"{head}\n\nProfile:\n{name}\n{arn}\n"


def set_state_region(path, value):
    """改 state 表里的登录区域；真实 kiro-cli 存的是 JSON 字符串（带双引号）。"""
    sql = ("INSERT INTO state(key, value) VALUES('auth.idc.region', '"
           + str(value).replace("'", "''")
           + "') ON CONFLICT(key) DO UPDATE SET value=excluded.value;")
    _sql_exec(path, sql)


def set_profile(path, arn, name=""):
    """像 kiro-cli 3.x 那样在 state 表里记下选中的 Kiro 配置（JSON）。arn 为空就删掉那一行。"""
    if not arn:
        sql = "DELETE FROM state WHERE key='api.codewhisperer.profile';"
    else:
        value = json.dumps({"arn": arn, "profile_name": name or "KiroProfile-" + arn.split(":")[3],
                            "device_code_disabled": False}).replace("'", "''")
        sql = ("INSERT INTO state(key, value) VALUES('api.codewhisperer.profile', '" + value + "') "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value;")
    _sql_exec(path, sql)


class TempCase(unittest.TestCase):
    """每个用例一套独立的临时目录 + 临时数据库 + 假钥匙串 + 假 CLI。

    数据路径守门：settings / pool_state / update_check 的 ROOT 在导入时就指向真实的
    ~/.shiftkey，忘了传 root 的测试会把假数据写进真实目录（1.1.0 出过一次），所以
    这里统一指到临时目录，并把 HOME 也指过去。真的 /usr/bin/security 一次都不许跑：
    走 keychain 的代码必须显式传 runner（假钥匙串），漏传的当场抛错；后台线程吞掉
    异常时由 TestCase.run 的包装统一兜底（见模块级守门）。"""

    def setUp(self):
        FORBIDDEN_NOTIFY_CALLS.clear()
        FORBIDDEN_SECURITY_CALLS.clear()
        FORBIDDEN_PROCESS_CALLS.clear()
        FORBIDDEN_OS_CALLS.clear()
        self.tmp = tempfile.mkdtemp(prefix="shiftkey-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        # 备份加密的内存缓存跨测试会串味：每个用例前后都清一次
        backup_crypto.reset_cached_key()
        self.addCleanup(backup_crypto.reset_cached_key)
        self.root = os.path.join(self.tmp, "accounts")
        os.makedirs(self.root)
        self.db = os.path.join(self.tmp, "data.sqlite3")
        make_db(self.db)
        # 初始时钥匙串旧副本与库里 auth_kv 是同一登录（现行 kiro-cli 以库为准）
        self.kc = FakeKeychain({
            keychain.SERVICE_TOKEN: dict(AUTH_KV_ROWS)[keychain.SERVICE_TOKEN].encode(),
            keychain.SERVICE_DEVREG: dict(AUTH_KV_ROWS)[keychain.SERVICE_DEVREG].encode(),
        })
        self.cli = fake_cli()
        self.store = account_store.AccountStore(
            root=self.root, db_path=self.db, cli_path="/fake/kiro-cli",
            cli_runner=self.cli, keychain_runner=self.kc,
        )

        # 数据路径守门（每个测试都有，不只起 HTTP 服务的那部分）
        import pool_state
        for target, name, value in ((pool_state, "ROOT", self.tmp),
                                    (settings, "ROOT", self.tmp),
                                    (update_check, "ROOT", self.tmp)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        home = mock.patch.dict(os.environ, {"HOME": self.tmp})
        home.start()
        self.addCleanup(home.stop)
        # 钥匙串守门不再挂在这里：_support 模块级已把 keychain._run 换成守门版、
        # keychain.SECURITY 指到不存在的路径，对整个测试进程生效；
        # 记到的违禁调用由 TestCase.run 的包装统一收尾。


def sign(secret, method, target, body=b"", ts=None, nonce=None):
    """按网关的算法造一对 (X-KiroCrew-Proxy-V2, X-KiroCrew-Proxy-Nonce)。"""
    ts = str(int(time.time()) if ts is None else ts)
    nonce = nonce or secrets.token_hex(16)
    body_hash = hashlib.sha256(body or b"").hexdigest()
    message = f"v2:{ts}:{nonce}:{method}:{target}:{body_hash}"
    sig = hmac.new(secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{ts}:{sig}", nonce


class IdlePool:
    """测试用的账号池：不联网。点「刷新」只记一笔次数。"""

    def __init__(self):
        self.lock = threading.Lock()
        self.store = None
        self.pool_state = None
        self.started = 0

    def refresh_in_background(self):
        self.started += 1
        return True

    def read_current(self):
        return False, "测试里不读额度", None


class ServerCase(TempCase):
    """起一个真的回环 HTTP 服务，用真签名打进去；数据和钥匙串都是假的。"""

    SECRET = "unit-test-secret"

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(server, "STORE_OBJ", self.store)
        patcher.start()
        self.addCleanup(patcher.stop)
        # 数据路径和 HOME 的守门在 TempCase 里（每个测试都有）；这里只换账号池
        # 默认为不联网的假的，要测它的用例自己再换
        for target, name, value in ((server, "POOL_STATE", None),
                                    (server, "POOL", IdlePool())):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.pool = server.POOL

        env = mock.patch.dict(os.environ, {"KIROCREW_PROXY_SECRET": self.SECRET})
        env.start()
        self.addCleanup(env.stop)
        proxy_guard.reset_replays()

        self.srv = server.make_server(port=0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def request(self, method, path, body=b"", headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body=body or None, headers=headers or {})
            resp = conn.getresponse()
            return resp.status, resp.read()
        finally:
            conn.close()

    def signed(self, method, path, body=b"", **kw):
        sig, nonce = sign(self.SECRET, method, path, body, **kw)
        return {"X-KiroCrew-Proxy-V2": sig, "X-KiroCrew-Proxy-Nonce": nonce}

    def post(self, path, payload):
        body = json.dumps(payload).encode("utf-8")
        headers = self.signed("POST", path, body)
        headers["Content-Type"] = "application/json"
        status, raw = self.request("POST", path, body, headers)
        return status, json.loads(raw or b"{}")

