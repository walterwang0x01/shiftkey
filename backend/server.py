"""账号切换 App 的后台 —— Kiro Crew App。

把一个 Kiro 账号的完整登录状态整套备份/还原，实现免扫码切换。
一个账号 = 系统钥匙串两条凭证 + data.sqlite3 的 auth_kv 表 + state 身份键。

Kiro Crew 会把 /apps/shiftkey/api/* 的请求代理到本进程（前缀已剥掉），
所以这里看到的路径是从根开始的：/health, /api/list, /api/save ...
仅监听本机回环地址。

路由：GET_ROUTES / POST_ROUTES 把「路径 → 处理函数」钉在一张表里；处理函数
收 Handler 实例（读 body/query 用），返回 (http 状态码, 回给页面的内容)。
验签（_guard）和 /health 探活留在 Handler 里，别的分支逻辑都在处理函数里。
"""
from __future__ import annotations

import base64
import json
import os
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import account_store
import backup_crypto
import bridge_accounts
import bridge_vendors
import pool_state
import auto_switch
import crew_account
import crew_vault
import diagnose
import export_import
import feishu
import i18n
import login_flow
import login_settings
import manual_switch
import notes
import os_mac
import os_select
import pool_credits
import private_browser
import profile_picker
import proxy_guard
import regions
import running_check
import settings
import update_check
import usage_export
import usage_curve
import usage

PORT = int(os.environ.get("PORT", 9100))
APP_NAME = os.environ.get("KIROCREW_APP_NAME", "shiftkey")

HOME = os.path.expanduser("~")


def _os_module():
    """选系统模块；系统没有对应模块时暂用 Mac 的（和现在的行为一样）。"""
    return os_select.load()[0] or os_mac


OS = _os_module()
APP_SUPPORT = OS.kiro_data_dir()
DB = OS.kiro_db_path()
STORE = os.path.join(HOME, ".shiftkey", "accounts")

# 选文件导入时解码后的上限
MAX_IMPORT_BYTES = 2 * 1024 * 1024


def _kiro_cli():
    """kiro-cli 的位置；哪里都找不到就返回名字，让调用时自己报错。"""
    return OS.find_kiro_cli() or "kiro-cli"


KIRO_CLI = _kiro_cli()

# 测试会把 STORE_OBJ 换成一个指向临时目录的实例
STORE_OBJ = account_store.AccountStore(root=STORE, db_path=DB, cli_path=KIRO_CLI)


def store():
    return STORE_OBJ


def restart_notice():
    """切换成功后的说明：新对话用新号，开着的对话发下一条消息时换。按后台语言出。"""
    return i18n.t("server.restart_notice_1") + i18n.t("server.restart_notice_2")

def region_notice(label):
    """只换区域（不动账号）后的说明，按后台语言出。"""
    return i18n.t("server.region_notice_1", label=label) + i18n.t("server.region_notice_2")

# 测试会把换成假的检查函数
RUNNING_CHECK = running_check.check_running

# 在伪终端里列出、切换 Kiro 区域（测试会换成假的）
PROFILE_PICKER = profile_picker

# 登录流程实例在第一次用到时创建（测试会直接替换成假的）
LOGIN_FLOW = None


# 额度快用完时自动换 kiro-cli 的账号或区域（测试会直接替换成假的）
AUTO = None

# 账号池的额度、提醒和下一格（测试会直接替换成假的）
POOL_STATE = None

# 账号池里每个账号 × 每个区域的额度（测试会直接替换成假的）
POOL = None


def pool_state_instance():
    global POOL_STATE
    if POOL_STATE is None:
        POOL_STATE = pool_state.PoolState(store(), KIRO_CLI, PROFILE_PICKER)
    elif POOL_STATE.store is not store():
        POOL_STATE.store = store()
    return POOL_STATE


def _after_auto_switch():
    pool_instance().refresh_in_background()
    crew_vault.request_sync(force_account=True)


def auto_instance():
    """自动切换。持 PoolState 的锁，第一次用到时才建。"""
    global AUTO
    if AUTO is None:
        AUTO = auto_switch.AutoSwitch(
            pool_state_instance(), lambda: pool_instance().read_current(),
            terminal=auto_switch.terminal_busy, crew=auto_crew_busy,
            on_switched=_after_auto_switch)
    return AUTO


def pool_instance():
    global POOL
    if POOL is None:
        POOL = pool_credits.PoolCredits(store(), pool_state_instance())
    else:
        if POOL.store is not store():
            POOL.store = store()
        if POOL.pool_state is not pool_state_instance():
            POOL.pool_state = pool_state_instance()
    return POOL


def pool_view():
    state = pool_state_instance().view()
    state["pool_refreshing"] = pool_instance().lock.locked()
    state.update(auto_instance().status_view())
    return state


def settings_view():
    """GET /api/settings：给页面的设置摘要。feishu 只返回设没设、地址末 4 位、带不带签名。"""
    cfg = settings.load(pool_state_instance().root)
    feishu = cfg.get("feishu") or {}
    webhook = feishu.get("webhook") or ""
    return {"auto_switch": cfg["auto_switch"], "threshold": cfg["threshold"],
            "threshold_amount": cfg["threshold_amount"],
            "manual_switch_gate": cfg["manual_switch_gate"],
            "order": list(cfg["order"]), "skip": list(cfg["skip"]),
            "hidden": list(cfg["hidden"]),
            "full_use": list(cfg["full_use"]),
            "pick": cfg.get("pick", "order"),
            "update_check": cfg["update_check"],
            "language": cfg["language"], "ui_lang": cfg["ui_lang"],
            "pinned_tools": list(cfg["pinned_tools"]),
            "feishu": {"set": bool(webhook),
                       "tail": webhook[-4:] if webhook else "",
                       "signed": bool(feishu.get("secret"))}}


