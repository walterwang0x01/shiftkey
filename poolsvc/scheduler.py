"""池服务调度纯逻辑：挑号、占名额、换号线、停借、放回、宽限期、收回。

不碰 HTTP、不读配置文件、不读时钟：数值从 cfg 传入，时间由调用方传 now（epoch 秒）。
只调用 poolsvc.db；占名额用「一条带条件的 INSERT」：条件和插入在同一条语句里，
并发抢最后一个名额只会成一个；宽限期算进名额里（占名额的 SQL 只在这里有一份）。

错误用异常表示，code 就是接口约定里的错误码：
    NoAvailableAccount  no_available_account  （全被滤掉；换号时旧租约不动）
    LeaseMismatch       lease_mismatch        （租约不是你的，或已过宽限期）
    LeaseRevoked        lease_revoked         （租约已撤销）
"""
from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field
from typing import Iterable, Optional

from . import db, short_token

# 默认值照 v8 第 5、6 节；T03 集成时用配置覆盖。键名和 api-contract 第 4 节一致。
DEFAULT_CFG = {
    "pool_switch_at": 9500,       # 已用 >= 此数，在用的人换号
    "pool_stop_at": 10000,        # 已用 >= 此数，停借
    "pool_max_users": 3,          # 一个号（所有区域合计）同时在用设备数上限
    "pool_spread": 1,             # 新借/换号按剩余额度分散设备
    "pool_rebalance": 0,          # 续租时主动均衡迁移，默认关闭
    "pool_cross_region": 0,       # 设备所在区域没号可借时，借另一个区域有额度的格子；默认关闭
    "lease_ttl_secs": 7200,       # 租约 2 小时，续租从当时起重算
    "lease_grace_secs": 1800,     # 到期后再等 30 分钟才放名额
    "renew_interval_secs": 600,   # 建议续租周期
    "token_mode": "central",      # 令牌模式全局默认（号上有覆盖值时以号为准）；device 号不看访问令牌剩余时间
    "full_ok": True,              # 请求的客户端能处理完整包（X-Client-Caps 带 device-login）；不能时不借 device 号
}

REASON_QUOTA = "quota_at_switch_line"
DEVICES_FULL_TEXT = "这个号已有 %d 台设备在用"
HANDOFF_SECS = 1800         # 一起换号：偏好目标号保留 30 分钟
SWITCH_RATIO = 0.95         # 换号线 = min(pool_switch_at, 停借线 × 0.95)
# shortcut: 主动均衡的阈值暂时写死，线上观察后再决定是否配成在线参数。
REBALANCE_MIN_AGE = 7200
REBALANCE_GAIN = 1.5
REBALANCE_MIN_SCORE = 200
REBALANCE_SPACING = 1800

# 不借出的原因。页面、sk list、借号失败提示都用这一份（lend_state）
WHY_RELOGIN, WHY_DISABLED, WHY_STOP, WHY_FULL = "needs_relogin", "disabled", "stop_line", "devices_full"
WHY_TOKEN = "token_refreshing"      # 访问令牌快过期、号池还没刷新到：先不借，别让一个刷新卡住的号挡住所有借号
WHY_NO_REGION = "no_region"         # 号在设备所在区域没有 Kiro 配置（有别的区域的格子，没有这个区域的）
WHY_CLIENT = "client_upgrade_required"     # 设备令牌模式的号，请求的客户端不会处理完整包（老版本）：不借给它
CLIENT_UPGRADE_TEXT = "这台设备的客户端版本太旧，借不了设备令牌模式的号，请升级客户端"
WHY_TEXT = {WHY_RELOGIN: "需要重新登录", WHY_DISABLED: "已停用", WHY_STOP: "已用到停借线",
            WHY_FULL: DEVICES_FULL_TEXT, WHY_TOKEN: "令牌刷新中，稍后可借",
            WHY_NO_REGION: "这个号在设备所在区域没有 Kiro 配置", WHY_CLIENT: CLIENT_UPGRADE_TEXT}
REASON_RELOGIN = "account_needs_relogin"
REASON_NO_REGION = "account_no_region"
REASON_CLIENT = "client_upgrade_required"     # 续租：device 号在老客户端上，叫它换成 central 号
REASON_REBALANCE = "rebalance"
REASON_PIN = "pinned"           # 设备被指定了另一个号，而且那个号现在能借：续租时叫设备换过去
PIN_ONLY_TEXT = "这台设备只借指定的号，它现在借不了"


class SchedulerError(Exception):
    code = "error"

    def __init__(self, message: str = ""):
        super().__init__(message or self.code)


class NoAvailableAccount(SchedulerError):
    code = "no_available_account"


