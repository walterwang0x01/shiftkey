"""额度快用完时，自动把 kiro-cli 换到池子里下一个还有额度的「账号 + 区域」。

只改 kiro-cli 的登录，Kiro Crew 自己保管的那份登录不碰。Crew 跟着 kiro-cli 用同一个
登录时，Crew 也会换过去，所以 Crew 有任务在跑时也不切。

开关存在 ~/.shiftkey/settings.json 的 auto_switch（默认关）。上次检查的状态
（status / detail / last_check）并进账号池状态文件 ~/.shiftkey/pool.json。

规则：
1. 开着时每 10 分钟读一次当前那格的额度（用 pool_credits 的 read_current）。
2. 到了切换线才切。终端里开着 kiro-cli 聊天、Kiro Crew 有任务在跑、读不到 Crew 的
   运行状态时不切，等空下来。真要切之前再看一次，免得刚好有任务开始跑。终端里有
   没有人聊天，用 process_check 的 pgrep 看：看不到进程表也当不能切，但说法如实写
   「看不到正在跑的程序」。
3. 挑下一格用 pool_state 的 next_slot：跳过试过的、满了的、没开通 Kiro 的和登录
   过期的格。切完再读一次额度，新的这格也过了切换线就接着往下找。
4. 全都满了就不切，记下来并提醒一次。读不到额度就不切，在页面上写原因。
5. 「已切换」和「全都快满了」两种提醒先推到 Kiro Crew 的铃铛，推不出去再弹系统
   通知；推送在放开锁以后才发。
"""
from __future__ import annotations

import threading
import time

import i18n
import notify_push
import pool_state
import process_check
import settings
import usage_history

INTERVAL = 600

# 不能切的种类：终端里开着 kiro-cli 聊天、看不到正在跑的程序、Kiro Crew 在忙或读不到
BLOCK_TERMINAL = "terminal"
BLOCK_UNSEEN = "unseen"
BLOCK_CREW = "crew"


class Blocked(str):
    """不能切的原因。文字给人看，kind 给程序分种类——判断只看 kind，不拿文字比。"""

    def __new__(cls, kind, text):
        obj = super().__new__(cls, text)
        obj.kind = kind
        return obj


def terminal_busy_msg():
    """终端忙的原因，按后台语言出。"""
    return i18n.t("auto_switch.terminal_busy")


def check_in_progress_msg():
    """自动切换正在检查的提示，按后台语言出。"""
    return i18n.t("auto_switch.check_in_progress")


def terminal_state():
    """看一次终端：返回 (种类, 说明)；能切就是 ("", "")。

    用 process_check 的 pgrep：看不到进程表时如实说看不到，不当成「有人在用」。
    """
    result = process_check.scan()
    running = process_check.chat_running(result)
    if running is None:
        return BLOCK_UNSEEN, i18n.t("auto_switch.processes_unseen",
                                    why=process_check.why(result))
    if running:
        return BLOCK_TERMINAL, terminal_busy_msg()
    return "", ""


def terminal_busy():
    """只看终端。返回不能切的原因（带种类），能切就返回空串。"""
    kind, text = terminal_state()
    return Blocked(kind, text) if text else ""


def _idle_crew():
    """没接 Crew 检查时的默认值：不拦（生产环境 server 一定传真的检查）。"""
    return ""


