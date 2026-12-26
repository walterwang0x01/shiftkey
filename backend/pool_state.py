"""账号池状态、额度提醒和手动切换。

池子：每个已保存的账号 × 它能用的每个 Kiro 区域算一格，按账号列表的顺序排。
每格的额度各算各的，存在 ~/.shiftkey/pool.json（只有数字，没有令牌）。

页面读 pool() 和 view()；手动切换用 use_slot()。账号池每 10 分钟刷新一次额度，
刷新时把读数、错误和提醒记录并进同一个状态文件。任何一格用到 95%、用完或开始
超额时提醒一次；每格每个额度周期（以重置日期为准）每一级只提醒一次，升级了再提醒。

自动切换（auto_switch.py）的上次检查状态（status / detail / last_check）也存在这里。
"""
from __future__ import annotations

import datetime
import json
import math
import os
import tempfile
import threading
import time

import full_use
import notify_push
import os_select
import settings
import state_file
import switch_check
import usage_history
import daily
import feishu as feishu_mod
import i18n

THRESHOLD = 95.0
LOG_KEEP = 50
REGION_PICKER_TRIES = 2
REGION_RECHECK_TRIES = 10
REGION_RECHECK_SECS = 0.3
VERIFY_TRIES = 8
VERIFY_SLEEP = 0.75
OVERAGE_PRICE = 0.04
OVERAGE_ALERT_STEP = 10.0

ROOT = os.path.expanduser("~/.shiftkey")


def _path(root=None):
    return os.path.join(root or ROOT, "pool.json")


def _blank():
    return {"threshold": THRESHOLD, "readings": {}, "profiles": {}, "errors": {},
            "alerts": {}, "daily_alerts": {}, "log": [], "pool_refreshed": 0,
            "status": "", "detail": "", "last_check": 0}


