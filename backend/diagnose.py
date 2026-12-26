"""ShiftKey 一键自检：只读、独立限时，不碰钥匙串、不触发 macOS 权限弹窗。

十项检查都在守护线程里并行跑。每项有自己的截止时间，另有 20 秒总截止时间；
卡住的一项只会被标成「有问题」，不会拖住其他项。连接性检查只做 TLS 握手，
不发 HTTP 请求、不附带任何令牌。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import socket
import ssl
import stat
import threading
import time
import urllib.parse

import account_store
import auto_switch
import backup_crypto
import i18n
import pool_state
import crew_account
import kiro_api
import os_select
import process_check
import running_check

TOTAL_LIMIT = 20.0
ITEM_LIMIT = 5.0
LOGIN_LIMIT = 15.0
NETWORK_LIMIT = 12.0
CONNECTION_ATTEMPTS = 3
CONNECTION_TIMEOUT = 5.0
def crew_key_expired():
    """后台钥匙过期时的处理建议，按后台语言出。"""
    return (i18n.t("dg.crew_key_expired_1") + i18n.t("dg.crew_key_expired_2")
            + i18n.t("dg.crew_key_expired_3"))


def login_advice():
    """没登录时的处理建议，按后台语言出。"""
    return i18n.t("dg.login_advice")


def relogin_advice():
    """备份登录过期时的处理建议，按后台语言出。"""
    return i18n.t("dg.relogin_advice")


def _item(key, label, status, detail, advice):
    """构造一项自检结果；status 只允许 ok / unstable / problem。"""
    return {"key": key, "label": label, "status": status,
            "detail": detail, "advice": advice}


def _safe_cli(runner, *args):
    """只跑 --version 或 whoami；命令出错返回空文字，不抛到自检结果之外。"""
    try:
        return runner(*args) or ""
    except Exception:
        return ""


def check_cli_version(runner):
    """检查 kiro-cli 命令是否存在，并从 --version 读取版本号。"""
    version = " ".join(str(_safe_cli(runner, "--version")).split())[:120]
    if version:
        return _item("cli", i18n.t("dg.cli_label"), "ok", i18n.t("dg.cli_found", version=version),
                 i18n.t("dg.no_action"))
    return _item("cli", i18n.t("dg.cli_label"), "problem", i18n.t("dg.cli_missing"),
                 i18n.t("dg.cli_install_hint"))


def check_login(whoami_text):
    """从 whoami 的结构化输出判断登录身份；没有邮箱或带 error 就按未登录/过期处理。"""
    info = account_store.parse_whoami(whoami_text)
    structured_error = False
    first = (whoami_text or "").splitlines()[:1]
    if first:
        try:
            head = json.loads(first[0])
            structured_error = isinstance(head, dict) and bool(
                head.get("error") or head.get("signedIn") is False)
        except ValueError:
            pass
    if info["email"] and not structured_error:
        return _item("login", i18n.t("dg.login_label"), "ok", i18n.t("dg.login_ok", email=info["email"]),
                 i18n.t("dg.no_action"))
    return _item("login", i18n.t("dg.login_label"), "problem", i18n.t("dg.login_expired"),
                 login_advice())


def check_login_cli(runner):
    """跑一次 whoami 再判断登录身份。

    whoami 每次都要联网，慢的时候要二十秒，所以它只能在这一项的线程里跑：
    这一项单独限时，卡住时只标成超时，不会拖住其他检查，也不会拖过总时限。
    """
    return check_login(_safe_cli(runner, "whoami", "-f", "json"))


def login_region(store):
    """从 kiro-cli 数据库只读登录区域；读不到返回空串，网络项会退回默认区域。"""
    try:
        return store.current_login_region() or ""
    except Exception:
        return ""


def check_region(store):
    """直接读 kiro-cli 数据库里选中的 Kiro 区域，不运行 profile 命令。"""
    try:
        arn = (store.current_profile() or {}).get("arn") or ""
    except Exception:
        arn = ""
    if arn:
        return _item("region", i18n.t("dg.region_label"), "ok", i18n.t("dg.region_ok"),
                 i18n.t("dg.no_action"))
    return _item("region", i18n.t("dg.region_label"), "problem", i18n.t("dg.region_missing"),
                 i18n.t("dg.region_pick_hint"))


def connection_targets(idc_region=""):
    """列出 kiro_api 使用的登录服务器与各区域 Kiro 服务器，去重后返回 (名称, 主机名)。"""
    region = idc_region if kiro_api._IDC_REGION_RE.match(idc_region or "") else "us-east-1"
    targets = [(i18n.t("dg.oidc_label"), f"oidc.{region}.amazonaws.com")]
    seen = {targets[0][1]}
    for region_name, url in kiro_api._HOSTS.items():
        host = urllib.parse.urlsplit(url).hostname or ""
        if not host or host in seen:
            continue
        seen.add(host)
        targets.append((i18n.t("dg.kiro_server_label", region=region_name), host))
    return targets


def socket_connect(host, timeout=CONNECTION_TIMEOUT, clock=None,
                   connect=None, context=None):
    """连到 443 端口并做完 TLS 握手，量到握手完成为止；返回 (是否成功, 用时秒数)。

    只握手，不发 HTTP 请求、不带任何令牌。握手出错（证书不对、超时、被断开）都算
    这一次没通。clock/connect/context 默认用真的，测试传假的。
    """
    clock = clock or time.monotonic
    connect = connect or socket.create_connection
    if context is None:
        context = ssl.create_default_context()
    started = clock()
    try:
        raw = connect((host, 443), timeout=timeout)
    except Exception:
        return False, clock() - started
    try:
        tls = context.wrap_socket(raw, server_hostname=host)
        try:
            tls.close()
        except Exception:
            pass
        return True, clock() - started
    except Exception:
        try:
            raw.close()
        except Exception:
            pass
        return False, clock() - started


def _connect_all(targets, connector, attempts, timeout, clock):
    """所有地址的所有次连接同时开始，最多等 timeout + 0.2 秒；按地址返回各次结果。

    一个地址一个地址轮流连，地址一多、网络一慢，整项就会先撞上自己的时限，只剩一句
    「这项检查超时」，看不出每个地址通了没。同时连才能在一次超时里收齐每个地址的结果。
    """
    slots = {}
    threads = []

    def one(index, host, attempt):
        """执行一次连接并把结果写回自己的槽位。"""
        try:
            slots[(index, attempt)] = connector(host, timeout)
        except Exception:
            slots[(index, attempt)] = (False, timeout)

    for index, (_label, host) in enumerate(targets):
        for attempt in range(attempts):
            thread = threading.Thread(target=one, args=(index, host, attempt), daemon=True)
            thread.start()
            threads.append(thread)
    deadline = clock() + timeout + 0.2
    for thread in threads:
        thread.join(max(0.0, deadline - clock()))
    return [[slots.get((index, attempt), (False, timeout)) for attempt in range(attempts)]
            for index in range(len(targets))]


def check_network(connector=socket_connect, idc_region="", attempts=CONNECTION_ATTEMPTS,
                  timeout=CONNECTION_TIMEOUT, clock=time.monotonic):
    """所有地址同时连接，每个地址连三次、每次限时五秒；汇总成正常、不稳或有问题。"""
    targets = connection_targets(idc_region)
    got_all = _connect_all(targets, connector, attempts, timeout, clock)
    lines, total_ok, total = [], 0, 0
    all_good = True
    for (label, _host), got in zip(targets, got_all):
        ok_count = sum(1 for success, _elapsed in got if success)
        average = sum(float(elapsed) for _success, elapsed in got) / max(1, len(got))
        total_ok += ok_count
        total += attempts
        if ok_count != attempts:
            all_good = False
        lines.append(i18n.t("dg.connection_line", label=label, attempts=attempts,
                            ok_count=ok_count, average=f"{average:.1f}"))
    detail = i18n.t("alert.joiner").join(lines)
    if total_ok == 0:
        status, advice = "problem", i18n.t("dg.network_problem")
    elif all_good and total_ok == total:
        status, advice = "ok", i18n.t("dg.no_action")
    else:
        status, advice = "unstable", i18n.t("dg.network_unstable")
    return _item("network", i18n.t("dg.network_label"), status, detail, advice)


def check_crew_gateway(env=None, opener=None, timeout=ITEM_LIMIT):
    """复用运行检查/读额度共用的网关换令牌与 JSON 调用，只判断连接状态。"""
    env = os.environ if env is None else env
    opener = opener or running_check._default_open
    origin = (env.get("KIROCREW_GATEWAY_ORIGIN") or "").strip().rstrip("/")
    secret = env.get("KIROCREW_PROXY_SECRET") or ""
    proof = (env.get("KIROCREW_GATEWAY_ORIGIN_PROOF") or "").strip().lower()
    app = env.get("KIROCREW_APP_NAME") or running_check.DEFAULT_APP_NAME
    if not origin or not secret:
        return _item("crew", i18n.t("dg.crew_label"), "problem", i18n.t("notify_push.no_gateway"),
                     i18n.t("dg.crew_started_hint"))
    expected = hmac.new(secret.encode("utf-8"), origin.encode("utf-8"),
                        hashlib.sha256).hexdigest()
    if not proof or not hmac.compare_digest(expected, proof):
        return _item("crew", i18n.t("dg.crew_label"), "problem", i18n.t("notify_push.bad_proof"),
                     i18n.t("dg.crew_started_hint"))
    try:
        token = running_check._exchange_token(origin, app, secret, opener, timeout)
        code, _ = running_check._get_json(origin, crew_account.USAGE_PATH, None,
                                          token, opener, timeout)
    except running_check._GatewayError as exc:
        reason = str(exc)
        if any(mark in reason for mark in (" 401", " 403")):
            return _item("crew", i18n.t("dg.crew_label"), "problem", i18n.t("dg.crew_denied"),
                         crew_key_expired())
        return _item("crew", i18n.t("dg.crew_label"), "problem", reason,
                     i18n.t("dg.crew_started_hint_retry"))
    except Exception:
        return _item("crew", i18n.t("dg.crew_label"), "problem", i18n.t("dg.crew_error"),
                     i18n.t("dg.crew_retry_hint"))
    if code in (401, 403):
        return _item("crew", i18n.t("dg.crew_label"), "problem", i18n.t("dg.crew_denied_code", code=code),
                     crew_key_expired())
    if code == 200:
        return _item("crew", i18n.t("dg.crew_label"), "ok", i18n.t("dg.crew_ok"),
                     i18n.t("dg.no_action"))
    return _item("crew", i18n.t("dg.crew_label"), "unstable", i18n.t("dg.crew_status", code=code),
                 i18n.t("dg.crew_retry_hint"))


def check_permissions(root=None):
    """只读取 ~/.shiftkey 的目录与文件权限：目录 700、文件 600，不 chmod。"""
    if not os_select.current().mode_check_applies():
        return _item("permissions", i18n.t("dg.permissions_label"), "ok",
                     i18n.t("dg.permissions_not_applicable"), i18n.t("dg.no_action"))
    root = root or pool_state.ROOT
    if not os.path.isdir(root):
        return _item("permissions", i18n.t("dg.permissions_label"), "problem", i18n.t("dg.config_dir_missing"),
                     i18n.t("dg.config_dir_create_hint"))
    bad = []
    for current, dirs, files in os.walk(root, followlinks=False):
        mode = stat.S_IMODE(os.stat(current).st_mode)
        if mode != 0o700:
            bad.append(i18n.t("dg.dir_mode_bad", name=os.path.basename(current) or current,
                              mode=oct(mode)))
        for name in files:
            path = os.path.join(current, name)
            try:
                fmode = stat.S_IMODE(os.stat(path).st_mode)
            except OSError:
                bad.append(i18n.t("dg.file_mode_unreadable", name=name))
                continue
            if fmode != 0o600:
                bad.append(i18n.t("dg.file_mode_bad", name=name, mode=oct(fmode)))
    if bad:
        return _item("permissions", i18n.t("dg.permissions_label"), "problem",
                     i18n.t("server.name_joiner").join(bad[:6]),
                     i18n.t("dg.permissions_fix_hint"))
    return _item("permissions", i18n.t("dg.permissions_label"), "ok", i18n.t("dg.permissions_ok"),
                 i18n.t("dg.no_action"))


def expired_backup_count(store, root=None):
    """按持久化的 auth 错误类型数出登录过期的备份行数。"""
    errors = pool_state.load(root or pool_state.ROOT)["errors"]
    emails = {str(key).split("|", 1)[0].lower()
              for key, error in errors.items()
              if isinstance(error, dict) and error.get("kind") == "auth"}
    accounts = store.list_accounts().get("accounts", [])
    return sum(1 for account in accounts
               if (account.get("email") or "").lower() in emails)


def check_backup_encryption(store):
    """检查备份加密：全都加密了算正常；还有明文的算不稳；钥匙串读不到算有问题。

    只读：不调 backup_crypto.get_key —— 新装机器（钥匙串回 44、还没有加密文件）
    它会生成新钥匙写进钥匙串，点一下「自检」钥匙串就多出一条记录。这里只用
    read_key_hex 和 has_encrypted_files 看一眼，绝不改钥匙串。
    """
    hex_text, code = backup_crypto.read_key_hex(store.keychain_runner)
    key_ok = False
    if hex_text:
        try:
            key_ok = len(bytes.fromhex(hex_text)) == backup_crypto.KEY_BYTES
        except ValueError:
            key_ok = False
    plain = 0
    for name in store.names():
        for filename in account_store.ENCRYPTED_FILES:
            try:
                with open(os.path.join(store.acct_dir(name), filename), "rb") as f:
                    head = f.read(len(backup_crypto.MAGIC))
            except OSError:
                continue
            if head and not head.startswith(backup_crypto.MAGIC):
                plain += 1
    if not key_ok:
        if code == backup_crypto.NOT_FOUND:
            # 钥匙串里确实没有这条记录：有加密文件（或说不准有没有）都当钥匙没了报
            if backup_crypto.has_encrypted_files(store.root) is not False:
                return _item("backup", i18n.t("dg.backup_label"), "problem",
                             i18n.t("dg.backup_key_missing"), relogin_advice())
            if plain:
                # 有明文备份：等下次启动后台再加密，这里不生成钥匙
                return _item("backup", i18n.t("dg.backup_label"), "unstable",
                             i18n.t("dg.backup_plain_left", count=plain),
                             i18n.t("dg.backup_encrypt_next_start"))
            return _item("backup", i18n.t("dg.backup_label"), "ok",
                         i18n.t("dg.backup_all_encrypted"), i18n.t("dg.no_action"))
        # 别的退出码，或读到的不是合格的钥匙
        key = ("dg.backup_unreadable_windows"
               if getattr(os_select.current(), "PLATFORM", "") == "win32"
               else "dg.backup_unreadable")
        return _item("backup", i18n.t("dg.backup_label"), "problem",
                     i18n.t(key, why=code), i18n.t("dg.retry_later"))
    if plain:
        return _item("backup", i18n.t("dg.backup_label"), "unstable",
                     i18n.t("dg.backup_plain_left", count=plain),
                     i18n.t("dg.backup_migrate_hint"))
    return _item("backup", i18n.t("dg.backup_label"), "ok",
                 i18n.t("dg.backup_all_encrypted"), i18n.t("dg.no_action"))


def check_expired_backups(store, root=None):
    """检查账号池里有几份备份登录过期，并给出重新登录指引。"""
    count = expired_backup_count(store, root)
    if count:
        return _item("expired", i18n.t("dg.expired_label"), "problem",
                     i18n.t("dg.expired_backups", count=count),
                     relogin_advice() + i18n.t("dg.period"))
    return _item("expired", i18n.t("dg.expired_label"), "ok", i18n.t("dg.expired_ok"),
                 i18n.t("dg.no_action"))


def check_crew_chats(checker=None):
    """看一次 Kiro Crew 里看得到几个对话、有几个在跑；读不到算有问题。

    只看个数和 kind，不碰标题：结果里不写任何会话标题。checker 在测试里换成假的。"""
    check = checker or running_check.check_running
    try:
        state = check()
    except Exception:
        state = {"busy": True, "kind": "unreadable",
                 "reason": i18n.t("running_check.check_failed"),
                 "why": i18n.t("running_check.why_check_failed")}
    if not isinstance(state, dict):
        state = {"kind": "unreadable", "reason": i18n.t("running_check.check_failed"),
                 "why": i18n.t("running_check.why_check_failed")}
    kind = state.get("kind") or ""
    advice = i18n.t("dg.crew_chats_advice", line=auto_switch.FORCE_LINE)
    if kind == "unseen":
        return _item("crew_chats", i18n.t("dg.crew_chats_label"), "unstable",
                     i18n.t("dg.crew_chats_unseen"), advice)
    if kind == "unreadable":
        why = state.get("why") or i18n.t("running_check.why_check_failed")
        return _item("crew_chats", i18n.t("dg.crew_chats_label"), "problem",
                     i18n.t("dg.crew_chats_unreadable", why=why), advice)
    chats = state.get("chats") if isinstance(state.get("chats"), int) else 0
    running = state.get("running") if isinstance(state.get("running"), int) else 0
    return _item("crew_chats", i18n.t("dg.crew_chats_label"), "ok",
                 i18n.t("dg.crew_chats_ok", chats=chats, running=running),
                 i18n.t("dg.no_action"))


def check_processes(runner=None):
    """看一次正在跑的程序：看得到就数 kiro-cli acp 和终端里的聊天，看不到算有问题。"""
    result = process_check.scan(runner=runner)
    counts = process_check.counts(result)
    if counts is None:
        return _item("processes", i18n.t("dg.processes_label"), "problem",
                     i18n.t("dg.processes_unseen", why=process_check.why(result)),
                     i18n.t("dg.processes_advice", line=auto_switch.FORCE_LINE))
    acp, terminal = counts
    return _item("processes", i18n.t("dg.processes_label"), "ok",
                 i18n.t("dg.processes_ok", acp=acp, terminal=terminal),
                 i18n.t("dg.no_action"))


def run_checks(specs, total_limit=TOTAL_LIMIT, clock=time.monotonic):
    """并行执行检查；每项单独限时，总耗时不超过 total_limit。

    超时线程是守护线程，不等待它退出，因此一个永久卡住的检查也不会拖住接口。
    """
    started = clock()
    deadline = started + total_limit
    threads, results = [], {}
    for spec in specs:
        def worker(item=spec):
            """执行单项检查，把异常也转成一条有问题结果。"""
            try:
                results[item["key"]] = item["fn"]()
            except Exception:
                results[item["key"]] = _item(
                    item["key"], item["label"], "problem", i18n.t("dg.item_error"),
                    i18n.t("dg.retry_later"))
        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        threads.append((spec, thread))
    for spec, thread in threads:
        limit = min(total_limit, float(spec.get("limit", ITEM_LIMIT)))
        remaining = max(0.0, min(deadline, started + limit) - clock())
        thread.join(remaining)
        if spec["key"] not in results:
            results[spec["key"]] = _item(
                spec["key"], spec["label"], "problem", i18n.t("dg.item_timeout"),
                i18n.t("dg.item_timeout_hint"))
    items = [results[spec["key"]] for spec in specs]
    return {"ok": all(item["status"] == "ok" for item in items),
            "total_seconds": round(clock() - started, 2), "items": items}


def run(store, root=None, cli_runner=None, connector=socket_connect,
        gateway_env=None, gateway_opener=None, process_runner=None,
        crew_checker=None, clock=time.monotonic, total_limit=TOTAL_LIMIT,
        runner=run_checks):
    """组装并运行十项只读自检；测试可以注入假命令、连接、网关、假 pgrep 和假运行检查。"""
    root = root or pool_state.ROOT
    cli_runner = cli_runner or (lambda *args: "")
    specs = [
        {"key": "cli", "label": i18n.t("dg.cli_label"), "limit": ITEM_LIMIT,
         "fn": lambda: check_cli_version(cli_runner)},
        {"key": "login", "label": i18n.t("dg.login_label"), "limit": LOGIN_LIMIT,
         "fn": lambda: check_login_cli(cli_runner)},
        {"key": "region", "label": i18n.t("dg.region_label"), "limit": ITEM_LIMIT,
         "fn": lambda: check_region(store)},
        {"key": "network", "label": i18n.t("dg.network_label"), "limit": NETWORK_LIMIT,
         # 读登录区域（查 sqlite）也得在这一项自己的线程里：run() 在并行检查开始前，
         # 不能留下任何不限时的读取。
         "fn": lambda: check_network(connector=connector, idc_region=login_region(store))},
        {"key": "crew", "label": i18n.t("dg.crew_label"), "limit": ITEM_LIMIT,
         "fn": lambda: check_crew_gateway(env=gateway_env, opener=gateway_opener)},
        {"key": "crew_chats", "label": i18n.t("dg.crew_chats_label"), "limit": ITEM_LIMIT,
         "fn": lambda: check_crew_chats(crew_checker)},
        {"key": "permissions", "label": i18n.t("dg.permissions_label"), "limit": ITEM_LIMIT,
         "fn": lambda: check_permissions(root)},
        {"key": "expired", "label": i18n.t("dg.expired_label"), "limit": ITEM_LIMIT,
         "fn": lambda: check_expired_backups(store, root)},
        {"key": "backup", "label": i18n.t("dg.backup_label"), "limit": ITEM_LIMIT,
         "fn": lambda: check_backup_encryption(store)},
        {"key": "processes", "label": i18n.t("dg.processes_label"), "limit": ITEM_LIMIT,
         "fn": lambda: check_processes(process_runner)},
    ]
    return runner(specs, total_limit=total_limit, clock=clock)