class AutoSwitch:
    """自动检查和切换。持有 PoolState，和手动切换、额度刷新共用同一把锁。

    terminal / crew 是两个「能不能切」的检查：返回不能切的原因，空串 = 能切。
    终端里开着 kiro-cli 聊天谁来了都不切；Crew 在忙时 busy_override 开着也切。
    """

    def __init__(self, state, usage_reader, terminal=None, crew=None, clock=time.time,
                 today=None, notifier=None, pusher=None, on_switched=None,
                 idle_sleep=time.sleep):
        self.state = state                  # pool_state.PoolState：切格子用它，锁也用它
        self.lock = state.lock
        self.root = state.root
        self.usage_reader = usage_reader    # () -> (ok, 说明, 读数)
        self.terminal = terminal or terminal_busy
        self.crew = crew if crew is not None else _idle_crew
        self.clock = clock
        self.today = today
        self.idle_sleep = idle_sleep        # 等空下来的 60 秒轮询用，测试换假时钟
        # 用到时才取 pool_state.notify：构造时就绑死的话，测试替换模块属性就挡不住。
        self.notifier = notifier
        self.pusher = pusher if pusher is not None else notify_push.push
        self.on_switched = on_switched
        self.thread = None
        self._wait_lock = threading.Lock()
        self.waiting = False
        self._waiting_slot = None       # 进入等待时的当前格（邮箱|ARN）

    # ---------- 状态 ----------
    def _set(self, data, status, detail=""):
        data["status"] = status
        data["detail"] = detail
        data["last_check"] = int(self.clock())

    def _why_terminal(self):
        """终端能不能切：返回 (种类, 说明)；能切就是 ("", "")。检查本身出错算看不到。"""
        try:
            got = self.terminal()
        except Exception:
            return BLOCK_UNSEEN, i18n.t("auto_switch.processes_unseen",
                                        why=i18n.t("process_check.failed"))
        if not got:
            return "", ""
        kind = getattr(got, "kind", BLOCK_TERMINAL)
        text = got if isinstance(got, str) else i18n.t("auto_switch.terminal_busy_generic")
        return kind, text

    def _why_crew(self):
        """Kiro Crew 能不能切：返回 (种类, 说明)；能切就是 ("", "")。出错也当忙。"""
        try:
            got = self.crew()
        except Exception:
            return BLOCK_CREW, i18n.t("auto_switch.crew_check_failed")
        if not got:
            return "", ""
        return BLOCK_CREW, (got if isinstance(got, str)
                            else i18n.t("auto_switch.crew_busy_generic"))

    def _blocks(self, cfg):
        """现在不能切的全部原因，按终端、Kiro Crew 的顺序；空列表 = 能切。

        终端里开着 kiro-cli 聊天谁来了都不切——那里可能有人在打字。Crew 在忙或读不到
        Crew 的运行状态时，busy_override 开着（实验）也切。"""
        out = []
        kind, text = self._why_terminal()
        if text:
            out.append(Blocked(kind, text))
        kind, text = self._why_crew()
        if text and not cfg.get("busy_override"):
            out.append(Blocked(kind, text))
        return out

    def _busy_reason(self, cfg):
        """现在不能切的第一个原因，空串 = 能切。等待的说明用它。"""
        blocks = self._blocks(cfg)
        return blocks[0] if blocks else ""

    def _read(self, data, email, arn):
        """读一次当前格的额度，并进状态。读不到就记下错误，返回 (None, 原因)。"""
        ok, why, reading = self.usage_reader()
        if not ok or not reading:
            text = why or i18n.t("auto_switch.read_failed")
            data["errors"][pool_state.slot_key(email, arn)] = {
                "at": int(self.clock()), "text": str(text)[:200],
                "kind": str(getattr(text, "kind", "") or "")[:40]}
            return None, text
        reading = dict(reading)
        reading["seen_at"] = int(self.clock())
        key = pool_state.slot_key(email, arn)
        data["readings"][key] = reading
        usage_history.record(self.root or pool_state.ROOT, key, reading, reading["seen_at"])
        data["errors"].pop(key, None)
        return reading, ""

    def _cache_profiles(self, data, email):
        """把这一账号能用的区域记进状态，免得下次重新列。"""
        ok, _, items = self.state.picker.list_profiles(self.state.cli_path)
        if ok and items:
            data["profiles"][email.lower()] = [it["arn"] for it in items if it.get("arn")]

    def status_view(self):
        """GET /api/pool 里自动切换的那几项：开关、上次检查、是否正在查。"""
        data = pool_state.load(self.root)
        return {"enabled": settings.load(self.root)["auto_switch"],
                "status": data["status"], "detail": data["detail"],
                "last_check": data["last_check"], "checking": self.lock.locked(),
                "interval": INTERVAL}

    # ---------- 检查一次 ----------
    def check_once(self, force=False):
        """读一次额度，需要的话切换。返回检查完的状态。同一时间只跑一个。

        开关关着时什么都不切；force=True（手动「现在检查一次」）也只读额度。
        """
        alerts, notices = [], []
        if not self.lock.acquire(blocking=False):
            return pool_state.load(self.root)
        try:
            cfg = settings.load(self.root)
            enabled = cfg["auto_switch"]
            if not enabled and not force:
                return pool_state.load(self.root)
            data = pool_state.load(self.root)
            self._check(data, notices, enabled, cfg)
            alerts = self.state._alerts(data, cfg["threshold"])
            pool_state.save(data, self.root)
            return data
        finally:
            self.lock.release()
            self._notify_notices(notices)
            self.state._notify_alerts(alerts)

    def _check(self, data, notices, enabled, cfg=None):
        cfg = cfg or settings.load(self.root)
        threshold = cfg["threshold"]
        email, arn = self.state._current()
        if not email or not arn:
            return self._set(data, "error", i18n.t("pool_credits.not_logged_in"))
        reading, why = self._read(data, email, arn)
        if reading is None:
            return self._set(data, "error", why)
        if reading["percentage"] < threshold:
            return self._set(data, "ok", i18n.t("auto_switch.no_switch_needed", pct=reading["percentage"]))
        if not enabled:
            return self._set(data, "off",
                             i18n.t("auto_switch.off_not_switching", pct=reading["percentage"]))
        why = self._busy_reason(cfg)
        if why:
            self._mark_waiting_slot(email, arn)
            self._start_wait()
            return self._set(data, "waiting", i18n.t("auto_switch.waiting_prefix") + why)
        return self._switch_next(data, notices, cfg, threshold)

    def _mark_waiting_slot(self, email, arn):
        """记下进入等待时的当前格。轮询只切这一格；用户手动换过格就不切。"""
        self._waiting_slot = pool_state.slot_key(email, arn)

    def _switch_next(self, data, notices, cfg, threshold):
        """从当前格往后挑下一格并切过去；新的这格也到线就接着往下找。"""
        email, arn = self.state._current()
        start = pool_state.slot_key(email, arn)
        self._cache_profiles(data, email)
        tried = {start}
        today = self.today() if callable(self.today) else self.today
        while True:
            slots = pool_state.ordered_slots(self.state.pool(data),
                                             cfg["order"], cfg["skip"])
            cur = pool_state.slot_key(*self.state._current())
            nxt = pool_state.next_slot(slots, cur, data["readings"], data["errors"],
                                       tried=tried, today=today, threshold=threshold)
            if nxt is None:
                text = i18n.t("auto_switch.all_full")
                self.state._log(data, text)
                notices.append({"key": "all-full", "text": text})
                return self._set(data, "all_full", text)
            k = pool_state.slot_key(nxt["email"], nxt["arn"])
            tried.add(k)
            # 列区域要开 kiro-cli，几秒钟里可能有任务开始跑：真要切之前再看一次
            why = self._busy_reason(cfg)
            if why:
                # 记进入等待这一刻的当前格（可能已不是起点格）
                self._mark_waiting_slot(*self.state._current())
                self._start_wait()
                return self._set(data, "waiting", i18n.t("auto_switch.waiting_prefix") + why)
            ok, msg = self.state._apply(nxt)
            if not ok:
                self.state._log(data, i18n.t("auto_switch.switch_failed_log", name=nxt["name"], msg=msg))
                continue
            self._cache_profiles(data, nxt["email"])
            got, why = self._read(data, nxt["email"], nxt["arn"])
            if got is None:
                self.state._log(data, i18n.t("auto_switch.switch_read_failed_log", name=nxt["name"], why=why))
                return self._set(data, "error",
                                 i18n.t("auto_switch.switched_read_failed", name=nxt["name"], why=why))
            if got["percentage"] < threshold:
                text = i18n.t("auto_switch.switched_detail", name=nxt["name"], region=pool_state._region(nxt["arn"]), pct=got["percentage"])
                self.state._log(data, i18n.t("auto_switch.switched_prefix") + text)
                notices.append({"key": "switched", "text": i18n.t("auto_switch.switched_notice_prefix") + text})
                if self.on_switched:
                    self.on_switched()
                return self._set(data, "switched", i18n.t("auto_switch.switched_prefix") + text)
            self.state._log(data, i18n.t("auto_switch.next_still_full_1", name=nxt["name"],
                                  region=pool_state._region(nxt["arn"]))
                      + i18n.t("auto_switch.next_still_full_2", pct=got["percentage"]))

    # ---------- 等空下来 ----------
    def _start_wait(self):
        """到线但在忙：起一个每 60 秒的轮询，一空就切。

        只问本机的 Kiro Crew 和进程表，不重新读 Kiro 的额度（额度还是每 10 分钟
        读一次）。已经在等就不再起。"""
        with self._wait_lock:
            if self.waiting:
                return
            self.waiting = True

        def loop():
            try:
                while True:
                    self.idle_sleep(60)
                    cfg = settings.load(self.root)
                    if not cfg["auto_switch"]:
                        return
                    data = pool_state.load(self.root)
                    if data["status"] != "waiting":
                        return          # 别的检查已经切走了或出了错
                    if self._busy_reason(cfg):
                        continue
                    if not self.lock.acquire(blocking=False):
                        continue        # 别处在切换，下一轮再看
                    alerts, notices = [], []
                    try:
                        data = pool_state.load(self.root)
                        if data["status"] != "waiting":
                            return
                        # 等待期间用户可能手动换了格、月初重置了额度、或调高了切换线。
                        # 只用 pool.json 里已有的读数判断，不重新读额度。
                        email, arn = self.state._current()
                        cur = pool_state.slot_key(email, arn) if email else ""
                        if cur != self._waiting_slot:
                            self._set(data, "ok", i18n.t("auto_switch.slot_changed"))
                            pool_state.save(data, self.root)
                            return
                        reading = data["readings"].get(cur)
                        if isinstance(reading, dict):
                            try:
                                pct = float(reading.get("percentage"))
                            except (TypeError, ValueError):
                                pct = None
                            if pct is not None and pct < cfg["threshold"]:
                                self._set(data, "ok", i18n.t("auto_switch.no_switch_needed", pct=reading["percentage"]))
                                pool_state.save(data, self.root)
                                return
                        self._switch_next(data, notices, cfg, cfg["threshold"])
                        alerts = self.state._alerts(data, cfg["threshold"])
                        pool_state.save(data, self.root)
                    finally:
                        self.lock.release()
                        self._notify_notices(notices)
                        self.state._notify_alerts(alerts)
                    return              # 切完（或全满）就收工
            finally:
                self.waiting = False

        threading.Thread(target=loop, daemon=True).start()

    # ---------- 后台定时 ----------
    def start(self, interval=INTERVAL):
        """每 interval 秒查一次。开关关着时 check_once 自己会直接返回。"""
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
        """写开关。关掉时清掉上次检查的状态。返回检查完的状态。"""
        on = bool(on)
        settings.save({"auto_switch": on}, self.root)
        with self.lock:
            data = pool_state.load(self.root)
            self.state._log(data, i18n.t("auto_switch.turned_on") if on else i18n.t("auto_switch.turned_off"))
            if not on:
                data["status"], data["detail"] = "", ""
            pool_state.save(data, self.root)
            return data

    # ---------- 提醒 ----------
    def _push(self, key, body):
        """推一条通知；返回 (成功, 原因)。推送本身出错也算失败，不影响提醒。"""
        try:
            ok, why = self.pusher("ShiftKey", body, key, notify_push.APP_URL)
        except Exception:
            return False, i18n.t("pool_state.push_error")
        return bool(ok), str(why or "")

    def _fallback_notify(self, text):
        """推送失败时的兜底通知。"""
        (self.notifier or pool_state.notify)(text)

    def _notify_notices(self, notices):
        """锁外推「全满」「已切换」提醒；推不出去再退回系统通知并记进最近记录。

        铃铛全部推完之后，填了飞书地址就每条也发一份到飞书；
        飞书一条最多等 10 秒，不能让它挡在铃铛前面。"""
        for notice in notices:
            ok, why = self._push(notice["key"], notice["text"])
            if ok:
                continue
            self._fallback_notify(notice["text"])
            self.state._log_push_failures([notice], [why])
        for notice in notices:
            self.state._feishu(notice["text"])