class LeaseMismatch(SchedulerError):
    code = "lease_mismatch"


class LeaseRevoked(SchedulerError):
    code = "lease_revoked"

    def __init__(self, message: str = "", reason: str | None = None):
        super().__init__(message)
        self.reason = reason


@dataclass
class Grant:
    """借号或换号的结果。"""
    lease: dict                      # 见 lease_view
    account_id: str
    reading_stale: bool              # 号的读数是重置日前的旧值，设备借到后要立即读一次
    reused: bool = False             # True：沿用了这个人已有的租约，没新占名额
    previous_lease_id: Optional[int] = None   # 换号时填旧租约号


@dataclass
class RenewResult:
    action: str                      # keep / switch
    reason: Optional[str]            # action 为 switch 时：REASON_QUOTA 或 REASON_RELOGIN
    lease: dict


def resolve_cfg(cfg: Optional[dict] = None) -> dict:
    """默认值加覆盖。cfg 里没有的键用默认值，None 的键也用默认值。"""
    out = dict(DEFAULT_CFG)
    for k, v in (cfg or {}).items():
        if k in out and v is not None:
            out[k] = v
    return out


# ---------- 读数 ----------

def _reset_ts(reset_day) -> Optional[float]:
    """重置日转 epoch 秒。认 epoch 数字、YYYY-MM-DD（按 UTC 零点）、ISO 时间。认不出返回 None。
    shortcut: 日期没带时区一律当 UTC 零点，实际 Kiro 重置时刻若不同，最多差几小时；有需要再改。"""
    if reset_day is None or reset_day == "":
        return None
    if isinstance(reset_day, (int, float)):
        return float(reset_day)
    s = str(reset_day).strip()
    try:
        return float(s)
    except ValueError:
        pass
    try:
        return _dt.datetime.combine(_dt.date.fromisoformat(s), _dt.time(0), _dt.timezone.utc).timestamp()
    except ValueError:
        pass
    try:
        d = _dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=_dt.timezone.utc)
        return d.timestamp()
    except ValueError:
        return None


def effective_reading(acct: Optional[dict], now: float):
    """返回 (已用, 读数待更新, 读数缺失)。acct 是一个槽的读数（db.slot_for），None 当读数缺失。

    已用含超额，直接用槽的 used。重置日已过而读数早于重置日：旧值作废，按 0 算（放回），
    并标「读数待更新」。从没读过（read_at 为空）：读数缺失，已用按 0 算，挑号排后。"""
    if acct is None or acct.get("read_at") is None:
        return 0.0, False, True
    used = float(acct.get("used") or 0)
    rt = _reset_ts(acct.get("reset_day"))
    if rt is not None and rt <= now and acct["read_at"] < rt:
        return 0.0, True, False
    return used, False, False


ACCOUNT_COLS = "id, alias, tags, status, last_lease_at, allow_overage, dedicated"


def _account(conn, account_id: str) -> Optional[dict]:
    r = conn.execute("SELECT %s FROM accounts WHERE id=?" % ACCOUNT_COLS, (account_id,)).fetchone()
    return _acct_row(r)


def _acct_row(r) -> Optional[dict]:
    if r is None:
        return None
    return {"id": r[0], "alias": r[1], "tags": r[2], "status": r[3], "last_lease_at": r[4],
            "allow_overage": bool(r[5]), "dedicated": bool(r[6])}


def _pin_allows(acct: dict, pin) -> bool:
    """指定和专用的过滤：专用号只给指定了它的设备；「只借这个」的设备只看它指定的号。"""
    mine = pin is not None and pin[0] == acct["id"]
    if acct.get("dedicated") and not mine:
        return False
    return mine or pin is None or pin[1] != "only"


def _pin_first(ids: list, pin) -> list:
    """「优先」：指定的号在候选里就排到第一个。"""
    if pin is not None and pin[0] in ids:
        return [pin[0]] + [x for x in ids if x != pin[0]]
    return ids


def lines(acct: Optional[dict], slot: Optional[dict], cfg: dict) -> tuple:
    """槽的 (换号线, 停借线)。停借线 = min(pool_stop_at, 该槽套餐上限)；上限 <= 0 当未知，只看 pool_stop_at；
    该号打开「允许超额」时也只看 pool_stop_at。换号线 = min(pool_switch_at, 停借线 × 0.95)。"""
    stop = float(cfg["pool_stop_at"])
    limit = float((slot or {}).get("limit") or 0)
    if limit > 0 and not (acct or {}).get("allow_overage"):
        stop = min(stop, limit)
    return min(float(cfg["pool_switch_at"]), stop * SWITCH_RATIO), stop


