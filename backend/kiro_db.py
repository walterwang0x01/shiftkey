"""读写 kiro-cli 的数据库（data.sqlite3）：三个系统共用，不在系统模块的约定里。

库是 WAL 模式，kiro-cli 可能同时在写。这里只做「跑一段脚本、把结果按行拆开」，
不判断业务含义；失败返回状态，不抛异常，不记日志，也没有给人看的字。

搬进来的原因：这一段和系统绑着的地方只有「怎么起 sqlite3」，以后 Linux、Windows
换的是那一段，拆行和读登录的逻辑三个系统一样。
"""
from __future__ import annotations

import re
import subprocess

HEX_RE = re.compile(r"^[0-9a-fA-F]*$")
KEY_RE = re.compile(r"^[A-Za-z0-9._:-]{1,120}$")


def sql_quote(text):
    """SQL 里的单引号转义（两写一）。"""
    return text.replace("'", "''")


def run(script, db_path, runner=None, sqlite_bin="sqlite3", timeout=30):
    """跑一段 sqlite3 脚本，返回 (ok, out)。

    runner 给了（测试注入的假 sqlite3）就交给它跑；没给就起 sqlite_bin 这条命令。
    ok 是退出码等于 0；out 是 stdout，没有就是空串。起进程抛异常返回 (False, "")。
    """
    try:
        p = _call(script, db_path, runner, sqlite_bin, timeout)
    except Exception:
        return False, ""
    return p.returncode == 0, p.stdout or ""


def _call(script, db_path, runner, sqlite_bin, timeout):
    """真正跑一次：runner 给了用它，没给就起命令（-bail：出错就停）。"""
    args = [sqlite_bin, "-bail", db_path]
    if runner is not None:
        return runner(args, script)
    return subprocess.run(args, capture_output=True, text=True, input=script, timeout=timeout)


def parse_rows(out):
    """把 sqlite3 的输出按行拆开，只留键和值都合格的行：[(键, 十六进制文字)]。"""
    rows = []
    for line in (out or "").splitlines():
        if "|" not in line:
            continue
        key, value = line.split("|", 1)
        if KEY_RE.match(key) and HEX_RE.match(value or ""):
            rows.append((key, value))
    return rows


def read_login_rows(run_sql, state_keys, db_path=None):
    """读 auth_kv 全部行和 state 里 state_keys 那几行，返回 ([(键, hex)], [(键, hex)])。

    run_sql 收 (脚本, db_path)、返回文字；读不到就是空列表。
    """
    kv = parse_rows(run_sql("SELECT key, hex(value) FROM auth_kv;", db_path))
    script = ("SELECT key, hex(value) FROM state WHERE key IN ("
              + ",".join(f"'{sql_quote(k)}'" for k in state_keys) + ");")
    st = parse_rows(run_sql(script, db_path))
    return kv, st