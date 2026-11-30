"""KiroFather 一键自检：只读、独立限时，不碰钥匙串、不触发 macOS 权限弹窗。

七项检查都在守护线程里并行跑。每项有自己的截止时间，另有 20 秒总截止时间；
卡住的一项只会被标成「有问题」，不会拖住其他项。连接性检查只建立 TCP 连接，
不发送 HTTP 请求、不附带任何令牌。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import socket
import stat
import threading
import time
import urllib.parse

import account_store
import auto_switch
import crew_account
import kiro_api
import running_check

TOTAL_LIMIT = 20.0
ITEM_LIMIT = 5.0
LOGIN_LIMIT = 15.0
NETWORK_LIMIT = 12.0
CONNECTION_ATTEMPTS = 3
CONNECTION_TIMEOUT = 5.0
CREW_KEY_EXPIRED = (
    "KiroFather 后台的钥匙过期了，Kiro Crew 升级后常见。"
    "在终端跑 kirocrew app disable kiro-account-switch，"
    "再跑 kirocrew app enable kiro-account-switch。"
)
LOGIN_ADVICE = "在终端跑 kiro-cli login"
RELOGIN_ADVICE = "在那一行用「重新登录」"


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
        return _item("cli", "kiro-cli 命令", "ok", f"找得到，版本 {version}", "不用处理。")
    return _item("cli", "kiro-cli 命令", "problem", "找不到，或 --version 没有输出",
                 "确认装了 kiro-cli，并能在终端跑 kiro-cli --version。")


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
        return _item("login", "kiro-cli 登录", "ok", f"登录的是 {info['email']}", "不用处理。")
    return _item("login", "kiro-cli 登录", "problem", "没登录，或登录已过期", LOGIN_ADVICE)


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
        return _item("region", "Kiro 区域", "ok", "已经选好 Kiro 区域", "不用处理。")
    return _item("region", "Kiro 区域", "problem", "没有选 Kiro 区域",
                 "在页面上点「切换区域」选一个。")


def connection_targets(idc_region=""):
    """列出 kiro_api 使用的登录服务器与各区域 Kiro 服务器，去重后返回 (名称, 主机名)。"""
    region = idc_region if kiro_api._IDC_REGION_RE.match(idc_region or "") else "us-east-1"
    targets = [("登录服务器", f"oidc.{region}.amazonaws.com")]
    seen = {targets[0][1]}
    for region_name, url in kiro_api._HOSTS.items():
        host = urllib.parse.urlsplit(url).hostname or ""
        if not host or host in seen:
            continue
        seen.add(host)
        targets.append((f"{region_name} Kiro 服务器", host))
    return targets


def socket_connect(host, timeout=CONNECTION_TIMEOUT):
    """只建立到 443 端口的 TCP 连接并立即关闭；返回 (是否成功, 用时秒数)。"""
    started = time.monotonic()
    try:
        with socket.create_connection((host, 443), timeout=timeout):
            return True, time.monotonic() - started
    except Exception:
        return False, time.monotonic() - started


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
        lines.append(f"{label}：{attempts} 次通 {ok_count} 次，平均 {average:.1f} 秒")
    detail = "；".join(lines)
    if total_ok == 0:
        status, advice = "problem", "检查网络、代理和防火墙，过一会再自检。"
    elif all_good and total_ok == total:
        status, advice = "ok", "不用处理。"
    else:
        status, advice = "unstable", "网络不太稳，过一会再自检一次。"
    return _item("network", "Kiro 接口连接", status, detail, advice)


def check_crew_gateway(env=None, opener=None, timeout=ITEM_LIMIT):
    """复用运行检查/读额度共用的网关换令牌与 JSON 调用，只判断连接状态。"""
    env = os.environ if env is None else env
    opener = opener or running_check._default_open
    origin = (env.get("KIROCREW_GATEWAY_ORIGIN") or "").strip().rstrip("/")
    secret = env.get("KIROCREW_PROXY_SECRET") or ""
    proof = (env.get("KIROCREW_GATEWAY_ORIGIN_PROOF") or "").strip().lower()
    app = env.get("KIROCREW_APP_NAME") or running_check.DEFAULT_APP_NAME
    if not origin or not secret:
        return _item("crew", "Kiro Crew 网关", "problem", "没有网关地址或应用密钥",
                     "确认 KiroFather 后台是由 Kiro Crew 启动的。")
    expected = hmac.new(secret.encode("utf-8"), origin.encode("utf-8"),
                        hashlib.sha256).hexdigest()
    if not proof or not hmac.compare_digest(expected, proof):
        return _item("crew", "Kiro Crew 网关", "problem", "网关地址校验不通过",
                     "确认 KiroFather 后台是由 Kiro Crew 启动的。")
    try:
        token = running_check._exchange_token(origin, app, secret, opener, timeout)
        code, _ = running_check._get_json(origin, crew_account.USAGE_PATH, None,
                                          token, opener, timeout)
    except running_check._GatewayError as exc:
        reason = str(exc)
        if any(mark in reason for mark in (" 401", " 403")):
            return _item("crew", "Kiro Crew 网关", "problem", "网关拒绝了请求（401 或 403）",
                         CREW_KEY_EXPIRED)
        return _item("crew", "Kiro Crew 网关", "problem", reason,
                     "确认 KiroFather 后台是由 Kiro Crew 启动的，过一会再自检。")
    except Exception:
        return _item("crew", "Kiro Crew 网关", "problem", "网关调用出错",
                     "过一会再自检；一直不行请重启 Kiro Crew。")
    if code in (401, 403):
        return _item("crew", "Kiro Crew 网关", "problem", f"网关拒绝了请求（{code}）",
                     CREW_KEY_EXPIRED)
    if code == 200:
        return _item("crew", "Kiro Crew 网关", "ok", "读额度用的网关调用正常", "不用处理。")
    return _item("crew", "Kiro Crew 网关", "unstable", f"网关返回 {code}",
                 "过一会再自检；一直不行请重启 Kiro Crew。")


def check_permissions(root=None):
    """只读取 ~/.kiro-switch 的目录与文件权限：目录 700、文件 600，不 chmod。"""
    root = root or auto_switch.ROOT
    if not os.path.isdir(root):
        return _item("permissions", "配置目录权限", "problem", "配置目录不存在",
                     "先保存一次账号或打开一次页面，让配置目录建好。")
    bad = []
    for current, dirs, files in os.walk(root, followlinks=False):
        mode = stat.S_IMODE(os.stat(current).st_mode)
        if mode != 0o700:
            bad.append(f"目录 {os.path.basename(current) or current} 是 {oct(mode)}")
        for name in files:
            path = os.path.join(current, name)
            try:
                fmode = stat.S_IMODE(os.stat(path).st_mode)
            except OSError:
                bad.append(f"文件 {name} 读不到权限")
                continue
            if fmode != 0o600:
                bad.append(f"文件 {name} 是 {oct(fmode)}")
    if bad:
        return _item("permissions", "配置目录权限", "problem", "、".join(bad[:6]),
                     "把 ~/.kiro-switch 设为 700，里面的文件设为 600；自检不会替你修改。")
    return _item("permissions", "配置目录权限", "ok", "只有自己能读", "不用处理。")


def expired_backup_count(store, root=None):
    """按持久化的 auth 错误类型数出登录过期的备份行数。"""
    errors = auto_switch.load(root or auto_switch.ROOT)["errors"]
    emails = {str(key).split("|", 1)[0].lower()
              for key, error in errors.items()
              if isinstance(error, dict) and error.get("kind") == "auth"}
    accounts = store.list_accounts().get("accounts", [])
    return sum(1 for account in accounts
               if (account.get("email") or "").lower() in emails)


def check_expired_backups(store, root=None):
    """检查账号池里有几份备份登录过期，并给出重新登录指引。"""
    count = expired_backup_count(store, root)
    if count:
        return _item("expired", "过期备份", "problem", f"有 {count} 个备份登录过期了",
                     RELOGIN_ADVICE + "。")
    return _item("expired", "过期备份", "ok", "没有登录过期的备份", "不用处理。")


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
                    item["key"], item["label"], "problem", "这项检查出错了", "过一会再自检。")
        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        threads.append((spec, thread))
    for spec, thread in threads:
        limit = min(total_limit, float(spec.get("limit", ITEM_LIMIT)))
        remaining = max(0.0, min(deadline, started + limit) - clock())
        thread.join(remaining)
        if spec["key"] not in results:
            results[spec["key"]] = _item(
                spec["key"], spec["label"], "problem", "这项检查超时",
                "过一会再自检；一项卡住不会影响其他项。")
    items = [results[spec["key"]] for spec in specs]
    return {"ok": all(item["status"] == "ok" for item in items),
            "total_seconds": round(clock() - started, 2), "items": items}


def run(store, root=None, cli_runner=None, connector=socket_connect,
        gateway_env=None, gateway_opener=None, clock=time.monotonic,
        total_limit=TOTAL_LIMIT, runner=run_checks):
    """组装并运行七项只读自检；测试可以注入假命令、连接和网关。"""
    root = root or auto_switch.ROOT
    cli_runner = cli_runner or (lambda *args: "")
    specs = [
        {"key": "cli", "label": "kiro-cli 命令", "limit": ITEM_LIMIT,
         "fn": lambda: check_cli_version(cli_runner)},
        {"key": "login", "label": "kiro-cli 登录", "limit": LOGIN_LIMIT,
         "fn": lambda: check_login_cli(cli_runner)},
        {"key": "region", "label": "Kiro 区域", "limit": ITEM_LIMIT,
         "fn": lambda: check_region(store)},
        {"key": "network", "label": "Kiro 接口连接", "limit": NETWORK_LIMIT,
         # 读登录区域（查 sqlite）也得在这一项自己的线程里：run() 在并行检查开始前，
         # 不能留下任何不限时的读取。
         "fn": lambda: check_network(connector=connector, idc_region=login_region(store))},
        {"key": "crew", "label": "Kiro Crew 网关", "limit": ITEM_LIMIT,
         "fn": lambda: check_crew_gateway(env=gateway_env, opener=gateway_opener)},
        {"key": "permissions", "label": "配置目录权限", "limit": ITEM_LIMIT,
         "fn": lambda: check_permissions(root)},
        {"key": "expired", "label": "过期备份", "limit": ITEM_LIMIT,
         "fn": lambda: check_expired_backups(store, root)},
    ]
    return runner(specs, total_limit=total_limit, clock=clock)