def lend_line(acct: Optional[dict], slot: Optional[dict], cfg: dict) -> float:
    """借出线：和续租换号线完全同口径；硬上限仍由 lines()[1] 保留给展示与套餐边界。"""
    return lines(acct, slot, cfg)[0]


def why_text(why: Optional[str], cfg: dict) -> str:
    text = WHY_TEXT.get(why or "", "")
    return text % int(cfg["pool_max_users"]) if "%d" in text else text


def region_missing(conn, account_id: str, region: str) -> bool:
    """设备报了区域，这个号有别的区域的格子、却没有这个区域的格子：True（借给这个区域的设备会装号失败）。
    设备没报区域、号没有任何格子、号只有「区域未读到」那一格：False（保持原行为）。"""
    if not region:
        return False
    r = conn.execute("SELECT COALESCE(SUM(region = ?), 0), COALESCE(SUM(region <> ''), 0) "
                     "FROM account_slots WHERE account_id=?", (region, account_id)).fetchone()
    return r[0] == 0 and r[1] > 0


def is_device_account(conn, account_id: str, cfg: dict) -> bool:
    """号的生效令牌模式是 device（号上的覆盖值，没有就看 cfg 里的全局默认）。"""
    r = conn.execute("SELECT token_mode FROM accounts WHERE id=?", (account_id,)).fetchone()
    return r is not None and (r[0] or cfg.get("token_mode", "central")) == "device"


def lend_state(conn, acct: dict, region: str, cfg: dict, *, now: float) -> tuple:
    """这个号对这个区域的设备现在能不能借：返回 (能借, 原因)。不看标签。"""
    if acct["status"] == "disabled":
        return False, WHY_DISABLED
    if acct["status"] == "relogin":
        return False, WHY_RELOGIN
    if db.region_blocked(conn, acct["id"], region) or region_missing(conn, acct["id"], region):
        return False, WHY_NO_REGION
    exp = conn.execute("SELECT token_expires_at, token_mode FROM accounts WHERE id=?", (acct["id"],)).fetchone()
    device = exp is not None and (exp[1] or cfg.get("token_mode", "central")) == "device"   # 设备本机刷新，不看剩余时间
    if device and not cfg.get("full_ok", True):
        return False, WHY_CLIENT
    if not device and exp is not None and exp[0] is not None and exp[0] - now < short_token.MIN_LEFT_SECS:
        return False, WHY_TOKEN
    slot = db.slot_for(conn, acct["id"], region)
    used, _stale, _missing = effective_reading(slot, now)
    if used >= lend_line(acct, slot, cfg):
        return False, WHY_STOP
    if holder_count(conn, acct["id"], cfg, now=now) >= cfg["pool_max_users"]:
        return False, WHY_FULL
    return True, None


def _tags_ok(tags_json: str, person_groups) -> bool:
    """账号没标签：谁都能借。有标签：这个人的组里至少有一个在标签里。"""
    import json
    try:
        tags = set(json.loads(tags_json or "[]"))
    except ValueError:
        tags = set()
    if not tags:
        return True
    return bool(tags & set(person_groups or ()))


# ---------- 名额 ----------

def holder_count(conn, account_id: str, cfg: dict, *, now: float) -> int:
    """占名额的租约数（一台设备一条，账号下所有区域合计）：没撤销，且（到期时间 + 宽限期）还没过。"""
    return conn.execute("SELECT COUNT(*) FROM leases WHERE account_id=? AND revoked_at IS NULL "
                        "AND expires_at + ? > ?", (account_id, cfg["lease_grace_secs"], now)).fetchone()[0]


_CLAIM_SQL = """
INSERT INTO leases(account_id, person_id, expires_at, created_at, region, device_id, home_region)
SELECT ?1, ?2, ?3, ?4, ?7, ?8, ?9
WHERE EXISTS (SELECT 1 FROM accounts WHERE id = ?1 AND status = 'available')
  AND NOT EXISTS (SELECT 1 FROM leases WHERE account_id = ?1
                  AND (CASE WHEN ?8 IS NULL THEN person_id = ?2 ELSE device_id = ?8 END)
                  AND revoked_at IS NULL AND expires_at + ?6 > ?4)
  AND (SELECT COUNT(*) FROM leases WHERE account_id = ?1
       AND revoked_at IS NULL AND expires_at + ?6 > ?4) < ?5
"""