def _check_in_background(force=False):
    """马上在后台查一次额度（自动切换开着时可能切换）。"""
    threading.Thread(target=lambda: auto_instance().check_once(force=force),
                     daemon=True).start()


def diagnose_state():
    """运行只读一键自检；测试可以替换本函数以避开任何真实命令或连接。"""
    return diagnose.run(
        store=store(), root=pool_state_instance().root or pool_state.ROOT,
        cli_runner=store().kiro_cli, connector=diagnose.socket_connect,
        gateway_env=os.environ, gateway_opener=running_check._default_open)


def on_relogin_saved(name):
    """重新登录成功后立即在后台刷新账号池，清掉这一格旧的登录过期状态。"""
    pool_instance().refresh_in_background()
    return name


def login_flow_instance():
    global LOGIN_FLOW
    if LOGIN_FLOW is None:
        LOGIN_FLOW = login_flow.LoginFlow(store(), KIRO_CLI, on_relogin=on_relogin_saved)
    elif LOGIN_FLOW.store is not store():
        LOGIN_FLOW.store = store()
    return LOGIN_FLOW


def running_state():
    """运行检查。检查函数本身出异常也当忙，绝不放行。"""
    try:
        state = RUNNING_CHECK()
    except Exception:
        return {"busy": True, "kind": "unreadable",
                "reason": i18n.t("running_check.check_failed"),
                "why": i18n.t("running_check.why_check_failed"), "sessions": []}
    if not isinstance(state, dict) or "busy" not in state:
        return {"busy": True, "kind": "unreadable",
                "reason": i18n.t("server.check_result_bad_shape"),
                "why": i18n.t("server.why_check_result_bad_shape"), "sessions": []}
    return state


def running_view():
    """GET /api/running：只回个数和种类，不回标题（sessions 里的 title 不给页面）。"""
    state = running_state()
    running = state.get("running")
    if not isinstance(running, int) or isinstance(running, bool):
        running = len(state.get("sessions") or [])
    return {"busy": bool(state.get("busy")), "kind": state.get("kind") or "",
            "reason": state.get("reason") or "", "running": running,
            "chats": int(state.get("chats") or 0)}


def busy_reply(state):
    """409：告诉页面是哪一种忙、有几个在跑，最多列 5 个会话，其余只给个数。"""
    sessions = [{"key": str(s.get("key") or ""), "title": str(s.get("title") or "")[:60]}
                for s in (state.get("sessions") or []) if isinstance(s, dict)]
    return {"ok": False, "busy": True, "kind": state.get("kind") or "",
            "reason": state.get("reason") or i18n.t("server.tasks_running"),
            "running": crew_count(state), "sessions": sessions[:5],
            "more": max(0, len(sessions) - 5)}


def forced_manual_note(state):
    """手动切换时 Crew 在忙，切成功后记进最近记录的那一句：只写个数，不写标题。"""
    kind = (state or {}).get("kind") or ""
    if kind == "running":
        return i18n.t("server.forced_manual", count=crew_count(state))
    if kind == "subagents":
        return i18n.t("server.forced_manual_subagents", count=crew_count(state))
    if kind == "unseen":
        return i18n.t("server.forced_manual_unseen")
    if kind == "unreadable":
        return i18n.t("server.forced_manual_unreadable")
    return ""


def manual_gate_reply():
    """手动切换的门禁：开着时先读一次现在这格的用量，该拦就回一段说明。

    开关关着（默认）时一步都不多做；读不到用量也不拦，切照旧。
    """
    cfg = settings.load(pool_state_instance().root)
    if not cfg["manual_switch_gate"]:
        return ""
    return manual_switch.gate_msg(pool_instance().read_current, cfg)


def switch_changes_nothing(name):
    """切到这一份备份是不是真的一点没变：同一份账号，而且存的区域就是现在的区域。

    区域要求两边都有、而且相等；备份里没记区域时切过去区域还是空的，算变了，照旧
    记一笔。只有「切了也白切」才不记那一笔「仍然切了」。查号、读备份出错都当 False
    （照旧记一笔），切换本身照常进行，不会因为这里的查询卡住。
    """
    try:
        same = False
        for acc in store().list_accounts().get("accounts", []):
            if acc.get("name") == name:
                same = bool(acc.get("same_login"))
                break
        if not same:
            return False
        stored = store().backup_profile(name)["arn"]
        current = store().current_profile()["arn"]
        # 两边都空不叫「没变」：那份备份没记区域，切过去区域还是空的，照样记一笔。
        return bool(stored) and stored == current
    except Exception:
        return False


def log_manual_force(text):
    """把手动强切那一笔记进最近记录；记不进去也不影响已经切好的号。"""
    log_pool_note(text)


def log_pool_note(text):
    """把一句话记进账号池的最近记录；记不进去也不影响已经做完的事。"""
    if not text:
        return
    state = pool_state_instance()
    try:
        with state.lock:
            data = pool_state.load(state.root)
            state._log(data, text)
            pool_state.save(data, state.root)
    except Exception:
        pass


