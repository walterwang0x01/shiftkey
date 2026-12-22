"""~/.shiftkey/settings.json：持久设置。

文件不在、坏了、字段不对，都当默认值。每一项单独校验：哪一项不合格，那一项用
默认值，别的照用。目录用 account_store.ensure_private_dir 建，文件用
account_store._replace_file 写（0600，先写临时文件再改名）。
"""
from __future__ import annotations

import json
import os
import re
import threading

import account_store

ROOT = os.path.expanduser("~/.shiftkey")

# 格子键：邮箱|arn:aws:...（邮箱不含竖线和空白，arn 以 arn:aws: 开头）
KEY_RE = re.compile(r"^[^|\s]+\|arn:aws:\S+$")

# 账号页按钮行里能自定义的工具 id（顺序同页面）；默认前 3 个常驻，其余收进「更多」
TOOL_IDS = ("save", "import", "export", "regions", "usage-export", "diagnose", "auto", "alerts")

MAX_KEYS = 200
MAX_KEY_LEN = 300

# 写文件加锁，避免两个线程同时写丢更新
_lock = threading.RLock()   # follow_account 持锁时还要调 save


def _path(root=None):
    return os.path.join(root or ROOT, "settings.json")


def defaults():
    """返回所有设置项的默认值。"""
    # threshold_amount：固定用量切换线，None = 关（默认，照旧按 threshold 百分比）；
    # 正整数 1 到 1000000 = 已用量 >= 它才切
    return {"auto_switch": False, "threshold": 95, "threshold_amount": None,
            "manual_switch_gate": False,
            "order": [], "skip": [], "hidden": [],
            "full_use": [], "pick": "order",
            "feishu": {}, "update_check": True,
            "language": "auto", "ui_lang": "zh",
            "pinned_tools": list(TOOL_IDS[:3])}


def _is_pick(value):
    return isinstance(value, str) and value in ("order", "most")


def _is_bool(value):
    return isinstance(value, bool)


def _is_lang(value):
    return isinstance(value, str) and value in ("zh", "en")


def _is_threshold(value):
    return isinstance(value, int) and not isinstance(value, bool) and 10 <= value <= 99


def _is_amount(value):
    """threshold_amount：None（关）或 1 到 1000000 的整数。"""
    return value is None or (isinstance(value, int) and not isinstance(value, bool)
                             and 1 <= value <= 1000000)


def _is_key_list(value):
    """order / skip：字符串列表，最多 200 个，每个 ≤300 字符，格式「邮箱|arn:aws:...」。"""
    return (isinstance(value, list) and len(value) <= MAX_KEYS
            and all(isinstance(x, str) and 0 < len(x) <= MAX_KEY_LEN and KEY_RE.match(x)
                    for x in value))


def _is_name_list(value):
    """hidden：账号名列表（和备份目录同名，比如 alice、alice-2），最多 200 个。

    不能照着 order / skip 的 KEY_RE 抄：那两条存的是「邮箱|arn:aws:...」，而账号名只是
    邮箱的本地部分，过不了 KEY_RE，抄过来会让读出来的 hidden 每次都被当坏值清空。
    """
    return (isinstance(value, list) and len(value) <= MAX_KEYS
            and all(isinstance(x, str) and account_store.user_name_ok(x) for x in value))


def _is_pinned_tools(value):
    """pinned_tools：列表，元素是已知工具 id；重复的读出来时去重；空列表合法（全部收进「更多」）。"""
    return isinstance(value, list) and all(isinstance(x, str) and x in TOOL_IDS for x in value)


def _is_pool_url(value):
    """pool_url：空串（没设）或 https 开头、无空白、不超过 300 字符的地址。"""
    return isinstance(value, str) and (value == "" or (
        value.startswith("https://") and len(value) <= MAX_KEY_LEN and not any(c.isspace() for c in value)))


def _is_feishu(value):
    """feishu：dict，键只有 webhook / secret，值是字符串。webhook 可空（还没设）。"""
    if not isinstance(value, dict) or not set(value) <= {"webhook", "secret"}:
        return False
    return all(isinstance(value.get(k), str) for k in ("webhook", "secret"))


# 每一项的校验器：返回 True = 合法，False = 用默认值
_VALIDATORS = {
    "auto_switch": _is_bool,
    "threshold": _is_threshold,
    "threshold_amount": _is_amount,
    "manual_switch_gate": _is_bool,
    "order": _is_key_list,
    "skip": _is_key_list,
    "hidden": _is_name_list,
    "full_use": _is_key_list,
    "pick": _is_pick,
    "feishu": _is_feishu,
    "update_check": _is_bool,
    "language": lambda v: isinstance(v, str) and v in ("auto", "zh", "en"),
    "ui_lang": _is_lang,
    "pinned_tools": _is_pinned_tools,
}