def _claim(conn, account_id: str, person_id: str, cfg: dict, *, now: float, region: str = "",
           device_id: Optional[str] = None, home_region: str = "") -> Optional[int]:
    """占一个名额（一台设备一个）。条件和插入在同一条语句里，并发抢最后一个名额只会成一个。
    返回新租约号；名额满、号不可借、或这台设备在这个号上已有租约时返回 None。
    device_id 为空时按人去重（只有测试造数据这样用）。
    home_region：跨区域借出时设备自己所在的区域；空 = 和 region 相同。"""
    cur = conn.execute(_CLAIM_SQL, (account_id, person_id, now + cfg["lease_ttl_secs"], now,
                                    int(cfg["pool_max_users"]), cfg["lease_grace_secs"], region or "",
                                    device_id, home_region if home_region != region else ""))
    if cur.rowcount != 1:
        return None
    conn.execute("UPDATE accounts SET last_lease_at=? WHERE id=?", (now, account_id))
    return cur.lastrowid


# ---------- 租约 ----------

def _lease_row(conn, lease_id: int) -> Optional[dict]:
    r = conn.execute("SELECT id, account_id, person_id, expires_at, created_at, revoked_at, region, device_id, end_reason, "
                     "home_region FROM leases WHERE id=?", (lease_id,)).fetchone()
    if r is None:
        return None
    return {"id": r[0], "account_id": r[1], "person_id": r[2], "expires_at": r[3],
            "created_at": r[4], "revoked_at": r[5], "region": r[6], "device_id": r[7], "end_reason": r[8],
            "home_region": r[9] or ""}


def _view(conn, lease_id: int, cfg: dict) -> dict:
    """lease_view，换号线、停借线按租约所在的槽算。"""
    lease = _lease_row(conn, lease_id)
    sw, st = lines(_account(conn, lease["account_id"]), db.slot_for(conn, lease["account_id"], lease["region"]), cfg)
    return lease_view(lease, cfg, switch_at=sw, stop_at=st)


def lease_view(lease: dict, cfg: dict, *, switch_at=None, stop_at=None) -> dict:
    """接口 4.1 的 lease 对象（时间用 epoch 秒，路由自己转字符串）。"""
    return {"lease_id": lease["id"], "account_id": lease["account_id"], "region": lease["region"],
            "expires_at": lease["expires_at"],
            "grace_until": lease["expires_at"] + cfg["lease_grace_secs"],
            "renew_interval_secs": cfg["renew_interval_secs"],
            "switch_at": cfg["pool_switch_at"] if switch_at is None else switch_at,
            "stop_at": cfg["pool_stop_at"] if stop_at is None else stop_at,
            "created_at": lease.get("created_at")}


def check_lease(conn, lease_id: int, person_id: str, cfg: dict, *, now: float,
                device_id: Optional[str] = None) -> dict:
    """核对租约属于这个人且有效（宽限期内也算有效）。
    租约记了设备（device_id 不空）时，请求设备要一致：所有服务器设备同属 server-pool 一个人，只看人会让一台服务器动别台的租约。
    只有 device_id 为空的 v1 老租约按人放行。传 device_id=None 的调用方（内部）不查设备。
    不属于、不存在、已过宽限期抛 LeaseMismatch；已撤销抛 LeaseRevoked。"""
    row = _lease_row(conn, lease_id)
    if row is None or row["person_id"] != person_id:
        raise LeaseMismatch("lease not yours")
    if device_id is not None and row["device_id"] is not None and row["device_id"] != device_id:
        raise LeaseMismatch("lease belongs to another device")
    if row["revoked_at"] is not None:
        raise LeaseRevoked("lease revoked", row.get("end_reason"))
    if row["expires_at"] + cfg["lease_grace_secs"] <= now:
        raise LeaseMismatch("lease expired past grace")
    return row


def _extend(conn, lease_id: int, cfg: dict, *, now: float) -> bool:
    """续租：到期后宽限期内也能续，到期时间从 now 起重算。"""
    cur = conn.execute("UPDATE leases SET expires_at=? WHERE id=? AND revoked_at IS NULL "
                       "AND expires_at + ? > ?",
                       (now + cfg["lease_ttl_secs"], lease_id, cfg["lease_grace_secs"], now))
    return cur.rowcount == 1


def _account_state(conn, account_id: str, cfg: dict, *, now: float, region: str = ""):
    """返回 (要不要换号, 原因, 读数待更新)。读数取「账号 + 区域」的槽；没有这个槽或区域为空走账号级老规则。"""
    a = _account(conn, account_id)
    if a is None or a["status"] == "disabled":
        return True, REASON_RELOGIN, False
    slot = db.slot_for(conn, account_id, region)
    used, stale, _missing = effective_reading(slot, now)
    if a["status"] == "relogin":
        return True, REASON_RELOGIN, stale
    if region_missing(conn, account_id, region):
        return True, REASON_NO_REGION, stale
    if not cfg.get("full_ok", True) and is_device_account(conn, account_id, cfg):
        return True, REASON_CLIENT, stale
    if used >= lend_line(a, slot, cfg):
        return True, REASON_QUOTA, stale
    return False, None, stale