def auto_crew_busy():
    """只看 Kiro Crew 能不能切。返回不能切的原因，能切就返回空串。

    Crew 跟着 kiro-cli 用同一个登录时，切 kiro-cli 就是切 Crew，所以 Crew 有任务
    在跑也不切。读不到 Crew 的运行状态也当有任务，不切。说法按 kind 出，不拿
    翻译后的文字拼；返回的原因带上 kind，强切提醒就知道该接哪一句。"""
    state = running_state()
    if not state.get("busy"):
        return ""
    kind = state.get("kind") or ""
    if kind == "running":
        return auto_switch.Blocked(auto_switch.BLOCK_CREW,
                                   i18n.t("server.crew_running", count=crew_count(state)))
    if kind == "subagents":
        return auto_switch.Blocked(auto_switch.BLOCK_CREW,
                                   i18n.t("server.crew_subagents", count=crew_count(state)))
    if kind == "unseen":
        return auto_switch.Blocked(auto_switch.BLOCK_CREW_UNSEEN,
                                   i18n.t("auto_switch.crew_unseen"))
    why = state.get("why") or i18n.t("running_check.why_check_failed")
    return auto_switch.Blocked(auto_switch.BLOCK_CREW,
                               i18n.t("server.crew_unreadable", why=why))


def crew_count(state):
    """在跑的任务个数：running 是对话数，subagents 是子代理数。"""
    if (state.get("kind") or "") == "subagents":
        n = state.get("subagents")
    else:
        n = state.get("running")
    if isinstance(n, int) and not isinstance(n, bool):
        return n
    return len(state.get("sessions") or [])


def auto_busy():
    """终端和 Kiro Crew 都空着才能切。等待轮询的兜底检查。"""
    why = auto_switch.terminal_busy()
    if why:
        return why
    return auto_crew_busy()


def current_credits():
    """kiro-cli 现在这个账号、这个区域的额度：就是账号池里那一格的读数。

    以前读的是 Kiro Crew 的额度缓存。Crew 用它自己的登录时，那个数是 Crew 那个号的，
    不一定是 kiro-cli 这个号的，所以不再用它。"""
    who = store().current_for_display()
    arn = store().current_profile()["arn"]
    region = profile_picker.region_of(arn) if arn else ""
    out = {"available": False, "region": region,
           "label": regions.kiro_label(region) if region else "", "email": who.get("email") or ""}
    if not out["email"] or not arn:
        out["reason"] = i18n.t("pool_credits.not_logged_in")
        return out
    data = pool_state.load(pool_state_instance().root)
    key = pool_state.slot_key(out["email"], arn)
    reading, error = data["readings"].get(key), data["errors"].get(key)
    if reading:
        out.update(available=True, used=reading.get("used"), limit=reading.get("limit"),
                   remaining=reading.get("remaining"), percentage=reading.get("percentage"),
                   plan=reading.get("plan") or "", resets=reading.get("resets") or "",
                   overage=reading.get("overage_used") or 0, seen_at=reading.get("seen_at"))
        if error:
            out["stale"] = error.get("text") or ""
        return out
    out["reason"] = (error.get("text") if error else "") or i18n.t("server.reading_credits")
    return out


def expired_login_emails():
    """按账号池持久化的 ApiError.kind 找出登录过期邮箱，绝不根据中文文案猜测。"""
    errors = pool_state.load(pool_state_instance().root)["errors"]
    return pool_state.expired_login_emails(errors)


def crew_account_state():
    """Kiro Crew 自己用的账号，和 kiro-cli 的、和上次切换目标比一比。只读。"""
    crew = crew_account.fetch()
    cli = store().current_for_display()
    arn = store().current_profile()["arn"]
    cli_region = profile_picker.region_of(arn) if arn else ""
    target = (store().last_switch() or {}).get("email") or ""
    out = crew_account.compare(crew, cli.get("email") or "", cli_region, target)
    out["region_label"] = regions.kiro_label(out.get("region") or "") if out.get("region") else ""
    out["target_email"] = target
    # Crew 0.17 只认自己库里的登录：发现 Crew 没登录或跟 kiro-cli 不是一个账号，叫后台对账线程同步
    if out.get("signed_in") is False or out.get("matches_cli") is False:
        crew_vault.request_sync(force_account=out.get("matches_cli") is False)
    return out


def switch_region(arn):
    """换 Kiro 区域。返回 (http 状态码, 回给页面的内容)。调用方已经确认没有任务在跑。"""
    label = regions.kiro_label(profile_picker.region_of(arn)) or i18n.t("server.this_region")
    if store().current_profile()["arn"] == arn:
        return 200, {"ok": True, "msg": i18n.t("server.already_this_region", label=label), "notice": ""}
    OS = os_select.current()
    # 只有 Windows 没有 POSIX 伪终端，才直写 state 表；Linux 的 PICK_STATE 是给
    # kiro-cli 自己的 TUI 读的，切区域仍要走 kiro-cli 选择器。
    if (getattr(OS, "PLATFORM", "") == "win32"
            and hasattr(store(), "set_profile_state")):
        ok, msg = store().set_profile_state(arn)
    else:
        ok, msg = PROFILE_PICKER.select_profile(KIRO_CLI, arn)
    # 换没换成以 kiro-cli 数据库为准，不信按键那一步自己说的
    if store().current_profile()["arn"] != arn:
        return 200, {"ok": False, "msg": ((msg or i18n.t("pool_state.cli_switch_failed"))
                                      + i18n.t("server.region_unchanged_suffix"))}
    pool_instance().refresh_in_background()
    pool_state_instance().write_state()
    crew_vault.request_sync(force_account=True)
    # 这个账号的备份也跟着记下新区域，以后切回这个账号时还是这个区域
    note = ""
    name = store().primary_backup(account_store.login_key(store().current_for_display()))
    if name:
        saved, why = store().update_backup(name)
        note = (i18n.t("server.backup_updated", name=name) if saved
                else i18n.t("server.backup_not_updated", name=name, why=why))
    return 200, {"ok": True, "msg": i18n.t("server.switched_region_msg", label=label, note=note),
                 "notice": region_notice(label)}