# 号池两项设置。故意不放进 defaults() 和 load()：页面设置接口和关着时的 settings.json
# 都要和 1.9.3 一样，所以这两项只有设过才写进文件，读写走下面单独的函数。
POOL_DEFAULTS = {"pool_sync": False, "pool_url": ""}
_POOL_VALIDATORS = {"pool_sync": _is_bool, "pool_url": _is_pool_url}
# 客户端自动升级开关：默认开，不放进 pool_load 的结果（它的返回值保持原样），只有关过才写进文件
_POOL_EXTRA_VALIDATORS = {"pool_auto_upgrade": _is_bool}


def pool_auto_upgrade(root=None):
    """客户端自动升级开关；没设过、文件坏了、值不合格都算开。"""
    try:
        with open(_path(root), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return True
    return not (isinstance(data, dict) and data.get("pool_auto_upgrade") is False)


def pool_load(root=None):
    """读号池两项设置；文件不在、坏了、单项不合格都用默认值（关、空）。"""
    out = dict(POOL_DEFAULTS)
    try:
        with open(_path(root), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return out
    if isinstance(data, dict):
        for key, check in _POOL_VALIDATORS.items():
            if key in data and check(data[key]):
                out[key] = data[key]
    return out


def pool_validate(updates):
    """检查 sk set pool-sync / pool-url 的输入。返回 (合法的字段 dict, 第一个错误说明)。"""
    import i18n
    rules = (("pool_sync", _is_bool, i18n.t("pool.sync_rule")),
             ("pool_url", _is_pool_url, i18n.t("pool.url_rule")),
             ("pool_auto_upgrade", _is_bool, i18n.t("pool.upgrade_rule")))
    out = {}
    for key, check, msg in rules:
        if key in updates:
            if not check(updates[key]):
                return {}, msg
            out[key] = updates[key]
    return out, ""


def load(root=None):
    """读设置。每一项单独校验：哪一项不合格，那一项用默认值，别的照用。"""
    out = defaults()
    try:
        with open(_path(root), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return out
    if not isinstance(data, dict):
        return out
    for key, check in _VALIDATORS.items():
        if key in data and check(data[key]):
            out[key] = data[key]
    out["pinned_tools"] = list(dict.fromkeys(out["pinned_tools"]))
    return out


def _stored_pool(root=None):
    """文件里真存过的号池项（没存过的不返回，关着时写回的文件才和 1.9.3 一样）。"""
    try:
        with open(_path(root), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: data[k] for k, check in {**_POOL_VALIDATORS, **_POOL_EXTRA_VALIDATORS}.items()
            if k in data and check(data[k])}


def save(updates, root=None):
    """把 updates 并进现有设置再写回。返回写完的设置。updates 不做校验。"""
    with _lock:
        data = load(root)
        data.update(_stored_pool(root))     # load 不认号池两项，写回时要带上，不能丢
        data.update(updates)
        account_store.ensure_private_dir(root or ROOT)
        account_store._replace_file(_path(root), json.dumps(data, ensure_ascii=False))
        return data


def follow_account(old, new=None, root=None):
    """备份改名或删除成功后，让 hidden 跟上：改名换成新名，删除（new 为空）就去掉旧名。

    hidden 按账号名存；不跟的话改名会让账号重新出现，旧名还会留成孤项。
    命令行和网页都调这一个函数。order / skip / full_use 按邮箱加 arn 存，不用管。"""
    with _lock:
        hidden = load(root)["hidden"]
        if old not in hidden:
            return
        rest = []
        for n in hidden:
            n = new if n == old else n
            if n and n not in rest:
                rest.append(n)
        save({"hidden": rest}, root)


def validate(updates):
    """检查 POST /api/settings 的输入。返回 (合法的字段 dict, 第一个错误说明)。

    只认 threshold、order、skip、hidden、update_check、language、ui_lang 几项；错误说明写清
    是哪一项。不认识的字段（比如旧页面发来的、已经不认的选项）直接忽略，不报错。"""
    import i18n
    rules = (
        ("threshold", _is_threshold, i18n.t("settings.threshold_range")),
        ("threshold_amount", _is_amount, i18n.t("settings.threshold_amount_range")),
        ("manual_switch_gate", _is_bool, i18n.t("settings.manual_switch_gate_rule")),
        ("order", _is_key_list, i18n.t("settings.order_rule")),
        ("skip", _is_key_list, i18n.t("settings.skip_rule")),
        ("hidden", _is_name_list, i18n.t("settings.hidden_rule")),
        ("full_use", _is_key_list, i18n.t("settings.full_use_rule")),
        ("pick", _is_pick, i18n.t("settings.pick_rule")),
        ("update_check", _is_bool, i18n.t("settings.update_check_rule")),
        ("language", _VALIDATORS["language"], i18n.t("settings.language_rule")),
        ("ui_lang", _is_lang, i18n.t("settings.ui_lang_rule")),
        ("pinned_tools", _is_pinned_tools, i18n.t("settings.pinned_tools_rule")),
    )
    out = {}
    for key, check, msg in rules:
        if key not in updates:
            continue
        if not check(updates[key]):
            return {}, msg
        out[key] = updates[key]
    if "pinned_tools" in out:
        out["pinned_tools"] = list(dict.fromkeys(out["pinned_tools"]))
    return out, ""
