"""设备把本机原来的号放进号池（接入脚本的「放进号池」用）。只认设备令牌，任何有效设备都能调，但只能做这几件事：

- 只新建：号池里已经有的号（含已移出的）不覆盖、不复活，回 exists 并带池里该号的状态。设备不能借此改别人入池的令牌。
- 令牌包必须是号池能刷新的（有长期令牌、格式认得出），否则这个号 failed，不入池。
- 一次最多 50 个；同一台设备累计最多 50 个新号（数审计里 account_contribute 的条数）。
- 已移出的号（令牌已删）不复活，回 failed removed_in_pool：设备据此不清本机的号。
- 条目带 alias_auto=true（设备替没名字的号按邮箱前缀起的名）时，重名加 -2、-3；人手起的名字不改。
- 标签、用量读数不收（设备说了不算）；每个新号写审计，actor 是设备所属的人，after 里带设备号和负责人。
- 号的负责人记成这次接入的人：服务器取登记时选的负责人（server_meta.owner），个人电脑取设备所属的人。存在 config 的 account_owner:<号> 里。
管理员入池仍走 /api/v1/admin/accounts/*，本文件不改它。
"""
from __future__ import annotations

import json

from . import audit, auth, auto_alias, db, short_token, servers_db
from .auth import ApiError
from .routes_accounts import IMPORT_MAX_ITEMS, _check_item, _store

DEVICE_TOTAL_MAX = 50


def register(app):
    app.route("POST", "/api/v1/device/accounts/contribute", contribute, auth.DEVICE, max_body=1 << 20)


def _already_given(conn, device_id) -> int:
    return conn.execute("SELECT COUNT(*) FROM audit WHERE action='account_contribute' "
                        "AND json_extract(after, '$.device_id')=?", (device_id,)).fetchone()[0]


def owner_of_device(conn, identity) -> str:
    """这台设备的负责人：服务器是登记时选的负责人，没有就取设备所属的人。"""
    row = conn.execute("SELECT owner FROM server_meta WHERE device_id=?", (identity.device_id,)).fetchone()
    return row[0] if row and row[0] else identity.person_id


def owner_of_account(conn, account_id: str):
    """号池里这个号的负责人（放进来时记的）；没记过返回 None。"""
    row = conn.execute("SELECT value FROM config WHERE key=?", ("account_owner:" + account_id,)).fetchone()
    return json.loads(row[0]) if row else None


def contribute(req):
    items = req.json().get("items")
    if not isinstance(items, list) or not items or len(items) > IMPORT_MAX_ITEMS:
        raise ApiError(400, "invalid_request", "items 必须是 1 到 %d 项的数组" % IMPORT_MAX_ITEMS)
    conn, who = req.conn, req.identity
    servers_db.init(conn)               # server_meta 表在事务外先建好
    given = _already_given(conn, who.device_id)
    results = []
    for raw in items:
        aid = raw.get("account_id") if isinstance(raw, dict) else None
        aid = aid if isinstance(aid, str) else None
        try:
            item = _check_item(raw)
            item["labels"], item["quota"] = None, None          # 标签和用量只收管理员的
            if not short_token.has_refresh_token(item["credential"]):
                raise ApiError(400, "no_refresh_token", "令牌包里没有长期令牌，号池没法刷新")
            with db.tx(conn):
                row = conn.execute("SELECT status FROM accounts WHERE id=?", (item["account_id"],)).fetchone()
                if row:
                    if db.account_removed(conn, item["account_id"]):
                        raise ApiError(409, "removed_in_pool", "这个号在号池里已被移出")
                    # 带上池里这个号的状态：不是 available 时设备不能当成功处理，不清本机的号
                    results.append({"account_id": aid, "result": "exists", "error_code": None, "status": row[0]})
                    continue
                if given >= DEVICE_TOTAL_MAX:
                    raise ApiError(409, "contribute_limit", "这台设备放进号池的号已经够多了")
                if isinstance(raw, dict) and raw.get("alias_auto") is True:      # 设备按邮箱前缀起的名：重名加 -2、-3
                    item["alias"] = auto_alias.unique(conn, item["alias"], item["account_id"])
                _store(req, item)
                given += 1
                owner = owner_of_device(conn, who)
                conn.execute("INSERT INTO config(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                             ("account_owner:" + item["account_id"], json.dumps(owner)))
                audit.write(conn, who.person_id, "account_contribute", item["account_id"],
                            after={"alias": item["alias"], "device_id": who.device_id, "owner": owner}, now=req.now)
            results.append({"account_id": aid, "result": "created", "error_code": None})
        except ApiError as e:
            results.append({"account_id": aid, "result": "failed", "error_code": e.code})
    return {"results": results}
