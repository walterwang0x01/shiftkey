"""命令行：不经过 Kiro Crew 网关，直接调后台那几个模块。

所有接口请求都要带网关签的那个特殊头（proxy_guard），本机另起一个程序去 curl
回环端口签不出来，一律 401；所以这里不走 HTTP，而是在进程里调 server.py 用的
同一批模块：account_store（账号列表）、pool_state（额度、切换）、manual_switch
（切换 + 切完核对 / 没生效照留底换回）、os_select（按系统取路径和 kiro-cli）。

    python3 cli.py list
    python3 cli.py use <名字>
    python3 cli.py use-slot <名字> <arn>
    python3 cli.py status
    python3 cli.py file-key enable | status

每条命令都打印「成功」或「失败：原因」；退出码 0 成功、1 失败、2 用法不对。
任何一步出错只报失败，不会带着栈崩出去。
"""
from __future__ import annotations

import os
import sys

import account_store
import auto_switch
import i18n
import manual_switch
import os_select
import pool_credits
import pool_state
import profile_picker
import regions
import settings

# 测试替换成指到临时目录的实例（和 server.py 里 STORE_OBJ / POOL_STATE 一个用法）
STORE = None
POOL = None


def _os():
    """当前系统的模块；这个系统没有对应模块时用 Mac 那份（和 server.py 一样）。"""
    return os_select.current()


def _cli_path():
    return _os().find_kiro_cli() or "kiro-cli"


def store():
    """kiro-cli 的账号备份库。"""
    global STORE
    if STORE is None:
        STORE = account_store.AccountStore(
            root=os.path.join(os.path.expanduser("~"), ".shiftkey", "accounts"),
            db_path=_os().kiro_db_path(), cli_path=_cli_path())
    return STORE


def pool_state_instance():
    global POOL
    if POOL is None:
        POOL = pool_state.PoolState(store(), _cli_path(), profile_picker)
    elif POOL.store is not store():
        POOL.store = store()
    return POOL


def current_email():
    """现在用的是谁：kiro-cli 这份登录的邮箱。没登录、读不到就是空串。"""
    return (store().current_for_display().get("email") or "").strip()