# ---------- 挑号 ----------

def _spread_score(conn, acct: dict, region: str, cfg: dict, *, now: float):
    """(读数缺失, -分数, 已用, 最近借出, id)。分数是剩余借出额度 / (设备数 + 1)。"""
    slot = db.slot_for(conn, acct["id"], region)
    used, _stale, missing = effective_reading(slot, now)
    holders = holder_count(conn, acct["id"], cfg, now=now)
    remaining = max(0.0, lend_line(acct, slot, cfg) - used)
    return (1 if missing else 0, -(remaining / (holders + 1)), used, acct["last_lease_at"] or 0.0, acct["id"])


def candidates(conn, person_id: str, cfg: dict, *, now: float, person_groups: Iterable = (),
               exclude: Iterable = (), region: str = "", why: Optional[set] = None, device_id=None) -> list:
    """按 v8 6.3 过滤并排好序的候选号（账号 id 列表，第一个最优）。

    过滤：lend_state 不可借（到停借线、名额满、状态不是可借）；标签不允许；在 exclude 里（刚换下来的号）。
    读数取「账号 + 设备所在区域」的槽（db.slot_for）。服务端不替设备挑区域。
    排序：离 stop_at 最远（已用最小）-> 当前人数少 -> 最后被借时间最早 -> 账号 id；读数缺失的排在最后。
    device_id：这台设备被指定的号（优先排第一 / 只借它）和专用号的过滤（_pin_allows）。"""
    skip = set(exclude)
    pin = db.device_pin(conn, device_id)
    rows = conn.execute("SELECT %s FROM accounts" % ACCOUNT_COLS).fetchall()
    ranked = []
    for r in rows:
        a = _acct_row(r)
        if a["id"] in skip or not _tags_ok(a["tags"], person_groups) or not _pin_allows(a, pin):
            continue
        ok, reason = lend_state(conn, a, region, cfg, now=now)
        if not ok:
            if why is not None:
                why.add(reason)
            continue
        used, _stale, missing = effective_reading(db.slot_for(conn, a["id"], region), now)
        n = holder_count(conn, a["id"], cfg, now=now)
        key = _spread_score(conn, a, region, cfg, now=now) if cfg.get("pool_spread") else \
            (1 if missing else 0, used, n, a["last_lease_at"] or 0.0, a["id"])
        ranked.append((key, a["id"]))
    ranked.sort(key=lambda x: x[0])
    return _pin_first([aid for _k, aid in ranked], pin)


def cross_candidates(conn, person_id: str, cfg: dict, *, now: float, person_groups: Iterable = (),
                     exclude: Iterable = (), home_region: str = "", device_id=None) -> list:
    """pool_cross_region 开着、设备所在区域一个候选都没有时：对每个号的其他区域格子各判一次，返回 (号, 区域) 对，
    第一个最优。只借上限大于 0、该号没开允许超额的格子；借出线照 lines() 算，已超额或到线的格子 lend_state 不放行。
    排序键和 candidates 一致（同一个 _spread_score 口径）。"""
    skip = set(exclude)
    pin = db.device_pin(conn, device_id)
    ranked = []
    for r in conn.execute("SELECT %s FROM accounts" % ACCOUNT_COLS).fetchall():
        a = _acct_row(r)
        if a["id"] in skip or a["allow_overage"] or not _tags_ok(a["tags"], person_groups) or not _pin_allows(a, pin):
            continue
        for slot in db.slots_of(conn, a["id"]):
            other = slot["region"]
            if not other or other == home_region or not (slot["limit"] or 0) > 0:
                continue
            if not lend_state(conn, a, other, cfg, now=now)[0]:
                continue
            used, _stale, missing = effective_reading(slot, now)
            key = _spread_score(conn, a, other, cfg, now=now) if cfg.get("pool_spread") else \
                (1 if missing else 0, used, holder_count(conn, a["id"], cfg, now=now), a["last_lease_at"] or 0.0, a["id"])
            ranked.append((key, a["id"], other))
    ranked.sort(key=lambda x: x[0])
    out = [(aid, other) for _k, aid, other in ranked]
    if pin is not None:
        out = [x for x in out if x[0] == pin[0]] + [x for x in out if x[0] != pin[0]]
    return out


def pick_account(conn, person_id: str, cfg=None, *, now: float, person_groups: Iterable = (),
                 exclude: Iterable = (), region: str = "") -> Optional[str]:
    """只挑不占。没有可借的返回 None。"""
    cfg = resolve_cfg(cfg)
    c = candidates(conn, person_id, cfg, now=now, person_groups=person_groups, exclude=exclude, region=region)
    return c[0] if c else None


