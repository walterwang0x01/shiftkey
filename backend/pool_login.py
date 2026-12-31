"""设备令牌模式：号池让本机登录一个号（管理员在号池网页上点了「在这台机器上登录」）。

run() 在 sk watch 的号池周期里同步执行：在本机走 Kiro 设备码登录（kiro_oidc，User-Agent 和 clientName 用客户端的），
只把登录网址、用户码和状态报给号池；授权后在本机装号核对，再把完整令牌包上报入池，并收下号池给的租约。
改本机之前先把恢复点（login_pending，只有名字和布尔值，不含令牌）写进 pool-agent.json，
中途退出或没收到号池回包时，reconcile() 下个周期先问号池再决定收下还是恢复本机。
会话、令牌、客户端密钥只在局部变量里，不写日志、不写临时文件；say 只说原因，不打印网址、码、邮箱、令牌。
"""
from __future__ import annotations

import re
import time

import export_import
import i18n
import kiro_oidc
import manual_switch
import pool_client
import switch_check

LOGIN_RE = re.compile(r"^dl_[0-9a-f]{24}$")
ACCOUNT_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
FINAL = ("success", "denied", "expired", "failed", "cancelled")
REJECT_FINAL = ("denied", "expired", "failed", "cancelled")
RESULT_TRIES, RESULT_WAIT = 3, 5
RECONCILE_MAX_SECS = 3600


def _clean(text) -> str:
    return kiro_oidc._SECRET_RE.sub("***", str(text or ""))[:200]


def _report(call, login_id, status, reason=""):
    """报进度；连不上不重试。返回号池回包的 data（连不上为 None）。"""
    body = {"status": status}
    if reason:
        body["reason"] = _clean(reason)
    res = call(pool_client.device_login_progress, login_id, body)
    return res.data if res.kind == pool_client.OK else None


def _valid(task) -> bool:
    if not isinstance(task, dict) or not isinstance(task.get("login_id"), str) or not LOGIN_RE.fullmatch(task["login_id"]):
        return False
    try:
        kiro_oidc.check_params(task.get("start_url"), task.get("region"))
    except kiro_oidc.LoginError:
        return False
    exp = task.get("expect_account_id")
    return exp is None or (isinstance(exp, str) and bool(ACCOUNT_RE.fullmatch(exp)))


def _regions(profiles) -> list:
    return [{k: p.get(k) for k in ("region", "arn", "name", "used", "limit", "overage", "resets")} for p in profiles][:4]


