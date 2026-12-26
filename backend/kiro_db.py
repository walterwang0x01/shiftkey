"""读写 kiro-cli 的数据库（data.sqlite3）：三个系统共用，不在系统模块的约定里。

库是 WAL 模式，kiro-cli 可能同时在写。这里只做「跑一段脚本、把结果按行拆开」，
不判断业务含义；失败返回状态，不抛异常，不记日志，也没有给人看的字。

搬进来的原因：这一段和系统绑着的地方只有「怎么起 sqlite3」，以后 Linux、Windows
换的是那一段，拆行和读登录的逻辑三个系统一样。
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import sqlite3
import subprocess

HEX_RE = re.compile(r"^[0-9a-fA-F]*$")
KEY_RE = re.compile(r"^[A-Za-z0-9._:-]{1,120}$")


def sql_quote(text):
    """SQL 里的单引号转义（两写一）。"""
    return text.replace("'", "''")


def run(script, db_path, runner=None, sqlite_bin="sqlite3", timeout=30, busy_ms=5000):
    """跑一段 sqlite3 脚本，返回 (ok, out)。

    runner 给了（测试注入的假 sqlite3）就交给它跑；没给、而且这台机器找得到
    sqlite_bin 这条命令，也起命令；命令都没有才走 Python 自带的 sqlite3 模块。
    ok 是成功；out 是 stdout，没有就是空串。起进程抛异常返回 (False, "")。
    """
    if runner is not None or shutil.which(sqlite_bin):
        try:
            p = _call(script, db_path, runner, sqlite_bin, timeout)
        except Exception:
            return False, ""
        return p.returncode == 0, p.stdout or ""
    return _run_python(script, db_path, busy_ms)


def _call(script, db_path, runner, sqlite_bin, timeout):
    """真正跑一次：runner 给了用它，没给就起命令（-bail：出错就停）。"""
    args = [sqlite_bin, "-bail", db_path]
    if runner is not None:
        return runner(args, script)
    return subprocess.run(args, capture_output=True, text=True, input=script, timeout=timeout)


def _run_python(script, db_path, busy_ms):
    """没有 sqlite3 命令时用 Python 自带的 sqlite3 模块跑同一段脚本，输出和它一样。

    mode=rw：库文件不存在时报错，不新建一个空库。语句按分号切开逐条执行，最后一句
    没写分号也执行（命令就是这么做的）。出错时回滚整段，和命令的 -bail 一样。
    """
    out = []
    conn = None
    if "\0" in str(db_path):
        # Windows 的 sqlite3 会把路径截在第一个 NUL，不能当它读的是原路径
        return False, ""
    try:
        uri = pathlib.Path(db_path).resolve().as_uri() + "?mode=rw"
        conn = sqlite3.connect(uri, uri=True, timeout=busy_ms / 1000.0, isolation_level=None)
        conn.execute("PRAGMA busy_timeout=%d;" % int(busy_ms))
        pending = ""
        for line in script.splitlines(True):
            pending += line
            if sqlite3.complete_statement(pending):
                out.extend(_statement_text(conn, pending))
                pending = ""
        if pending.strip():
            out.extend(_statement_text(conn, pending))
    except (sqlite3.Error, sqlite3.Warning, ValueError, OSError):
        if conn is not None and conn.in_transaction:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:      # 回滚自己出错没法再补救，忽略
                pass
        return False, "".join(out)
    finally:
        if conn is not None:
            conn.close()
    return True, "".join(out)


def _statement_text(conn, statement):
    """执行一条语句，把结果按命令的样子连成行：各列用 | 连，None 写成空串。"""
    cur = conn.execute(statement)
    if cur.description is None:
        return []
    return ["|".join("" if v is None else str(v) for v in row) + "\n"
            for row in cur.fetchall()]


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


def backup_kv_rows(text):
    """备份 auth_kv.tsv 里的合格行：(键, 小写十六进制)。筛选和整表写回时用的那套一样。"""
    rows = []
    for line in (text or "").splitlines():
        if "\t" not in line:
            continue
        key, value = line.split("\t", 1)
        value = value.strip()
        if not KEY_RE.match(key) or not value or not HEX_RE.match(value):
            continue
        rows.append((key, value.lower()))
    return rows


def backup_state_rows(text, state_keys):
    """备份 state.tsv 里身份键那几行：(键, 小写十六进制)。

    带 hex: 的取十六进制；老备份里的明文值取它的 UTF-8 十六进制（写回库时就是这段文字）。
    同一个键出现两次时只留最后一行（写库时是 ON CONFLICT 覆盖，后写的赢），
    顺序按第一次出现的位置。
    """
    rows = []
    for line in (text or "").splitlines():
        if "\t" not in line:
            continue
        key, value = line.split("\t", 1)
        if not KEY_RE.match(key) or key not in state_keys:
            continue
        if value.startswith("hex:"):
            value = value[4:].strip()
            if not HEX_RE.match(value):
                continue
            rows.append((key, value.lower()))
        else:
            rows.append((key, value.encode("utf-8").hex()))
    return list(dict(rows).items())


def _lower_rows(rows):
    """把一串 (键, 十六进制) 的十六进制转成小写。"""
    return [(key, str(value).lower()) for key, value in rows]


def rows_match(want, got):
    """两组登录行是不是完全一样：十六进制不分大小写，顺序不比。"""
    return sorted(_lower_rows(want)) == sorted(_lower_rows(got))


def rows_contained(want, got):
    """want 里的每一行在 got 里都有、值一样；got 多出来的行不算不一致。"""
    have = dict(_lower_rows(got))
    return all(have.get(key) == value for key, value in _lower_rows(want))


LOGIN_TABLE_SQL = "SELECT name FROM sqlite_master WHERE type='table' AND name='auth_kv';"


def login_table_ready(run_sql, db_path):
    """库文件在、而且里面有 auth_kv 表：没有就请用户先跑一次 kiro-cli，什么也不写。

    run_sql 是收 (脚本, db_path)、返回 (ok, out) 的函数；只看不改，不会建出空库。
    返回 True 有表；False 文件不在、或者查到了但没有这张表；None 是查询本身失败
    （被锁、超时），这时说不准库是不是好的，和「库不在」不是一回事。
    """
    if not os.path.isfile(db_path):
        return False
    ok, out = run_sql(LOGIN_TABLE_SQL, db_path)
    if not ok:
        return None
    return bool(out.strip())


def _token_refreshed(want_hex, got_hex):
    """两次读之间 kiro-cli 刷新了同一登录的令牌：access/refresh_token 变了，但身份字段没变。"""
    try:
        a = json.loads(bytes.fromhex(want_hex).decode("utf-8"))
        b = json.loads(bytes.fromhex(got_hex).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return False
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    if not a.get("access_token") or not b.get("access_token"):
        return False
    for field in ("start_url", "region", "oauth_flow", "scopes"):
        if a.get(field) is not None and a.get(field) != b.get(field):
            return False
    return True


def wrote_backup(kv_text, state_text, state_keys, rows):
    """写完核对：库里的登录（rows，就是读回的 (kv, st)）和备份对得上没有。

    令牌行允许读回前被 kiro-cli 并发刷新（身份字段一致即可），其余行照备份在库里；
    state 只比备份里有的身份键，库里多出来的不算不一致。
    """
    kv, st = rows
    want_kv = dict(backup_kv_rows(kv_text))
    if not want_kv:
        return False
    got_kv = dict(kv)
    for key, want_hex in want_kv.items():
        got_hex = got_kv.get(key)
        if got_hex is None:
            return False
        if key.endswith(":token") and str(got_hex).lower() != want_hex.lower():
            if not _token_refreshed(want_hex, got_hex):
                return False
    return rows_contained(backup_state_rows(state_text, state_keys), st)
