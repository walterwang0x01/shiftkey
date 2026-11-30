"""额度快用完时，自动把 kiro-cli 换到池子里下一个还有额度的「账号 + 区域」。

只改 kiro-cli 的登录，Kiro Crew 自己保管的那份登录不碰。Crew 跟着 kiro-cli 用同一个
登录时，Crew 也会换过去，所以 Crew 有任务在跑时也不切。

池子：每个已保存的账号 × 它能用的每个 Kiro 区域算一格，按账号列表的顺序排。
每格的额度各算各的，存在 ~/.kiro-switch/autoswitch.json（只有数字，没有令牌）。

规则：
1. 开关默认关。开着时每 10 分钟读一次当前那格的额度。
2. 用到 95% 才切。终端里开着 kiro-cli 聊天、或 Kiro Crew 有任务在跑时不切，等空下来。
   读不到 Crew 的运行状态也不切。真要切之前再看一次，免得刚好有任务开始跑。
3. 切到下一格后再读一次额度，确认它真的还有，没有就接着往下找。
4. 上次看到已满、还没到重置日期的格子跳过。每一格的读数由账号池（pool_credits）
   每 10 分钟直接从 Kiro 的接口读一遍，不用切过去。
5. 全都满了就不切，记下来并弹系统通知。
6. 额度提醒：任何一格用到 95%、用完、或开始超额时弹一次系统通知，开关关着也提醒。
   每格每个额度周期（以重置日期为准）每一级只提醒一次，升级了（例如从 95% 到超额）再提醒。
"""
from __future__ import annotations

import datetime
import json
import math
import os
import subprocess
import tempfile
import threading
import time

import notify_push
import usage_history

THRESHOLD = 95.0
INTERVAL = 600
LOG_KEEP = 50
OVERAGE_PRICE = 0.04
OVERAGE_ALERT_STEP = 10.0

ROOT = os.path.expanduser("~/.kiro-switch")


def _path(root=None):
    return os.path.join(root or ROOT, "autoswitch.json")


def _blank():
    return {"enabled": False, "threshold": THRESHOLD, "readings": {}, "profiles": {},
            "errors": {}, "alerts": {}, "log": [], "last_check": 0, "pool_refreshed": 0,
            "status": "", "detail": ""}


def load(root=None):
    try:
        with open(_path(root), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return _blank()
    if not isinstance(data, dict):
        return _blank()
    out = _blank()
    for key, kind in (("enabled", bool), ("readings", dict), ("profiles", dict), ("errors", dict),
                      ("alerts", dict), ("log", list), ("status", str), ("detail", str)):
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
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    data["log"] = data.get("log", [])[-LOG_KEEP:]
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".autoswitch-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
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


def is_full(reading, today=None, threshold=THRESHOLD):
    """上次看到的读数说这格满了，而且还没到重置日期。"""
    if not isinstance(reading, dict):
        return False
    try:
        pct = float(reading.get("percentage"))
    except (TypeError, ValueError):
        return False
    if pct < threshold:
        return False
    resets = reading.get("resets") or ""
    today = today or datetime.date.today().isoformat()
    return not (resets and today >= resets)


def next_slot(slots, current, readings, errors=None, tried=None, today=None):
    """从当前格之后按池子顺序找下一格，环绕后跳过已试过、已满和登录过期的格。"""
    keys = [slot_key(s["email"], s["arn"]) for s in slots]
    at = keys.index(current) if current in keys else -1
    tried = tried or set()
    expired = expired_login_emails(errors)
    for i in range(1, len(slots) + 1):
        slot = slots[(at + i) % len(slots)] if slots else None
        key = slot_key(slot["email"], slot["arn"]) if slot else ""
        if not slot or key in tried or slot["email"].lower() in expired:
            continue
        if is_full((readings or {}).get(key), today):
            continue
        return slot
    return None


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
    where = f"「{name}」{_region(arn)} "
    if level == OVER:
        over = overage_amount(reading)
        cost = overage_cost(reading)
        return (f"{where}开始超额：已超出 {_fmt(over)}，超额约 ${cost:.2f}"
                "（估算，以账单为准），超出的部分要另外付钱")
    if level == FULL:
        tail = "，超额没开，用满就停" if reading.get("overage") == "disabled" else ""
        return f"{where}额度用完了（{_fmt(reading['used'])} / {_fmt(reading['limit'])}）{tail}"
    return f"{where}已用 {reading['percentage']}%（{_fmt(reading['used'])} / {_fmt(reading['limit'])}）"


def terminal_chat_running(ps_output=None):
    """终端里有没有 kiro-cli 聊天在跑（`kiro-cli`、`kiro-cli chat`、`kiro-cli --tui` 这类）。

    Kiro Crew 自己起的 `kiro-cli acp` 不算。读不到进程表就当有，不切。
    """
    if ps_output is None:
        try:
            ps_output = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True,
                                       text=True, timeout=10).stdout
        except Exception:
            return True
        if not ps_output:
            return True
    for line in ps_output.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        if os.path.basename(parts[1]) not in ("kiro-cli", "kiro-cli-chat"):
            continue
        args = parts[2:]
        if not args or args[0] == "chat" or args[0].startswith("-"):
            return True
    return False


