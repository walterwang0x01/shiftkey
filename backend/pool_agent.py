"""号池设备小代理（T18）：每个周期读额度、续租、换号、上报用量、删借来的号。

sk watch 在 pool_sync 开着时每轮调一次 tick(out)。设备对服务的返回只有两种反应：
继续用，或删本机「借来的」号。动作表见 api-contract.md 第 4.6 节：

  连不上（unreachable）  继续用当前号，不删号，游标不前移，下个周期再试
  不是你的（not_yours）  只删本机借来的号（名字记在 pool-agent.json 里），不动用户自己的号
  其他拒绝（rejected）   不删号，写一行日志；no_available_account 保留租约，下周期再试
  租约到期               不在本地判断、不删号：到期与否只由服务端说了算

账号令牌包 credential.data_b64 = base64(JSON)，JSON 是导出文件里 accounts 那一段的格式：
{"v": 1, "accounts": {<名字>: {<文件名>: <base64>}}}，只含一个账号；设备按自己定的名字落地。
"""
from __future__ import annotations

import base64
import datetime
import json
import os
import re
import tempfile
import time

import account_store
import export_import
import i18n
import manual_switch
import pool_client
import pool_guard
import pool_state
import pool_usage
import profile_picker
import settings
import switch_check

STATE_FILE = "pool-agent.json"
CURSOR_FILE = "pool-usage-cursor.json"
NAME_PREFIX = "pool-"
DROP_REPORT_CODES = frozenset({"invalid_request", "account_not_leased"})   # 带用量包时收到这两种拒绝，丢掉待发包
# 选完后读库不对时再读一次前的等待。0.5 秒：比 profile_picker 的 SETTLE(0.3) 稍长，够 kiro-cli 退出后把选择落进库，
# 又不会让一次失败多拖感觉得到的时间；只重读一次。
REGION_RECHECK_SECS = 0.3     # 重查间隔
REGION_RECHECK_TRIES = 10     # 最多重查次数，约 3 秒
NO_REGION_PROFILE = "no_region_profile"       # install_error 的种类：列表读到了，但没有租约区域的配置（服务端据此立刻换号收回）
INSTALL_TRIES = 3     # 一个周期里最多试装几个号（含第一个）；都装不上就停在原来的登录上，下个周期再试
KEEP_FPS = 100        # shortcut: 记下的令牌指纹只留最近这些；老令牌早已过期，对应的 HOME 轮次也早报完了
KEEP_HOME_FPS = 20    # 每个额外 HOME 最多保存的令牌变更时间线条数
KEEP_HOME_FP_HOMES = 200  # 最多跟踪的额外 HOME 数，防止临时 agent 目录无限增长
KEEP_SEGMENTS = 50     # shortcut: 换号时间段只留最近这些，老于它的轮次已在更早的周期报完；要更稳就按游标时间清理


keychain_token_row = "kirocli:odic:token"      # kiro-cli 登录表里令牌那一行的键（同 keychain.SERVICE_TOKEN）
devreg_row = "kirocli:odic:device-registration"     # 设备注册（OIDC 客户端）那一行
_UNSET = object()
_PENDING_PHASES = ("installing", "reported")
_FRAC = re.compile(r"(\.\d{6})\d+")