# ---------- 路由处理函数：收 Handler，返回 (状态码, 内容) ----------

def _get_list(h):
    if not os.path.isfile(store().db_path):
        return 200, {"current_email": "", "accounts": [],
                     "error": i18n.t("server.kiro_db_missing")}
    data = pool_state.load(pool_state_instance().root)
    expired = pool_state.expired_login_emails(data.get("errors", {}))
    payload = store().list_accounts()
    for account in payload.get("accounts", []):
        account["login_expired"] = (account.get("email") or "").lower() in expired
    payload["confirm_notice"] = running_check.confirm_notice()
    payload["last_switch"] = store().last_switch()
    payload["switch_state"] = store().switch_state()
    return 200, payload


def _get_profiles(h):
    who = store().current_for_display()
    if not who.get("email"):
        return 200, {"ok": False, "msg": i18n.t("profile_picker.not_logged_in"), "profiles": []}
    ok, msg, items = PROFILE_PICKER.list_profiles(KIRO_CLI)
    current = store().current_profile()["arn"]
    readings = pool_state.load(pool_state_instance().root)["readings"]
    for item in items:
        item["active"] = bool(item.get("active")) or item.get("arn") == current
        # 每个区域的额度：账号池里这个账号这一格的读数
        item["credits"] = readings.get(pool_state.slot_key(who["email"], item.get("arn")))
    return 200, {"ok": ok, "msg": msg, "profiles": items, "current_arn": current}


def _get_credits(h):
    return 200, current_credits()


def _get_crew_account(h):
    return 200, crew_account_state()


def _get_pool(h):
    return 200, pool_view()


def _get_regions(h):
    current = store().current_for_display()
    return 200, {"regions": list(regions.REGIONS),
                 "current": current.get("region", "")}


def _get_diagnose(h):
    return 200, diagnose_state()


def _get_settings(h):
    return 200, settings_view()


def _get_update(h):
    return 200, update_check.view(pool_state.ROOT)


def _get_login_company_link(h):
    return 200, dict(login_settings.load(), ok=True)


def _get_login_status(h):
    sid = ""
    if "?" in h.path:
        query = h.path.split("?", 1)[1]
        for part in query.split("&"):
            if part.startswith("id="):
                sid = part[3:]
    session = login_flow_instance().poll(sid)
    if session is None:
        return 404, {"ok": False, "msg": i18n.t("route.no_such_login_flow")}
    return 200, {"ok": True, "session": session}


def _get_usage_curve(h):
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(h.path).query)
    names = query.get("name") or []
    wanted = query.get("days") or []
    if len(names) != 1 or len(wanted) != 1:
        return 400, {"ok": False, "msg": i18n.t("usage_curve.bad")}
    name, days = names[0], wanted[0]
    if not account_store.NAME_RE.match(name) or days not in ("7", "30"):
        return 400, {"ok": False, "msg": i18n.t("usage_curve.bad")}
    if not store().exists(name):
        return 404, {"ok": False, "msg": i18n.t("login_flow.no_backup", name=name)}
    try:
        # 和 /api/usage-export 一样把 root 传进去：读的是同一份 daily.json
        found = usage_curve.curve(store(), name, int(days), root=pool_state.ROOT)
        reply = {"ok": True, "name": name, "days": found["days"],
                 "series": found["series"]}
    except Exception:
        return 500, {"ok": False, "msg": i18n.t("usage_curve.failed")}
    return 200, reply


def _post_save(h):
    data = h._read_json()
    name = str(data.get("name", "")).strip()
    # 不给名字是「备份当前」：这个账号存过就更新那一份，没存过才新建
    if not name:
        ok, msg, saved = store().save_current()
        return 200, {"ok": ok, "msg": msg, "name": saved}
    if not account_store.NAME_RE.match(name):
        return 400, {"ok": False, "msg": i18n.t("route.bad_account_name")}
    # 给了名字是「更新备份」：只能用同一个账号的当前登录去更新
    ok, msg = store().update_backup(name)
    return 200, {"ok": ok, "msg": msg, "name": name if ok else ""}


def _post_profile(h):
    data = h._read_json()
    arn = str(data.get("arn", "") or "").strip()
    if not profile_picker.ARN_RE.match(arn):
        return 400, {"ok": False, "msg": i18n.t("route.unknown_region")}
    state = running_state()
    force = data.get("force") is True
    if state.get("busy") and not force:
        return 409, busy_reply(state)
    before = store().current_profile()["arn"]
    code, reply = switch_region(arn)
    if force and reply.get("ok") and before != arn:
        log_manual_force(forced_manual_note(state))
    return code, reply