def notify(text):
    """尽量弹一条系统通知，弹不出来就算了。"""
    try:
        subprocess.run(["osascript", "-e", "on run argv", "-e",
                        'display notification (item 1 of argv) with title "KiroFather"',
                        "-e", "end run", text], capture_output=True, timeout=10)
    except Exception:
        pass


TERMINAL_BUSY = "终端里开着 kiro-cli，等它关掉再切"
CHECK_IN_PROGRESS = "自动切换正在检查，请稍等再切"


def terminal_busy():
    """只看终端。返回不能切的原因，能切就返回空串。"""
    return TERMINAL_BUSY if terminal_chat_running() else ""


class AutoSwitch:
    def __init__(self, store, cli_path, picker, usage_reader, busy=None, root=None,
                 clock=time.time, today=None, notifier=None, pusher=None, on_switched=None):
        self.store = store
        self.cli_path = cli_path
        self.picker = picker
        self.usage_reader = usage_reader      # () -> (ok, 说明, 读数)
        self.busy = busy or terminal_busy     # () -> 不能切的原因，空串 = 能切
        self.root = root
        self.clock = clock
        self.today = today
        # 用到时才取模块里的 notify：默认参数在函数定义时就把函数绑死了，
        # 测试替换 auto_switch.notify 就挡不住真的 osascript。
        self.notifier = notifier if notifier is not None else notify
        # 同上：默认的推送函数也在构造时再取，测试才好整条换掉。
        self.pusher = pusher if pusher is not None else notify_push.push
        self.on_switched = on_switched
        self.lock = threading.Lock()
        self.thread = None

    # ---------- 状态 ----------
    def _set(self, data, status, detail=""):
        data["status"] = status
        data["detail"] = detail
        data["last_check"] = int(self.clock())

    def _log(self, data, text):
        data["log"].append({"at": int(self.clock()), "text": text})

    def _why_busy(self):
        """现在不能切的原因，能切就是空串。检查本身出错也当不能切。"""
        try:
            got = self.busy()
        except Exception:
            return "读不到运行状态，先不切"
        if not got:
            return ""
        return got if isinstance(got, str) else "有任务在运行，等它跑完再切"

    def _current(self):
        who = self.store.current_for_display()
        return (who.get("email") or ""), self.store.current_profile()["arn"]

    def _read(self, data, email, arn):
        ok, why, reading = self.usage_reader()
        if not ok or not reading:
            text = why or "读不到额度"
            data["errors"][slot_key(email, arn)] = {
                "at": int(self.clock()), "text": str(text)[:200],
                "kind": str(getattr(text, "kind", "") or "")[:40]}
            return None, text
        reading = dict(reading)
        reading["seen_at"] = int(self.clock())
        key = slot_key(email, arn)
        data["readings"][key] = reading
        usage_history.record(self.root or ROOT, key, reading, reading["seen_at"])
        data["errors"].pop(key, None)
        return reading, ""

    def _cache_profiles(self, data, email):
        ok, _, items = self.picker.list_profiles(self.cli_path)
        if ok and items:
            data["profiles"][email.lower()] = [it["arn"] for it in items if it.get("arn")]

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
        """切到这一格。返回 (ok, 说明)。换没换成以 kiro-cli 数据库为准。"""
        email, arn = self._current()
        if email.lower() != slot["email"].lower():
            ok, msg = self.store.use_account(slot["name"])
            if not ok:
                return False, msg
        if self.store.current_profile()["arn"] != slot["arn"]:
            ok, msg = self.picker.select_profile(self.cli_path, slot["arn"])
            if not ok and self.store.current_profile()["arn"] != slot["arn"]:
                return False, msg or "区域没换成"
        email, arn = self._current()
        if email.lower() != slot["email"].lower() or arn != slot["arn"]:
            return False, "kiro-cli 没换成功"
        # 备份跟着记下现在的区域，以后切回这个账号还是它
        self.store.update_backup(slot["name"])
        return True, ""

    def use_slot(self, name, arn):
        """手动一步切到指定账号和区域；自动检查持锁时立即拒绝，不排队等待。"""
        if not self.lock.acquire(blocking=False):
            return False, CHECK_IN_PROGRESS
        try:
            slot = next((s for s in self.pool()
                         if s["name"] == name and s["arn"] == arn), None)
            if slot is None:
                return False, "这一格不在账号池里"
            email, current_arn = self._current()
            if email.lower() == slot["email"].lower() and current_arn == slot["arn"]:
                return True, "已经是这一格了"
            ok, msg = self._apply(slot)
            if not ok:
                return False, msg or "没有切成功"
            return True, f"已切到「{slot['name']}」{_region(slot['arn'])}"
        finally:
            self.lock.release()

    # ---------- 检查一次 ----------
    def check_once(self, force=False):
        """读一次额度，需要的话切换。返回检查完的状态。同一时间只跑一个。"""
        alerts, notices = [], []
        if not self.lock.acquire(blocking=False):
            return load(self.root)
        try:
            data = load(self.root)
            if not data["enabled"] and not force:
                return data
            self._check(data, notices)
            alerts = self._alerts(data)
            save(data, self.root)
            return data
        finally:
            self.lock.release()
            self._notify_notices(notices)
            self._notify_alerts(alerts)

    def _check(self, data, notices):
        email, arn = self._current()
        if not email or not arn:
            return self._set(data, "error", "kiro-cli 现在没有登录，或者没选 Kiro 区域")
        reading, why = self._read(data, email, arn)
        if reading is None:
            return self._set(data, "error", why)
        if reading["percentage"] < THRESHOLD:
            return self._set(data, "ok", f"已用 {reading['percentage']}%，不用切")
        if not data["enabled"]:
            return self._set(data, "off", f"已用 {reading['percentage']}%，自动切换没打开，没有切")
        why = self._why_busy()
        if why:
            return self._set(data, "waiting", "额度快用完了，但" + why)

        start = slot_key(email, arn)
        self._cache_profiles(data, email)
        tried = {start}
        today = self.today() if callable(self.today) else self.today
        while True:
            slots = self.pool(data)
            cur = slot_key(*self._current())
            nxt = next_slot(slots, cur, data["readings"], data["errors"],
                            tried=tried, today=today)
            if nxt is None:
                text = "所有账号和区域的额度都快用完了，没有可切的"
                self._log(data, text)
                notices.append({"key": "all-full", "text": text})
                return self._set(data, "all_full", text)
            k = slot_key(nxt["email"], nxt["arn"])
            tried.add(k)
            # 列区域要开 kiro-cli，几秒钟里可能有任务开始跑：真要切之前再看一次
            why = self._why_busy()
            if why:
                return self._set(data, "waiting", "额度快用完了，但" + why)
            ok, msg = self._apply(nxt)
            if not ok:
                self._log(data, f"切到「{nxt['name']}」没成功：{msg}")
                continue
            self._cache_profiles(data, nxt["email"])
            got, why = self._read(data, nxt["email"], nxt["arn"])
            if got is None:
                self._log(data, f"切到「{nxt['name']}」后读不到额度：{why}")
                return self._set(data, "error", f"已切到「{nxt['name']}」，但读不到额度：{why}")
            if got["percentage"] < THRESHOLD:
                text = f"「{nxt['name']}」{_region(nxt['arn'])}，已用 {got['percentage']}%"
                self._log(data, "已切换到" + text)
                notices.append({"key": "switched", "text": "额度快用完了，已切换到" + text})
                if self.on_switched:
                    self.on_switched()
                return self._set(data, "switched", "已切换到" + text)
            self._log(data, f"「{nxt['name']}」{_region(nxt['arn'])}也快满了（{got['percentage']}%），接着找")

    # ---------- 后台定时 ----------
    def start(self, interval=INTERVAL):
        if self.thread is not None:
            return
        def loop():
            while True:
                time.sleep(interval)
                try:
                    self.check_once()
                except Exception:
                    pass
        self.thread = threading.Thread(target=loop, daemon=True)
        self.thread.start()

    def set_enabled(self, on):
        with self.lock:
            data = load(self.root)
            data["enabled"] = bool(on)
            self._log(data, "打开了自动切换" if on else "关掉了自动切换")
            if not on:
                data["status"], data["detail"] = "", ""
            save(data, self.root)
            return data

    def record_pool(self, results, now=None):
        """把账号池刷新的结果并进来：每格的读数、这次没读到的原因、每个账号能用的区域。

        results 是 [{"email", "profiles"（None = 这次没列出来，留着上次的）, "readings", "errors"}]，
        readings / errors 都按 ARN 分。读到了就去掉那格以前的错误；没读到只记原因，旧读数留着。
        """
        now = int(self.clock() if now is None else now)
        with self.lock:
            data = load(self.root)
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
            save(data, self.root)
        self._notify_alerts(alerts)
        return data

    # ---------- 额度提醒 ----------
    def _alerts(self, data):
        """每一格该不该提醒：只返回这次新冒出来的（同时记进最近记录）。出错就不提醒，不影响记读数。"""
        try:
            found = []
            for s in self.pool(data):
                k = slot_key(s["email"], s["arn"])
                reading = data["readings"].get(k)
                level = alert_level(reading)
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
            self._log(data, "额度提醒：" + alert["text"])
        return found

    def _push(self, key, body):
        """推一条通知；返回 (成功, 原因)。推送本身出错也算失败，不影响提醒。"""
        try:
            ok, why = self.pusher("KiroFather", body, key, notify_push.APP_URL)
        except Exception:
            return False, "推送出错"
        return bool(ok), str(why or "")

    def _notify_notices(self, notices):
        """锁外推「全满」「已切换」提醒；推不出去再退回 osascript 并记进最近记录。"""
        for notice in notices:
            ok, why = self._push(notice["key"], notice["text"])
            if ok:
                continue
            self.notifier(notice["text"])
            self._log_push_failures([notice], [why])

    def _log_push_failures(self, alerts, reasons):
        """推送失败记进最近记录；单独加锁重读，免得盖掉同时发生的别的改动。"""
        with self.lock:
            data = load(self.root)
            for alert, why in zip(alerts, reasons):
                self._log(data, f"Kiro Crew 通知没推出去（{why or '未知原因'}），改用 osascript："
                                + alert["text"][:100])
            save(data, self.root)

    def _notify_alerts(self, alerts):
        """每条提醒先推送；推不出去的那些合并成一条 osascript，并记进最近记录。"""
        if not alerts:
            return
        failed, reasons = [], []
        for alert in alerts:
            ok, why = self._push(alert["key"], "额度提醒：" + alert["text"])
            if not ok:
                failed.append(alert)
                reasons.append(why)
        if not failed:
            return
        texts = [alert["text"] for alert in failed]
        if len(texts) == 1:
            self.notifier("额度提醒：" + texts[0])
        else:
            self.notifier(f"额度提醒（{len(texts)} 条）：" + "；".join(texts))
        self._log_push_failures(failed, reasons)

    def view(self):
        """给页面看：开关、上次检查、每一格的额度、最近的记录。"""
        data = load(self.root)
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
            slots.append({"name": s["name"], "email": s["email"], "arn": s["arn"],
                          "region": _region(s["arn"]), "current": k == cur,
                          "reading": r, "full": is_full(r, today),
                          "level": alert_level(r), "overage": overage_amount(r),
                          "prediction": usage_history.forecast(history, k, r, now),
                          "overage_cost": round(cost, 2),
                          "error": data["errors"].get(k)})
        nxt = next_slot(slots, cur, data["readings"], data["errors"],
                        tried={cur}, today=today)
        return {"enabled": data["enabled"], "threshold": THRESHOLD, "interval": INTERVAL,
                "overage_total": round(overage_total, 2),
                "status": data["status"], "detail": data["detail"],
                "last_check": data["last_check"], "checking": self.lock.locked(),
                "pool_refreshed": data["pool_refreshed"], "next": dict(nxt) if nxt else None,
                "slots": slots, "log": list(reversed(data["log"][-10:]))}


def _region(arn):
    import profile_picker
    import regions
    return regions.kiro_label(profile_picker.region_of(arn)) or ""

