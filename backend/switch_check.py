"""切换以后马上核对：没生效就把切之前的登录原样写回去。

留底只放在内存里（take 的返回值）：登录令牌和设备登记不写进任何新文件，也不进
日志、「最近记录」、提醒和报错文字。给人看的说法里只有备份名和区域。

调用方（pool_state._apply / server.py 的 /api/use）拿到的说明是 Outcome：
文字给人看，kind 给程序分种类，判断只看 kind，不拿文字比。
"""
from __future__ import annotations

import os
import re

import account_store
import i18n
import keychain

REVERTED = "reverted"
REVERTED_FROM_LOGGED_OUT = "reverted_from_logged_out"
REVERT_FAILED = "revert_failed"


class Outcome(str):
    """切换没生效的说明。文字给人看，kind 给程序分种类（reverted / revert_failed）。"""

    def __new__(cls, kind, text):
        obj = super().__new__(cls, text)
        obj.kind = kind
        return obj


# 说明里不该给人看的东西：ARN、邮箱和 12 位的 AWS 账号数字（ARN 里也有账号 ID）
_HIDDEN = (
    re.compile(r"arn:[A-Za-z0-9:/._+=,@-]+"),
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+"),
    re.compile(r"(?<!\d)\d{12}(?!\d)"),
)


def clean(text):
    """把 ARN、邮箱和 12 位账号数字换成「…」：给人看的字里只留备份名和区域。"""
    out = str(text or "")
    for pattern in _HIDDEN:
        out = pattern.sub("…", out)
    return out


def was_logged_out(snap):
    """留底时 kiro-cli 本来就没登录（auth_kv 0 行）：换回后是未登录，不是换回某个账号。"""
    return bool(snap) and not snap.get("kv")


def outcome(kind, where, why):
    """按种类挑一句给人看的话。where 是「名字」加区域，why 是原来那一步给的原因。

    只洗 why：kiro-cli 屏幕上的那句话可能带着 ARN 和邮箱，不能进提醒和「最近记录」。"""
    if kind == REVERTED:
        key = "switch_check.reverted"
    elif kind == REVERTED_FROM_LOGGED_OUT:
        key = "switch_check.reverted_from_logged_out"
    else:
        key = "switch_check.revert_failed"
    return Outcome(kind, i18n.t(key, where=where, why=clean(why)))


def take(store):
    """切之前留底，只放在内存里。读不了 auth_kv 返回 None；表读得了但一行都没有（已经是未登录，
    例如短期令牌过期被 kiro-cli 删光）照样留底，失败时才能退回「未登录」，不留半截登录。"""
    try:
        kv, st = store._db_rows()
        if not kv and not _table_empty(store):
            return None
        runner = getattr(store, "keychain_runner", None)
        token = keychain.read_secret(keychain.SERVICE_TOKEN, runner, kv_rows=kv)
        devreg = keychain.read_secret(keychain.SERVICE_DEVREG, runner, kv_rows=kv)
        return {"token": token or None, "devreg": devreg or None,
                "kv": list(kv), "state": list(st),
                "fingerprint": store.login_fingerprint(),
                "last_switch": _read_last_switch(store)}
    except Exception:
        return None


def _table_empty(store):
    """auth_kv 表确实读到了、而且里面 0 行（和「读不出来」分开：读不出来时不能当成未登录去清库）。"""
    ok, out = store._sqlite_ok("SELECT count(*) FROM auth_kv;")
    return bool(ok and out.strip() == "0")


def changed(store, snap):
    """现在的登录和留底不一样没有：钥匙串令牌变了，或者登录那几行变了。"""
    if not snap:
        return False
    try:
        runner = getattr(store, "keychain_runner", None)
        token = keychain.read_secret(keychain.SERVICE_TOKEN, runner,
                                     kv_rows=store._db_rows()[0]) or None
        if token != snap["token"]:
            return True
        return store.login_fingerprint() != snap["fingerprint"]
    except Exception:
        return False


def restore(store, snap):
    """照留底写回。返回 (成功, 原因)。写完核对登录指纹和钥匙串令牌，一样才算成功。"""
    if not snap:
        return False, i18n.t("switch_check.restore_failed")
    try:
        runner = getattr(store, "keychain_runner", None)
        if snap["token"] is not None:
            keychain.write_secret(keychain.SERVICE_TOKEN, snap["token"], runner)
        if snap["devreg"] is not None:
            keychain.write_secret(keychain.SERVICE_DEVREG, snap["devreg"], runner)
        _write_rows(store, snap)
        _write_last_switch(store, snap["last_switch"])
    except Exception:
        return False, i18n.t("switch_check.restore_failed")
    return _verified(store, snap)


def _quote(text):
    return str(text).replace("'", "''")


def _write_rows(store, snap):
    """auth_kv 整张表照留底重写；state 里那几行照留底写回，留底没有的删掉。"""
    stmts = ["BEGIN IMMEDIATE;", "DELETE FROM auth_kv;"]
    for key, value in snap["kv"]:
        stmts.append(f"INSERT INTO auth_kv(key,value) VALUES('{_quote(key)}', "
                     f"CAST(x'{value}' AS TEXT));")
    saved = dict(snap["state"])
    for key in account_store.STATE_KEYS:
        if key in saved:
            stmts.append(f"INSERT INTO state(key,value) VALUES('{_quote(key)}', "
                         f"CAST(x'{saved[key]}' AS TEXT)) "
                         f"ON CONFLICT(key) DO UPDATE SET value=excluded.value;")
        else:
            stmts.append(f"DELETE FROM state WHERE key='{_quote(key)}';")
    stmts.append("COMMIT;")
    store._sqlite("\n".join(stmts))


def _read_last_switch(store):
    try:
        with open(store.last_switch_path(), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def _write_last_switch(store, text):
    """last-switch.json 写回原文；留底时它不存在就删掉，别留下一条假的「上次切换」。"""
    path = store.last_switch_path()
    if text is None:
        try:
            os.unlink(path)
        except OSError:
            pass
        return
    account_store._replace_file(path, text)


def _verified(store, snap):
    """核对换回的结果：登录指纹和钥匙串令牌都要和留底一样（留底是 None 的不比）。"""
    try:
        runner = getattr(store, "keychain_runner", None)
        token = keychain.read_secret(keychain.SERVICE_TOKEN, runner,
                                     kv_rows=store._db_rows()[0]) or None
        if snap["token"] is not None and token != snap["token"]:
            return False, i18n.t("switch_check.restore_failed")
        if store.login_fingerprint() != snap["fingerprint"]:
            return False, i18n.t("switch_check.restore_failed")
    except Exception:
        return False, i18n.t("switch_check.restore_failed")
    return True, ""


# 退回「未登录」用的空留底（设备登录中断后恢复本机时用）：只有空值，不含任何令牌
EMPTY_SNAP = {"token": None, "devreg": None, "kv": [], "state": [], "fingerprint": "", "last_switch": None}