def _num(value):
    """读数里的数字给人看；没有这个数（或不是数字）就画个横线。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "—"
    return pool_state._fmt(value)


def _pct_text(reading):
    """这一格用了百分之几；没读到读数就说没读到。"""
    pct = auto_switch._percentage(reading)
    if pct is None:
        return i18n.t("cli.not_read")
    return i18n.t("cli.pct", pct=auto_switch._fmt_pct(pct))


def _over_text(reading):
    """这一格超额了没有；真的超了（超额开着）就带上超出多少。"""
    if not isinstance(reading, dict):
        return i18n.t("cli.not_read")
    over = pool_state.overage_amount(reading)
    if over <= 0:
        return i18n.t("cli.no_over")
    return i18n.t("cli.over", over=_num(over))


def _text(msg):
    """pool_state 的哨兵键换成文案；已经是文案的原样用（t() 认不出键就回原文）。"""
    return i18n.t(str(msg))


def cmd_list(out):
    """列出池子里每一格（账号 × 区域）：名字、区域、用了百分之几、超额没有。"""
    slots = pool_state_instance().view()["slots"]
    if not slots:
        return False, i18n.t("cli.no_accounts")
    out(i18n.t("cli.list_header"))
    for slot in slots:
        name = i18n.t("cli.current_name", name=slot["name"]) if slot["current"] else slot["name"]
        out(i18n.t("cli.list_row",
                   name=name,
                   region=slot["region"] or i18n.t("cli.no_region"),
                   used=_pct_text(slot["reading"]),
                   over=_over_text(slot["reading"])))
    return True, i18n.t("cli.listed", count=len(slots))


def gate_reply():
    """手动切换的门禁，和网页端 server.manual_gate_reply 一样：开着且没到线就回一段说明，否则空串。"""
    cfg = settings.load(pool_state_instance().root)
    if not cfg["manual_switch_gate"]:
        return ""
    credits = pool_credits.PoolCredits(store(), pool_state_instance())
    return manual_switch.gate_msg(credits.read_current, cfg)


def cmd_use(name):
    """手动切到这份备份：切完核对、没生效照留底换回，都在 manual_switch 里。"""
    blocked = gate_reply()
    if blocked:
        return False, blocked
    before = current_email()
    ok, msg, _reverted = manual_switch.use_account_checked(store(), name)
    was = before or i18n.t("cli.nobody")
    if ok:
        return True, i18n.t("cli.switched", name=name, was=was)
    # 没生效时 msg 已经写明是「已换回」还是「换回也没成功」，照原样带出来
    return False, i18n.t("cli.switch_failed", name=name, was=was, why=_text(msg))


def cmd_use_slot(name, arn):
    """切到这一格（账号 + 区域）：查池子、看现在是不是已经这一格、忙不忙，都在 use_slot 里。"""
    blocked = gate_reply()
    if blocked:
        return False, blocked
    before = current_email()
    label = regions.kiro_label(profile_picker.region_of(arn)) or arn
    ok, msg = pool_state_instance().use_slot(name, arn)
    was = before or i18n.t("cli.nobody")
    if ok and msg == pool_state.ALREADY_THIS_SLOT:
        return True, i18n.t("cli.slot_already", name=name, region=label)
    if ok:
        return True, i18n.t("cli.slot_switched", name=name, region=label, was=was)
    return False, i18n.t("cli.slot_failed", name=name, region=label, was=was, why=_text(msg))


def cmd_status(out):
    """现在用的是哪个账号、这一格还剩多少。"""
    email = current_email()
    if not email:
        return False, i18n.t("pool_credits.not_logged_in")
    arn = store().current_profile()["arn"]
    label = regions.kiro_label(profile_picker.region_of(arn)) if arn else ""
    cur = next((s for s in pool_state_instance().view()["slots"] if s["current"]), None)
    out(i18n.t("cli.status_line", name=cur["name"] if cur else email,
               region=label or i18n.t("cli.no_region")))
    reading = (cur or {}).get("reading")
    if not isinstance(reading, dict):
        why = ((cur or {}).get("error") or {}).get("text") or i18n.t("server.reading_credits")
        return True, i18n.t("cli.unread", why=why)
    out(i18n.t("cli.remaining", remaining=_num(reading.get("remaining")),
               used=_num(reading.get("used")), limit=_num(reading.get("limit"))))
    return True, ""


def cmd_file_key(action, out):
    """Linux 没有钥匙环时，用本机文件存备份钥匙：enable 建文件，status 看放在哪。"""
    mod = _os()
    if not hasattr(mod, "file_key_create"):
        return False, i18n.t("cli.file_key_linux_only")
    where, mode = mod.key_status()
    if action == "status":
        out(i18n.t("cli.file_key_" + where, mode=mode))
        return True, ""
    if where == "keyring":
        return False, i18n.t("cli.file_key_has_keyring")
    if where == "file":
        return False, i18n.t("cli.file_key_exists", path=mod.key_file_path())
    state, path = mod.file_key_create()
    if state != mod.OK:
        return False, i18n.t("cli.file_key_not_created", path=path)
    out(i18n.t("cli.file_key_risk"))
    return True, i18n.t("cli.file_key_created", path=path)


def run(argv, out=print):
    """跑一条命令，返回退出码：0 成功、1 失败、2 用法不对。失败也不抛异常出去。"""
    cmd, rest = (argv[0], list(argv[1:])) if argv else ("", [])
    try:
        if cmd == "list" and not rest:
            ok, msg = cmd_list(out)
        elif cmd == "status" and not rest:
            ok, msg = cmd_status(out)
        elif cmd == "use" and len(rest) == 1:
            ok, msg = cmd_use(rest[0])
        elif cmd == "use-slot" and len(rest) == 2:
            ok, msg = cmd_use_slot(rest[0], rest[1])
        elif cmd == "file-key" and len(rest) == 1 and rest[0] in ("enable", "status"):
            ok, msg = cmd_file_key(rest[0], out)
        else:
            out(i18n.t("cli.usage"))
            return 2
    except Exception as exc:      # 出什么错都只报失败，不把程序崩掉
        out(i18n.t("cli.failed", why=i18n.t("cli.crashed", why=exc)))
        return 1
    if not ok:
        out(i18n.t("cli.failed", why=msg))
        return 1
    out(i18n.t("cli.ok_line", msg=msg) if msg else i18n.t("cli.ok"))
    return 0


def _apply_language():
    """跟着设置里的界面语言出字（没存过就中文）。"""
    try:
        lang = settings.load().get("ui_lang")
    except Exception:
        return
    if lang in ("zh", "en"):
        i18n.set_ui_lang(lang)


def main(argv=None):
    """喂命令行参数、打印、回退出码；给 __main__ 用。"""
    _apply_language()
    return run(list(sys.argv[1:] if argv is None else argv))


if __name__ == "__main__":
    sys.exit(main())