def no_account(why: set, cfg: dict) -> NoAvailableAccount:
    """借不到：只因为号都满了设备，就说「这个号已有 N 台设备在用」；只因为客户端太旧借不了 device 号，就叫它升级。"""
    if why == {WHY_FULL}:
        return NoAvailableAccount(DEVICES_FULL_TEXT % int(cfg["pool_max_users"]))
    if why == {WHY_CLIENT}:
        return NoAvailableAccount(CLIENT_UPGRADE_TEXT)
    return NoAvailableAccount("no account can be leased")


def _claim_best(conn, person_id: str, cfg: dict, *, now: float, person_groups, exclude, region="",
                device_id=None) -> Grant:
    """按顺序试候选号，占名额失败（被别人抢先）就试下一个。都不行抛 NoAvailableAccount。"""
    why: set = set()
    cands = candidates(conn, person_id, cfg, now=now, person_groups=person_groups, exclude=exclude,
                       region=region, why=why, device_id=device_id)
    for aid in cands:
        lid = _claim(conn, aid, person_id, cfg, now=now, region=region, device_id=device_id)
        if lid is not None:
            _u, stale, _m = effective_reading(db.slot_for(conn, aid, region), now)
            return Grant(lease=_view(conn, lid, cfg), account_id=aid, reading_stale=stale)
        why.add(WHY_FULL)           # 刚被别人抢满
    if not cands and region and cfg.get("pool_cross_region"):
        for aid, other in cross_candidates(conn, person_id, cfg, now=now, person_groups=person_groups,
                                           exclude=exclude, home_region=region, device_id=device_id):
            lid = _claim(conn, aid, person_id, cfg, now=now, region=other, device_id=device_id, home_region=region)
            if lid is not None:
                _u, stale, _m = effective_reading(db.slot_for(conn, aid, other), now)
                return Grant(lease=_view(conn, lid, cfg), account_id=aid, reading_stale=stale)
            why.add(WHY_FULL)
    pin = db.device_pin(conn, device_id)
    if pin is not None and pin[1] == "only":
        raise NoAvailableAccount(PIN_ONLY_TEXT)
    raise no_account(why, cfg)


# ---------- 对外：借、续、换、放 ----------

def acquire(conn, person_id: str, cfg=None, *, now: float, person_groups: Iterable = (),
            exclude: Iterable = (), region: str = "", device_id: Optional[str] = None) -> Grant:
    """借号（接口 4.2）。这台设备（device_id 为空时按人）已有有效租约且那个号没到换号线、状态可借：
    沿用并续租，不新占名额。同一台设备重复借号拿到的是同一条。
    否则新挑号（到线的旧号不再挑）。全滤掉抛 NoAvailableAccount。
    region 是设备当前区域（空 = 没报）；沿用的租约改记这个区域。"""
    cfg = resolve_cfg(cfg)
    skip = set(exclude)
    key, val = ("device_id", device_id) if device_id else ("person_id", person_id)
    rows = conn.execute("SELECT id FROM leases WHERE %s=? AND revoked_at IS NULL "
                        "AND expires_at + ? > ? ORDER BY id" % key, (val, cfg["lease_grace_secs"], now)).fetchall()
    for (lid,) in rows:
        lease = _lease_row(conn, lid)
        if region and lease["region"] != region and lease["home_region"] != region:     # 跨区域租约：设备区域 = 它的 home_region 时不改回
            conn.execute("UPDATE leases SET region=?, home_region='' WHERE id=?", (region, lid))
            lease["region"], lease["home_region"] = region, ""
        need_switch, _reason, stale = _account_state(conn, lease["account_id"], cfg, now=now,
                                                     region=lease["region"])
        if need_switch:
            skip.add(lease["account_id"])
            continue
        if lease["account_id"] in skip:
            continue
        if _extend(conn, lid, cfg, now=now):
            return Grant(lease=_view(conn, lid, cfg), account_id=lease["account_id"],
                         reading_stale=stale, reused=True)
    return _claim_best(conn, person_id, cfg, now=now, person_groups=person_groups, exclude=skip, region=region,
                       device_id=device_id)