def run(task, *, store, state, root, call, say, clock=time.time, sleep=time.sleep, post=None, collect=None, commit=None):
    """执行一条 queued 的登录待办，返回结局：success / no_lease / denied / expired / failed / closed / rejected /
    pending（结果没送到，留恢复点下周期对账）/ reconcile（号池可能已收下，调用方马上对账）/ error。"""
    import pool_agent
    if not _valid(task):
        if isinstance(task, dict) and isinstance(task.get("login_id"), str) and LOGIN_RE.fullmatch(task["login_id"]):
            _report(call, task["login_id"], "failed", i18n.t("pool.agent_login_bad_task"))
        return "failed"
    lid, start_url, region = task["login_id"], task["start_url"], task["region"]
    post = post or kiro_oidc.http_post
    ctx = {"snap": None, "name": None, "fresh": False, "saved": None, "installing": False}

    def fail(status, why):
        say("pool.agent_login_failed", why=_clean(why))
        _report(call, lid, status, why)
        return status

    def undo():
        """把本机恢复到装号前（只在本函数改过本机时）：换回原来的登录，删新备份或写回留底，清恢复点。"""
        if ctx["snap"] is not None:
            switch_check.restore(store, ctx["snap"])
        name = ctx["name"]
        if name and ctx["installing"]:
            if ctx["fresh"]:
                store.remove_account(name)
            elif ctx["saved"]:
                export_import._write_account(store, name, ctx["saved"])
        state["login_pending"] = None
        pool_agent.save_state(state, root)

    try:
        say("pool.agent_login_start")
        try:
            sess = kiro_oidc.start(start_url, region, post, ua=kiro_oidc.CLIENT_UA, client_name="ShiftKey")
        except kiro_oidc.LoginError as e:
            return fail("failed", e.text)
        got = None
        for _ in range(RESULT_TRIES):
            res = call(pool_client.device_login_progress, lid, {"status": "waiting", "url": sess["url"],
                                                                "code": sess["code"], "expires_in": sess["expires_in"]})
            if res.kind != pool_client.UNREACHABLE:
                got = res.data if res.kind == pool_client.OK else {}
                break
            sleep(RESULT_WAIT)
        if not got or not got.get("accepted"):
            return "closed"
        began, tokens = clock(), None
        while clock() < began + sess["expires_in"]:
            sleep(sess["interval"])
            g = call(pool_client.device_login_get, lid)
            if g.kind == pool_client.OK and (g.data or {}).get("status") in FINAL:
                return "closed"         # 管理员取消、截止过期：不再问 AWS
            if g.kind == pool_client.NOT_YOURS or g.kind == pool_client.REJECTED:
                return "closed"
            try:
                tokens = kiro_oidc.poll(sess, post, now=clock(), ua=kiro_oidc.CLIENT_UA)
            except kiro_oidc.LoginError as e:
                return fail(e.kind if e.kind in ("denied", "expired") else "failed", e.text)
            if tokens:
                break
        if not tokens:
            return fail("expired", i18n.t("pool.agent_login_timeout"))
        try:
            profiles = kiro_oidc.profiles_and_usage(tokens["access_token"], post, ua=kiro_oidc.CLIENT_UA)
        except kiro_oidc.LoginError as e:
            return fail("failed", e.text)
        prof = next((p for p in profiles if p.get("email")), None)
        if prof is None:
            return fail("failed", i18n.t("pool.agent_login_no_email"))
        email = prof["email"]
        aid = kiro_oidc.account_id_of(email, start_url)
        res = call(pool_client.device_login_progress, lid, {"status": "authorized", "account_id": aid})
        if res.kind != pool_client.OK or not (res.data or {}).get("accepted"):
            say("pool.agent_login_failed", why=(res.data or {}).get("code") or res.code or "")
            return "rejected"           # 账号不符、号已在池里、已取消：本机一个字节都没改
        # —— 本机装号核对 ——
        region0 = pool_agent._current_region(store)
        alias = task.get("alias") or kiro_oidc.alias_of(email)
        name = pool_agent._local_name(store, state, alias, aid)
        fresh = not store.exists(name)
        saved = None
        if not fresh:
            saved = export_import.ExportImport(store).build_payload([name])["accounts"].get(name)
        snap = switch_check.take(store)
        if snap is None:
            return fail("failed", i18n.t("pool.agent_login_no_snapshot"))
        live_key = pool_agent._live_key(store)
        prev_name = next((n for n in store.names() if n != name and pool_agent._same_login(store, n, live_key)), "")
        ctx.update(snap=snap, name=name, fresh=fresh, saved=saved)
        state["login_pending"] = {"login_id": lid, "name": name, "fresh": fresh, "prev_name": prev_name,
                                  "prev_logged_out": switch_check.was_logged_out(snap), "phase": "installing",
                                  "since": clock()}
        pool_agent.save_state(state, root)
        ctx["installing"] = True
        files = kiro_oidc.build_files(sess, tokens, prof)
        why = ""
        if not export_import._write_account(store, name, files):
            why = i18n.t("pool.agent_write_failed")
        else:
            ok, msg, _rev = manual_switch.use_account_checked(store, name)
            if not ok:
                why = str(msg)
            else:
                ok, msg, _code = pool_agent._match_region(store, name, region0)
                why = "" if ok else (msg or i18n.t("pool.agent_region_not_changed", region=region0))
        if why:
            undo()
            return fail("failed", switch_check.clean(why))
        # —— 上报结果 ——
        state["login_pending"]["phase"] = "reported"
        pool_agent.save_state(state, root)
        report = collect() if collect else None
        body = {"credential": {"kind": "full", "data_b64": pool_agent.pack_credential(store, name)}, "alias": alias,
                "region": region0, "regions": _regions(profiles)}
        if report:
            body["usage_report"] = report
        data = None
        for i in range(RESULT_TRIES):
            res = call(pool_client.device_login_result, lid, body)
            if res.kind == pool_client.OK:
                data = res.data or {}
                break
            if res.kind != pool_client.UNREACHABLE:
                if res.code == "login_closed":
                    st = ((res.data or {}).get("details") or {}).get("status")
                    if st not in REJECT_FINAL:
                        return "reconcile"      # 之前那次请求其实已经在号池提交了：按号池的记录对账（W3）
                undo()
                say("pool.agent_login_failed", why=res.code or "")
                return "rejected"
            if i < RESULT_TRIES - 1:
                sleep(RESULT_WAIT)
        if data is None:
            return "pending"        # 号池可能已经提交：留着恢复点，下个周期对账
        if commit and report:
            commit(report)
        if data.get("status") == "success" and isinstance(data.get("lease"), dict):
            pool_agent._adopt(store, state, root, data["lease"],
                              {"kind": "full", "version": data.get("credential_version")}, name, int(clock() * 1000))
            state["login_failed"] = state["install_failed"] = False
            state["install_error"] = None
            state["login_pending"] = None
            pool_agent.save_state(state, root)
            say("pool.agent_login_done", alias=data["lease"].get("alias") or alias)
            return "success"
        if data.get("status") == "success" and data.get("took_over") is not False:
            state["lease"] = None       # 号池接管过、旧租约已按换号收回
        # took_over 为 False（设备被暂停借号、号满员）：号池没动原来的租约，本机照旧续它
        undo()
        say("pool.agent_login_failed", why=i18n.t("pool.agent_login_not_taken"))
        return "no_lease"
    except Exception as e:      # 没料到的异常：尽力恢复本机、尽力报失败（只写异常类名）
        if state.get("login_pending") and state["login_pending"].get("phase") == "reported":
            return "pending"
        try:
            undo()
        except Exception:
            pass
        try:
            _report(call, lid, "failed", i18n.t("pool.agent_login_error", kind=type(e).__name__))
        except Exception:
            pass
        return "error"