def _post_login_start(h):
    data = h._read_json()
    name = str(data.get("name", "")).strip()
    mode = str(data.get("mode", "") or "add").strip() or "add"
    if mode not in login_flow.MODES:
        return 400, {"ok": False, "msg": i18n.t("route.unknown_mode")}
    raw_region = str(data.get("region", "") or "").strip()
    region = regions.normalize(raw_region)
    if raw_region and not region:
        return 400, {"ok": False, "msg": i18n.t("region.bad_shape")}
    # 登录新账号在单独的 HOME 里做，不影响正在跑的任务，所以不做运行检查
    typed = ""
    if mode == "add":
        typed = data.get("start_url", "")
        typed = typed.strip() if isinstance(typed, str) else typed
    if typed:
        # 填了公司登录链接：先校验，不合格不启动、不记住
        start_url, bad = login_settings.normalize(typed)
        if bad:
            return 400, {"ok": False, "msg": bad}
    else:
        current = store().current_for_display()
        start_url = current.get("startUrl", "")
    ok, msg, session = login_flow_instance().start(
        region=region, start_url=start_url, mode=mode, name=name)
    if ok and typed:
        try:
            login_settings.save(start_url, region)
        except OSError:
            pass
    return 200 if ok else 400, {"ok": ok, "msg": msg, "session": session}


def _post_login_forget(h):
    try:
        login_settings.forget()
    except OSError:
        return 500, {"ok": False, "msg": i18n.t("route.clear_failed")}
    return 200, {"ok": True}


def _post_login_open_private(h):
    data = h._read_json()
    # 只打开这个登录流程自己的验证链接，不接受页面传来的网址
    sid = str(data.get("id", "")).strip()
    url = login_flow_instance().waiting_url(sid)
    if url is None:
        return 404, {"ok": False, "msg": i18n.t("route.no_such_login_flow")}
    if not url:
        return 400, {"ok": False, "msg": i18n.t("route.no_login_link_yet")}
    if not login_flow_instance().can_open_private(sid):
        return 400, {"ok": False, "msg": i18n.t("route.incognito_only_when_waiting")}
    ok, msg, window = private_browser.open_private(url)
    if ok:
        login_flow_instance().remember_private_window(sid, window)
    return 200 if ok else 400, {"ok": ok, "msg": msg}


def _post_login_cancel(h):
    data = h._read_json()
    sid = str(data.get("id", "")).strip()
    session = login_flow_instance().cancel(sid)
    if session is None:
        return 404, {"ok": False, "msg": i18n.t("route.no_such_login_flow")}
    return 200, {"ok": True, "session": session}


def _post_use(h):
    data = h._read_json()
    name = str(data.get("name", "")).strip()
    if not account_store.NAME_RE.match(name):
        return 400, {"ok": False, "msg": i18n.t("route.account_name_invalid")}
    state = running_state()
    force = data.get("force") is True
    if state.get("busy") and not force:
        return 409, busy_reply(state)
    blocked = manual_gate_reply()
    if blocked:
        return 200, {"ok": False, "busy": False, "msg": blocked,
                     "notice": ""}
    unchanged = switch_changes_nothing(name)
    ok, msg, reverted = manual_switch.use_account_checked(store(), name)
    if ok:
        if not unchanged:
            log_manual_force(forced_manual_note(state))
        pool_instance().refresh_in_background()
        pool_state_instance().write_state()
        crew_vault.request_sync(force_account=True)
    elif reverted or getattr(msg, "kind", ""):
        # 没生效、已经换回：这一笔也记进最近记录（手动切换不推提醒）
        log_pool_note(msg)
    return 200, {"ok": ok, "busy": False, "msg": msg,
                 "notice": restart_notice() if ok else ""}


def _post_use_slot(h):
    data = h._read_json()
    name = str(data.get("name", "")).strip()
    arn = str(data.get("arn", "") or "").strip()
    if not account_store.NAME_RE.match(name):
        return 400, {"ok": False, "msg": i18n.t("route.account_name_invalid")}
    if not profile_picker.ARN_RE.match(arn):
        return 400, {"ok": False, "msg": i18n.t("route.unknown_region")}
    source = pool_state_instance()
    slot = next((s for s in source.pool()
                 if s["name"] == name and s["arn"] == arn), None)
    if slot is None:
        return 400, {"ok": False, "msg": i18n.t("route.slot_not_in_pool")}
    if slot["email"].lower() in expired_login_emails():
        return 400, {"ok": False, "msg": i18n.t("route.login_expired")}
    state = running_state()
    force = data.get("force") is True
    if state.get("busy") and not force:
        return 409, busy_reply(state)
    blocked = manual_gate_reply()
    if blocked:
        return 200, {"ok": False, "busy": False, "msg": blocked,
                     "notice": ""}
    ok, msg = source.use_slot(name, arn)
    # 「已是这一格」认的是键，不是翻译后的文字
    already = ok and msg == pool_state.ALREADY_THIS_SLOT
    if ok and not already:
        log_manual_force(forced_manual_note(state))
    if not ok and msg == pool_state.SWITCH_BUSY:
        text = i18n.t(msg)
        return 409, {"ok": False, "busy": True, "msg": text,
                     "reason": text, "sessions": []}
    if ok:
        pool_instance().refresh_in_background()
        if not already:
            crew_vault.request_sync(force_account=True)
    notice = restart_notice() if ok and not already else ""
    if already:
        msg = i18n.t(msg)   # 回包里的字和原来一样
    return 200, {"ok": ok, "busy": False, "msg": msg, "notice": notice}


def _post_pool_refresh(h):
    if not pool_instance().refresh_in_background():
        return 200, {"ok": True, "msg": i18n.t("route.pool_refreshing")}
    return 200, {"ok": True, "msg": i18n.t("route.pool_refresh_started")}