def _rebalance_target(conn, lease: dict, cfg: dict, *, now: float, person_groups=()) -> str | None:
    """返回可迁移目标；仅在 pool_rebalance 开启时调用。

    shortcut: 阈值写死，线上观察后再决定是否做成配置。"""
    old_id = lease["account_id"]
    old_n = holder_count(conn, old_id, cfg, now=now)
    if old_n < 2 or now - lease["created_at"] < REBALANCE_MIN_AGE:
        return None
    oldest = conn.execute("SELECT id FROM leases WHERE account_id=? AND revoked_at IS NULL "
                          "AND expires_at + ? > ? ORDER BY created_at, id LIMIT 1",
                          (old_id, cfg["lease_grace_secs"], now)).fetchone()
    if oldest is None or oldest[0] != lease["id"]:
        return None
    old = _account(conn, old_id)
    old_slot = db.slot_for(conn, old_id, lease["region"])
    old_used = effective_reading(old_slot, now)[0]
    old_each = max(0.0, lend_line(old, old_slot, cfg) - old_used) / old_n
    for aid in candidates(conn, lease["person_id"], cfg, now=now, person_groups=person_groups,
                          exclude={old_id}, region=lease["region"], device_id=lease["device_id"]):
        target = _account(conn, aid)
        target_n = holder_count(conn, aid, cfg, now=now)
        if target_n > old_n - 2:
            continue
        recent = conn.execute("SELECT 1 FROM leases WHERE account_id=? AND created_at>? LIMIT 1",
                              (aid, now - REBALANCE_SPACING)).fetchone()
        if recent is not None:
            continue
        score = -_spread_score(conn, target, lease["region"], cfg, now=now)[1]
        if score >= REBALANCE_MIN_SCORE and score >= REBALANCE_GAIN * old_each:
            return aid
    return None


def renew(conn, lease_id: int, person_id: str, cfg=None, *, now: float,
          device_id: Optional[str] = None, person_groups: Iterable = ()) -> RenewResult:
    """续租（接口 4.3）。调用前路由先把设备报的额度写进槽（db.update_account_usage），租约区域已更新。
    宽限期内也能续。号已用 >= switch_at 或需重新登录时 action=switch。
    租约不属于这个人/过宽限期抛 LeaseMismatch，已撤销抛 LeaseRevoked。"""
    cfg = resolve_cfg(cfg)
    row = check_lease(conn, lease_id, person_id, cfg, now=now, device_id=device_id)
    _extend(conn, lease_id, cfg, now=now)
    need_switch, reason, _stale = _account_state(conn, row["account_id"], cfg, now=now, region=row["region"])
    pin = db.device_pin(conn, device_id or row["device_id"])
    if not need_switch and pin is not None and pin[0] != row["account_id"] and _pin_lendable(conn, pin[0], row, cfg, now):
        need_switch, reason = True, REASON_PIN          # 指定的号能借了：换过去
    if not need_switch and pin is None and cfg.get("pool_rebalance") and \
            _rebalance_target(conn, row, cfg, now=now, person_groups=person_groups):
        need_switch, reason = True, REASON_REBALANCE    # 指定了号的设备不参与迁移
    view = _view(conn, lease_id, cfg)
    return RenewResult(action="switch" if need_switch else "keep", reason=reason, lease=view)


def _pin_lendable(conn, account_id: str, lease: dict, cfg: dict, now: float) -> bool:
    """续租时看指定的号能不能借给这台设备：按租约区域判 lend_state。"""
    acct = _account(conn, account_id)
    return acct is not None and lend_state(conn, acct, lease["home_region"] or lease["region"], cfg, now=now)[0]


def switch(conn, lease_id: int, person_id: str, cfg=None, *, now: float, person_groups: Iterable = (),
           exclude: Iterable = (), device_id: Optional[str] = None) -> Grant:
    """换号（接口 4.4）。先给这个人挑新号并占名额，成功后才撤销旧租约；挑不到抛
    NoAvailableAccount，旧租约保持原样。旧号自动排除（刚换下来的号不再挑给同一个人）。"""
    cfg = resolve_cfg(cfg)
    old = check_lease(conn, lease_id, person_id, cfg, now=now, device_id=device_id)
    skip = set(exclude) | {old["account_id"]}
    dev = device_id or old["device_id"]
    home = old["home_region"] or old["region"]        # 先按设备自己的区域挑，没有再跨区域（开关开着时）
    if cfg.get("pool_spread"):
        grant = _claim_best(conn, person_id, cfg, now=now, person_groups=person_groups, exclude=skip,
                            region=home, device_id=dev)
    else:
        grant = None
        if home == old["region"] and db.device_pin(conn, dev) is None:   # 一起换号只在新旧区域相同、设备没指定号时用
            grant = _claim_handoff(conn, old, person_id, cfg, now=now, person_groups=person_groups, exclude=skip,
                                   device_id=dev)
        if grant is None:
            grant = _claim_best(conn, person_id, cfg, now=now, person_groups=person_groups, exclude=skip,
                                region=home, device_id=dev)
            conn.execute("INSERT OR REPLACE INTO handoffs(account_id, target_account, expires_at) VALUES (?,?,?)",
                         (old["account_id"], grant.account_id, now + HANDOFF_SECS))
    db.revoke_lease(conn, lease_id, now=now, reason="switched")
    grant.previous_lease_id = lease_id
    return grant


