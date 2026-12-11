"""账号切换 App 的后台 —— Kiro Crew App。

把一个 Kiro 账号的完整登录状态整套备份/还原，实现免扫码切换。
一个账号 = 系统钥匙串两条凭证 + data.sqlite3 的 auth_kv 表 + state 身份键。

Kiro Crew 会把 /apps/shiftkey/api/* 的请求代理到本进程（前缀已剥掉），
所以这里看到的路径是从根开始的：/health, /api/list, /api/save ...
仅监听本机回环地址。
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
import pool_state
import auto_switch
import crew_account
import diagnose
import export_import
import feishu
import i18n
import login_flow
import login_settings
import notes
import pool_credits
import private_browser
import profile_picker
import proxy_guard
import regions
import running_check
import settings
import switch_check
import update_check
import usage_export
import usage_curve
import usage

PORT = int(os.environ.get("PORT", 9100))
APP_NAME = os.environ.get("KIROCREW_APP_NAME", "shiftkey")

HOME = os.path.expanduser("~")
APP_SUPPORT = os.path.join(HOME, "Library", "Application Support", "kiro-cli")
DB = os.path.join(APP_SUPPORT, "data.sqlite3")
STORE = os.path.join(HOME, ".shiftkey", "accounts")

# 选文件导入时解码后的上限
MAX_IMPORT_BYTES = 2 * 1024 * 1024


def _find_kiro_cli():
    """后台进程的 PATH 未必含 ~/.local/bin，逐个候选位置找 kiro-cli。"""
    import shutil
    cand = shutil.which("kiro-cli")
    if cand:
        return cand
    for p in (
        os.path.join(HOME, ".local", "bin", "kiro-cli"),
        "/usr/local/bin/kiro-cli",
        "/opt/homebrew/bin/kiro-cli",
    ):
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return "kiro-cli"  # 兜底，让它自己报错


KIRO_CLI = _find_kiro_cli()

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

# 测试会替换成假的检查函数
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


def auto_instance():
    """自动切换。持 PoolState 的锁，第一次用到时才建。"""
    global AUTO
    if AUTO is None:
        AUTO = auto_switch.AutoSwitch(
            pool_state_instance(), lambda: pool_instance().read_current(),
            terminal=auto_switch.terminal_busy, crew=auto_crew_busy,
            on_switched=lambda: pool_instance().refresh_in_background())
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
            "order": list(cfg["order"]), "skip": list(cfg["skip"]),
            "full_use": list(cfg["full_use"]),
            "pick": cfg.get("pick", "order"),
            "update_check": cfg["update_check"],
            "language": cfg["language"], "ui_lang": cfg["ui_lang"],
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


def login_taken(name):
    """手动切完马上核对：现在的登录就是这份备份吗。是返回空串，不是返回原因。

    现跑一次 whoami（不用缓存）；读不到邮箱、或者登录的不是这份备份，都算没生效。
    """
    now = store().current()
    if not now.get("email"):
        return i18n.t("switch_check.why_no_whoami")
    if account_store.login_key(now) != account_store.login_key(store().backup_whoami(name)):
        return i18n.t("switch_check.why_other_login")
    return ""


def use_account_checked(name):
    """手动切到这份备份，切完马上核对；没生效就照留底换回。

    返回 (ok, 说明, 换回了没有)：说明在换回时是带 kind 的 Outcome。
    """
    snap = switch_check.take(store())
    ok, msg = store().use_account(name)
    if ok:
        why = login_taken(name)
        if not why:
            return True, msg, False
    else:
        why = msg
        if snap is not None and not switch_check.changed(store(), snap):
            return False, msg, False     # 什么都没写进去，不用换回
    if snap is None:
        return False, why, False
    reverted, _why = switch_check.restore(store(), snap)
    kind = switch_check.REVERTED if reverted else switch_check.REVERT_FAILED
    prof = store().backup_profile(name)
    where = i18n.t("pool_state.where", name=name,
                   region=regions.kiro_label(profile_picker.region_of(prof["arn"])))
    return False, switch_check.outcome(kind, where, why), reverted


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
    return out


def switch_region(arn):
    """换 Kiro 区域。返回 (http 状态码, 回给页面的内容)。调用方已经确认没有任务在跑。"""
    label = regions.kiro_label(profile_picker.region_of(arn)) or i18n.t("server.this_region")
    if store().current_profile()["arn"] == arn:
        return 200, {"ok": True, "msg": i18n.t("server.already_this_region", label=label), "notice": ""}
    ok, msg = PROFILE_PICKER.select_profile(KIRO_CLI, arn)
    # 换没换成以 kiro-cli 数据库为准，不信按键那一步自己说的
    if store().current_profile()["arn"] != arn:
        return 200, {"ok": False, "msg": ((msg or i18n.t("pool_state.cli_switch_failed"))
                                      + i18n.t("server.region_unchanged_suffix"))}
    pool_instance().refresh_in_background()
    pool_state_instance().write_state()
    # 这个账号的备份也跟着记下新区域，以后切回这个账号时还是这个区域
    note = ""
    name = store().primary_backup(account_store.login_key(store().current_for_display()))
    if name:
        saved, why = store().update_backup(name)
        note = (i18n.t("server.backup_updated", name=name) if saved
                else i18n.t("server.backup_not_updated", name=name, why=why))
    return 200, {"ok": True, "msg": i18n.t("server.switched_region_msg", label=label, note=note),
                 "notice": region_notice(label)}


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
        if self._route() == "/api/list":
            if not os.path.isfile(store().db_path):
                return self._json(200, {"current_email": "", "accounts": [],
                                        "error": i18n.t("server.kiro_db_missing")})
            payload = store().list_accounts()
            expired = expired_login_emails()
            for account in payload.get("accounts", []):
                account["login_expired"] = (account.get("email") or "").lower() in expired
            payload["confirm_notice"] = running_check.confirm_notice()
            payload["last_switch"] = store().last_switch()
            payload["switch_state"] = store().switch_state()
            return self._json(200, payload)
        if self._route() == "/api/profiles":
            who = store().current_for_display()
            if not who.get("email"):
                return self._json(200, {"ok": False, "msg": i18n.t("profile_picker.not_logged_in"), "profiles": []})
            ok, msg, items = PROFILE_PICKER.list_profiles(KIRO_CLI)
            current = store().current_profile()["arn"]
            readings = pool_state.load(pool_state_instance().root)["readings"]
            for item in items:
                item["active"] = bool(item.get("active")) or item.get("arn") == current
                # 每个区域的额度：账号池里这个账号这一格的读数
                item["credits"] = readings.get(pool_state.slot_key(who["email"], item.get("arn")))
            return self._json(200, {"ok": ok, "msg": msg, "profiles": items, "current_arn": current})
        if self._route() == "/api/running":
            return self._json(200, running_view())
        if self._route() == "/api/usage":
            return self._json(200, {"today": usage.today_usage()})
        if self._route() == "/api/credits":
            return self._json(200, current_credits())
        if self._route() == "/api/crew-account":
            return self._json(200, crew_account_state())
        if self._route() == "/api/pool":
            return self._json(200, pool_view())
        if self._route() == "/api/regions":
            current = store().current_for_display()
            return self._json(200, {"regions": list(regions.REGIONS),
                                    "current": current.get("region", "")})
        if self._route() == "/api/diagnose":
            return self._json(200, diagnose_state())
        if self._route() == "/api/settings":
            return self._json(200, settings_view())
        if self._route() == "/api/update":
            return self._json(200, update_check.view(pool_state.ROOT))
        if self._route() == "/api/login/company-link":
            return self._json(200, dict(login_settings.load(), ok=True))
        if self._route() == "/api/login/status":
            sid = ""
            if "?" in self.path:
                query = self.path.split("?", 1)[1]
                for part in query.split("&"):
                    if part.startswith("id="):
                        sid = part[3:]
            session = login_flow_instance().poll(sid)
            if session is None:
                return self._json(404, {"ok": False, "msg": i18n.t("route.no_such_login_flow")})
            return self._json(200, {"ok": True, "session": session})
        if self._route() == "/api/usage-curve":
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            names = query.get("name") or []
            wanted = query.get("days") or []
            if len(names) != 1 or len(wanted) != 1:
                return self._json(400, {"ok": False, "msg": i18n.t("usage_curve.bad")})
            name, days = names[0], wanted[0]
            if not account_store.NAME_RE.match(name) or days not in ("7", "30"):
                return self._json(400, {"ok": False, "msg": i18n.t("usage_curve.bad")})
            if not store().exists(name):
                return self._json(404, {"ok": False, "msg": i18n.t("login_flow.no_backup", name=name)})
            try:
                # 和 /api/usage-export 一样把 root 传进去：读的是同一份 daily.json
                found = usage_curve.curve(store(), name, int(days), root=pool_state.ROOT)
                reply = {"ok": True, "name": name, "days": found["days"],
                         "series": found["series"]}
            except Exception:
                return self._json(500, {"ok": False, "msg": i18n.t("usage_curve.failed")})
            return self._json(200, reply)
        return self._json(404, {"error": "not found"})

    def do_POST(self):
        if not self._guard():
            return
        data = self._read_json()
        name = str(data.get("name", "")).strip()

        if self._route() == "/api/save":
            # 不给名字是「备份当前」：这个账号存过就更新那一份，没存过才新建
            if not name:
                ok, msg, saved = store().save_current()
                return self._json(200, {"ok": ok, "msg": msg, "name": saved})
            if not account_store.NAME_RE.match(name):
                return self._json(400, {"ok": False, "msg": i18n.t("route.bad_account_name")})
            # 给了名字是「更新备份」：只能用同一个账号的当前登录去更新
            ok, msg = store().update_backup(name)
            return self._json(200, {"ok": ok, "msg": msg, "name": name if ok else ""})

        if self._route() == "/api/profile":
            arn = str(data.get("arn", "") or "").strip()
            if not profile_picker.ARN_RE.match(arn):
                return self._json(400, {"ok": False, "msg": i18n.t("route.unknown_region")})
            state = running_state()
            force = data.get("force") is True
            if state.get("busy") and not force:
                return self._json(409, busy_reply(state))
            before = store().current_profile()["arn"]
            code, reply = switch_region(arn)
            if force and reply.get("ok") and before != arn:
                log_manual_force(forced_manual_note(state))
            return self._json(code, reply)

        if self._route() == "/api/login/start":
            mode = str(data.get("mode", "") or "add").strip() or "add"
            if mode not in login_flow.MODES:
                return self._json(400, {"ok": False, "msg": i18n.t("route.unknown_mode")})
            raw_region = str(data.get("region", "") or "").strip()
            region = regions.normalize(raw_region)
            if raw_region and not region:
                return self._json(400, {"ok": False, "msg": i18n.t("region.bad_shape")})
            # 登录新账号在单独的 HOME 里做，不影响正在跑的任务，所以不做运行检查
            typed = ""
            if mode == "add":
                typed = data.get("start_url", "")
                typed = typed.strip() if isinstance(typed, str) else typed
            if typed:
                # 填了公司登录链接：先校验，不合格不启动、不记住
                start_url, bad = login_settings.normalize(typed)
                if bad:
                    return self._json(400, {"ok": False, "msg": bad})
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
            return self._json(200 if ok else 400,
                              {"ok": ok, "msg": msg, "session": session})

        if self._route() == "/api/login/company-link/forget":
            try:
                login_settings.forget()
            except OSError:
                return self._json(500, {"ok": False, "msg": i18n.t("route.clear_failed")})
            return self._json(200, {"ok": True})

        if self._route() == "/api/login/open-private":
            # 只打开这个登录流程自己的验证链接，不接受页面传来的网址
            sid = str(data.get("id", "")).strip()
            url = login_flow_instance().waiting_url(sid)
            if url is None:
                return self._json(404, {"ok": False, "msg": i18n.t("route.no_such_login_flow")})
            if not url:
                return self._json(400, {"ok": False, "msg": i18n.t("route.no_login_link_yet")})
            if not login_flow_instance().can_open_private(sid):
                return self._json(400, {"ok": False, "msg": i18n.t("route.incognito_only_when_waiting")})
            ok, msg, window = private_browser.open_private(url)
            if ok:
                login_flow_instance().remember_private_window(sid, window)
            return self._json(200 if ok else 400, {"ok": ok, "msg": msg})

        if self._route() == "/api/login/cancel":
            sid = str(data.get("id", "")).strip()
            session = login_flow_instance().cancel(sid)
            if session is None:
                return self._json(404, {"ok": False, "msg": i18n.t("route.no_such_login_flow")})
            return self._json(200, {"ok": True, "session": session})

        if self._route() == "/api/use":
            if not account_store.NAME_RE.match(name):
                return self._json(400, {"ok": False, "msg": i18n.t("route.account_name_invalid")})
            state = running_state()
            force = data.get("force") is True
            if state.get("busy") and not force:
                return self._json(409, busy_reply(state))
            unchanged = switch_changes_nothing(name)
            ok, msg, reverted = use_account_checked(name)
            if ok:
                if not unchanged:
                    log_manual_force(forced_manual_note(state))
                pool_instance().refresh_in_background()
                pool_state_instance().write_state()
            elif reverted or getattr(msg, "kind", ""):
                # 没生效、已经换回：这一笔也记进最近记录（手动切换不推提醒）
                log_pool_note(msg)
            return self._json(200, {"ok": ok, "busy": False, "msg": msg,
                                    "notice": restart_notice() if ok else ""})

        if self._route() == "/api/use-slot":
            arn = str(data.get("arn", "") or "").strip()
            if not account_store.NAME_RE.match(name):
                return self._json(400, {"ok": False, "msg": i18n.t("route.account_name_invalid")})
            if not profile_picker.ARN_RE.match(arn):
                return self._json(400, {"ok": False, "msg": i18n.t("route.unknown_region")})
            source = pool_state_instance()
            slot = next((s for s in source.pool()
                         if s["name"] == name and s["arn"] == arn), None)
            if slot is None:
                return self._json(400, {"ok": False, "msg": i18n.t("route.slot_not_in_pool")})
            if slot["email"].lower() in expired_login_emails():
                return self._json(400, {"ok": False, "msg": i18n.t("route.login_expired")})
            state = running_state()
            force = data.get("force") is True
            if state.get("busy") and not force:
                return self._json(409, busy_reply(state))
            ok, msg = source.use_slot(name, arn)
            # 「已是这一格」认的是键，不是翻译后的文字
            already = ok and msg == pool_state.ALREADY_THIS_SLOT
            if ok and not already:
                log_manual_force(forced_manual_note(state))
            if not ok and msg == pool_state.SWITCH_BUSY:
                text = i18n.t(msg)
                return self._json(409, {"ok": False, "busy": True, "msg": text,
                                        "reason": text, "sessions": []})
            if ok:
                pool_instance().refresh_in_background()
            notice = restart_notice() if ok and not already else ""
            if already:
                msg = i18n.t(msg)   # 回包里的字和原来一样
            return self._json(200, {"ok": ok, "busy": False, "msg": msg, "notice": notice})

        if self._route() == "/api/pool/refresh":
            if not pool_instance().refresh_in_background():
                return self._json(200, {"ok": True, "msg": i18n.t("route.pool_refreshing")})
            return self._json(200, {"ok": True, "msg": i18n.t("route.pool_refresh_started")})

        if self._route() == "/api/auto-switch":
            on = data.get("enabled")
            if not isinstance(on, bool):
                return self._json(400, {"ok": False, "msg": i18n.t("route.enabled_not_bool")})
            auto_instance().set_enabled(on)
            pool_state_instance().write_state()
            if on:
                _check_in_background()          # 打开就先查一次，不用等 10 分钟
            return self._json(200, {"ok": True, "msg": i18n.t("route.auto_switch_on") if on else i18n.t("route.auto_switch_off"),
                                    "state": pool_view()})

        if self._route() == "/api/auto-switch/check":
            if auto_instance().lock.locked():
                return self._json(200, {"ok": True, "msg": auto_switch.check_in_progress_msg()})
            _check_in_background(force=True)
            return self._json(200, {"ok": True, "msg": i18n.t("route.check_started")})

        if self._route() == "/api/settings":
            # 只接受这几项；任何一项不合格就整份不保存
            accepted, bad = settings.validate(data)
            if bad:
                return self._json(400, {"ok": False, "msg": bad})
            if accepted:
                settings.save(accepted, pool_state_instance().root)
                pool_state_instance().write_state()
                if "ui_lang" in accepted:
                    i18n.set_ui_lang(accepted["ui_lang"])
            return self._json(200, {"ok": True, "msg": i18n.t("route.settings_saved"),
                                    "settings": settings_view()})

        if self._route() == "/api/settings/feishu":
            webhook = str(data.get("webhook", "") or "").strip()
            secret = data.get("secret")
            secret = secret if isinstance(secret, str) else ""
            bad = feishu.validate_webhook(webhook)
            if bad:
                return self._json(400, {"ok": False, "msg": bad})
            bad = feishu.validate_secret(secret)
            if bad:
                return self._json(400, {"ok": False, "msg": bad})
            settings.save({"feishu": {"webhook": webhook, "secret": secret}},
                          pool_state_instance().root)
            return self._json(200, {"ok": True, "msg": i18n.t("route.feishu_saved"),
                                    "settings": settings_view()})

        if self._route() == "/api/settings/feishu/test":
            feishu_cfg = settings.load(pool_state_instance().root).get("feishu") or {}
            webhook = feishu_cfg.get("webhook") or ""
            if not webhook:
                return self._json(400, {"ok": False, "msg": i18n.t("route.feishu_not_set")})
            ok, why = feishu.send(i18n.t("server.feishu_test_text"), webhook,
                                  feishu_cfg.get("secret") or None)
            return self._json(200, {"ok": ok,
                                    "msg": i18n.t("route.feishu_test_sent") if ok
                                    else i18n.t("pool_state.feishu_failed_log", why=why)})

        if self._route() == "/api/settings/feishu/clear":
            settings.save({"feishu": {}}, pool_state_instance().root)
            return self._json(200, {"ok": True, "msg": i18n.t("route.feishu_cleared"),
                                    "settings": settings_view()})

        if self._route() == "/api/usage-export":
            range_name = str(data.get("range", "") or "")
            try:
                path, rows = usage_export.export_usage(store(), range_name,
                                                       root=pool_state.ROOT)
            except export_import.ExportError as e:
                return self._json(400, {"ok": False, "msg": str(e)})
            except Exception:
                return self._json(500, {"ok": False,
                                        "msg": i18n.t("usage_export.failed")})
            return self._json(200, {"ok": True, "path": path, "rows": rows})

        if self._route() == "/api/update/check":
            result = update_check.check(pool_state.ROOT)
            return self._json(200, {"ok": True, "update": result})

        if self._route() == "/api/rename":
            new_name = str(data.get("new_name", "")).strip()
            if not account_store.NAME_RE.match(name):
                return self._json(400, {"ok": False, "msg": i18n.t("route.account_name_invalid")})
            ok, msg = store().rename_account(name, new_name)
            return self._json(200 if ok else 400, {"ok": ok, "msg": msg})

        if self._route() == "/api/remove":
            if not account_store.NAME_RE.match(name):
                return self._json(400, {"ok": False, "msg": i18n.t("route.account_name_invalid")})
            ok, msg = store().remove_account(name)
            return self._json(200, {"ok": ok, "msg": msg})

        if self._route() == "/api/note":
            if not account_store.NAME_RE.match(name):
                return self._json(400, {"ok": False, "msg": i18n.t("route.account_name_invalid")})
            if not store().exists(name):
                return self._json(400, {"ok": False, "msg": i18n.t("login_flow.no_backup", name=name)})
            text = data.get("note")
            ok, msg = notes.write(store(), name, text if isinstance(text, str) else "")
            return self._json(200 if ok else 400,
                              {"ok": ok, "msg": msg, "note": notes.read(store(), name)})

        if self._route() == "/api/export":
            password = str(data.get("password", "") or "")
            if not password:
                return self._json(400, {"ok": False, "msg": i18n.t("route.password_required")})
            try:
                path, size = export_import.ExportImport(store()).export_to_file(password)
            except export_import.ExportError as e:
                return self._json(400, {"ok": False, "msg": str(e)})
            except Exception:
                return self._json(500, {"ok": False, "msg": i18n.t("usage_export.failed")})
            return self._json(200, {"ok": True, "path": path, "size": size,
                                    "msg": i18n.t("server.exported_to", path=path)})

        if self._route() == "/api/import":
            password = str(data.get("password", "") or "")
            path = str(data.get("path", "") or "").strip()
            file_b64 = str(data.get("file_b64", "") or "")
            file_name = str(data.get("file_name", "") or "")
            if not password:
                return self._json(400, {"ok": False, "msg": i18n.t("route.password_required")})
            if file_b64:
                try:
                    blob = base64.b64decode(file_b64, validate=True)
                except Exception:
                    return self._json(400, {"ok": False, "msg": i18n.t("server.bad_file_content")})
                if len(blob) > MAX_IMPORT_BYTES:
                    return self._json(400, {"ok": False, "msg": i18n.t("server.file_too_big")})
            elif path:
                try:
                    with open(os.path.expanduser(path), "rb") as f:
                        blob = f.read()
                except Exception:
                    return self._json(400, {"ok": False, "msg": i18n.t("server.file_unreadable")})
            else:
                return self._json(400, {"ok": False, "msg": i18n.t("server.no_file_or_path")})
            try:
                result = export_import.ExportImport(store()).import_bytes(blob, password)
            except export_import.ExportError as e:
                return self._json(400, {"ok": False, "msg": str(e)})
            except Exception:
                return self._json(500, {"ok": False, "msg": i18n.t("server.import_failed")})
            msg = i18n.t("server.imported_count", count=len(result["imported"]))
            if result["skipped"]:
                msg += (i18n.t("server.skipped_same_name", count=len(result["skipped"]))
                    + i18n.t("server.name_joiner").join(result["skipped"]))
            joiner = i18n.t("server.name_joiner")
            if result.get("renamed"):
                pairs = [i18n.t("server.import_rename_pair", old=o, new=n)
                         for o, n in result["renamed"]]
                msg += i18n.t("server.import_renamed", count=len(pairs)) + joiner.join(pairs)
            if result.get("already"):
                items = [n if n == here else i18n.t("server.import_already_other",
                                                    name=n, local=here)
                         for n, here in result["already"]]
                msg += i18n.t("server.import_already", count=len(items)) + joiner.join(items)
                if any(n == here for n, here in result["already"]):
                    msg += i18n.t("server.import_already_hint")
            for key, names in (("server.import_invalid", result.get("invalid")),
                               ("server.import_not_written", result.get("failed"))):
                if names: msg += i18n.t(key, count=len(names)) + joiner.join(names)
            if file_name:
                msg = i18n.t("server.imported_from", name=file_name, msg=msg)
            return self._json(200, {"ok": True, "msg": msg, **result})

        return self._json(404, {"ok": False, "msg": i18n.t("server.no_such_route")})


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
