"""命令行：不经过 Kiro Crew 网关，直接调后台那几个模块。

所有接口请求都要带网关签的那个特殊头（proxy_guard），本机另起一个程序去 curl
回环端口签不出来，一律 401；所以这里不走 HTTP，而是在进程里调 server.py 用的
同一批模块：account_store（账号列表）、pool_state（额度、切换）、manual_switch
（切换 + 切完核对 / 没生效照留底换回）、os_select（按系统取路径和 kiro-cli）。

    python3 cli.py list [--cached]
    python3 cli.py use <名字>
    python3 cli.py use-slot <名字> <arn>
    python3 cli.py status [--cached]
    python3 cli.py refresh
    python3 cli.py file-key enable | status
    python3 cli.py watch
    python3 cli.py settings | set auto-switch on|off | set threshold <10-99> | set amount <正整数>|off | set manual-gate on|off
    python3 cli.py set pool-sync on|off | set pool-url <https 地址> | set pool-auto-upgrade on|off
    python3 cli.py pool join|push|import|list|devices|log|revoke
    python3 cli.py rename <旧名> <新名>
    python3 cli.py forget <名字> [--yes]
    python3 cli.py save [名字] | login | export <文件> [名字...] | import <文件>

每条命令都打印「成功」或「失败：原因」；退出码 0 成功、1 失败、2 用法不对。
任何一步出错只报失败，不会带着栈崩出去。
"""
from __future__ import annotations

import getpass
import os
import signal
import subprocess
import sys
import threading
import time

import account_store
import auto_switch
import export_import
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
AUTO = None
CREDITS = None
REFRESH_TIMEOUT = 30    # 命令行里读一遍额度最多等多少秒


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


def credits_instance():
    """读额度的那个对象；命令行里没有网页后台的定时线程，要读就得自己调它。"""
    global CREDITS
    if (CREDITS is None or getattr(CREDITS, "store", None) is not store()
            or getattr(CREDITS, "pool_state", None) is not pool_state_instance()):
        CREDITS = pool_credits.PoolCredits(store(), pool_state_instance())
    return CREDITS


def _refresh():
    """同步把每个账号每个区域的额度读一遍，最多等 REFRESH_TIMEOUT 秒。

    返回 (有没有读成, 原因)：别处正在读（refresh_all 回 None）算「没读」但没有原因，直接用已存读数；
    超时或出错不抛，原因交给调用的人说，显示的就是已存读数。"""
    box = {}

    def work():
        try:
            box["done"] = credits_instance().refresh_all()
        except Exception as exc:
            box["error"] = exc

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(REFRESH_TIMEOUT)
    if thread.is_alive():
        return False, i18n.t("cli.refresh_timeout", seconds=REFRESH_TIMEOUT)
    if "error" in box:
        return False, i18n.t("cli.crashed", why=box["error"])
    return box.get("done") is not None, ""


def _slot_why(slot):
    """这一格没读到的具体原因；没记过原因就是空串。"""
    return ((slot.get("error") or {}).get("text") or "").strip()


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