def take_over(conn, account_id: str, person_id: str, device_id: str, cfg=None, *, now: float, region: str = ""):
    """设备在本机登录入池成功后直接拿这个号的租约（设备令牌模式）。只看这一个号，不看标签、专用、指定。
    返回 (租约号, 被换下的旧租约 [(租约号, 号, 区域)], 是否新占的名额)；设备被暂停借号或这个号满员返回 None（旧租约不动）。"""
    from . import relogin_guard      # 放在函数里：relogin_guard 不依赖调度
    cfg = resolve_cfg(cfg)
    if relogin_guard.blocked(conn, device_id, now):
        return None
    row = conn.execute("SELECT id FROM leases WHERE account_id=? AND device_id=? AND revoked_at IS NULL "
                       "AND expires_at + ? > ? ORDER BY id DESC LIMIT 1",
                       (account_id, device_id, cfg["lease_grace_secs"], now)).fetchone()
    if row is not None:
        _extend(conn, row[0], cfg, now=now)
        return row[0], [], False
    lid = _claim(conn, account_id, person_id, cfg, now=now, region=region, device_id=device_id)
    if lid is None:
        return None
    old = conn.execute("SELECT id, account_id, region FROM leases WHERE device_id=? AND id<>? AND revoked_at IS NULL "
                       "AND expires_at + ? > ?", (device_id, lid, cfg["lease_grace_secs"], now)).fetchall()
    for r in old:
        db.revoke_lease(conn, r[0], now=now, reason="switched")
    return lid, [tuple(r) for r in old], True


def _claim_handoff(conn, old: dict, person_id: str, cfg: dict, *, now: float, person_groups, exclude,
                   device_id) -> Optional[Grant]:
    """一起换号（轻量）：同一个号上先换走的设备留下「偏好目标号」，30 分钟内后面的设备先试它。
    目标不合格（到停借线、满员、状态、标签、被排除）就丢掉它，返回 None 让调用方按原办法挑。不占位、不告警。"""
    row = conn.execute("SELECT target_account FROM handoffs WHERE account_id=? AND expires_at > ?",
                       (old["account_id"], now)).fetchone()
    if row is None:
        return None
    target = _account(conn, row[0])
    lid = None
    if (target is not None and target["id"] not in exclude and _tags_ok(target["tags"], person_groups)
            and not target["dedicated"] and lend_state(conn, target, old["region"], cfg, now=now)[0]):
        lid = _claim(conn, target["id"], person_id, cfg, now=now, region=old["region"], device_id=device_id)
    if lid is None:
        conn.execute("DELETE FROM handoffs WHERE account_id=?", (old["account_id"],))
        return None
    _u, stale, _m = effective_reading(db.slot_for(conn, target["id"], old["region"]), now)
    return Grant(lease=_view(conn, lid, cfg), account_id=target["id"], reading_stale=stale)


def release(conn, lease_id: int, person_id: str, cfg=None, *, now: float, device_id: Optional[str] = None) -> bool:
    """释放（接口 4.5）。幂等：本来是这个人的但已不在/已撤销，返回 False；释放成功 True。
    租约属于别人抛 LeaseMismatch；租约号不存在返回 False。"""
    row = _lease_row(conn, lease_id)
    if row is None:
        return False
    if row["person_id"] != person_id or (device_id is not None and row["device_id"] not in (None, device_id)):
        raise LeaseMismatch("lease not yours")
    return db.revoke_lease(conn, lease_id, now=now, reason="released")


# ---------- 收回（T06 T10 T12 调用） ----------

def link_device(conn, lease_id: int, device_id: str) -> None:
    db.link_lease_device(conn, lease_id, device_id)


def revoke_by_person(conn, person_id: str, *, now: float) -> int:
    """按人收回：这个人的全部有效租约。返回条数。"""
    return db.revoke_leases_of_person(conn, person_id, now=now)


def revoke_by_account(conn, account_id: str, *, now: float, reason: str = "revoked") -> int:
    """按号收回：这个号的全部有效租约。返回条数。"""
    return db.revoke_leases_of_account(conn, account_id, now=now, reason=reason)


def revoke_by_device(conn, device_id: str, *, now: float) -> int:
    """按设备收回：这台设备的租约（一台一条），同一个人别的设备不受影响。返回撤销的租约数。"""
    return db.revoke_leases_of_device(conn, device_id, now=now)
