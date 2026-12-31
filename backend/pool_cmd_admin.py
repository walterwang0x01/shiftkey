"""sk pool 管理命令（T20）：push、import、list、devices、log、revoke，以及设备自己用的 contribute。

接口见 api-contract.md 第 5、6、8.3 节。令牌只由 pool_client 放进请求头；本模块不读令牌、
不把令牌或令牌包打到输出里。list 读网页同一个账号接口（8.3），数字和网页一致。
返回退出码：0 成功、1 失败、2 用法不对。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re

import account_store
import export_import
import i18n
import keychain
import pool_client

BATCH = 50                      # 5.2 一次最多 50 项
MAX_PAGES = 20                  # shortcut: 读列表最多翻 20 页，账号和设备多到超过时再改成按需翻页
_LABEL_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_CONTEXT = None                 # ssl.SSLContext，测试放自签证书的信任；平时为空，用系统信任库


def _store():
    import cli
    return cli.store()


def _passphrase():
    import cli
    return cli._passphrase()


# —— 小工具 ——

def account_id_of(info):
    """账号指纹：邮箱加公司登录地址的哈希，同一个号永远一样；认不出身份返回 None。"""
    key = account_store.login_key(info)
    if key is None:
        return None
    return "acc_" + hashlib.sha256(f"{key[0]}\n{key[1]}".encode("utf-8")).hexdigest()[:16]


def pack_credential(name, files):
    """令牌包：和设备小代理 pool_agent.pack_credential 同一种格式（{"v":1,"accounts":{名字: files}}，和 .skex 同形）。服务端不解析。"""
    raw = json.dumps({"v": 1, "accounts": {name: files}}, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return {"kind": "full", "version": 1, "data_b64": base64.b64encode(raw).decode("ascii")}


def _b64(text):
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _num(v):
    if isinstance(v, float) and v == int(v):
        return str(int(v))
    return "-" if v is None else str(v)


def _fail(out, why):
    out(i18n.t("cli.failed", why=why))
    return 1


def _explain(res):
    """把没成功的 Result 变成一句话。只用错误码，不用服务端的 message，也不含令牌。"""
    if res.kind == pool_client.REJECTED:
        if res.code == "forbidden":
            return i18n.t("pool.admin_forbidden")
        if res.code in ("token_missing", "token_invalid"):
            return i18n.t("pool.admin_token_rejected")
        if res.code == "not_found":
            return i18n.t("pool.admin_not_found")
        if res.code == "payload_too_large":
            return i18n.t("pool.admin_too_large")
        if res.code == "invalid_request":
            return i18n.t("pool.admin_invalid", code=res.code)
    return pool_client.describe(res)


def _call(out, fn, *args, **kw):
    """调 pool_client；地址或令牌文件不合格时打一句话，返回 None。"""
    try:
        return fn(*args, context=_CONTEXT, **kw)
    except pool_client.PoolClientError as exc:
        out(i18n.t("cli.failed", why=str(exc)))
        return None


def _parse(args, valued, flags=(), multi=(), positional=0):
    """解析参数。valued 是带值的选项，flags 是不带值的，multi 是可重复的带值选项。
    不认识的选项、缺值、位置参数个数不对都返回 None。"""
    opts, pos, i = {}, [], 0
    while i < len(args):
        a = args[i]
        if a in flags:
            opts[a] = True
        elif a in valued or a in multi:
            if i + 1 >= len(args):
                return None
            if a in multi:
                opts.setdefault(a, []).append(args[i + 1])
            else:
                opts[a] = args[i + 1]
            i += 1
        elif a.startswith("--"):
            return None
        else:
            pos.append(a)
        i += 1
    if len(pos) != positional:
        return None
    return opts, pos


def _limit(opts, out):
    """--limit：1 到 500 的整数；不给返回 (True, None)；不合格打提示返回 (False, None)。"""
    raw = opts.get("--limit")
    if raw is None:
        return True, None
    if raw.isdigit() and 1 <= int(raw) <= 500:
        return True, int(raw)
    out(i18n.t("cli.failed", why=i18n.t("pool.admin_bad_limit")))
    return False, None


def _labels(raw_list):
    labels = []
    for chunk in raw_list or []:
        labels.extend(p for p in chunk.split(",") if p)
    ok = len(labels) <= 20 and all(_LABEL_RE.match(x) for x in labels)
    return (list(dict.fromkeys(labels)) if ok else None)


def _alias_ok(alias):
    return bool(alias) and len(alias) <= 64 and "@" not in alias


def _email_alias(info):
    """本机登录的邮箱 @ 前面那段；拿不到或不合格返回 None。"""
    local = ((info or {}).get("email") or "").partition("@")[0].strip()
    return local if "@" in ((info or {}).get("email") or "") and _alias_ok(local) else None


def _default_alias(account_id, info=None):
    """没人起名的号：优先用邮箱前缀，拿不到才用 acct- 加编号。"""
    return _email_alias(info) or "acct-" + account_id[4:10]


# —— push ——

def _current_files(store):
    """读本机当前登录，拼成和 .skex 一个账号同形的 files。返回 (files, info, 原因)。"""
    text, info, err = store._current_for_save()
    if err:
        return None, info, err
    kv, st = store._db_rows()
    token = keychain.read_secret(keychain.SERVICE_TOKEN, store.keychain_runner, kv_rows=kv)
    if not token:
        return None, info, i18n.t("pool.admin_login_unreadable")
    devreg = keychain.read_secret(keychain.SERVICE_DEVREG, store.keychain_runner, kv_rows=kv)
    files = {
        "token.hex": _b64(token.hex()),
        "devreg.hex": _b64((devreg or b"").hex()),
        "auth_kv.tsv": _b64("".join(f"{k}\t{v}\n" for k, v in kv)),
        "state.tsv": _b64("".join(f"{k}\thex:{v}\n" for k, v in st)),
        "whoami.json": _b64(text.strip()),
    }
    return files, info, ""


def _push(args, out):
    parsed = _parse(args, valued=("--alias",), multi=("--label",))
    if parsed is None:
        out(i18n.t("pool.admin_usage"))
        return 2
    opts = parsed[0]
    labels = _labels(opts.get("--label"))
    if labels is None:
        return _fail(out, i18n.t("pool.admin_bad_label"))
    files, info, why = _current_files(_store())
    if files is None:
        return _fail(out, why)
    account_id = account_id_of(info)
    if account_id is None:
        return _fail(out, i18n.t("account_store.not_logged_in_current"))
    alias = opts.get("--alias") or _default_alias(account_id, info)
    if not _alias_ok(alias):
        return _fail(out, i18n.t("pool.admin_bad_alias"))
    res = _call(out, pool_client.account_push, account_id, alias, pack_credential(alias, files), labels=labels)
    if res is None:
        return 1
    if not res.ok:
        return _fail(out, _explain(res))
    data = res.data or {}
    word = i18n.t("pool.admin_result_" + ("created" if data.get("result") == "created" else "updated"))
    out(i18n.t("pool.admin_push_done", alias=alias, result=word, status=data.get("status", "-")))
    return 0


# —— import ——

def _import(args, out):
    parsed = _parse(args, valued=(), positional=1)
    if parsed is None:
        out(i18n.t("pool.admin_usage"))
        return 2
    try:
        with open(os.path.expanduser(parsed[1][0]), "rb") as f:
            blob = f.read()
    except OSError:
        return _fail(out, i18n.t("pool.admin_import_unreadable"))
    password = _passphrase()
    if not password:
        return _fail(out, i18n.t("cli.passphrase_bad"))
    try:
        payload = json.loads(export_import.decrypt(blob, password))
        accounts = payload["accounts"]
        if not isinstance(accounts, dict):
            raise ValueError
    except export_import.ExportError as exc:
        return _fail(out, str(exc))
    except (ValueError, KeyError, TypeError):
        return _fail(out, i18n.t("export_import.bad_json"))
    items, skipped = [], 0
    for name, files in sorted(accounts.items()):
        item = _item_of(name, files)
        if item is None:
            skipped += 1
        else:
            items.append(item)
    if not items:
        return _fail(out, i18n.t("pool.admin_import_empty"))
    counts = {"created": 0, "updated": 0, "failed": 0}
    failed = []
    for start in range(0, len(items), BATCH):
        chunk = items[start:start + BATCH]
        res = _call(out, pool_client.accounts_import, chunk)
        if res is None:
            return 1
        if not res.ok:
            return _fail(out, _explain(res))
        for r in (res.data or {}).get("results", []):
            kind = r.get("result") if r.get("result") in counts else "failed"
            counts[kind] += 1
            if kind == "failed":
                failed.append(r.get("account_id", "-"))
    out(i18n.t("pool.admin_import_done", **counts))
    for account_id in failed:
        out(i18n.t("pool.admin_import_failed_item", name=account_id))
    if skipped:
        out(i18n.t("pool.admin_import_skipped", count=skipped))
    return 1 if counts["failed"] else 0


def _item_of(name, files):
    """.skex 里一个账号变成 5.1 的请求体；认不出身份返回 None。"""
    if not isinstance(files, dict):
        return None
    try:
        who = base64.b64decode(files.get("whoami.json", ""), validate=True).decode("utf-8")
    except Exception:
        return None
    account_id = account_id_of(account_store.parse_whoami(who))
    if account_id is None:
        return None
    named = isinstance(name, str) and _alias_ok(name)
    alias = name if named else _default_alias(account_id, account_store.parse_whoami(who))
    item = {"account_id": account_id, "alias": alias, "labels": [], "credential": pack_credential(alias, files)}
    if not named:
        item["alias_auto"] = True
    return item


# —— contribute ——

def _contribute_items(store):
    """本机所有保存的号（加上当前登录，如果它不在里面），变成 contribute 的条目。返回 (items, 认不出身份的个数)。"""
    items, seen, skipped = [], set(), 0
    for name, files in sorted(export_import.ExportImport(store).build_payload()["accounts"].items()):
        item = _item_of(name, files)
        if item is None:
            skipped += 1
        elif item["account_id"] not in seen:
            seen.add(item["account_id"])
            items.append(item)
    files, info, _why = _current_files(store)
    account_id = account_id_of(info) if files else None
    if account_id and account_id not in seen:
        alias = _default_alias(account_id, info)
        items.append({"account_id": account_id, "alias": alias, "labels": [], "alias_auto": True,
                      "credential": pack_credential(alias, files)})
    return items, skipped


_CONTRIBUTE_WHY = ("removed_in_pool", "no_refresh_token", "contribute_limit", "invalid_request")


def _contribute(args, out):
    """把本机的号放进号池（设备令牌就够，不要管理员）。只要有一个没成功就返回 1，调用方据此什么都不清。"""
    if _parse(args, valued=()) is None:
        out(i18n.t("pool.admin_usage"))
        return 2
    items, skipped = _contribute_items(_store())
    if skipped:
        return _fail(out, i18n.t("pool.contribute_unknown", count=skipped))
    counts, failed, stale = {"created": 0, "exists": 0, "failed": 0}, [], False
    alias_of = {i["account_id"]: i["alias"] for i in items}
    for start in range(0, len(items), BATCH):
        res = _call(out, pool_client.account_contribute, items[start:start + BATCH])
        if res is None:
            return 1
        if not res.ok:
            return _fail(out, _explain(res))
        got = (res.data or {}).get("results", [])
        if len(got) != len(items[start:start + BATCH]):
            return _fail(out, i18n.t("pool.contribute_mismatch"))
        for r in got:
            kind = r.get("result") if r.get("result") in counts else "failed"
            name = alias_of.get(r.get("account_id")) or r.get("account_id") or "-"
            if kind == "exists" and r.get("status", "available") != "available":
                kind = "failed"        # 池里这个号已失效：本机的号不能清
                stale = True
                r = dict(r, error_code="pool_" + str(r.get("status")))
            counts[kind] += 1
            if kind == "failed":
                failed.append((name, r.get("error_code") or "-"))
    out(i18n.t("pool.contribute_done", total=len(items), **counts))
    for account_id, code in failed:
        why = i18n.t("pool.contribute_why_" + code) if code in _CONTRIBUTE_WHY else ""
        out(i18n.t("pool.contribute_failed_item", name=account_id, code=code, why=why))
    if stale:
        out(i18n.t("pool.contribute_stale"))
    return 1 if failed else 0


def _leave(args, out):
    """卸载前告诉号池「我走了」：设备用自己的令牌吊销自己。成功或本来就已吊销返回 0；没加入过也返回 0；没送达返回 1。"""
    if _parse(args, valued=()) is None:
        out(i18n.t("pool.admin_usage"))
        return 2
    if not pool_client.has_token():
        out(i18n.t("pool.leave_not_joined"))
        return 0
    import pool_agent
    pool_agent.drop_full_for_leave()        # 设备令牌模式借来的长期令牌先从本机清掉，通知送没送到都清
    res = _call(out, pool_client.device_leave, timeout=8)
    if res is None:
        return 1
    if res.ok or (res.kind == pool_client.NOT_YOURS and res.code == "device_revoked"):
        out(i18n.t("pool.leave_done"))
        return 0
    return _fail(out, _explain(res))


# —— 读列表 ——

def _pages(out, fetch, limit):
    """一页一页取，直到没有 next_cursor。返回 items 或 None（失败时已打提示）。"""
    items, cursor = [], None
    for _ in range(MAX_PAGES):
        try:
            res = fetch(cursor, limit)
        except pool_client.PoolClientError as exc:
            _fail(out, str(exc))
            return None
        if not res.ok:
            _fail(out, _explain(res))
            return None
        data = res.data or {}
        items.extend(data.get("items") or [])
        cursor = data.get("next_cursor")
        if not cursor:
            break
    return items


def _list(args, out):
    parsed = _parse(args, valued=("--limit",))
    if parsed is None:
        out(i18n.t("pool.admin_usage"))
        return 2
    good, limit = _limit(parsed[0], out)
    if not good:
        return 1
    items = _pages(out, lambda cur, lim: pool_client.request(
        "GET", "/api/v1/web/accounts", query={"limit": lim, "cursor": cur}, context=_CONTEXT), limit)
    if items is None:
        return 1
    out(i18n.t("pool.admin_list_header", count=len(items)))
    for a in items:
        out(i18n.t("pool.admin_list_row", alias=a.get("alias", "-"), status=a.get("status", "-"),
                   used=_num(a.get("used")), limit=_num(a.get("limit")), overage=_num(a.get("overage")),
                   users=_num(a.get("user_count")),
                   labels=",".join(a.get("labels") or []) or i18n.t("pool.admin_no_labels"),
                   stale=i18n.t("pool.admin_stale") if a.get("reading_stale") else "",
                   lend=lend_text(a), account_id=a.get("account_id", "-")))
    return 0


def lend_text(a):
    """不借出的号写原因（和网页同一个来源：接口的 lendable、why）；老服务没这两个字段就不写。"""
    why = a.get("why")
    if a.get("lendable", True) or not why:
        return ""
    key = "pool.admin_why_" + str(why)
    text = i18n.t(key, max=a.get("max_devices", 3))
    if text == key:             # 不认识的原因：用服务端给的文字
        text = a.get("why_text") or str(why)
    return i18n.t("pool.admin_not_lent", why=text)


def _devices(args, out):
    parsed = _parse(args, valued=("--person",), flags=("--all",))
    if parsed is None:
        out(i18n.t("pool.admin_usage"))
        return 2
    opts = parsed[0]
    items = _pages(out, lambda cur, lim: pool_client.admin_devices(
        person_id=opts.get("--person"), include_revoked=bool(opts.get("--all")), cursor=cur,
        context=_CONTEXT), None)
    if items is None:
        return 1
    out(i18n.t("pool.admin_devices_header", count=len(items)))
    for d in items:
        out(i18n.t("pool.admin_device_row", name=d.get("name", "-"), os=d.get("os", "-"),
                   person=d.get("person_name", "-"),
                   revoked=i18n.t("pool.admin_revoked_tag") if d.get("revoked") else "",
                   renew=d.get("last_renew_at") or "-", account=d.get("alias") or "-",
                   device_id=d.get("device_id", "-")))
    return 0


def _log(args, out):
    parsed = _parse(args, valued=("--actor", "--action", "--target", "--from", "--to", "--limit"))
    if parsed is None:
        out(i18n.t("pool.admin_usage"))
        return 2
    opts = parsed[0]
    good, limit = _limit(opts, out)
    if not good:
        return 1
    items = _pages(out, lambda cur, lim: pool_client.admin_audit(
        actor=opts.get("--actor"), action=opts.get("--action"), target=opts.get("--target"),
        time_from=opts.get("--from"), time_to=opts.get("--to"), limit=lim, cursor=cur,
        context=_CONTEXT), limit)
    if items is None:
        return 1
    out(i18n.t("pool.admin_log_header", count=len(items)))
    for r in items:
        out(i18n.t("pool.admin_log_row", ts=r.get("ts", "-"), actor=r.get("actor_name") or r.get("actor") or "-",
                   action=r.get("action", "-"), target=r.get("target") or "-"))
    return 0


def _revoke(args, out):
    parsed = _parse(args, valued=(), positional=1)
    if parsed is None:
        out(i18n.t("pool.admin_usage"))
        return 2
    device_id = parsed[1][0]
    res = _call(out, pool_client.device_revoke, device_id)
    if res is None:
        return 1
    if not res.ok:
        return _fail(out, _explain(res))
    data = res.data or {}
    out(i18n.t("pool.admin_revoke_done", device_id=device_id, leases=_num(data.get("revoked_leases", 0))))
    return 0


_SUBS = {"leave": _leave, "contribute": _contribute, "push": _push, "import": _import, "list": _list, "devices": _devices, "log": _log, "revoke": _revoke}


def run(sub, args, out=print):
    """push / import / list / devices / log / revoke 的入口，返回退出码。"""
    handler = _SUBS.get(sub)
    if handler is None:
        out(i18n.t("pool.admin_usage"))
        return 2
    return handler(list(args), out)