def _expiry(tok):
    """令牌 JSON 里的 expires_at（RFC 3339，小数位可能很长）-> 秒；读不出返回 None。"""
    v = tok.get("expires_at") if isinstance(tok, dict) else None
    try:
        return datetime.datetime.fromisoformat(_FRAC.sub(r"\1", v).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


# —— 本机状态文件 ——

def _root(root):
    return root or pool_state.ROOT


def _blank():
    return {"lease": None, "borrowed": [], "segments": [], "fps": [], "home_fps": {}, "login_failed": False, "install_failed": False,
            "install_error": None, "login_pending": None, "login_poll": False}


def _clean_pending(value):
    """本机登录的恢复点（pool_login 第 7 步写下）：字段齐全才留，否则当没有。"""
    if not isinstance(value, dict):
        return None
    ok = (isinstance(value.get("login_id"), str) and isinstance(value.get("name"), str)
          and isinstance(value.get("fresh"), bool) and isinstance(value.get("prev_logged_out"), bool)
          and isinstance(value.get("prev_name"), str) and value.get("phase") in _PENDING_PHASES
          and isinstance(value.get("since"), (int, float)) and not isinstance(value.get("since"), bool))
    return {k: value[k] for k in ("login_id", "name", "fresh", "prev_logged_out", "prev_name", "phase", "since")} \
        if ok else None


def _clean_install_error(value):
    """校验持久化的 install_error：只认 no_region_profile 加一个短区域名，别的一律丢掉。"""
    if isinstance(value, dict) and value.get("kind") == NO_REGION_PROFILE and isinstance(value.get("region"), str) \
            and len(value["region"]) <= 40:
        return {"kind": NO_REGION_PROFILE, "region": value["region"]}
    return None


def _clean_home_fps(value):
    """校验持久化的额外 HOME 指纹时间线，并应用本地保留上限。"""
    if not isinstance(value, dict):
        return {}
    out = {}
    for home, timeline in value.items():
        if not isinstance(home, str) or not isinstance(timeline, list):
            continue
        valid = [[start, fp] for start, fp in timeline
                 if isinstance(start, int) and not isinstance(start, bool) and isinstance(fp, str) and fp]
        valid.sort(key=lambda entry: entry[0])
        if valid:
            out[home] = valid[-KEEP_HOME_FPS:]
    while len(out) > KEEP_HOME_FP_HOMES:
        del out[next(iter(out))]
    return out


def load_state(root=None):
    try:
        with open(os.path.join(_root(root), STATE_FILE), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return _blank()
    out = _blank()
    if isinstance(data, dict):
        if isinstance(data.get("lease"), dict):
            out["lease"] = data["lease"]
            if out["lease"].get("cred_kind") is not None and out["lease"]["cred_kind"] not in ("full", "short"):
                out["lease"]["cred_kind"] = "short"
        if isinstance(data.get("borrowed"), list):
            out["borrowed"] = [n for n in data["borrowed"] if isinstance(n, str)]
        if isinstance(data.get("segments"), list):
            out["segments"] = [s for s in data["segments"] if isinstance(s, list) and len(s) == 2]
        if isinstance(data.get("fps"), list):       # [[令牌指纹, account_id], ...]，装过的每个访问令牌一条
            out["fps"] = [f for f in data["fps"] if isinstance(f, list) and len(f) == 2 and all(isinstance(x, str) for x in f)]
        out["home_fps"] = _clean_home_fps(data.get("home_fps"))
        out["login_failed"] = bool(data.get("login_failed"))
        out["install_failed"] = bool(data.get("install_failed"))
        out["install_error"] = _clean_install_error(data.get("install_error"))
        out["login_pending"] = _clean_pending(data.get("login_pending"))
        out["login_poll"] = bool(data.get("login_poll"))
        if isinstance(data.get("settings_version"), str):      # 服务端下发的设置，本机写入的最后一版
            out["settings_version"] = data["settings_version"][:32]
    return out


def save_state(state, root=None):
    base = _root(root)
    os.makedirs(base, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=base, prefix=".pool-agent-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
        os.chmod(tmp, 0o600)
        os.replace(tmp, os.path.join(base, STATE_FILE))
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


# —— 令牌包 ——

def pack_credential(store, name):
    """把本机一个账号备份打成令牌包的 data_b64（和导出文件同一种格式，不加密）。"""
    payload = export_import.ExportImport(store).build_payload([name])
    return base64.b64encode(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).decode("ascii")


def _unpack(credential):
    """令牌包 -> 那个账号的 files；格式不对返回 None。"""
    try:
        data = json.loads(base64.b64decode(credential["data_b64"], validate=True))
        accounts = data["accounts"]
        if not isinstance(accounts, dict) or len(accounts) != 1:
            return None
        files = next(iter(accounts.values()))
        return files if isinstance(files, dict) and files else None
    except (KeyError, TypeError, ValueError):
        return None


# —— 默认依赖（测试可换）——

def _default_store():
    import cli
    return cli.store()


def _default_read_quota():
    import cli
    return cli.credits_instance().read_current()


def _current_region(store):
    """本机 kiro-cli 当前档案的区域；读不到返回空。"""
    try:
        import profile_picker
        return profile_picker.region_of((store.current_profile() or {}).get("arn"))
    except Exception:
        return ""


_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def _mask_arn(arn):
    """日志用：只留区域和末 4 位，不带账号段。"""
    arn = arn or ""
    return f"{profile_picker.region_of(arn) or '?'}:...{arn[-4:]}" if arn else "none"


def _default_picker():
    """区域选择器和 kiro-cli 的位置（测试可换）。"""
    import cli
    return profile_picker, cli._cli_path()


def _match_region(store, name, region):
    """借来的号的 Kiro 区域要和租约区域一致：令牌包里的 profile 是入池时那个区域，租约区域是设备借号前报的区域，
    两者不同就用区域选择器换成租约区域的那一个，并把备份跟着更新。租约没带区域、或已经一致：什么都不做。
    返回 (ok, 原因, 代号)；那个区域没有 profile 返回 False。代号只在「列表读成功、非空、但没有租约区域的配置」时是
    NO_REGION_PROFILE，其余失败（列表读不到或为空，可能只是 kiro-cli 暂时读不到）为空。服务端据代号立刻换号收回，
    不拿文字比，中英文切换也不会认错。"""
    if not region or profile_picker.region_of(store.current_profile()["arn"]) == region:
        return True, "", ""
    picker, cli_path = _default_picker()
    ok, why, items = picker.list_profiles(cli_path)
    if not ok:
        return False, why, ""
    arn = next((it["arn"] for it in items if picker.region_of(it["arn"]) == region), "")
    if not arn:
        return False, i18n.t("pool.agent_no_region_profile", region=region), (NO_REGION_PROFILE if items else "")
    ok, why = picker.select_profile(cli_path, arn)
    now = store.current_profile()["arn"]
    if now != arn:
        # kiro-cli may write its db a moment after the menu exits: poll a few times, stop at the first match
        # shortcut: fixed short interval, about 3s in all; raise TRIES if a slow machine still loses the race
        for _ in range(REGION_RECHECK_TRIES):
            time.sleep(REGION_RECHECK_SECS)
            now = store.current_profile()["arn"]
            if now == arn:
                break
    if now != arn:
        base = why or i18n.t("pool.agent_region_not_changed", region=region)
        return False, f"{base} [select_ok={bool(ok)}; read_back={_mask_arn(now)}; want={_mask_arn(arn)}]", ""
    ok, why = store.update_backup(name)
    if ok:
        return True, "", ""
    # the real reason (e.g. not logged in after the profile switch) used to be dropped, leaving only the generic text
    return False, f"[update_backup: {_EMAIL_RE.sub('***', str(why or ''))}]", ""


def _quota(read_quota, clock):
    """读当前号额度 -> 接口约定的 quota 对象；读不到返回 None。"""
    try:
        ok, _why, reading = read_quota()
    except Exception:
        return None
    if not ok or not isinstance(reading, dict):
        return None
    q = {"used": reading.get("used"), "limit": reading.get("limit"),
         "overage": reading.get("overage_used"), "reset_at": reading.get("resets") or None,
         "read_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(clock()))}
    if reading.get("region"):       # 账号池按「账号 + 区域」记额度
        q["region"] = reading["region"]
    return q


# —— 本地账号动作 ——

def _local_name(store, state, alias, account_id):
    """借来的号在本机叫什么：pool- 加别名加号指纹末 6 位，同一个号永远同名；撞上用户自己的名字就另取一个。"""
    clean = re.sub(r"[^A-Za-z0-9._-]", "-", str(alias or ""))[:20].strip("-.") or "acct"
    tail = re.sub(r"[^A-Za-z0-9]", "", str(account_id or ""))[-6:] or "x"
    base = f"{NAME_PREFIX}{clean}-{tail}"
    return store.unique_name(base) if store.exists(base) and base not in state["borrowed"] else base


def _drop_borrowed(store, state, root, keep=None):
    """删本机借来的号（只删记在 borrowed 里的，用户自己的号一个都不碰）。keep 是要留的那个名字。"""
    left = []
    for name in state["borrowed"]:
        if name == keep:
            left.append(name)
            continue
        if store.exists(name):
            ok, _msg = store.remove_account(name)
            if not ok:
                left.append(name)
                continue
            settings.follow_account(name, None, root)
    state["borrowed"] = left


def _note_fp(store, state, name, account_id):
    """记下备份 name 里访问令牌的指纹（sha256 前 12 位），指纹 -> 号，给读 Loop 等其他 HOME 的用量时归号用。
    只存指纹，不存令牌。读不出来就不记（那些 HOME 的轮改按换号时间段归）。"""
    if not account_id:
        return
    try:
        fp = pool_usage.token_fp(store.login_rows(name).get(keychain_token_row))
    except Exception:
        return
    if not fp:
        return
    fps = [f for f in state.setdefault("fps", []) if f[0] != fp]
    fps.append([fp, account_id])
    state["fps"] = fps[-KEEP_FPS:]


def _install(store, state, root, grant, now_ms):
    """把服务给的号落地：写备份、切过去、核对、删旧副本。成功返回 (True, 空, 空, 空)，失败返回 (False, 原因, 代号, stray)；
    代号见 _match_region，只有 NO_REGION_PROFILE 一种。stray 见 _drop_stray_full：完整包没装好、本机清不掉时是备份名。"""
    lease, cred = grant.get("lease"), grant.get("credential")
    if not isinstance(lease, dict) or not isinstance(cred, dict) or not lease.get("lease_id"):
        return False, i18n.t("pool.agent_bad_grant"), "", ""
    files = _unpack(cred)
    if files is None:
        return False, i18n.t("pool.agent_bad_grant"), "", ""
    full = cred.get("kind") == "full"
    name = _local_name(store, state, lease.get("alias"), lease.get("account_id"))
    fresh = not store.exists(name)
    snap = switch_check.take(store)
    if not export_import._write_account(store, name, files):
        return False, i18n.t("pool.agent_write_failed"), "", ""
    ok, msg, reverted = manual_switch.use_account_checked(store, name)
    if not ok:
        # 完整包：use_account_checked 没退回去（拿不到留底、退回失败）时再照留底退一次，还不行就当场清掉
        left = full and not reverted and (snap is None or switch_check.changed(store, snap)) \
            and not switch_check.restore(store, snap)[0]
        stray = _drop_stray_full(store, state, name) if left else ""
        if fresh and not stray:
            store.remove_account(name)
        return False, str(msg), "", stray
    ok, why, code = _match_region(store, name, lease.get("region"))
    if not ok:
        left = not switch_check.restore(store, snap)[0]       # 本机登录退回借号前的样子，借来的备份删掉
        stray = _drop_stray_full(store, state, name) if full and left else ""
        if fresh and not stray:
            store.remove_account(name)
        return False, why or i18n.t("pool.agent_region_not_changed", region=lease.get("region")), code, stray
    _adopt(store, state, root, lease, cred, name, now_ms)
    return True, "", "", ""


def _full_name(lease):
    """本机装着这个租约的完整包（含长期令牌）时的备份名：完整包租约的 local_name，或装号失败留下的 stray_full。"""
    if not lease:
        return ""
    if lease.get("cred_kind") == "full" and lease.get("local_name"):
        return lease["local_name"]
    return lease.get("stray_full") or ""


def _drop_stray_full(store, state, name):
    """完整包装号失败、又退不回借号前的样子：kiro-cli 里留着这个号的长期令牌。按 drop_full_login 的规则当场清：
    本机只有一个自己的号就切回它，否则退回未登录。清掉了返回空；还清不掉（或读不出）返回 name，
    调用方留着备份、把它记进借号名单和临时租约的 stray_full，收回、移出、卸载时再清。"""
    try:
        own = [n for n in store.names() if n not in state["borrowed"] and n != name]
        if not (len(own) == 1 and manual_switch.use_account_checked(store, own[0])[0]):
            switch_check.restore(store, switch_check.EMPTY_SNAP)
    except Exception:
        pass
    try:
        rt = (_row_json(store.login_rows(name), keychain_token_row) or {}).get("refresh_token")
        if not rt or (_row_json(store.login_rows(), keychain_token_row) or {}).get("refresh_token") != rt:
            return ""
    except Exception:
        pass        # 读不出：当作还在
    if name not in state["borrowed"]:
        state["borrowed"].append(name)
    return name


def _adopt(store, state, root, lease, cred, name, now_ms):
    """本机已装好备份 name：记下租约、借号名单、令牌指纹和换号时间段，删旧借号。_install 和设备上登录共用。"""
    if name not in state["borrowed"]:
        state["borrowed"].append(name)
    _drop_borrowed(store, state, root, keep=name)       # 换号后旧令牌副本被删
    state["lease"] = {"lease_id": lease["lease_id"], "account_id": lease.get("account_id", ""),
                      "alias": lease.get("alias", ""), "local_name": name,
                      "expires_at": lease.get("expires_at"), "grace_until": lease.get("grace_until"),
                      "switch_at": lease.get("switch_at"), "stop_at": lease.get("stop_at"),
                      "cred_version": cred.get("version"),
                      "cred_kind": "full" if cred.get("kind") == "full" else "short"}
    if lease.get("region"):
        state["lease"]["region"] = lease["region"]
    state["login_failed"] = False
    state["install_failed"] = False
    state["install_error"] = None
    _note_fp(store, state, name, lease.get("account_id", ""))
    state["segments"].append([now_ms, lease.get("account_id", "")])
    state["segments"] = state["segments"][-KEEP_SEGMENTS:]


# —— 设备令牌模式：本机登着的是不是这个号、本机刷新 ——

def _row_json(rows, key):
    try:
        obj = json.loads(rows.get(key) or "")
    except (TypeError, ValueError):
        return None
    return obj if isinstance(obj, dict) else None


def _live_key(store):
    """本机现在登着的号的身份（邮箱 + 登录地址）；读不出返回 None。whoami 结果按登录行缓存（current_for_display）。"""
    try:
        return account_store.login_key(store.current_for_display() or {})
    except Exception:
        return None


def _same_login(store, name, live_key=_UNSET):
    """本机现在登着的就是备份 name 这个号：设备注册的 client_id 相同，且身份相同；whoami 读不出身份时改比长期令牌。"""
    try:
        live, mine = store.login_rows(), store.login_rows(name)
        a, b = _row_json(live, devreg_row), _row_json(mine, devreg_row)
        if not a or not b or not a.get("client_id") or a.get("client_id") != b.get("client_id"):
            return False
        if live_key is _UNSET:
            live_key = _live_key(store)
        if live_key is not None:
            return live_key == export_import._local_key(store, name)
        ta, tb = _row_json(live, keychain_token_row), _row_json(mine, keychain_token_row)
        return bool(ta and tb and ta.get("refresh_token")) and ta.get("refresh_token") == tb.get("refresh_token")
    except Exception:
        return False


def _same_account(store, name):
    """本机现在登着的是备份 name 这个号（按账号身份：whoami 的邮箱 + 登录地址），不管设备注册换没换。
    whoami 读不出身份时退回 _same_login。"""
    live_key = _live_key(store)
    if live_key is None:
        return _same_login(store, name, live_key=None)
    try:
        return live_key == export_import._local_key(store, name)
    except Exception:
        return False


def _same_reg(store, name):
    """本机登录和备份 name 用的是同一个设备注册（client_id 相同）。读不出就当相同。"""
    try:
        a, b = _row_json(store.login_rows(), devreg_row), _row_json(store.login_rows(name), devreg_row)
    except Exception:
        return True
    if not a or not b or not a.get("client_id") or not b.get("client_id"):
        return True
    return a.get("client_id") == b.get("client_id")


def _rt_same(store, name):
    """本机令牌行和备份 name 的令牌行带着同一个长期令牌（_same_login 第 3 条）。"""
    try:
        a = _row_json(store.login_rows(), keychain_token_row)
        b = _row_json(store.login_rows(name), keychain_token_row)
        return bool(a and b and a.get("refresh_token")) and a.get("refresh_token") == b.get("refresh_token")
    except Exception:
        return False


def _row_expiry(store, name=None):
    """本机（name=None）或备份 name 的令牌行里访问令牌的过期时刻；读不出返回 None。"""
    try:
        return _expiry(_row_json(store.login_rows(name), keychain_token_row))
    except Exception:
        return None


def _quota_probe(read_quota, clock):
    """和 _quota 同样读一次，另外说明是不是 AWS 明确拒绝了本机长期令牌：(quota 或 None, auth_dead)。"""
    try:
        ok, why, reading = read_quota()
    except Exception:
        return None, False
    if not ok or not isinstance(reading, dict):
        return None, (not ok) and getattr(why, "kind", "") == "auth"
    return _quota(lambda: (ok, why, reading), clock), False


def _default_refresh_probe(source):
    """用本机登录行（source=None）或备份 source 强制刷新一次访问令牌，定性：
    返回 (ok / auth / network / other, 是否换发了长期令牌)。缺长期令牌或注册字段不联网，返回 other。"""
    try:
        import cli
        import kiro_api
        import pool_credits
        pc = cli.credits_instance()
        creds = pool_credits._Creds(pc.store.login_rows(source), source)
        if not creds.token.get("refresh_token") or not creds.devreg.get("client_id") \
                or not creds.devreg.get("client_secret"):
            return "other", False
        before = creds.token.get("refresh_token")
        try:
            pc._access(creds, force=True)
        except kiro_api.ApiError as e:
            return (e.kind if e.kind in ("auth", "network", "other") else "other"), False
        return "ok", creds.token.get("refresh_token") != before
    except Exception:
        return "other", False


# —— 一个周期 ——

class _Tick:
    def __init__(self, out, root, context, store, read_quota, clock, refresh_probe=None):
        self.out, self.root, self.context, self.clock = out, root, context, clock
        self.refresh_probe = refresh_probe or _default_refresh_probe
        self.store = store or _default_store()
        self.read_quota = read_quota or _default_read_quota
        self.state = load_state(root)
        self.cursor = os.path.join(_root(root), CURSOR_FILE)
        self.report = None
        self.probe = None

    def say(self, key, **params):
        self.out(i18n.t(key, time=time.strftime("%H:%M:%S", time.localtime(self.clock())), **params))

    def call(self, fn, *args, **kw):
        return fn(*args, root=self.root, context=self.context, caps=pool_client.CAP_DEVICE_LOGIN, **kw)

    def drop_full_login(self, lease):
        """完整包租约（含长期令牌，kiro-cli 会一直刷新下去）被收回、号被移出：本机登着的就是这个借来的号时，
        本机登录退回借号前：本机只有一个自己的号就切回它，否则退回未登录。短期包租约不走这里（和以前一样）。"""
        name = _full_name(lease)
        if not name:
            return
        lease = dict(lease, local_name=name)
        try:
            if not (_same_account(self.store, name) or self.live_is_borrowed(lease)):
                return
            own = [n for n in self.store.names() if n not in self.state["borrowed"]]
            if len(own) == 1 and manual_switch.use_account_checked(self.store, own[0])[0]:
                return
            switch_check.restore(self.store, switch_check.EMPTY_SNAP)
        except Exception:
            pass

    def not_yours(self, res):
        """服务明确说不是你的：删本机借来的号，下个周期重新借。完整包租约先把本机登录退回借号前。"""
        self.drop_full_login(self.state["lease"])
        _drop_borrowed(self.store, self.state, self.root)
        self.state["lease"] = None
        self.state["login_failed"] = False
        self.state["install_failed"] = False
        self.state["install_error"] = None
        save_state(self.state, self.root)
        self.say("pool.agent_not_yours", code=res.code)

    def failed(self, res):
        """连不上或被拒：号不动、状态不动，只说一声。"""
        if self.report and res.kind == pool_client.REJECTED and res.code in DROP_REPORT_CODES:
            # 服务端整包拒绝（例如备份恢复后号对不上租约）：丢掉这个待发包，否则每个周期都带着它再被拒
            pool_usage.commit(self.cursor, self.report["report_id"])
            self.report = None
            self.say("pool.agent_report_dropped", code=res.code)
        if res.kind == pool_client.UNREACHABLE:
            self.say("pool.agent_unreachable")
        elif res.code == "no_available_account":
            self.say("pool.agent_no_account")
        else:
            self.say("pool.agent_rejected", code=res.code)

    def settle(self, res):
        """统一处理一次返回。返回 True 表示 2xx，可以往下走。"""
        if res.kind == pool_client.NOT_YOURS:
            self.not_yours(res)
            return False
        if res.kind != pool_client.OK:
            self.failed(res)
            return False
        return True

    def ensure_segment(self):
        """借着的号在换号记录里没有位置（老客户端借的、记录丢了）：补一段，轮次才归得到号。
        起点用号池说的借号时间（lease.started_ms），这样已经发生的轮次也能补报；
        记录是空的才补报（说明早前读到的轮次都没报过），并把游标退回到起点。
        号池还没说借号时间：先等一轮（这一轮不读用量，轮次留着），再不说就从现在起算。
        返回 False 表示这一轮先不读用量。"""
        lease, segs = self.state.get("lease"), self.state.setdefault("segments", [])
        if not lease or not lease.get("local_name") or not lease.get("account_id"):
            return True
        if segs and segs[-1][1] == lease["account_id"]:
            return True
        start, backfill = lease.get("started_ms"), not segs
        if not isinstance(start, int):
            if not lease.get("segment_wait"):
                lease["segment_wait"] = True
                save_state(self.state, self.root)
                return False
            start, backfill = int(self.clock() * 1000), False
        if segs:
            start = max(start, segs[-1][0])
        if backfill and not pool_usage.rewind(self.cursor, start):
            return False        # 有待发包：它发完再补
        segs.append([start, lease["account_id"]])
        self.state["segments"] = segs[-KEEP_SEGMENTS:]
        save_state(self.state, self.root)
        return True

    def _scan_extra_fps(self, homes):
        """把额外 HOME 当前登录的变更写到本地时间线，返回是否有新记录。"""
        changed = False
        home_fps = self.state.setdefault("home_fps", {})
        observed_ms = int(self.clock() * 1000)
        for home in homes:
            real = os.path.realpath(home)
            try:
                fingerprint, sqlite_mtime_ms = pool_usage.home_fp_info(home)
            except Exception:
                continue
            if not fingerprint or not isinstance(sqlite_mtime_ms, int):
                continue
            timeline = home_fps.get(real, [])
            if timeline and timeline[-1][1] == fingerprint:
                continue
            start_ms = min(observed_ms, sqlite_mtime_ms)
            if timeline:
                start_ms = max(timeline[-1][0], start_ms)
            timeline = (timeline + [[start_ms, fingerprint]])[-KEEP_HOME_FPS:]
            home_fps[real] = timeline
            changed = True
        while len(home_fps) > KEEP_HOME_FP_HOMES:
            del home_fps[next(iter(home_fps))]
            changed = True
        return changed

    def extra_roots(self):
        """其他 kiro 会话根（Loop 给每个 agent 单独的 HOME）。

        返回的指纹时间线只存本地状态；上报包和 probe 不会包含它。
        """
        try:
            found = pool_usage.find_extra_homes()
        except Exception:
            return None
        if not found:
            return None
        homes = [h for _g, h in found]
        changed = self._scan_extra_fps(homes)
        lease = self.state.get("lease") or {}
        if lease.get("local_name") and lease.get("account_id") and [f for f in self.state.get("fps") or [] if f[1] == lease["account_id"]] == []:
            # 升级前借的号：令牌指纹还没记，补记一次（只在这个号一条指纹都没有时）
            _note_fp(self.store, self.state, lease["local_name"], lease["account_id"])
            changed = True
        if changed:
            save_state(self.state, self.root)
        return {"homes": homes, "globs": [g for g, _h in found],
                "fps": {f[0]: f[1] for f in self.state.get("fps") or []},
                "home_fps": self.state.get("home_fps") or {}}

    def collect(self):
        """本机新增用量的上报包；没有库、没有新用量、读不了都返回 None，不影响续租。
        同时把「读到了什么」放进 self.probe（续租时作为 usage_probe 带给号池）。"""
        db = pool_usage.db_path()
        sessions = pool_usage.sessions_dir()
        extra = self.extra_roots()
        err = ""
        report = None
        if (db or sessions or extra) and self.ensure_segment():
            try:
                kw = {"extra": extra} if extra else {}
                report = pool_usage.collect(db, self.cursor, self.state["segments"], sessions, **kw)
            except Exception as exc:
                err = type(exc).__name__
                self.say("pool.agent_usage_error", kind=err)      # 只说类型名，不带内容
        try:
            kw = {"extra": extra} if extra else {}
            self.probe = pool_usage.probe(db, sessions, self.state["segments"], error=err, **kw)
        except Exception as exc:
            self.probe = None
            if not err:
                self.say("pool.agent_usage_error", kind=type(exc).__name__)
        return report

    def committed(self):
        if self.report:
            pool_usage.commit(self.cursor, self.report["report_id"])

    def grant(self, data, key):
        old = self.state["lease"] or {}
        ok, why, code, stray = _install(self.store, self.state, self.root, data, int(self.clock() * 1000))
        save_state(self.state, self.root)
        if ok:
            self.say(key, alias=self.state["lease"]["alias"])
        else:
            self.say("pool.agent_install_failed", why=why)
            lease_region = (data.get("lease") or {}).get("region") if isinstance(data.get("lease"), dict) else None
            self.state["install_error"] = {"kind": NO_REGION_PROFILE, "region": str(lease_region or "")[:40]} \
                if code == NO_REGION_PROFILE else None
            # 服务端已经给了租约：记下来，下个周期向服务端申请换号（不然会一直拿到同一个坏包）。
            # 只有 kiro-cli 明确读不到登录（切完 whoami 没有结果）才当作「号登录失效」，续租时带 login_error；
            # 写文件失败、令牌包格式不对、切换命令失败等本机问题走 switch（reason=manual），不让共享号被标成需重新登录。
            # shortcut: 「kiro-cli 明确报登录失效」用切换核对里「读不到登录信息」这句来认；要更准就让 use_account_checked 返回种类。
            login_dead = i18n.t("switch_check.why_no_whoami") in str(why)
            new = data.get("lease") if isinstance(data.get("lease"), dict) else {}
            if new.get("lease_id"):
                self.state["lease"] = {"lease_id": new["lease_id"], "account_id": new.get("account_id", ""),
                                       "alias": new.get("alias", ""), "local_name": "", "cred_version": None}
                # 完整包没装好、本机又清不掉（_drop_stray_full）：记下备份名，收回、移出、卸载时照完整包租约清。
                # 上一个临时租约留下的也接着记（它的备份还在借号名单里，本机可能退回的正是它）
                stray = stray or (old.get("stray_full") if old.get("stray_full") in self.state["borrowed"] else "")
                if stray:
                    self.state["lease"]["stray_full"] = stray
            self.state["login_failed"] = login_dead
            self.state["install_failed"] = not login_dead
            save_state(self.state, self.root)
        return ok

    def _account_removed(self, cause=None):
        """账号被移出或暂停借出：保留旧备份直到新号安装成功；借不到时每分钟 quick_check 重试。
        完整包租约例外：本机登录退回借号前、借来的备份当场删掉，不留长期令牌。"""
        lease = self.state["lease"]
        if lease and (lease.get("cred_kind") == "full" or lease.get("stray_full")):
            self.drop_full_login(lease)
            _drop_borrowed(self.store, self.state, self.root)
        self.state["lease"] = None
        self.state["login_failed"] = False
        self.state["install_failed"] = False
        self.state["install_error"] = None
        save_state(self.state, self.root)
        self.say("pool.agent_account_paused" if cause == "account_paused" else "pool.agent_account_removed")
        self.acquire()

    def quick_check(self):
        """每分钟轻量检查。只有账号被移除才同轮重新借；其他收回仍按原样只清理本机借号。
        号池下发了「在本机登录」的待办（login_task）就执行；没有租约时只在号池开了设备令牌模式（login_poll）才去查。"""
        if not self._recover_login():
            return
        lease = self.state["lease"]
        if not lease or not lease.get("lease_id") or not self.state["borrowed"]:
            if not self.state.get("login_poll"):
                return
            res = self.call(pool_client.device_status, None)
            if res.kind == pool_client.OK:
                self.take_task((res.data or {}).get("login_task"))
            return
        res = self.call(pool_client.device_status, lease["lease_id"])
        if res.kind == pool_client.NOT_YOURS:
            self.not_yours(res)
        elif res.kind == pool_client.OK and (res.data or {}).get("status") == "lease_revoked":
            if (res.data or {}).get("reason") == "account_removed":
                self._account_removed((res.data or {}).get("cause"))
            else:
                self.not_yours(pool_client.Result(pool_client.NOT_YOURS, code="lease_revoked"))
        elif res.kind == pool_client.OK:
            self.take_task((res.data or {}).get("login_task"))

    # —— 设备令牌模式：号池下发的「在本机登录」 ——

    def take_task(self, task):
        """回包里带了 login_task：记下号池开着设备令牌模式（之后没租约也每分钟查），然后执行。"""
        if not isinstance(task, dict):
            return
        if not self.state.get("login_poll"):
            self.state["login_poll"] = True
            save_state(self.state, self.root)
        self.login(task)

    def login(self, task):
        import pool_login
        st, lid = task.get("status"), task.get("login_id")
        if st == "queued":
            if pool_login.run(task, store=self.store, state=self.state, root=self.root, call=self.call, say=self.say,
                              clock=self.clock, collect=self.collect, commit=self._commit_report) == "reconcile":
                self._recover_login()
        elif st in ("waiting", "authorized") and isinstance(lid, str):
            # 本进程以前领过、已中断（客户端重启）：告诉号池失败，管理员重新发起
            self.call(pool_client.device_login_progress, lid,
                      {"status": "failed", "reason": i18n.t("pool.agent_login_interrupted")})

    def _commit_report(self, report):
        if report:
            pool_usage.commit(self.cursor, report["report_id"])

    def _recover_login(self):
        """上次在本机登录没收尾：先和号池对账再决定收下还是恢复本机。返回 False 表示本周期别的都不做。"""
        if not self.state.get("login_pending"):
            return True
        import pool_login
        return pool_login.reconcile(self)

    def _probe(self, source):
        got = self.refresh_probe(source)
        return got if isinstance(got, tuple) else (got, False)

    def _push_backup(self, lease):
        """把备份 local_name 里的完整包回传号池（R5）。备份的访问令牌过期时刻要比号池给过的版本新。"""
        name = lease.get("local_name")
        exp = _row_expiry(self.store, name)
        if not name or exp is None or int(exp) <= int(lease.get("cred_version") or 0):
            return
        try:
            data_b64 = pack_credential(self.store, name)
        except Exception:
            return
        res = self.call(pool_client.lease_credential, lease["lease_id"], {"kind": "full", "data_b64": data_b64})
        if res.kind == pool_client.OK and (res.data or {}).get("accepted") and isinstance((res.data or {}).get("version"), int):
            lease["cred_version"] = res.data["version"]
            save_state(self.state, self.root)

    def push_refreshed(self, lease):
        """完整包租约：本机令牌比号池给过的新（kiro-cli 或读额度时刷新过），先让备份等于本机，再回传。"""
        name = lease.get("local_name")
        exp = _row_expiry(self.store)
        if lease.get("cred_kind") != "full" or not name or exp is None or int(exp) <= int(lease.get("cred_version") or 0) \
                or not _same_login(self.store, name):
            return
        ok, _why = self.store.update_backup(name)
        if not ok:
            return
        _note_fp(self.store, self.state, name, lease.get("account_id", ""))
        save_state(self.state, self.root)
        self._push_backup(lease)

    def _sync_backup_from_live(self, lease):
        """本机刷新成功（whoami 读不出、不能 update_backup）：令牌行比较后写进备份，让备份和本机一致（D1）。"""
        name = lease.get("local_name")
        try:
            live = self.store.login_rows().get(keychain_token_row)
            mine = self.store.login_rows(name).get(keychain_token_row)
            return bool(live and mine) and (live == mine or self.store.replace_login_row(name, keychain_token_row, mine, live))
        except Exception:
            return False

    def acquire(self):
        kw = {"usage_report": self.report}
        region = _current_region(self.store)
        if region:
            kw["region"] = region
        res = self.call(pool_client.lease_acquire, **kw)
        if res.code == "no_available_account":
            details = (res.data or {}).get("details") if isinstance(res.data, dict) else None
            details = details if isinstance(details, dict) else {}
            poll = bool(details.get("login_poll")) or isinstance(details.get("login_task"), dict)
            if poll != bool(self.state.get("login_poll")):
                self.state["login_poll"] = poll
                save_state(self.state, self.root)
        if not self.settle(res):
            if res.code == "no_available_account":
                self.take_task(((res.data or {}).get("details") or {}).get("login_task"))
            return
        self.committed()
        if not self.grant(res.data or {}, "pool.agent_borrowed") and not self.retry_install():
            self.note_not_logged_in()
            return
        quota = _quota(self.read_quota, self.clock)    # 借到后立即读一次真实额度
        if quota is None:
            return
        if (res.data or {}).get("reading_stale"):     # 号上是旧读数：到线就直接换
            line = self.state["lease"].get("switch_at")
            if isinstance(line, (int, float)) and isinstance(quota["used"], (int, float)) and quota["used"] >= line:
                self.say("pool.agent_stale_over")
                self.switch("quota_line", quota)
                return
        self.renew(quota)       # 同一轮就把读数报上去，不等下一轮；失败不影响已借到的号

    def switch(self, reason, quota, install_error=None):
        lease = self.state["lease"]
        self.report = self.collect()
        kw = {"install_error": install_error} if install_error else {}
        res = self.call(pool_client.lease_switch, lease["lease_id"], reason, quota=quota, usage_report=self.report, **kw)
        if not self.settle(res):
            return
        self.committed()
        if not self.grant(res.data or {}, "pool.agent_switched") and (install_error or not self.retry_install()):
            self.note_not_logged_in()

    def note_not_logged_in(self):
        """借号最终失败（一个周期里所有尝试都装不上）：本机现在没有登录就再说一句，有登录不加。
        借号失败会退回借号前的登录，借号前没登录就退回未登录，状态上却只显示借了号。
        判断用本机登录表里有没有令牌行（同 login_row_lost），读不出来就不说。"""
        try:
            logged_in = self.store.login_rows().get(keychain_token_row) is not None
        except Exception:
            return
        if not logged_in:
            self.say("pool.agent_not_logged_in")

    def install_error(self):
        """换号时带给服务端的装号失败原因：上一次是「该区域没有配置」就带它，其余照旧 install_failed。"""
        return dict(self.state.get("install_error") or {"kind": "install_failed"})

    def retry_install(self):
        """借来的号装不上（切完核对不过）：当场把号还回去换下一个，最多 INSTALL_TRIES 次。
        每次失败都已照留底换回原来的登录；全失败就停在原来的登录上，下个周期再说。
        服务端按连续装号失败次数暂停借号并发设备告警（relogin_guard）。返回最后装上了没有。"""
        for _ in range(INSTALL_TRIES - 1):
            lease = self.state["lease"] or {}
            if not lease.get("lease_id") or lease.get("local_name"):
                return bool(lease.get("local_name"))
            kind = "login_failed" if self.state["login_failed"] else "manual"
            res = self.call(pool_client.lease_switch, lease["lease_id"], kind, quota=None,
                            install_error=self.install_error())
            if not self.settle(res) or not isinstance((res.data or {}).get("lease"), dict):
                return False        # 没换成或服务没给新号：停在原来的登录上，下个周期再说
            if self.grant(res.data, "pool.agent_switched"):
                return True
        return False

    def my_settings(self):
        """本机现在的四项自动切换设置，续租时报给服务端，页面上能看到。"""
        cfg = settings.load(self.root)
        return {"auto_switch": cfg["auto_switch"], "threshold": cfg["threshold"],
                "amount": cfg["threshold_amount"], "manual_gate": cfg["manual_switch_gate"]}

    def apply_settings(self, new):
        """服务端在续租里下发了设置：四项都合格才写进本机 settings.json，并记下版本；
        没下发、格式不对、哪一项不合格都不动本机设置（旧服务端、旧客户端互不影响）。"""
        if not isinstance(new, dict) or not isinstance(new.get("version"), str):
            return
        ok = (settings._is_bool(new.get("auto_switch")) and settings._is_threshold(new.get("threshold"))
              and settings._is_amount(new.get("amount")) and settings._is_bool(new.get("manual_gate")))
        if not ok:
            return
        settings.save({"auto_switch": new["auto_switch"], "threshold": new["threshold"],
                       "threshold_amount": new["amount"], "manual_switch_gate": new["manual_gate"]}, self.root)
        self.state["settings_version"] = new["version"][:32]
        save_state(self.state, self.root)

    def login_row_lost(self, lease):
        """借来的号是短期令牌：过期时 kiro-cli 会把整条登录行删掉（T44 实测）。
        本机登录里没有令牌行，或有一行没有长期令牌却已过期，就算「没了」：续租时说自己没有令牌（credential_version=0），
        服务端会把当前令牌整包再发，装的时候整条登录行（含 region、start_url、scopes）重新写回。
        用户自己的号（令牌行里带长期令牌）、读不出来、令牌行不是 JSON（旧格式）都不算。"""
        if not lease.get("local_name") or self.state["login_failed"]:
            return False
        try:
            raw = self.store.login_rows().get(keychain_token_row)
        except Exception:
            return False
        if raw is None:
            return True
        try:
            tok = json.loads(raw)
        except ValueError:
            return False
        exp = _expiry(tok)
        return isinstance(tok, dict) and not tok.get("refresh_token") and exp is not None and exp <= self.clock()

    def live_is_borrowed(self, lease):
        """现在登着的就是借来的这个号吗：登录表里的令牌行和这个号的备份里那一行是同一个访问令牌（读不出 JSON 就比原文）。
        用户中途手动切到自己的号后这里是 False：新令牌只更新备份，不把人切回来。"""
        name = lease.get("local_name")
        try:
            live, mine = self.store.login_rows().get(keychain_token_row), self.store.login_rows(name).get(keychain_token_row)
        except Exception:
            return False
        if live is None or mine is None:
            return False
        try:
            a, b = json.loads(live), json.loads(mine)
            return bool(a.get("access_token")) and a.get("access_token") == b.get("access_token")
        except (ValueError, AttributeError):
            return live == mine

    def renew(self, quota=None):
        self._task = None
        self._renew(quota)
        if self._task is not None:       # 先处理完换号、令牌包并存盘，最后才在本机登录（H6）
            self.take_task(self._task)

    def _auth_probe(self, lease, quota):
        """续租前读额度（完整包租约另外定性本机登录是不是失效）。返回 quota；AWS 明确拒绝本机长期令牌、
        且本机登着的就是这个借来的号时置 login_failed。短期包租约和基线一样只读额度。"""
        if lease.get("cred_kind") != "full" or not lease.get("local_name"):
            return _quota(self.read_quota, self.clock)
        name = lease["local_name"]
        quota, auth_dead = _quota_probe(self.read_quota, self.clock)
        if quota is None and not auth_dead and _live_key(self.store) is None and not self._row_missing(lease) \
                and _rt_same(self.store, name):
            # whoami 读不出身份（可能只是连不上 AWS）：用本机长期令牌实际刷新一次，只有 AWS 明确拒绝才算失效（W2）
            kind, rotated = self._probe(None)
            auth_dead = kind == "auth"
            if kind == "ok" and rotated and self._sync_backup_from_live(lease):
                self._push_backup(lease)        # 换发了长期令牌：同一周期回传，号池里不留作废的那份（D1）
        if auth_dead and _same_account(self.store, name) and not _rt_same(self.store, name):
            # 备份里是号池后来发的另一份长期令牌（本机只换了备份），本机这份被拒：先装上备份再读一次，
            # 只有最新的包也被拒才算失效（前提不成立时不拿本机的旧令牌去凑 N 台）
            if self._write_live(lease, restore=True)[0]:
                quota, auth_dead = _quota_probe(self.read_quota, self.clock)
            else:
                auth_dead = self._probe(name)[0] == "auth"
                if not auth_dead:
                    return None     # 备份没被拒、只是装不上：这一轮不报失效，下个周期再试
        if auth_dead and _same_login(self.store, name):
            self.state["login_failed"] = True
            save_state(self.state, self.root)
            return None
        return quota

    def _write_live(self, lease, restore=False):
        """把备份 local_name 写回本机登录并换成租约区域。返回 (成功, 本机留着没装好的新令牌)。
        restore 为真时，没装好就照写之前的留底退回；退不回去时第二项为真。"""
        name = lease["local_name"]
        snap = switch_check.take(self.store) if restore else None
        ok = manual_switch.use_account_checked(self.store, name)[0]
        if not ok:      # use_account_checked 没生效时自己会退回；它也没退回去时再照留底退一次
            if restore and (snap is None or switch_check.changed(self.store, snap)):
                return False, not switch_check.restore(self.store, snap)[0]
            return False, False
        ok = _match_region(self.store, name, lease.get("region"))[0]
        if ok or not restore:
            return ok, False
        return False, not switch_check.restore(self.store, snap)[0]

    def _row_missing(self, lease):
        """完整包租约：本机 kiro-cli 登录表里没有令牌行（用户 logout、kiro-cli 删了失效的登录）。读不出返回 False。"""
        if not lease.get("local_name"):
            return False
        try:
            return self.store.login_rows().get(keychain_token_row) is None
        except Exception:
            return False

    def _live_stale(self, cred):
        """本机令牌行（这一刻重新读）的访问令牌已过期，且新包的没过期。"""
        exp = _row_expiry(self.store)
        ver = cred.get("version")
        return (exp is None or exp <= self.clock()) and isinstance(ver, int) and ver > self.clock()

    def _renew(self, quota=None):
        lease = self.state["lease"]
        full = lease.get("cred_kind") == "full"
        lost = self.login_row_lost(lease)
        row_missing = full and self._row_missing(lease)
        if quota is None:
            quota = None if self.state["login_failed"] else self._auth_probe(lease, quota)
        if full and not self.state["login_failed"]:
            self.push_refreshed(lease)
        login_error = {"kind": "login_failed"} if self.state["login_failed"] else None
        if full:
            live_exp = _row_expiry(self.store)
            version = 0 if (lost or row_missing) else max(int(lease.get("cred_version") or 0), int(live_exp or 0))
        else:
            version = 0 if lost else lease.get("cred_version")
        res = self.call(pool_client.lease_renew, lease["lease_id"], quota, usage_report=self.report,
                        usage_probe=self.probe, login_error=login_error,
                        credential_version=version, credential_kind=lease.get("cred_kind"),
                        device_settings=self.my_settings(), settings_version=self.state.get("settings_version"))
        if not self.settle(res):
            return
        self.committed()
        data = res.data or {}
        if isinstance(data.get("login_task"), dict):
            self._task = data["login_task"]
        if isinstance(data.get("lease"), dict):
            for key in ("expires_at", "grace_until", "switch_at", "stop_at"):
                if key in data["lease"]:
                    lease[key] = data["lease"][key]
            started = pool_usage._ts_ms(data["lease"].get("started_at"))     # 号池说的借号时间，给补记换号记录用
            if started is not None:
                lease["started_ms"] = started
            save_state(self.state, self.root)
        self.apply_settings(data.get("settings"))
        if data.get("action") == "switch":
            reason = {"account_needs_relogin": "login_failed", "device_install_failed": "manual"}.get(
                data.get("reason"), "quota_line")      # 号没问题、只是本机装不上：照手动换号走，号池不再把号标失效
            self.switch(reason, quota)
            return
        if not lease.get("local_name"):
            # 这个号一直没装上（装的时候读不到登录），服务端也没让换：本机自己申请换一个，不能停在没登录上还报续租成功
            self.switch("manual", quota, install_error=self.install_error())
            return
        written, attempted = False, False
        cred = data.get("credential")
        if isinstance(cred, dict) and not full and cred.get("kind") != "full":
            # 短期包租约收到短期包：基线规则
            lease["cred_version"] = cred.get("version", lease.get("cred_version"))
            files = _unpack(cred)
            on_borrowed = self.live_is_borrowed(lease)       # 要在覆盖备份之前问
            if files and export_import._write_account(self.store, lease["local_name"], files):
                _note_fp(self.store, self.state, lease["local_name"], lease.get("account_id", ""))
                # 登录行没了（过期被 kiro-cli 删掉）或现在登的就是这个号：整行写回/换新令牌。
                # 用户中途手动切到别的号：只更新本机备份，不切回来。
                if lost or on_borrowed:
                    written = manual_switch.use_account_checked(self.store, lease["local_name"])[0]
                    if written:     # 新令牌包里的 profile 是入池时的区域，写回后再换成租约区域的
                        written = _match_region(self.store, lease["local_name"], lease.get("region"))[0]
        elif isinstance(cred, dict):
            # 完整包（设备令牌模式），或号切回 central 后的降级短期包
            new_full = cred.get("kind") == "full"
            on_this = lost or row_missing or _same_account(self.store, lease["local_name"]) \
                or self.live_is_borrowed(lease)
            files = _unpack(cred)
            if files and export_import._write_account(self.store, lease["local_name"], files):
                _note_fp(self.store, self.state, lease["local_name"], lease.get("account_id", ""))
                if new_full:
                    # 新包换了设备注册（号重新登录过）：本机还是旧注册时也要写回
                    need = on_this and (lost or row_missing or self.state["login_failed"] or not full
                                        or self._live_stale(cred) or not _same_reg(self.store, lease["local_name"]))
                else:
                    need = on_this
                left = False
                if need:
                    attempted = True
                    # 短期包换成完整包没装好：本机退回写之前的样子，不留没记账的长期令牌（下次续租仍报 short，号池重发）
                    written, left = self._write_live(lease, restore=new_full and not full)
                lease["cred_version"] = cred.get("version", lease.get("cred_version"))
                if written or not need or left:     # 本机登录确实换上了（或本机登的不是这个号、只改了备份）才算装着新包；
                    lease["cred_kind"] = "full" if new_full else "short"      # 退不回去时也记 full，收回时照样清
            if attempted and not written and full and new_full:
                # 最新的完整包也写不回本机：用这份包实际刷新一次定性（W1）
                q, _rotated = self._probe(lease["local_name"])
                if q == "ok":
                    self._push_backup(lease)        # 先回传刷新后的包，再换号删备份（D1）
                if q == "auth":
                    self.state["login_failed"] = True
                    self.state["install_failed"] = False
                    save_state(self.state, self.root)
                    self.say("pool.agent_install_failed", why=i18n.t("switch_check.why_no_whoami"))
                    return
        if (lost or row_missing) and not written:
            # 登录行没了又没写回去：kiro-cli 现在是未登录。不报续租成功，下个周期申请换号
            self.state["install_failed"] = True
            self.state["login_failed"] = False
            save_state(self.state, self.root)
            self.say("pool.agent_install_failed", why=i18n.t("switch_check.why_no_whoami"))
            return
        self.state["login_failed"] = False
        save_state(self.state, self.root)
        self.say("pool.agent_keep", alias=lease.get("alias", ""))

    def run(self):
        if not self._recover_login():     # 上次在本机登录没收尾，又连不上号池：这一轮什么都不做
            return
        # 上次崩在换号半路留下的、已不是当前租约的借来的号，先清掉（只清记在册的）。
        # 没有租约、或导入失败等换号时不清：不在服务没答话时凭空删号，等下次借到号落地时一起清。
        cur = (self.state["lease"] or {}).get("local_name")
        if self.state["lease"] and not self.state["login_failed"] and not self.state["install_failed"] \
                and any(n != cur for n in self.state["borrowed"]):
            _drop_borrowed(self.store, self.state, self.root, keep=cur)
            save_state(self.state, self.root)
        self.report = self.collect()
        if self.state["lease"] is not None:
            if self.state["install_failed"]:
                self.switch("manual", None, install_error=self.install_error())      # 本机装不上这个号：换一个，不报登录失效
            else:
                self.renew()
            return
        # 守卫只在开始借号前问：已经借到之后本机会有「自己的号加借来的号」，不能因此停掉续租
        ok, why = pool_guard.check_single_account(self.store)
        if not ok:
            self.say("pool.agent_guard", why=why)
            return
        self.acquire()


def drop_full_for_leave(root=None, store=None):
    """sk pool leave（卸载前）：借着的是完整包租约（设备令牌模式，含长期令牌）就像收回时一样清掉：
    本机登录退回借号前、删借来的备份、清租约。不管号池收没收到「我走了」都要清。短期包租约不动（和以前一样）。
    返回清了没有；出错不抛。"""
    try:
        lease = load_state(root).get("lease")
        if not lease or (lease.get("cred_kind") != "full" and not lease.get("stray_full")):
            return False
        t = _Tick(lambda _m: None, root, None, store, None, time.time)
        t.drop_full_login(t.state["lease"])
        _drop_borrowed(t.store, t.state, t.root)
        t.state["lease"] = None
        save_state(t.state, t.root)
        return True
    except Exception:
        return False


def quick_check(out, root=None, context=None, store=None, clock=time.time, refresh_probe=None):
    """sk watch 在两次完整续租之间每分钟调一次。出错一律静默。"""
    try:
        _Tick(out, root, context, store, None, clock, refresh_probe=refresh_probe).quick_check()
    except Exception:
        pass


def tick(out, root=None, context=None, store=None, read_quota=None, clock=time.time, refresh_probe=None):
    """sk watch 每轮在 pool_sync 开着时调一次。root、context、store、read_quota、clock、refresh_probe 给测试用。"""
    try:
        _Tick(out, root, context, store, read_quota, clock, refresh_probe=refresh_probe).run()
    except pool_client.PoolClientError as exc:
        out(i18n.t("pool.agent_not_ready", why=str(exc)))