def _restore_local(tick, lp, success):
    """恢复本机（对账没收下时）：每一步单独 try。"""
    import pool_agent
    store, state, name = tick.store, tick.state, lp["name"]
    try:
        if pool_agent._same_login(store, name):
            prev = lp["prev_name"]
            if prev and store.exists(prev) and not (success and prev in state["borrowed"]):
                manual_switch.use_account_checked(store, prev)
            elif lp["prev_logged_out"]:
                switch_check.restore(store, switch_check.EMPTY_SNAP)
            else:
                tick.say("pool.agent_login_orphan_live")
    except Exception:
        pass
    try:
        if lp["fresh"] and name not in state["borrowed"] and store.exists(name):
            store.remove_account(name)
    except Exception:
        pass
    state["login_pending"] = None
    pool_agent.save_state(state, tick.root)


def reconcile(tick) -> bool:
    """上次本机登录没收尾（进程退出，或结果没收到回包）：问号池，按号池的记录收下租约或恢复本机。
    返回 False 表示连不上号池、还没超时，本周期别的都不做。"""
    import pool_agent
    state, store = tick.state, tick.store
    lp = state["login_pending"]
    res = tick.call(pool_client.device_login_get, lp["login_id"])
    if res.kind == pool_client.UNREACHABLE:
        if tick.clock() - lp["since"] < RECONCILE_MAX_SECS:
            return False
        tick.say("pool.agent_login_reconcile_timeout")
        _restore_local(tick, lp, False)
        return True
    if res.kind != pool_client.OK:
        _restore_local(tick, lp, False)
        return True
    data = res.data or {}
    st, lease = data.get("status"), data.get("lease")
    if st == "success":
        if isinstance(lease, dict) and lease.get("lease_id") and store.exists(lp["name"]):
            exp = pool_agent._row_expiry(store, lp["name"])
            pool_agent._adopt(store, state, tick.root, lease, {"kind": "full", "version": int(exp) if exp else None},
                              lp["name"], int(tick.clock() * 1000))
            state["login_failed"] = state["install_failed"] = False
            state["install_error"] = None
            state["login_pending"] = None
            pool_agent.save_state(state, tick.root)
            tick.say("pool.agent_login_adopted", alias=lease.get("alias") or "")
            return True
        if data.get("took_over") is False:     # 号池没接管：原来的租约不动，本机退回原来的登录照旧续它
            old = (state.get("lease") or {}).get("local_name")
            if not lp.get("prev_name") and old and old != lp["name"]:
                lp["prev_name"] = old           # 登录前本机登着的就是这条租约借来的号
            _restore_local(tick, lp, False)
            return True
        state["lease"] = None           # 号池那边旧租约已按换号收回（H18）
        if isinstance(lease, dict) and lease.get("lease_id"):
            tick.call(pool_client.lease_release, str(lease["lease_id"]))
        _restore_local(tick, lp, True)
        return True
    if st in ("authorized", "waiting", "queued"):
        _report(tick.call, lp["login_id"], "failed", i18n.t("pool.agent_login_interrupted"))
    _restore_local(tick, lp, False)
    return True