def load(root=None):
    try:
        with open(_path(root), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return _blank()
    if not isinstance(data, dict):
        return _blank()
    out = _blank()
    for key, kind in (("readings", dict), ("profiles", dict), ("errors", dict),
                      ("alerts", dict), ("daily_alerts", dict),
                      ("log", list), ("status", str), ("detail", str)):
        if isinstance(data.get(key), kind):
            out[key] = data[key]
    for key in ("last_check", "pool_refreshed"):
        if isinstance(data.get(key), (int, float)):
            out[key] = data[key]
    # 旧版错误只有一段文字；统一成对象，但允许缺 kind，页面和自检照常工作。
    out["errors"] = {key: value if isinstance(value, dict) else {"text": str(value)}
                     for key, value in out["errors"].items()}
    return out


def save(data, root=None):
    path = _path(root)
    OS = os_select.current()
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    data["log"] = data.get("log", [])[-LOG_KEEP:]
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".pool-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        OS.chmod_private(tmp, 0o600)
        OS.replace_file(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def slot_key(email, arn):
    return f"{(email or '').lower()}|{arn}"


def expired_login_emails(errors):
    """按持久化错误的 kind 找出登录过期邮箱，不依赖任何展示文案。"""
    return {str(key).split("|", 1)[0].lower()
            for key, error in (errors or {}).items()
            if isinstance(error, dict) and error.get("kind") == "auth"}


def first_today(data, kind, ident, day):
    """同一种提醒同一个对象一天只在第一次返回 True。

    顺手删掉 daily_alerts 里不是今天的旧项，文件不会越存越大。key 是
    "<kind>|<ident>"；1.4.0 还要用它，名字和参数保持不变。
    """
    store = data.get("daily_alerts")
    if not isinstance(store, dict):
        store = {}
        data["daily_alerts"] = store
    for key in [k for k, value in store.items() if value != day]:
        del store[key]
    key = f"{kind}|{ident}"
    if store.get(key) != day:
        store[key] = day
        return True
    return False


def used_amount(reading):
    """读数里的已用量（数字）；没有读数、不是有限数字就返回 None。"""
    if not isinstance(reading, dict):
        return None
    value = reading.get("used")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def reached(reading, cfg, key=None):
    """这一格到切换线没有：True 到了，False 没到，None 读不到。

    自动切换（auto_switch）和手动门禁（manual_switch）都问这一个函数，线只在这里算：
    key 是勾了「用到 100%」的格 -> 看百分比是否到 100；设了 threshold_amount ->
    看已用量是否 >= 它；都没有 -> 看百分比是否 >= threshold。
    """
    line = full_use.lines_of(cfg).get(key) if key else None
    if line is None and cfg.get("threshold_amount"):
        used = used_amount(reading)
        return None if used is None else used >= cfg["threshold_amount"]
    if not isinstance(reading, dict):
        return None
    try:
        pct = float(reading.get("percentage"))
    except (TypeError, ValueError):
        return None
    return pct >= (cfg["threshold"] if line is None else line)


def is_full(reading, today=None, threshold=THRESHOLD, amount=None):
    """上次看到的读数说这格满了，而且还没到重置日期。amount 是固定用量线：设了就看已用量。"""
    if not isinstance(reading, dict):
        return False
    if amount:
        used = used_amount(reading)
        if used is None or used < amount:
            return False
    else:
        try:
            pct = float(reading.get("percentage"))
        except (TypeError, ValueError):
            return False
        if pct < threshold:
            return False
    resets = reading.get("resets") or ""
    today = today or datetime.date.today().isoformat()
    return not (resets and today >= resets)


def _remaining(reading, today=None):
    """读数里的剩余额度；重置日已经到了就按上限算（已经重置了）。没读数或不是数字返回 None。"""
    if not isinstance(reading, dict):
        return None
    resets = reading.get("resets") or ""
    day = today or datetime.date.today().isoformat()
    if resets and day >= resets:
        return _as_number(reading.get("limit"))
    return _as_number(reading.get("remaining"))


def _as_number(value):
    """读数里的数字：只认 int / float 的有限值，布尔、字符串、nan、inf 都不算数。

    这个函数只给读数的 remaining / limit 用；两边都来自 JSON 数字，所以字符串一律
    当没读数，NaN 和无穷也不能混进「剩余最多」的比较里。
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def next_slot(slots, current, readings, errors=None, tried=None, today=None,
              threshold=THRESHOLD, pick="order", lines=None, amount=None):
    """从当前格之后按池子顺序找下一格，跳过已试过、已满、没开通 Kiro 和登录过期的格。

    pick 是 order 时取顺序里第一个；most 时取剩余额度最多的一格，一样多取靠前的，
    没读数或读数不是数字的排在有读数的后面、也按顺序。lines 是勾了「用到 100%」的
    格子（键 -> 100）：这些格子按自己的线算满没满，别的按 threshold；amount 是固定用量线，
    设了就让别的格按已用量算满没满。
    """
    keys = [slot_key(s["email"], s["arn"]) for s in slots]
    at = keys.index(current) if current in keys else -1
    tried = tried or set()
    expired = expired_login_emails(errors)
    candidates = []
    for i in range(1, len(slots) + 1):
        slot = slots[(at + i) % len(slots)] if slots else None
        key = slot_key(slot["email"], slot["arn"]) if slot else ""
        if not slot or key in tried or slot["email"].lower() in expired:
            continue
        err = (errors or {}).get(key)
        if isinstance(err, dict) and err.get("kind") == "no_kiro":
            continue
        own = (lines or {}).get(key)
        if is_full((readings or {}).get(key), today, threshold if own is None else own,
                   None if own is not None else amount):
            continue
        candidates.append((slot, key))
    if not candidates:
        return None
    if pick != "most":
        return candidates[0][0]
    best, best_remaining = None, None
    for slot, key in candidates:
        remaining = _remaining((readings or {}).get(key), today)
        if remaining is None:
            if best is None:
                best = slot
            continue
        if best_remaining is None or remaining > best_remaining:
            best, best_remaining = slot, remaining
    return best


def _norm_key(key):
    """归一设置里的格子键：邮箱转小写，ARN 原样保留（ARN 大小写敏感）。"""
    text = str(key or "")
    email, sep, arn = text.partition("|")
    return email.lower() + sep + arn


def ordered_slots(slots, order=None, skip=None):
    """按设置里的 order / skip 重排池子，交给 next_slot 挑下一格用。

    order 里的格按 order 的顺序排在最前面；order 没提到的格接在后面，保持 pool()
    的顺序；skip 里的格去掉。order 里有、但池子里没有的键忽略。手动切换和表格
    的账号顺序不走这里。
    """
    skip_keys = {_norm_key(k) for k in (skip or [])}
    order_keys = [_norm_key(k) for k in (order or [])]
    keyed = {}
    for s in slots or []:
        k = slot_key(s["email"], s["arn"])
        if k not in skip_keys:
            keyed[k] = s
    picked = [keyed[k] for k in order_keys if k in keyed]
    tail = [s for k, s in keyed.items() if k not in set(order_keys)]
    return picked + tail


# 额度提醒的三级，后面的比前面的严重
NEAR, FULL, OVER = "near", "full", "over"
_RANK = {"": 0, NEAR: 1, FULL: 2, OVER: 3}


def alert_level(reading, threshold=THRESHOLD):
    """这一格现在该提醒到哪一级：OVER = 超额开着、已经超出（超出的部分另外收钱）；
    FULL = 用完了、没在超额；NEAR = 用到 95%。还没到 95% 或读数不对就是空串。"""
    if not isinstance(reading, dict):
        return ""
    try:
        used = float(reading.get("used"))
        limit = float(reading.get("limit"))
        pct = float(reading.get("percentage"))
    except (TypeError, ValueError):
        return ""
    if limit <= 0:
        return ""
    if used >= limit:
        return OVER if reading.get("overage") == "enabled" else FULL
    return NEAR if pct >= threshold else ""


def _fmt(n):
    return f"{float(n):,.2f}".rstrip("0").rstrip(".")


def overage_amount(reading):
    """返回超额开着、且已经超额时的超出个数；不合条件或数据无效返回 0。"""
    if not isinstance(reading, dict) or reading.get("overage") != "enabled":
        return 0.0
    try:
        used = float(reading.get("used"))
        limit = float(reading.get("limit"))
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(used) or not math.isfinite(limit) or used < limit:
        return 0.0
    try:
        over = float(reading.get("overage_used"))
    except (TypeError, ValueError):
        over = 0.0
    if not math.isfinite(over) or over <= 0:
        over = used - limit
    return max(0.0, over)


def overage_cost(reading):
    """按官网标价估算一格本周期的超额费用。"""
    return overage_amount(reading) * OVERAGE_PRICE


def _overage_step(cost):
    """返回已跨过的整十美元提醒档位；$6 是 0，$10 是 1，$20 是 2。"""
    return int(math.floor(float(cost) / OVERAGE_ALERT_STEP + 1e-9))


def alert_text(name, arn, level, reading):
    where = i18n.t("pool_state.where", name=name, region=_region(arn))
    if level == OVER:
        over = overage_amount(reading)
        cost = overage_cost(reading)
        return i18n.t("alert.over_started", where=where, over_fmt=_fmt(over),
                      cost=f"{cost:.2f}")
    if level == FULL:
        tail = i18n.t("alert.full_no_overage") \
            if reading.get("overage") == "disabled" else ""
        return i18n.t("alert.full_used_up", where=where,
                      used=_fmt(reading["used"]), limit=_fmt(reading["limit"])) + tail
    return i18n.t("alert.near_used", where=where,
                  percentage=reading["percentage"],
                  used=_fmt(reading["used"]), limit=_fmt(reading["limit"]))


def notify(text):
    """尽量弹一条系统通知，弹不出来就算了。"""
    try:
        os_select.current().notify_send("ShiftKey", text)
    except Exception:
        pass


SWITCH_BUSY = "pool_state.switch_busy"      # 哨兵键：调用方按它识别「正在忙」；出口 t() 出文案
ALREADY_THIS_SLOT = "pool_state.already_this_slot"   # 哨兵键：已是这一格；出口 t() 出文案


class PoolState:
    def __init__(self, store, cli_path, picker, root=None, clock=time.time,
                 today=None, notifier=None, pusher=None, feishu_sender=None):
        self.store = store
        self.cli_path = cli_path
        self.picker = picker
        self.root = root
        self.clock = clock
        self.today = today
        # 用到时才取模块里的 notify：默认参数在函数定义时就把函数绑死了，
        # 测试替换 pool_state.notify 就挡不住真的 osascript。
        self.notifier = notifier if notifier is not None else notify
        # 同上：默认的推送函数也在构造时再取，测试才好整条换掉。
        self.pusher = pusher if pusher is not None else notify_push.push
        # 飞书发送函数：None 表示用 feishu.send（测试替换模块属性就能拦住）。
        self.feishu_sender = feishu_sender
        self.lock = threading.Lock()

    def _log(self, data, text):
        data["log"].append({"at": int(self.clock()), "text": text})

    def _current(self):
        who = self.store.current_for_display()
        return (who.get("email") or ""), self.store.current_profile()["arn"]

    # ---------- 池子 ----------
    def pool(self, data=None):
        """按账号列表的顺序，列出每个账号能用的区域。只读，不开 kiro-cli。"""
        data = data or load(self.root)
        out = []
        for acc in self.store.list_accounts().get("accounts", []):
            if acc.get("duplicate_of") or acc.get("no_region") or not acc.get("email"):
                continue
            own = self.store.backup_profile(acc["name"])["arn"]
            if acc.get("current"):
                own = self.store.current_profile()["arn"] or own
            arns = list(data["profiles"].get(acc["email"].lower()) or [])
            if own and own not in arns:
                arns.insert(0, own)
            for arn in arns:
                out.append({"name": acc["name"], "email": acc["email"], "arn": arn})
        return out

    def _apply(self, slot):
        """切到这一格。返回 (ok, 说明)。换没换成以 kiro-cli 数据库为准。

        切之前先把登录留在内存里（switch_check.take）；任何一步没成功、而登录又已经
        被写过，就照留底换回切之前的样子，说明换成带 kind 的 Outcome。
        """
        snap = switch_check.take(self.store)
        ok, msg = self._switch_to(slot)
        if ok:
            return True, ""
        if snap is None:
            return False, msg + i18n.t("switch_check.no_snapshot")
        if not switch_check.changed(self.store, snap):
            return False, msg
        reverted, _why = switch_check.restore(self.store, snap)
        if not reverted:
            kind = switch_check.REVERT_FAILED
        elif switch_check.was_logged_out(snap):
            kind = switch_check.REVERTED_FROM_LOGGED_OUT
        else:
            kind = switch_check.REVERTED
        prof = self.store.backup_profile(slot["name"])
        region = _region(prof["arn"])
        where = i18n.t("pool_state.where", name=slot["name"], region=region)
        return False, switch_check.outcome(kind, where, msg)

    def _short_token_login(self, name):
        """这份备份的令牌行是不带 refresh_token 的短期令牌（号池下发）。"""
        reader = getattr(self.store, "login_rows", None)
        raw = reader(name).get("kirocli:odic:token") if reader else None
        if not raw:
            return False
        try:
            tok = json.loads(raw)
        except (ValueError, TypeError):
            return False
        return isinstance(tok, dict) and not tok.get("refresh_token")

    def _select_profile_verified(self, arn):
        """切区域后轮询库里的 profile（Windows 直接原子写 state 表，POSIX 走选择器）。"""
        OS = os_select.current()
        # 只有 Windows 没有 POSIX 伪终端，才用直写 state 表的办法；Linux 虽然也把
        # profile_select_mode 叫 PICK_STATE（TUI 读状态文件），但切区域仍必须走
        # kiro-cli 自己的选择器，否则可能写出 Linux kiro-cli 不认的配置。
        if getattr(OS, "PLATFORM", "") == "win32" and hasattr(self.store, "set_profile_state"):
            ok, why = self.store.set_profile_state(arn)
            if ok or self.store.current_profile()["arn"] == arn:
                return True, ""
            last_why = why or i18n.t("pool_state.region_not_changed")
            for _poll in range(REGION_RECHECK_TRIES):
                if self.store.current_profile()["arn"] == arn:
                    return True, ""
                time.sleep(REGION_RECHECK_SECS)
            return False, last_why

        last_why = ""
        for _attempt in range(REGION_PICKER_TRIES):
            ok, why = self.picker.select_profile(self.cli_path, arn)
            last_why = why
            for _poll in range(REGION_RECHECK_TRIES):
                if self.store.current_profile()["arn"] == arn:
                    return True, ""
                time.sleep(REGION_RECHECK_SECS)
            if self.store.current_profile()["arn"] == arn:
                return True, ""
        return False, (last_why or i18n.t("pool_state.region_not_changed"))

    def _verify_slot_taken(self, slot):
        """切后核对：本地库区域为准；邮箱用现跑读取并允许重试，避免一次 whoami 抖动误撤新登录。"""
        last_email = ""
        for attempt in range(VERIFY_TRIES):
            arn = self.store.current_profile()["arn"]
            if arn != slot["arn"]:
                if attempt + 1 < VERIFY_TRIES:
                    time.sleep(VERIFY_SLEEP)
                continue
            reader = getattr(self.store, "current", None) or self.store.current_for_display
            try:
                who = reader() or {}
            except Exception:
                who = {}
            last_email = who.get("email") or ""
            if last_email.lower() == slot["email"].lower():
                return True, ""
            if last_email and last_email.lower() != slot["email"].lower():
                # 明确查到了别的账号（可能被并发切走），不用无限重试
                return False, i18n.t("pool_state.cli_switch_failed")
            if attempt + 1 < VERIFY_TRIES:
                time.sleep(VERIFY_SLEEP)
        if not last_email:
            return False, i18n.t("pool_state.verify_email_unread")
        return False, i18n.t("pool_state.cli_switch_failed")

    def _switch_to(self, slot):
        """真的切：换账号、换区域，最后核对邮箱和 ARN。返回 (ok, 原因)。"""
        email, arn = self._current()
        if email.lower() != slot["email"].lower():
            ok, msg = self.store.use_account(slot["name"])
            if not ok:
                return False, msg
        if self.store.current_profile()["arn"] != slot["arn"]:
            # 短期令牌包没有 refresh_token：跑 kiro-cli profile 会让它把 token 行删掉
            if self._short_token_login(slot["name"]):
                return False, i18n.t("pool_state.short_token_region_mismatch")
            ok, msg = self._select_profile_verified(slot["arn"])
            if not ok and self.store.current_profile()["arn"] != slot["arn"]:
                return False, msg or i18n.t("pool_state.region_not_changed")
        ok, why = self._verify_slot_taken(slot)
        if not ok:
            return False, why
        # 备份跟着记下现在的区域，以后切回这个账号还是它
        self.store.update_backup(slot["name"])
        return True, ""

    def use_slot(self, name, arn):
        """手动一步切到指定账号和区域；刷新额度或另一处在切时立即拒绝，不排队。"""
        if not self.lock.acquire(blocking=False):
            return False, SWITCH_BUSY
        switched = False
        try:
            slot = next((s for s in self.pool()
                         if s["name"] == name and s["arn"] == arn), None)
            if slot is None:
                return False, i18n.t("pool_state.slot_not_in_pool")
            email, current_arn = self._current()
            if email.lower() == slot["email"].lower() and current_arn == slot["arn"]:
                return True, ALREADY_THIS_SLOT   # 出口按这个键认，不拿翻译后的文字比
            ok, msg = self._apply(slot)
            if not ok:
                return False, msg or i18n.t("pool_state.switch_failed")
            switched = True
            return True, i18n.t("pool_state.switched_to", name=slot["name"], region=_region(slot["arn"]))
        finally:
            self.lock.release()
            if switched:
                self.write_state()

    def record_pool(self, results, now=None):
        """把账号池刷新的结果并进来：每格的读数、这次没读到的原因、每个账号能用的区域。

        results 是 [{"email", "profiles"（None = 这次没列出来，留着上次的）, "readings", "errors"}]，
        readings / errors 都按 ARN 分。读到了就去掉那格以前的错误；没读到只记原因，旧读数留着。
        查现在登录的是谁、查登录过期这两步出错都不影响记读数，最多少一条提醒。
        """
        now = int(self.clock() if now is None else now)
        try:
            current_email = (self._current()[0] or "").lower()
        except Exception:
            current_email = ""
        with self.lock:
            data = load(self.root)
            daily.backfill_from_history(self.root or ROOT)
            for r in results:
                email = (r.get("email") or "").lower()
                if not email:
                    continue
                if r.get("profiles") is not None:
                    data["profiles"][email] = list(r["profiles"])
                for arn, reading in (r.get("readings") or {}).items():
                    k = slot_key(email, arn)
                    data["readings"][k] = dict(reading, seen_at=now)
                    usage_history.record(self.root or ROOT, k, reading, now)
                    daily.record(self.root or ROOT, email, arn, reading, now=now)
                    data["errors"].pop(k, None)
                for arn, error in (r.get("errors") or {}).items():
                    if isinstance(error, dict):
                        text, kind = error.get("text", ""), error.get("kind", "")
                    else:
                        text, kind = error, getattr(error, "kind", "")
                    data["errors"][slot_key(email, arn)] = {
                        "at": now, "text": str(text)[:200],
                        "kind": str(kind or "")[:40]}
            data["pool_refreshed"] = now
            alerts = self._alerts(data)
            try:
                alerts.extend(self._login_expired_alerts(data, now, current_email))
            except Exception:
                pass
            save(data, self.root)
        self._notify_alerts(alerts)
        self.write_state()
        return data

    def _login_expired_alerts(self, data, now, current_email):
        """登录过期的账号一天提一次：只看池子里的账号，文字里只有备份名。"""
        expired = expired_login_emails(data["errors"])
        if not expired:
            return []
        names = {}
        for s in self.pool(data):
            names.setdefault(s["email"].lower(), s["name"])
        day = datetime.date.fromtimestamp(now).isoformat()
        found = []
        for email in sorted(expired):
            name = names.get(email)
            if not name:
                continue
            if not first_today(data, "login", email, day):
                continue
            if email == (current_email or ""):
                text = i18n.t("pool_state.login_expired_current", name=name)
            else:
                text = i18n.t("pool_state.login_expired_backup", name=name)
            self._log(data, i18n.t("alert.prefix") + text)
            found.append({"key": f"login|{email}|{day}", "text": text})
        return found

    # ---------- 额度提醒 ----------
    def _alerts(self, data, threshold=None):
        """每一格该不该提醒：只返回这次新冒出来的（同时记进最近记录）。出错就不提醒，不影响记读数。

        threshold 是切换线，None 时用默认值（95）。"""
        try:
            if threshold is None:
                threshold = settings.load(self.root)["threshold"]
            found = []
            for s in self.pool(data):
                k = slot_key(s["email"], s["arn"])
                reading = data["readings"].get(k)
                level = alert_level(reading, threshold)
                if not level:
                    continue
                period = reading.get("resets") or ""
                sent = data["alerts"].get(k)
                sent = sent if isinstance(sent, dict) else {}
                entry = {"resets": period, "level": level}
                step = None
                if level == OVER:
                    step = _overage_step(overage_cost(reading))
                    entry["overage_step"] = step
                if sent.get("resets") == period and _RANK.get(sent.get("level"), 0) >= _RANK[level]:
                    prior = sent.get("overage_step")
                    try:
                        prior = float(prior)
                    except (TypeError, ValueError):
                        prior = None
                    if level == OVER and prior is None:
                        # 旧数据没有档位：补齐当次档位，但不补发一条重复通知。
                        data["alerts"][k] = entry
                        continue
                    if not (level == OVER and step > prior):
                        continue
                found.append({"slot": k, "entry": entry,
                              # 同一格同一级只留一条：键里带格子（邮箱 + 区域）和级别。
                              "key": f"{k}|{level}",
                              "text": alert_text(s["name"], s["arn"], level, reading)})
        except Exception:
            return []
        for alert in found:
            data["alerts"][alert["slot"]] = alert["entry"]
            self._log(data, i18n.t("alert.prefix") + alert["text"])
        return found

    def _push(self, key, body):
        """推一条通知；返回 (成功, 原因)。推送本身出错也算失败，不影响提醒。"""
        try:
            ok, why = self.pusher("ShiftKey", body, key, notify_push.APP_URL)
        except Exception:
            return False, i18n.t("pool_state.push_error")
        return bool(ok), str(why or "")

    def _log_push_failures(self, alerts, reasons):
        """推送失败记进最近记录；单独加锁重读，免得盖掉同时发生的别的改动。"""
        windows = getattr(os_select.current(), "PLATFORM", "") == "win32"
        log_key = ("pool_state.push_failed_log_windows" if windows
                   else "pool_state.push_failed_log")
        with self.lock:
            data = load(self.root)
            for alert, why in zip(alerts, reasons):
                self._log(data, i18n.t(
                    log_key,
                    why=why or i18n.t("pool_state.push_failed_unknown"),
                    text=alert["text"][:100]))
            save(data, self.root)

    def _notify_alerts(self, alerts):
        """每条提醒先推送；推不出去的那些合并成一条系统通知，并记进最近记录。

        铃铛全部推完之后，填了飞书地址就每条也发一份到飞书（都在锁外）；
        飞书一条最多等 10 秒，不能让它挡在铃铛前面。"""
        if not alerts:
            return
        failed, reasons = [], []
        for alert in alerts:
            ok, why = self._push(alert["key"], i18n.t("alert.prefix") + alert["text"])
            if not ok:
                failed.append(alert)
                reasons.append(why)
        if failed:
            texts = [alert["text"] for alert in failed]
            if len(texts) == 1:
                self.notifier(i18n.t("alert.prefix") + texts[0])
            else:
                self.notifier(i18n.t("alert.prefix_many", count=len(texts)) + i18n.t("alert.joiner").join(texts))
            self._log_push_failures(failed, reasons)
        for alert in alerts:
            self._feishu(alert["text"])

    def _feishu(self, text):
        """把一条提醒发到飞书群（填了地址才发）。

        文本开头固定带 ShiftKey，机器人设了关键词时可以用它。失败记进最近记录，
        原因里不带地址；飞书发失败不影响铃铛推送。"""
        feishu_cfg = settings.load(self.root).get("feishu") or {}
        webhook = feishu_cfg.get("webhook") or ""
        if not webhook:
            return
        sender = self.feishu_sender or feishu_mod.send
        try:
            ok, why = sender(i18n.t("pool_state.feishu_prefix") + text, webhook,
                             feishu_cfg.get("secret") or None)
        except Exception:
            ok, why = False, i18n.t("pool_state.feishu_send_error")
        if ok:
            return
        with self.lock:
            data = load(self.root)
            self._log(data, i18n.t("pool_state.feishu_failed_log", why=why or i18n.t("pool_state.push_failed_unknown")))
            save(data, self.root)

    def write_state(self):
        """把当前状态写成 state.json（给菜单栏工具读）。出任何错都吞掉，不影响别的。

        调用方在锁外调；里面自己读 pool.json 和设置，拿到的就是最后那次的样子。"""
        try:
            root = self.root or ROOT
            data = load(root)
            state_file.write(root, state_file.build(self.view(), settings.load(root), data,
                                                    store=self.store))
        except Exception:
            pass

    def view(self):
        """给页面看：每一格的额度、下一格和最近的提醒记录。

        切换线、顺序和跳过都来自设置：「下一个」卡按 order/skip 挑，表格顺序不变。"""
        data = load(self.root)
        cfg = settings.load(self.root)
        threshold = cfg["threshold"]
        lines = full_use.lines_of(cfg)
        email, arn = self._current()
        cur = slot_key(email, arn)
        today = self.today() if callable(self.today) else self.today
        history = usage_history.load(self.root or ROOT)
        now = self.clock()
        slots = []
        overage_total = 0.0
        for s in self.pool(data):
            k = slot_key(s["email"], s["arn"])
            r = data["readings"].get(k)
            cost = overage_cost(r)
            overage_total += cost
            line = lines.get(k, threshold)
            slots.append({"name": s["name"], "email": s["email"], "arn": s["arn"],
                          "region": _region(s["arn"]), "current": k == cur,
                          "reading": r, "full": is_full(r, today, line),
                          "level": alert_level(r, threshold), "overage": overage_amount(r),
                          "line": line,
                          "prediction": usage_history.forecast(history, k, r, now, line=line),
                          "overage_cost": round(cost, 2),
                          "error": data["errors"].get(k)})
        nxt = next_slot(ordered_slots(slots, cfg["order"], cfg["skip"]), cur,
                        data["readings"], data["errors"],
                        tried={cur}, today=today, threshold=threshold, lines=lines,
                        pick=cfg.get("pick", "order"), amount=cfg.get("threshold_amount"))
        return {"threshold": threshold, "overage_total": round(overage_total, 2),
                "pool_refreshed": data["pool_refreshed"],
                # switch_at 是「当前格」的线：自动切换要等它到多少才切走
                "next": dict(nxt, switch_at=lines.get(cur, threshold)) if nxt else None,
                "slots": slots, "log": list(reversed(data["log"][-10:]))}


def _region(arn):
    import profile_picker
    import regions
    return regions.kiro_label(profile_picker.region_of(arn)) or ""