def _post_auto_switch(h):
    data = h._read_json()
    on = data.get("enabled")
    if not isinstance(on, bool):
        return 400, {"ok": False, "msg": i18n.t("route.enabled_not_bool")}
    auto_instance().set_enabled(on)
    pool_state_instance().write_state()
    if on:
        _check_in_background()          # 打开就先查一次，不用等 10 分钟
    return 200, {"ok": True, "msg": i18n.t("route.auto_switch_on") if on else i18n.t("route.auto_switch_off"),
                 "state": pool_view()}


def _post_auto_switch_check(h):
    if auto_instance().lock.locked():
        return 200, {"ok": True, "msg": auto_switch.check_in_progress_msg()}
    _check_in_background(force=True)
    return 200, {"ok": True, "msg": i18n.t("route.check_started")}


def _post_settings(h):
    data = h._read_json()
    # 只接受这几项；任何一项不合格就整份不保存
    accepted, bad = settings.validate(data)
    if bad:
        return 400, {"ok": False, "msg": bad}
    if accepted:
        settings.save(accepted, pool_state_instance().root)
        pool_state_instance().write_state()
        if "ui_lang" in accepted:
            i18n.set_ui_lang(accepted["ui_lang"])
    return 200, {"ok": True, "msg": i18n.t("route.settings_saved"),
                 "settings": settings_view()}


def _post_feishu(h):
    data = h._read_json()
    webhook = str(data.get("webhook", "") or "").strip()
    secret = data.get("secret")
    secret = secret if isinstance(secret, str) else ""
    bad = feishu.validate_webhook(webhook)
    if bad:
        return 400, {"ok": False, "msg": bad}
    bad = feishu.validate_secret(secret)
    if bad:
        return 400, {"ok": False, "msg": bad}
    settings.save({"feishu": {"webhook": webhook, "secret": secret}},
                  pool_state_instance().root)
    return 200, {"ok": True, "msg": i18n.t("route.feishu_saved"),
                 "settings": settings_view()}


def _post_feishu_test(h):
    feishu_cfg = settings.load(pool_state_instance().root).get("feishu") or {}
    webhook = feishu_cfg.get("webhook") or ""
    if not webhook:
        return 400, {"ok": False, "msg": i18n.t("route.feishu_not_set")}
    ok, why = feishu.send(i18n.t("server.feishu_test_text"), webhook,
                          feishu_cfg.get("secret") or None)
    return 200, {"ok": ok,
                 "msg": i18n.t("route.feishu_test_sent") if ok
                 else i18n.t("pool_state.feishu_failed_log", why=why)}


def _post_feishu_clear(h):
    settings.save({"feishu": {}}, pool_state_instance().root)
    return 200, {"ok": True, "msg": i18n.t("route.feishu_cleared"),
                 "settings": settings_view()}


def _post_usage_export(h):
    data = h._read_json()
    range_name = str(data.get("range", "") or "")
    try:
        path, rows = usage_export.export_usage(store(), range_name,
                                               root=pool_state.ROOT)
    except export_import.ExportError as e:
        return 400, {"ok": False, "msg": str(e)}
    except Exception:
        return 500, {"ok": False,
                     "msg": i18n.t("usage_export.failed")}
    return 200, {"ok": True, "path": path, "rows": rows}


def _post_update_check(h):
    result = update_check.check(pool_state.ROOT)
    return 200, {"ok": True, "update": result}


def _post_rename(h):
    data = h._read_json()
    name = str(data.get("name", "")).strip()
    new_name = str(data.get("new_name", "")).strip()
    if not account_store.NAME_RE.match(name):
        return 400, {"ok": False, "msg": i18n.t("route.account_name_invalid")}
    ok, msg = store().rename_account(name, new_name)
    if ok:
        settings.follow_account(name, new_name, pool_state_instance().root)
    return 200 if ok else 400, {"ok": ok, "msg": msg}


def _post_remove(h):
    data = h._read_json()
    name = str(data.get("name", "")).strip()
    if not account_store.NAME_RE.match(name):
        return 400, {"ok": False, "msg": i18n.t("route.account_name_invalid")}
    ok, msg = store().remove_account(name)
    if ok:
        settings.follow_account(name, None, pool_state_instance().root)
    return 200, {"ok": ok, "msg": msg}


def _post_note(h):
    data = h._read_json()
    name = str(data.get("name", "")).strip()
    if not account_store.NAME_RE.match(name):
        return 400, {"ok": False, "msg": i18n.t("route.account_name_invalid")}
    if not store().exists(name):
        return 400, {"ok": False, "msg": i18n.t("login_flow.no_backup", name=name)}
    text = data.get("note")
    ok, msg = notes.write(store(), name, text if isinstance(text, str) else "")
    return 200 if ok else 400, {"ok": ok, "msg": msg, "note": notes.read(store(), name)}


def _post_export(h):
    data = h._read_json()
    password = str(data.get("password", "") or "")
    if not password:
        return 400, {"ok": False, "msg": i18n.t("route.password_required")}
    try:
        path, size = export_import.ExportImport(store()).export_to_file(password)
    except export_import.ExportError as e:
        return 400, {"ok": False, "msg": str(e)}
    except Exception:
        return 500, {"ok": False, "msg": i18n.t("usage_export.failed")}
    return 200, {"ok": True, "path": path, "size": size,
                 "msg": i18n.t("server.exported_to", path=path)}