def cmd_list(out, cached=False):
    """列出池子里每一格（账号 × 区域）：名字、邮箱、区域、用了百分之几、超额没有。
    默认先读一遍额度；cached 只看已存的读数，不联网。"""
    if not cached:
        ok, why = _refresh()
        if why:
            out(i18n.t("cli.refresh_failed", why=why))
    slots = pool_state_instance().view()["slots"]
    if not slots:
        return False, i18n.t("cli.no_accounts")
    out(i18n.t("cli.list_header"))
    for slot in slots:
        name = i18n.t("cli.current_name", name=slot["name"]) if slot["current"] else slot["name"]
        out(i18n.t("cli.list_row",
                   name=name,
                   email=slot["email"],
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


def cmd_status(out, cached=False):
    """现在用的是哪个账号、这一格还剩多少。默认先读一遍额度；cached 只看已存的读数。"""
    email = current_email()
    if not email:
        return False, i18n.t("pool_credits.not_logged_in")
    if not cached:
        ok, why = _refresh()
        if why:
            out(i18n.t("cli.refresh_failed", why=why))
    arn = store().current_profile()["arn"]
    label = regions.kiro_label(profile_picker.region_of(arn)) if arn else ""
    cur = next((s for s in pool_state_instance().view()["slots"] if s["current"]), None)
    out(i18n.t("cli.status_line", name=cur["name"] if cur else email,
               region=label or i18n.t("cli.no_region")))
    reading = (cur or {}).get("reading")
    if not isinstance(reading, dict):
        why = _slot_why(cur or {}) or i18n.t("cli.never_read")
        return True, i18n.t("cli.unread", why=why)
    out(i18n.t("cli.remaining", remaining=_num(reading.get("remaining")),
               used=_num(reading.get("used")), limit=_num(reading.get("limit"))))
    return True, ""


def cmd_refresh(out):
    """现在就读一遍所有账号所有区域的额度，打印每一格的结果；读不到写出原因。"""
    ok, why = _refresh()
    if why:
        return False, why
    if not ok:
        out(i18n.t("cli.refresh_busy"))
    slots = pool_state_instance().view()["slots"]
    if not slots:
        return False, i18n.t("cli.no_accounts")
    good = 0
    for slot in slots:
        name = slot["name"] or slot["email"]
        region = slot["region"] or i18n.t("cli.no_region")
        reading = slot["reading"]
        if isinstance(reading, dict) and not slot.get("error"):
            good += 1
            out(i18n.t("cli.refresh_row", name=name, region=region,
                       used=_num(reading.get("used")), remaining=_num(reading.get("remaining")),
                       limit=_num(reading.get("limit")), over=_over_text(reading)))
        else:
            out(i18n.t("cli.refresh_fail_row", name=name, region=region,
                       why=_slot_why(slot) or i18n.t("cli.never_read")))
    if good == 0:
        return False, i18n.t("cli.refresh_all_failed", total=len(slots))
    return True, i18n.t("cli.refresh_done", good=good, total=len(slots))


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


def _on_off(flag):
    return i18n.t("cli.on" if flag else "cli.off")


def cmd_settings(out):
    """打印几项和切换有关的设置现在的值。"""
    cfg = settings.load(pool_state_instance().root)
    out(i18n.t("cli.set_auto_switch", v=_on_off(cfg["auto_switch"])))
    out(i18n.t("cli.set_threshold", v=cfg["threshold"]))
    amount = cfg["threshold_amount"]
    out(i18n.t("cli.set_amount", v=amount if amount else i18n.t("cli.off")))
    out(i18n.t("cli.set_manual_gate", v=_on_off(cfg["manual_switch_gate"])))
    out(i18n.t("cli.set_hidden", v=", ".join(cfg["hidden"]) or i18n.t("cli.none")))
    pool = settings.pool_load(pool_state_instance().root)
    if pool["pool_sync"]:       # 号池关着时一行都不多打，和 1.9.3 一样
        out(i18n.t("pool.set_sync", v=_on_off(True)))
        out(i18n.t("pool.set_url", v=pool["pool_url"] or i18n.t("cli.none")))
        if not settings.pool_auto_upgrade(pool_state_instance().root):     # 默认开，只在关掉时多打一行
            out(i18n.t("pool.set_auto_upgrade", v=_on_off(False)))
    return True, ""


# set 后面第一个词 -> settings.json 里的键
SET_KEYS = {"auto-switch": "auto_switch", "threshold": "threshold", "amount": "threshold_amount",
            "manual-gate": "manual_switch_gate", "pool-sync": "pool_sync", "pool-url": "pool_url",
            "pool-auto-upgrade": "pool_auto_upgrade"}


def cmd_set(key, value):
    """改一项设置：值先过 settings.validate，再用 settings.save 写盘。"""
    name = SET_KEYS[key]
    if name in ("pool_sync", "pool_url", "pool_auto_upgrade"):
        return _set_pool(name, value)
    if name == "threshold":
        try:
            value = int(value)
        except ValueError:
            pass      # 留着字符串，交给 validate 报范围
    elif name == "threshold_amount":
        if value == "off":
            value = None
        else:
            try:
                value = int(value)
            except ValueError:
                pass      # 留着字符串，交给 validate 报范围
    elif value in ("on", "off"):
        value = value == "on"
    else:
        return False, i18n.t("cli.bad_on_off")
    if name == "auto_switch":     # validate 不管这一项，类型已经是 bool
        updates, err = {name: value}, ""
    else:
        updates, err = settings.validate({name: value})
    if err:
        return False, err
    settings.save(updates, pool_state_instance().root)
    return True, i18n.t("cli.set_done")


def _set_pool(name, value):
    """sk set pool-sync / pool-url：pool-sync 要开时先过 pool_guard（本机有多个账号就拒绝）。"""
    if name in ("pool_sync", "pool_auto_upgrade"):
        if value not in ("on", "off"):
            return False, i18n.t("pool.sync_rule" if name == "pool_sync" else "pool.upgrade_rule")
        value = value == "on"
    updates, err = settings.pool_validate({name: value})
    if err:
        return False, err
    if name == "pool_sync" and value:
        import pool_guard
        can, why = pool_guard.check_single_account(store())
        if not can:
            return False, i18n.t("pool.sync_refused", why=why)
    settings.save(updates, pool_state_instance().root)
    return True, i18n.t("cli.set_done")


def cmd_save(name=None):
    """把当前 kiro-cli 登录备份成这个名字：名字已有就只能更新同一个账号，否则新建。
    不带名字就用账号原名（和 login 一样）。"""
    if name is None:
        ok, msg, saved = store().save_current()
        return ok, (i18n.t("cli.saved", name=saved) if ok else msg)
    if not account_store.NAME_RE.match(name):
        return False, i18n.t("route.bad_account_name")
    if store().exists(name):
        return store().update_backup(name)
    ok, msg = store().save_account(name)
    return ok, (i18n.t("cli.saved", name=name) if ok else msg)


def cmd_rename(old, new):
    """改备份名：名字合法、重名、不存在的判断都在 account_store.rename_account 里。"""
    if not account_store.user_name_ok(old):
        return False, i18n.t("route.bad_account_name")
    new = new.strip()
    ok, msg = store().rename_account(old, new)
    if ok:
        settings.follow_account(old, new, pool_state_instance().root)
    return ok, msg


def _ask_yes(prompt):
    """交互确认：只有终端里输入 y / yes 才算同意。没接终端一律当没同意。"""
    if not sys.stdin or not sys.stdin.isatty():
        return False
    return input(prompt).strip().lower() in ("y", "yes")


def cmd_forget(name, yes=False):
    """删一份已保存的账号备份（和网页的删除同一个函数）。不带 --yes 要先确认。
    只删备份目录，kiro-cli 现在登录的账号不动，当前正在用的那份也照样能删。"""
    if not account_store.user_name_ok(name):
        return False, i18n.t("route.bad_account_name")
    if not store().exists(name):
        return store().remove_account(name)
    if not yes and not _ask_yes(i18n.t("cli.forget_ask", name=name)):
        return False, i18n.t("cli.forget_need_yes")
    ok, msg = store().remove_account(name)
    if ok:
        settings.follow_account(name, None, pool_state_instance().root)
    return ok, msg


def _run_login():
    """调 kiro-cli login，输出和输入都原样接在终端上（没有图形界面时它自己走设备码）。"""
    return subprocess.call([_cli_path(), "login"])


def cmd_login():
    """登录，成功后按邮箱本地部分备份（这个号存过就更新那一份）。"""
    if _run_login() != 0:
        return False, i18n.t("cli.login_failed")
    ok, msg, name = store().save_current()
    return ok, (i18n.t("cli.login_saved", name=name) if ok else msg)


def _passphrase(confirm=False):
    """口令只从环境变量 SHIFTKEY_PASSPHRASE 或交互输入拿，不进命令行参数。"""
    text = os.environ.get("SHIFTKEY_PASSPHRASE")
    if text is not None:
        return text
    text = getpass.getpass(i18n.t("cli.ask_passphrase"))
    if confirm and getpass.getpass(i18n.t("cli.ask_passphrase_again")) != text:
        return None
    return text


def cmd_export(path, names):
    """把备份导出成加密的 .skex 文件；不覆盖已有文件。"""
    path = os.path.expanduser(path)
    unknown = [n for n in names if not store().exists(n)]
    if unknown:
        return False, i18n.t("cli.no_such_account", names=", ".join(unknown))
    wanted = set(names) or None
    if not export_import.ExportImport(store()).build_payload(wanted)["accounts"]:
        return False, i18n.t("cli.nothing_to_export")
    password = _passphrase(confirm=True)
    if not password:
        return False, i18n.t("cli.passphrase_bad")
    try:
        blob = export_import.ExportImport(store()).export_bytes(password, wanted)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return False, i18n.t("cli.file_exists", path=path)
    except export_import.ExportError as exc:
        return False, str(exc)
    with os.fdopen(fd, "wb") as f:
        f.write(blob)
    return True, i18n.t("server.exported_to", path=path)


def cmd_import(path):
    """导入 .skex 文件，同名、同号的处理和网页端一样。"""
    try:
        with open(os.path.expanduser(path), "rb") as f:
            blob = f.read()
    except OSError:
        return False, i18n.t("server.file_unreadable")
    password = _passphrase()
    if not password:
        return False, i18n.t("cli.passphrase_bad")
    try:
        result = export_import.ExportImport(store()).import_bytes(blob, password)
    except export_import.ExportError as exc:
        return False, str(exc)
    return True, export_import.import_message(result)


def auto_instance():
    """自动切换：和 server.auto_instance 一样的构造，只是不查 Kiro Crew（没有网关也能切）。"""
    global AUTO
    if AUTO is None:
        credits = credits_instance()
        AUTO = auto_switch.AutoSwitch(
            pool_state_instance(), credits.read_current,
            terminal=auto_switch.terminal_busy, crew=auto_switch._idle_crew,
            on_switched=credits.refresh_in_background)
    return AUTO


def _watch_credits(out, stamp):
    """自动切换关着时每轮也读一次额度，打印一行已用/剩余（读不到就打原因）。"""
    ok, why = _refresh()
    cur = next((s for s in pool_state_instance().view()["slots"] if s["current"]), None)
    reading = (cur or {}).get("reading")
    if isinstance(reading, dict):
        out(i18n.t("cli.watch_credits", time=stamp, used=_num(reading.get("used")),
                   remaining=_num(reading.get("remaining")), limit=_num(reading.get("limit"))))
    else:
        out(i18n.t("cli.watch_credits_unread", time=stamp,
                   why=why or _slot_why(cur or {}) or i18n.t("cli.never_read")))


def watch_once(out, was_off=False):
    """查一次，打印一行带时间的日志；返回「开关是不是关着」，下一次用来只提示一回。"""
    stamp = time.strftime("%H:%M:%S")
    auto = auto_instance()
    if settings.pool_load(auto.root)["pool_sync"]:
        import pool_agent       # 只在号池同步开着时才导入，关着时一行新代码都不走
        pool_agent.tick(out)
        _pool_upgrade(out)      # 客户端自动升级：出什么错都不影响 watch
        return was_off          # 开着时号由池服务管，不走本机自动切换
    if not settings.load(auto.root)["auto_switch"]:
        if not was_off:
            out(i18n.t("cli.watch_off", time=stamp))
        _watch_credits(out, stamp)
        return True
    data = auto.check_once()
    out(i18n.t("cli.watch_line", time=stamp, status=data.get("status") or "-",
               detail=data.get("detail") or ""))
    return False


def _pool_upgrade(out):
    """tick 之后检查一次客户端要不要升级（自己限频、自己看开关）。"""
    try:
        import pool_upgrade
        pool_upgrade.run(out)
    except Exception as exc:        # 不让升级检查拖垮 watch，但要留一行原因（只有异常类型，不带内容）
        out(i18n.t("pool.upgrade_error", kind=type(exc).__name__))


def _upgrade_restart(out):
    """升级已换好程序文件：交给服务管理器重启（退出码 75），手动前台跑的只提醒一次、不强退。"""
    mod = sys.modules.get("pool_upgrade")
    if mod is None or not mod.restart_pending():
        return
    if mod.managed_by_service():
        out(i18n.t("pool.upgrade_restarting"))
        raise SystemExit(mod.RESTART_CODE)
    if mod.take_manual_notice():
        out(i18n.t("pool.upgrade_manual_restart"))


def watch_quick(out):
    """两次完整检查之间的每分钟轻量检查：只在号池同步开着时做，别的情况什么都不做。"""
    if settings.pool_load(auto_instance().root)["pool_sync"]:
        import pool_agent
        pool_agent.quick_check(out)


QUICK_SECS = 60


def _is_linux():
    return sys.platform.startswith("linux")


def cmd_watch(out, stop=None, interval=auto_switch.INTERVAL, quick=QUICK_SECS, clock=time.monotonic):
    """前台常驻：每隔一阵查一次额度，开关打开时到线就切。Ctrl+C 或 SIGTERM 退出。"""
    if not _is_linux():
        return False, i18n.t("cli.watch_linux_only")
    if stop is None:
        stop = threading.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: stop.set())
    was_off = False
    step = min(interval, quick)
    next_full = clock()
    while not stop.is_set():
        try:
            if clock() >= next_full:
                was_off = watch_once(out, was_off)
                next_full = clock() + interval
            else:
                watch_quick(out)
        except Exception as exc:      # 一次出错不让常驻的进程退出，下一轮再试
            out(i18n.t("cli.failed", why=i18n.t("cli.crashed", why=exc)))
        _upgrade_restart(out)
        stop.wait(step)
    return True, i18n.t("cli.watch_stopped")


def run(argv, out=print):
    """跑一条命令，返回退出码：0 成功、1 失败、2 用法不对。失败也不抛异常出去。"""
    cmd, rest = (argv[0], list(argv[1:])) if argv else ("", [])
    try:
        if cmd == "list" and rest in ([], ["--cached"]):
            ok, msg = cmd_list(out, cached=bool(rest))
        elif cmd == "status" and rest in ([], ["--cached"]):
            ok, msg = cmd_status(out, cached=bool(rest))
        elif cmd == "refresh" and not rest:
            ok, msg = cmd_refresh(out)
        elif cmd == "use" and len(rest) == 1:
            ok, msg = cmd_use(rest[0])
        elif cmd == "use-slot" and len(rest) == 2:
            ok, msg = cmd_use_slot(rest[0], rest[1])
        elif cmd == "file-key" and len(rest) == 1 and rest[0] in ("enable", "status"):
            ok, msg = cmd_file_key(rest[0], out)
        elif cmd == "watch" and not rest:
            ok, msg = cmd_watch(out)
        elif cmd == "settings" and not rest:
            ok, msg = cmd_settings(out)
        elif cmd == "set" and len(rest) == 2 and rest[0] in SET_KEYS:
            ok, msg = cmd_set(*rest)
        elif cmd == "rename" and len(rest) == 2:
            ok, msg = cmd_rename(*rest)
        elif cmd == "forget" and len(rest) in (1, 2) and rest.count("--yes") == len(rest) - 1:
            ok, msg = cmd_forget([a for a in rest if a != "--yes"][0], "--yes" in rest)
        elif cmd == "save" and len(rest) <= 1:
            ok, msg = cmd_save(*rest)
        elif cmd == "pool":
            import pool_cmd
            return pool_cmd.run(rest, out)
        elif cmd == "login" and not rest:
            ok, msg = cmd_login()
        elif cmd == "export" and rest:
            ok, msg = cmd_export(rest[0], rest[1:])
        elif cmd == "import" and len(rest) == 1:
            ok, msg = cmd_import(rest[0])
        else:
            out(i18n.t("cli.usage"))
            out(i18n.t("pool.usage"))
            return 2
    except KeyboardInterrupt:     # 口令提示处按 Ctrl+C：报已取消，不打栈
        out(i18n.t("cli.failed", why=i18n.t("cli.cancelled")))
        return 1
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