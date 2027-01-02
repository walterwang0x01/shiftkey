"""池模式关着时的命令输出探针：用固定的假账号和假额度跑一遍命令，把输出收成一份字典。

两种用法：
    python3 tests/_pool_off_probe.py --write-golden <文件>
        生成黄金文件 tests/fixtures/pool_off_golden.json。
        只在 5f15470（1.9.3，没有任何池代码）上跑；别的提交上跑会把「新行为」当成黄金。
    python3 tests/_pool_off_probe.py
        把这一次的结果打印成 JSON，给 test_pool_off_same_as_193.py 比对。

探针在单独的进程里跑：这样「没导入池模块、没发网络请求」只看这一轮，
不会被同一进程里别的测试导入的东西搅乱。数据、钥匙串、kiro-cli、额度全是假的。
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import socket
import sys
import tempfile
from unittest import mock

import _support
from _support import (EU_ARN, FakeKeychain, Proc, US_ARN, cli_from_db, fake_cli, make_db,
                      read_kv, save_backup, set_profile, set_token, whoami_text)

import account_store
import auto_switch
import backup_crypto
import cli
import export_import
import i18n
import keychain
import pool_state
import settings
import update_check

CURRENT = "test.user@example.com"
OTHER = "other@example.com"
PASS = "pw-for-test"
FIXED_CLOCK = 1000

# 池模块的名字：关着时一个都不许被导入
FORBIDDEN_MODULES = ("pool_agent", "pool_client", "pool_usage", "pool_guard", "pool_upgrade", "pool_build")
FORBIDDEN_PREFIXES = ("pool_cmd",)

NETWORK_CALLS = []


def _no_network(*args, **kwargs):
    NETWORK_CALLS.append("network")
    raise ConnectionError("探针里不许联网")


class FakeRefresh:
    """代替 PoolCredits：refresh_all 只记次数，不联网；读当前格的额度按现在登的账号给。"""

    def __init__(self, store, pool, result=()):
        self.store = store
        self.pool_state = pool
        self.result = result

    def refresh_all(self):
        return self.result

    def refresh_in_background(self):
        pass

    def read_current(self):
        email = (self.store.current_for_display().get("email") or "").strip()
        if email == OTHER:
            reading = {"used": 105, "limit": 100, "remaining": 0, "percentage": 105,
                       "overage": "enabled", "overage_used": 5}
        else:
            reading = {"used": 40, "limit": 100, "remaining": 60, "percentage": 40,
                       "overage": "disabled", "overage_used": 0}
        return True, "", reading


class Picker:
    """假的区域选择：只把库里的 Kiro 区域改掉。"""

    def __init__(self, db):
        self.db = db

    def list_profiles(self, cli_path):
        return True, "", [{"arn": US_ARN}, {"arn": EU_ARN}]

    def select_profile(self, cli_path, arn):
        set_profile(self.db, arn)
        return True, ""


class Env:
    """一套全新的假现场：两个账号 acct（美国 40%）和 other（欧洲 105% 超额），正在用 other。"""

    def __init__(self, stack):
        self.tmp = tempfile.mkdtemp(prefix="shiftkey-pooloff-")
        stack.callback(shutil.rmtree, self.tmp, True)
        backup_crypto.reset_cached_key()
        stack.callback(backup_crypto.reset_cached_key)
        root = os.path.join(self.tmp, "accounts")
        os.makedirs(root)
        self.db = os.path.join(self.tmp, "data.sqlite3")
        make_db(self.db)
        self.kc = FakeKeychain({keychain.SERVICE_TOKEN: b'{"token":"abc"}\n',
                                keychain.SERVICE_DEVREG: b'{"dev":"x"}\n'})
        self.store = account_store.AccountStore(
            root=root, db_path=self.db, cli_path="/fake/kiro-cli",
            cli_runner=fake_cli(), keychain_runner=self.kc)
        for target, name in ((pool_state, "ROOT"), (settings, "ROOT"), (update_check, "ROOT")):
            stack.enter_context(mock.patch.object(target, name, self.tmp))
        stack.enter_context(mock.patch.dict(os.environ, {"HOME": self.tmp}))
        # 命令行里的时间戳固定，输出才能逐字比对
        stack.enter_context(mock.patch.object(cli.time, "strftime", lambda fmt: "00:00:00"))
        self.who = {}
        set_profile(self.db, US_ARN)
        self._save("acct", "TOKEN-A", CURRENT, US_ARN)
        set_profile(self.db, EU_ARN)
        self._save("other", "TOKEN-B", OTHER, EU_ARN)
        set_token(self.db, "TOKEN-B")
        set_profile(self.db, EU_ARN)
        data = pool_state.load(self.tmp)
        data["profiles"][CURRENT] = [US_ARN]
        data["profiles"][OTHER] = [EU_ARN]
        data["readings"][pool_state.slot_key(CURRENT, US_ARN)] = {
            "used": 40, "limit": 100, "remaining": 60, "percentage": 40,
            "overage": "disabled", "overage_used": 0, "seen_at": 900}
        data["readings"][pool_state.slot_key(OTHER, EU_ARN)] = {
            "used": 105, "limit": 100, "remaining": 0, "percentage": 105,
            "overage": "enabled", "overage_used": 5, "seen_at": 900}
        pool_state.save(data, self.tmp)
        self.pool = pool_state.PoolState(
            self.store, "/fake/kiro-cli", Picker(self.db), root=self.tmp,
            clock=lambda: FIXED_CLOCK, today="2026-11-25", notifier=lambda text: None)
        self.credits = FakeRefresh(self.store, self.pool)
        for target, name, value in ((cli, "STORE", self.store), (cli, "POOL", self.pool),
                                    (cli, "CREDITS", self.credits), (cli, "AUTO", None),
                                    (cli, "_is_linux", lambda: True),
                                    (auto_switch, "terminal_busy", lambda: "")):
            stack.enter_context(mock.patch.object(target, name, value))

    def _save(self, name, token, email, arn):
        text = whoami_text(email, arn)
        save_backup(self.store, self.db, name, token, text)
        self.who[token] = text
        self.store.cli_runner = cli_from_db(self.db, self.who)

    def norm(self, text):
        return str(text).replace(self.tmp, "<TMP>").replace(_support.PROCESS_TMP_HOME, "<HOME>")

    def run(self, *argv, env=None):
        lines = []
        # sys.stdin 钉成空流：确认提示只在 tty 下打印，Windows 上 DEVNULL 也会报 isatty=True
        with mock.patch.dict(os.environ, env or {}), \
                mock.patch.object(sys, "stdin", io.StringIO("")):
            code = cli.run(list(argv), out=lines.append)
        return {"code": code, "lines": [self.norm(line) for line in lines]}

    def settings_now(self):
        return settings.load(self.tmp)

    def whoami(self):
        return (self.store.current_for_display().get("email") or "")


# —— 每一步：函数收一个 Env，返回能转成 JSON 的结果 ——

def step_list(env):
    return {"list": env.run("list"), "cached": env.run("list", "--cached")}


def step_status(env):
    first = env.run("status")
    return {"status": first, "cached": env.run("status", "--cached")}


def step_status_not_logged_in(env):
    env.store.cli_runner = lambda args, inp=None: Proc(0, "")
    return env.run("status")


def step_refresh(env):
    first = env.run("refresh")
    env.credits.result = None
    return {"refresh": first, "busy": env.run("refresh")}


def step_settings(env):
    return {"defaults_run": env.run("settings"), "saved": env.settings_now()}


def step_set(env):
    out = {}
    for argv in (("auto-switch", "on"), ("auto-switch", "off"), ("auto-switch", "maybe"),
                 ("threshold", "50"), ("threshold", "5"), ("threshold", "abc"),
                 ("amount", "10000"), ("amount", "0"), ("amount", "off"),
                 ("manual-gate", "on"), ("manual-gate", "off"), ("manual-gate", "x")):
        out["set " + " ".join(argv)] = {"run": env.run("set", *argv),
                                        "saved": env.settings_now()}
    out["settings_after"] = env.run("settings")
    return out


def step_use(env):
    out = {"use_acct": env.run("use", "acct"), "who": env.whoami()}
    out["use_missing"] = env.run("use", "nosuch")
    return out


def step_use_slot(env):
    out = {"already": env.run("use-slot", "other", EU_ARN),
           "switch": env.run("use-slot", "acct", US_ARN), "who": env.whoami()}
    out["outside"] = env.run("use-slot", "acct", EU_ARN.replace("ABCDEF123456", "NOPE"))
    return out


def step_use_gate(env):
    env.run("set", "manual-gate", "on")
    with mock.patch("pool_credits.PoolCredits.read_current",
                    return_value=(True, "", {"percentage": 40.5})):
        out = {"use": env.run("use", "acct"), "use_slot": env.run("use-slot", "acct", US_ARN)}
    with mock.patch("pool_credits.PoolCredits.read_current",
                    return_value=(True, "", {"percentage": 95})):
        out["use_at_line"] = env.run("use", "acct")
    out["who"] = env.whoami()
    return out


def step_rename(env):
    env.run("set", "manual-gate", "off")
    out = {}
    for argv in (("acct", "work"), ("work", "other"), ("nosuch", "x"), ("work", "../bad")):
        out["rename " + " ".join(argv)] = env.run("rename", *argv)
    out["names"] = env.store.names()
    out["saved"] = env.settings_now()
    return out


def step_forget(env):
    out = {"no_yes": env.run("forget", "acct"), "names_a": env.store.names()}
    out["yes"] = env.run("forget", "acct", "--yes")
    out["names_b"] = env.store.names()
    out["missing"] = env.run("forget", "nosuch", "--yes")
    out["bad"] = env.run("forget", "../x", "--yes")
    out["saved"] = env.settings_now()
    return out


def step_save(env):
    out = {"new": env.run("save", "mine"), "again": env.run("save", "mine"),
           "bad": env.run("save", "../x"), "names": env.store.names()}
    return out


def step_save_not_logged_in(env):
    env.store.cli_runner = lambda args, inp=None: Proc(0, "")
    return {"run": env.run("save", "other2"), "names": env.store.names()}


def _skex_shape(env, path):
    """.skex 的格式：魔数、头部（盐和一次性数只记长度）、权限；解开后的内容去掉导出时间。"""
    with open(path, "rb") as f:
        blob = f.read()
    magic = export_import.MAGIC
    header_len = int.from_bytes(blob[len(magic):len(magic) + 4], "big")
    header = json.loads(blob[len(magic) + 4:len(magic) + 4 + header_len])
    header["salt"] = len(header["salt"])
    header["nonce"] = len(header["nonce"])
    payload = json.loads(export_import.decrypt(blob, PASS))
    payload.pop("exported_at", None)
    return {"magic": magic.decode("ascii"), "header": header,
            "mode": oct(os.stat(path).st_mode & 0o777), "payload": payload}


def step_export_import(env):
    path = os.path.join(env.tmp, "out.skex")
    pw = {"SHIFTKEY_PASSPHRASE": PASS}
    out = {"export": env.run("export", path, "acct", env=pw), "shape": _skex_shape(env, path),
           "again": env.run("export", path, env=pw),
           "unknown": env.run("export", os.path.join(env.tmp, "x.skex"), "nobody", env=pw),
           "empty_pass": env.run("export", os.path.join(env.tmp, "y.skex"),
                                 env={"SHIFTKEY_PASSPHRASE": ""})}
    root = os.path.join(env.tmp, "other-accounts")
    os.makedirs(root)
    fresh = account_store.AccountStore(
        root=root, db_path=env.db, cli_path="/fake/kiro-cli",
        cli_runner=env.store.cli_runner, keychain_runner=env.kc)
    with mock.patch.object(cli, "STORE", fresh):
        out["import"] = env.run("import", path, env=pw)
        out["import_wrong"] = env.run("import", path, env={"SHIFTKEY_PASSPHRASE": "wrong"})
        out["import_again"] = env.run("import", path, env=pw)
        out["import_missing"] = env.run("import", os.path.join(env.tmp, "no.skex"), env=pw)
    out["names"] = fresh.names()
    return out


def _tick(env, was_off=False):
    lines = []
    off = cli.watch_once(lines.append, was_off)
    return {"off": off, "lines": [env.norm(line) for line in lines]}


def _fresh_auto(env):
    """自动切换对象：通知、时钟换成假的，不弹真通知。"""
    auto = cli.auto_instance()
    auto.notifier = lambda text: None
    auto.clock = lambda: FIXED_CLOCK
    auto.today = "2026-11-25"
    auto.idle_sleep = lambda seconds: None
    auto.pusher = lambda *a, **k: None
    return auto


def step_watch_off(env):
    _fresh_auto(env)
    first = _tick(env)
    second = _tick(env, was_off=True)
    return {"first": first, "second": second, "who": env.whoami()}


def step_watch_on_over_line(env):
    _fresh_auto(env)
    env.run("set", "auto-switch", "on")
    return {"tick": _tick(env), "who": env.whoami(), "state": _state_summary(env)}


def step_watch_on_below_line(env):
    _fresh_auto(env)
    env.run("set", "auto-switch", "on")
    env.run("use", "acct")
    return {"tick": _tick(env), "who": env.whoami(), "state": _state_summary(env)}


def step_watch_amount_line(env):
    _fresh_auto(env)
    env.run("set", "auto-switch", "on")
    env.run("use", "acct")
    env.run("set", "amount", "30")
    return {"tick": _tick(env), "who": env.whoami(), "state": _state_summary(env)}


def step_watch_busy_terminal(env):
    _fresh_auto(env)
    env.run("set", "auto-switch", "on")
    cli.auto_instance().terminal = lambda: "终端里开着聊天"
    return {"tick": _tick(env), "who": env.whoami()}


def _state_summary(env):
    data = pool_state.load(env.tmp)
    return {"status": data.get("status"), "detail": env.norm(data.get("detail") or "")}


def step_usage(env):
    out = {}
    for lang in ("zh", "en"):
        previous = i18n.get_ui_lang()
        i18n.set_ui_lang(lang)
        try:
            lines = []
            out["empty_" + lang] = {"code": cli.run([], out=lines.append),
                                    "lines": "\n".join(lines).split("\n")}
            lines = []
            out["unknown_" + lang] = {"code": cli.run(["boom"], out=lines.append),
                                      "lines": "\n".join(lines).split("\n")}
        finally:
            i18n.set_ui_lang(previous)
    return out


def step_defaults(env):
    return settings.defaults()


STEPS = {
    "list": step_list, "status": step_status,
    "status_not_logged_in": step_status_not_logged_in, "refresh": step_refresh,
    "settings": step_settings, "set": step_set, "use": step_use,
    "use_slot": step_use_slot, "use_gate": step_use_gate, "rename": step_rename,
    "forget": step_forget, "save": step_save,
    "save_not_logged_in": step_save_not_logged_in, "export_import": step_export_import,
    "watch_off": step_watch_off, "watch_on_over_line": step_watch_on_over_line,
    "watch_on_below_line": step_watch_on_below_line,
    "watch_amount_line": step_watch_amount_line,
    "watch_busy_terminal": step_watch_busy_terminal,
    "usage": step_usage, "defaults": step_defaults,
}


def collect():
    """跑所有步骤；一步出错只记那一步的错误，不影响别的步骤。"""
    results = {}
    for name, step in STEPS.items():
        with contextlib.ExitStack() as stack:
            try:
                results[name] = step(Env(stack))
            except Exception as exc:
                results[name] = {"error": type(exc).__name__ + ": " + str(exc)[:200]}
    return results


def imported_pool_modules():
    return sorted(m for m in sys.modules
                  if m in FORBIDDEN_MODULES or m.startswith(FORBIDDEN_PREFIXES))


def main(argv):
    with mock.patch.object(socket, "create_connection", _no_network), \
            mock.patch.object(socket.socket, "connect", _no_network), \
            mock.patch("urllib.request.urlopen", _no_network):
        golden = collect()
    if argv[:1] == ["--write-golden"]:
        with open(argv[1], "w", encoding="utf-8") as f:
            json.dump(golden, f, ensure_ascii=False, indent=1, sort_keys=True)
            f.write("\n")
        print("写好了：", argv[1])
        return 0
    print(json.dumps({"results": golden, "pool_modules": imported_pool_modules(),
                      "network_calls": len(NETWORK_CALLS)}, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