def _post_import(h):
    data = h._read_json()
    password = str(data.get("password", "") or "")
    path = str(data.get("path", "") or "").strip()
    file_b64 = str(data.get("file_b64", "") or "")
    file_name = str(data.get("file_name", "") or "")
    if not password:
        return 400, {"ok": False, "msg": i18n.t("route.password_required")}
    if file_b64:
        try:
            blob = base64.b64decode(file_b64, validate=True)
        except Exception:
            return 400, {"ok": False, "msg": i18n.t("server.bad_file_content")}
        if len(blob) > MAX_IMPORT_BYTES:
            return 400, {"ok": False, "msg": i18n.t("server.file_too_big")}
    elif path:
        try:
            with open(os.path.expanduser(path), "rb") as f:
                blob = f.read()
        except Exception:
            return 400, {"ok": False, "msg": i18n.t("server.file_unreadable")}
    else:
        return 400, {"ok": False, "msg": i18n.t("server.no_file_or_path")}
    try:
        result = export_import.ExportImport(store()).import_bytes(blob, password)
    except export_import.ExportError as e:
        return 400, {"ok": False, "msg": str(e)}
    except Exception:
        return 500, {"ok": False, "msg": i18n.t("server.import_failed")}
    msg = export_import.import_message(result)
    if file_name:
        msg = i18n.t("server.imported_from", name=file_name, msg=msg)
    return 200, {"ok": True, "msg": msg, **result}


# ---------- 模型网关（bridge，P1 只读三件套 + 账号增删） ----------
# 账号库路径；生产用默认 ~/.shiftkey/bridge，测试会把它换到临时目录
BRIDGE_ROOT = None


def _bridge_root():
    return BRIDGE_ROOT


def _get_bridge(_h):
    view = bridge_accounts.export_for_ui(root=_bridge_root())
    view["vendors"] = [{"name": n, "enabled": bridge_vendors.get_adapter(n).ENABLED}
                       for n in bridge_vendors.vendor_names()]
    return 200, view


def _post_bridge_add(h):
    data = h._read_json()
    ok, msg, _aid = bridge_accounts.add_account(
        str(data.get("vendor", "")).strip(),
        str(data.get("label", "")).strip(),
        identity=str(data.get("identity", "")).strip(),
        credential=data.get("credential"),
        root=_bridge_root())
    return 200 if ok else 400, {"ok": ok, "msg": msg}


def _post_bridge_remove(h):
    data = h._read_json()
    ok, msg = bridge_accounts.remove_account(str(data.get("id", "")).strip(),
                                             root=_bridge_root())
    return 200 if ok else 400, {"ok": ok, "msg": msg}


def _post_bridge_inspect(h):
    """对一个账号跑 probe + quota，结果写回账号库并返回给页面。"""
    data = h._read_json()
    aid = str(data.get("id", "")).strip()
    probe = bridge_vendors.run_for_account(aid, "probe", root=_bridge_root())
    quota = bridge_vendors.run_for_account(aid, "quota", root=_bridge_root())
    why = probe.get("why") or quota.get("why") or ""
    if not probe.get("ok") or not quota.get("ok"):
        return 200, {"ok": False,
                     "msg": bridge_vendors.why_text(why or "broken"),
                     "probe": {k: v for k, v in probe.items() if k != "text"}}
    return 200, {"ok": True, "msg": "", "probe": probe, "quota": quota}


def _post_bridge_checkin(h):
    data = h._read_json()
    aid = str(data.get("id", "")).strip()
    dry = bool(data.get("dry_run", False))
    if dry:
        accs = {a["id"]: a for a in bridge_accounts.list_accounts(root=_bridge_root())}
        acc = accs.get(aid)
        if not acc:
            return 400, {"ok": False, "msg": i18n.t("bridge.no_account")}
        return 200, {"ok": True, "msg": i18n.t(
            "bridge.checkin_dry", vendor=acc["vendor"], label=acc["label"])}
    result = bridge_vendors.run_for_account(aid, "checkin", root=_bridge_root())
    if result.get("why") == "not_configured":
        accs = {a["id"]: a for a in bridge_accounts.list_accounts(root=_bridge_root())}
        acc = accs.get(aid) or {}
        return 200, {"ok": False, "msg": i18n.t(
            "bridge.checkin_dry", vendor=acc.get("vendor", ""), label=acc.get("label", ""))}
    if result.get("ok"):
        msg = i18n.t("bridge.checkin_already") if result.get("already") \
            else i18n.t("bridge.checkin_done_ok")
        return 200, {"ok": True, "msg": msg}
    return 200, {"ok": False,
                 "msg": i18n.t("bridge.checkin_done_fail",
                               why=bridge_vendors.why_text(result.get("why", "broken")))}


GET_ROUTES = {
    "/api/list": _get_list,
    "/api/bridge": _get_bridge,
    "/api/profiles": _get_profiles,
    "/api/running": lambda h: (200, running_view()),
    "/api/usage": lambda h: (200, {"today": usage.today_usage()}),
    "/api/credits": _get_credits,
    "/api/crew-account": _get_crew_account,
    "/api/pool": _get_pool,
    "/api/regions": _get_regions,
    "/api/diagnose": _get_diagnose,
    "/api/settings": _get_settings,
    "/api/update": _get_update,
    "/api/login/company-link": _get_login_company_link,
    "/api/login/status": _get_login_status,
    "/api/usage-curve": _get_usage_curve,
}

