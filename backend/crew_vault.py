"""把 kiro-cli 当前登录同步进 Kiro Crew 自己的登录库（Crew 0.17 起只跑自有引擎）。

Crew 0.17 移除了 kiro-cli 聊天后端：agent.acp_backend 就算存 "kiro" 也落到 KAS
（agent_sdk/backends.py 的 KIRO_SELECTION_BACKEND）。KAS 只跑 Crew 自带引擎，凭据只
从 Crew 自己的加密库 kas/.vault/secrets.enc 取（acp/kas_host_auth.py 的
answer_from_vault），不再读 kiro-cli 的 data.sqlite3。kiro-cli 切得再成功，Crew 库
是空的就报「去设置里登录」，/api/sessions/usage 回 signin_required。

同步规则：
- refresh_token 故意不写进 Crew 库。Crew 自己因此永不调刷新接口，也就不会轮换刷新令牌、
  把 kiro-cli 和 ShiftKey 备份手里的 refresh_token 作废。刷新令牌仍只有 kiro-cli 和
  ShiftKey 碰；Crew 只拿访问令牌（access_token）用。
- 访问令牌一小时过期：后台线程每 60 秒对一次账。kiro-cli 库里的令牌剩不到 10 分钟时，
  用 kiro_api.refresh 续期并 CAS 写回 kiro-cli 库（别人已改过就重读库里最新的那份），
  再把新 access_token 写进 Crew 库。
- 只换 access_token（账号没变）时不 bump signin_generation：Crew 的 vault 身份指纹不
  变，正在跑的 KAS 会话不会被踢下线。换账号 / 换区域 / 手动要求跟随时 bump，Crew 的
  每轮身份清理会自动退役还拿着旧令牌的 KAS 进程。

单元测试通过参数传入假的 store / token_store / refresh_fn / kas_token_cls，绝不碰真库。
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from datetime import datetime, timezone

# 以 python -I 独立模式直接跑本文件时，解释器不会自动把脚本目录放进 sys.path
_SELF_DIR = os.path.dirname(os.path.abspath(__file__))
if _SELF_DIR not in sys.path:
    sys.path.insert(0, _SELF_DIR)

import keychain

TOKEN_KEY = keychain.SERVICE_TOKEN
DEVREG_KEY = keychain.SERVICE_DEVREG
BUILDER_ID_START_URL = "https://view.awsapps.com/start"
IDENTITIES = ("external_idp", "builder_id", "identity_center", "social")

REFRESH_AHEAD_SECS = 600        # 访问令牌剩不到 10 分钟就续，留出 Crew 3 分钟刷新余量
SYNC_INTERVAL_SECS = 60
DAEMON_INTERVAL_SECS = 20       # 外部守护进程对账间隔；轮询请求文件每 1.5 秒一次
REQUEST_POLL_SECS = 1.5
STARTUP_DELAY_SECS = 8

# Crew 的沙箱不让 App 后端读写 ~/.kiro/crew/kas（这是刻意隔离）。真正写 Crew 库的进程
# 是在沙箱外由 launchd 拉起的本文件守护模式；App 后端只往 ~/.shiftkey 下写一个小请求文件
# 通知它立刻对账，两边通过 ~/.shiftkey 交换非敏感状态。
DATA_ROOT = os.path.join(os.path.expanduser("~"), ".shiftkey")

_TIME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.\d+)?(?:Z|\+00:00)?$")


def _parse_expiry(text):
    """kiro-cli 的 expires_at（ISO 串）-> epoch 秒；认不出返回 None。"""
    m = _TIME_RE.match(text) if isinstance(text, str) else None
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S").replace(
            tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def _format_expiry(epoch):
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _loads(text):
    try:
        obj = json.loads(text or "")
    except Exception:
        return None
    return obj if isinstance(obj, dict) else None


def build_fields(tok, profile):
    """从 kiro-cli 的 token 字典和当前 profile 造 KasToken 的关键字参数（不含 refresh_token）。

    造不出来（缺 access_token、缺过期时间、IdC 缺 profile ARN）返回 None。
    """
    if not isinstance(tok, dict):
        return None
    access = tok.get("access_token")
    exp = _parse_expiry(tok.get("expires_at"))
    if not isinstance(access, str) or not access or exp is None:
        return None
    start_url = str(tok.get("start_url") or "").strip()
    arn = str((profile or {}).get("arn") or "").strip()
    region = str(tok.get("region") or "us-east-1").strip() or "us-east-1"
    if start_url and start_url.rstrip("/").lower() == BUILDER_ID_START_URL:
        identity, provider = "builder_id", "BuilderId"
        profile_arn = arn or None
    else:
        identity, provider = "identity_center", "Enterprise"
        profile_arn = arn or None
        if not profile_arn:
            return None
    return {
        "access_token": access,
        "expires_at": datetime.fromtimestamp(exp, tz=timezone.utc),
        "provider": provider,
        "identity": identity,
        "refresh_token": None,          # 关键：不给 Crew 刷新令牌，防止它和 kiro-cli 抢着轮换
        "profile_arn": profile_arn,
        "region": region,
        "auth_method": None,
        "client_id": None,              # 不参与刷新，也不影响指纹稳定（None 恒定）
        "client_secret": None,
        "extra": {"start_url": start_url} if start_url else {},
    }


def _default_refresh(region, client_id, client_secret, refresh_token):
    import kiro_api
    return kiro_api.refresh(region, client_id, client_secret, refresh_token)


def _default_kas_token_cls():
    from kiro_crew.auth.store import KasToken
    return KasToken


def _default_token_store():
    from kiro_crew.auth.bridge import default_token_store
    return default_token_store()


def _read_slot(token_store, identity):
    """读一个槽位；读错了让异常抛出去，绝不把「读失败」当成「空槽」去覆盖。

    Crew 的 TokenStore.load 会把底层 OSError 吞成 None，导致调用方误以为槽是空的而重写。
    有底层 _vault.get 就直接读并用 JSON 取比对字段；测试假库没有 _vault 就走它的 load。
    """
    vault_obj = getattr(token_store, "_vault", None)
    get_fn = getattr(vault_obj, "get", None) if vault_obj is not None else None
    if callable(get_fn):
        sec = get_fn(identity)
        if sec is None:
            return None
        obj = json.loads(sec.reveal())
        from types import SimpleNamespace
        return SimpleNamespace(**obj)
    loader = getattr(token_store, "load", None)
    return loader(identity) if callable(loader) else None


def _write_vault(token_store, fields, kas_token_cls, force_account):
    """在库锁里按 Crew 自己的登录提交方式写入；没变化就不写（不动 write_stamp）。"""
    outcome = ["unchanged"]

    def _action():
        cur = _read_slot(token_store, fields["identity"])
        others_present = [o for o in IDENTITIES
                          if o != fields["identity"] and _read_slot(token_store, o) is not None]
        account_changed = (
            force_account or cur is None
            or getattr(cur, "profile_arn", None) != fields["profile_arn"]
            or getattr(cur, "region", None) != fields["region"]
            or getattr(cur, "identity", None) != fields["identity"]
            or bool(others_present)
        )
        if (not account_changed and cur is not None
                and getattr(cur, "access_token", None) == fields["access_token"]
                and not getattr(cur, "refresh_token", None)):
            return
        if account_changed and hasattr(token_store, "bump_signin_generation"):
            token_store.bump_signin_generation()
        token_store.save(kas_token_cls(**fields))
        for other in IDENTITIES:
            if other != fields["identity"] and _read_slot(token_store, other) is not None:
                token_store.delete(other)
        outcome[0] = "saved"

    if hasattr(token_store, "with_signout_lock"):
        token_store.with_signout_lock(_action)
    else:
        _action()
    return outcome[0]


def _resolve_store(store):
    """允许传 AccountStore 实例，也允许传取实例的工厂函数（如 server.store）。"""
    if callable(store) and not hasattr(store, "login_rows"):
        return store()
    return store


def sync_once(store, token_store, now=None, refresh_fn=None, kas_token_cls=None,
              force_account=False):
    """对一次账，返回 (ok, 状态串)。失败绝不清空 Crew 库，也不抛异常给调用方。"""
    try:
        store = _resolve_store(store)
        now = time.time() if now is None else now
        reader = getattr(store, "login_rows", None)
        if not callable(reader):
            return False, "no_reader"
        rows = reader(None) or {}
        raw = rows.get(TOKEN_KEY) or ""
        tok = _loads(raw)
        if not tok or not tok.get("access_token"):
            return False, "no_kiro_cli_token"

        exp = _parse_expiry(tok.get("expires_at"))
        if exp is None or exp - now < REFRESH_AHEAD_SECS:
            dev = _loads(rows.get(DEVREG_KEY) or "") or {}
            if tok.get("refresh_token") and dev.get("client_id") and dev.get("client_secret"):
                rf = refresh_fn if refresh_fn is not None else _default_refresh
                try:
                    got = rf(str(tok.get("region") or dev.get("region") or "us-east-1"),
                             dev["client_id"], dev["client_secret"], tok["refresh_token"])
                except Exception:
                    got = None
                if got and got.get("access_token"):
                    nt = dict(tok)
                    nt["access_token"] = got["access_token"]
                    nt["expires_at"] = _format_expiry(now + float(got.get("expires_in") or 3600))
                    if got.get("refresh_token"):
                        nt["refresh_token"] = got["refresh_token"]
                    new_raw = json.dumps(nt, ensure_ascii=False, separators=(",", ":"))
                    cas = getattr(store, "replace_login_row", None)
                    if callable(cas) and cas(None, TOKEN_KEY, raw, new_raw):
                        tok, raw = nt, new_raw
                    else:
                        # CAS 没写成：说明 kiro-cli 或别的进程已刷新，重读库里最新的
                        rows2 = reader(None) or {}
                        raw2 = rows2.get(TOKEN_KEY) or ""
                        tok2 = _loads(raw2)
                        if tok2 and tok2.get("access_token"):
                            tok, raw = tok2, raw2

        prof_fn = getattr(store, "current_profile", None)
        profile = prof_fn() if callable(prof_fn) else {}
        fields = build_fields(tok, profile)
        if fields is None:
            return False, "unsupported_token"
        cls = kas_token_cls or _default_kas_token_cls()
        return True, _write_vault(token_store, fields, cls, force_account)
    except Exception as exc:   # noqa: BLE001 - 后台对账不能拖垮 ShiftKey
        # 只记异常类型，不回显可能带响应体的报错文字，更不能带令牌；守护模式留完整调用栈定位
        if _TRACE_ERRORS:
            import traceback
            traceback.print_exc(file=sys.stderr)
        return False, type(exc).__name__


def _trigger_path(root=None):
    return os.path.join(root or DATA_ROOT, "crew_vault_sync_request.json")


def _status_path(root=None):
    return os.path.join(root or DATA_ROOT, "crew_vault_status.json")


def _atomic_write_json(path, obj):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, mode=0o700, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            json.dump(obj, fp, ensure_ascii=False)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_trigger(root=None):
    try:
        with open(_trigger_path(root), "r", encoding="utf-8") as fp:
            obj = json.load(fp)
        if isinstance(obj, dict):
            return obj.get("ts"), bool(obj.get("force_account"))
    except Exception:
        pass
    return None, False


# ---------- App 内发请求 + 沙箱外守护进程 ----------

_req_lock = threading.Lock()
_last_req_at = 0.0


def request_sync(force_account=False, root=None):
    """通知沙箱外的同步守护进程尽快对一次账。只写 ~/.shiftkey 下的小文件，绝不碰 Crew 库。"""
    global _last_req_at
    now = time.time()
    with _req_lock:
        if not force_account and now - _last_req_at < 3.0:
            return
        _last_req_at = now
    try:
        prev_ts, prev_force = _read_trigger(root)
        _atomic_write_json(_trigger_path(root), {
            "ts": now,
            "force_account": bool(force_account or (prev_force and now - (prev_ts or 0) < 30)),
        })
    except Exception:   # noqa: BLE001 - 通知失败不影响主流程
        pass


def _build_live_store():
    import account_store
    import os_mac
    import os_select

    os_mod = os_select.load()[0] or os_mac
    home = os.path.expanduser("~")
    return account_store.AccountStore(
        root=os.path.join(home, ".shiftkey", "accounts"),
        db_path=os_mod.kiro_db_path(),
        cli_path=os_mod.find_kiro_cli() or "kiro-cli",
    )


def _acquire_daemon_lock(root=None):
    """单实例文件锁：已有守护进程在跑时返回 None（POSIX 用 flock，Windows 用 msvcrt 字节锁）。"""
    path = os.path.join(root or DATA_ROOT, "crew_vault_daemon.lock")
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_END)
            if os.lseek(fd, 0, os.SEEK_CUR) == 0:
                os.write(fd, b"0")
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        return None
    return fd     # 不关：锁随文件描述符一直持有到守护退出


def _release_daemon_lock(fd):
    if fd is None:
        return
    try:
        if os.name == "nt":
            import msvcrt
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


_TRACE_ERRORS = False


def run_daemon(interval=DAEMON_INTERVAL_SECS, store=None, token_store=None, root=None, stop_event=None):
    """在 Crew 沙箱外常驻运行：由网关 on_startup 钩子线程调用（或独立进程 __main__）。

    同时只跑一个实例（单实例文件锁）；stop_event 置位后尽快退出并在 finally 释放锁。
    写状态文件只记非敏感字段。
    """
    global _TRACE_ERRORS
    _TRACE_ERRORS = True
    _lock_fd = _acquire_daemon_lock(root)
    if _lock_fd is None:
        return
    try:
        store = store or _build_live_store()
        ts_obj = token_store
        last_sync = 0.0
        last_trig_ts = None
        force = True        # 刚启动先强同步一次当前登录
        min_gap = 5.0
        while stop_event is None or not stop_event.is_set():
            trig_ts, trig_force = _read_trigger(root)
            gap = time.time() - last_sync
            if gap >= max(5, interval):
                due = True
            elif trig_ts is not None and trig_ts != last_trig_ts and gap >= min_gap:
                due = True
            else:
                due = False
            if due:
                new_force = False
                if trig_ts is not None and trig_ts != last_trig_ts:
                    last_trig_ts = trig_ts
                    new_force = trig_force
                cur_force = force or new_force
                force = False
                last_sync = time.time()
                try:
                    ts_obj = ts_obj or _default_token_store()
                    ok, why = sync_once(store, ts_obj, force_account=cur_force)
                except Exception as exc:   # noqa: BLE001
                    ok, why = False, type(exc).__name__
                status = {"ts": datetime.now(timezone.utc).isoformat(), "ok": ok, "why": why}
                try:
                    with _read_slot_quiet(ts_obj) as t:
                        if t is not None:
                            status["identity"] = t.identity
                            exp = t.expires_at
                            status["expires_at"] = exp if isinstance(exp, str) else exp.isoformat()
                    _atomic_write_json(_status_path(root), status)
                except Exception as exc:   # noqa: BLE001
                    import traceback
                    sys.stderr.write("crew_vault status write failed: %s\n%s\n" % (type(exc).__name__, traceback.format_exc()))
                    sys.stderr.flush()
                if not ok:
                    sys.stderr.write("crew_vault sync failed: %s\n" % why)
                    sys.stderr.flush()
            if stop_event is not None:
                stop_event.wait(REQUEST_POLL_SECS)
            else:
                time.sleep(REQUEST_POLL_SECS)
    finally:
        _release_daemon_lock(_lock_fd)


import contextlib as _contextlib


@_contextlib.contextmanager
def _read_slot_quiet(token_store):
    try:
        t = _read_slot(token_store, "identity_center") or _read_slot(token_store, "builder_id")
    except Exception:
        t = None
    yield t


if __name__ == "__main__":
    run_daemon()