POST_ROUTES = {
    "/api/save": _post_save,
    "/api/bridge/account/add": _post_bridge_add,
    "/api/bridge/account/remove": _post_bridge_remove,
    "/api/bridge/inspect": _post_bridge_inspect,
    "/api/bridge/checkin": _post_bridge_checkin,
    "/api/profile": _post_profile,
    "/api/login/start": _post_login_start,
    "/api/login/company-link/forget": _post_login_forget,
    "/api/login/open-private": _post_login_open_private,
    "/api/login/cancel": _post_login_cancel,
    "/api/use": _post_use,
    "/api/use-slot": _post_use_slot,
    "/api/pool/refresh": _post_pool_refresh,
    "/api/auto-switch": _post_auto_switch,
    "/api/auto-switch/check": _post_auto_switch_check,
    "/api/settings": _post_settings,
    "/api/settings/feishu": _post_feishu,
    "/api/settings/feishu/test": _post_feishu_test,
    "/api/settings/feishu/clear": _post_feishu_clear,
    "/api/usage-export": _post_usage_export,
    "/api/update/check": _post_update_check,
    "/api/rename": _post_rename,
    "/api/remove": _post_remove,
    "/api/note": _post_note,
    "/api/export": _post_export,
    "/api/import": _post_import,
}


# ---------- HTTP ----------
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n > 0 else b""

    def _read_json(self):
        raw = getattr(self, "_body", b"") or b"{}"
        try:
            return json.loads(raw or b"{}")
        except Exception:
            return {}

    def _route(self):
        """去掉查询串和尾部斜杠后的路由路径。"""
        return self.path.split("?", 1)[0].rstrip("/") or "/"

    def _authorized(self):
        """/health 是网关探活用的，必须不验签；其余一律验 v2 签名。"""
        if self.path.split("?", 1)[0] == "/health":
            return True
        return proxy_guard.verify(self.headers, self.command, self.path,
                                  getattr(self, "_body", b""))

    def _guard(self):
        """读原始请求体（签名覆盖 body，必须先读），再验签。"""
        self._body = self._read_body()
        if self._authorized():
            return True
        self._json(401, {"error": "unauthorized"})
        return False

    def do_GET(self):
        if not self._guard():
            return
        if self.path.split("?", 1)[0] == "/health":
            return self._json(200, {"status": "ok", "app": APP_NAME})
        handler = GET_ROUTES.get(self._route())
        if handler is None:
            return self._json(404, {"error": "not found"})
        code, obj = handler(self)
        self._json(code, obj)

    def do_POST(self):
        if not self._guard():
            return
        handler = POST_ROUTES.get(self._route())
        if handler is None:
            return self._json(404, {"ok": False, "msg": i18n.t("server.no_such_route")})
        code, obj = handler(self)
        self._json(code, obj)


class Server(ThreadingHTTPServer):
    allow_reuse_address = not sys.platform.startswith("win")


def make_server(host="127.0.0.1", port=PORT):
    return Server((host, port), Handler)


def prepare_data_dirs(root, store_dir):
    """把数据目录建好并收紧权限：已经是 755 的老目录，启动一次也会变成 700。"""
    account_store.ensure_private_dir(root)
    account_store.ensure_private_dir(store_dir)


def migrate_backups_at_startup(state):
    """启动时把还是明文的备份文件加密迁移；结果记进最近记录。

    钥匙串暂时读不到或钥匙没了时不动任何文件，只记一条，下次启动再试。"""
    try:
        results = store().migrate_backups_to_encrypted()
    except Exception:
        return
    if not results:
        return
    key_failures = {why for _n, _f, ok, why in results
                    if not ok and why in (backup_crypto.MISSING, backup_crypto.UNAVAILABLE)}
    try:
        data = pool_state.load(state.root)
    except Exception:
        return
    if backup_crypto.MISSING in key_failures:
        state._log(data, i18n.t("account_store.migrate_key_missing"))
    elif backup_crypto.UNAVAILABLE in key_failures:
        why = backup_crypto.unavailable_reason(store().keychain_runner)
        state._log(data, i18n.t("account_store.migrate_key_unavailable", why=why))
    for name, filename, ok, why in results:
        if ok or why in (backup_crypto.MISSING, backup_crypto.UNAVAILABLE):
            continue
        if why == "account_store.migrate_verify_failed":
            state._log(data, i18n.t("account_store.migrate_verify_failed",
                                    name=name, filename=filename))
        else:
            state._log(data, i18n.t("account_store.migrate_failed",
                                    name=name, filename=filename))
    try:
        pool_state.save(data, state.root)
    except Exception:
        pass


def restore_ui_lang(root=None):
    """启动时把存着的界面语言交给 i18n：设置里存了 zh/en 就跟着它，
    文件不在或没存过就用中文。页面选好语言后会 POST /api/settings 存进来。"""
    saved = settings.load(root).get("ui_lang", "")
    if saved in ("zh", "en"):
        i18n.set_ui_lang(saved)


if __name__ == "__main__":
    prepare_data_dirs(pool_state.ROOT, STORE)
    restore_ui_lang(pool_state.ROOT)
    store().recover_relogin_leftovers()
    # 明文备份迁移成加密的；结果（失败要保原文件）记进最近记录
    migrate_backups_at_startup(pool_state_instance())
    # 一启动就在后台先查好当前账号：whoami 要联网，慢的时候要 20 秒，别让第一次打开页面干等
    threading.Thread(target=store().current_for_display, daemon=True).start()
    # 自动切换：开着时每 10 分钟查一次，关着时查了也不切
    auto_instance().start()
    # 账号池每个账号、每个区域的额度：启动 5 秒后读一次，之后每 10 分钟一次
    pool_instance().start()
    # 新版本检查：启动 60 秒后查一次，之后每 24 小时一次；设置里可以关掉
    update_check.start(root=pool_state.ROOT)
    print(f"{APP_NAME} backend on port {PORT}")
    make_server().serve_forever()
