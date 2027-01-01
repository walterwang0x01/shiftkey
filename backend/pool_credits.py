"""账号池里每个账号 × 每个 Kiro 区域的额度。直接调 Kiro 的接口读（kiro_api），不开 kiro-cli。

登录令牌从哪来：
- kiro-cli 现在登着的账号：读 kiro-cli 数据库里那份，它最新。
- 别的账号：读它的备份。
访问令牌一小时就过期。过期了就用刷新令牌换一个新的，只放在内存里用，不写回去。
只有 AWS 真的换了刷新令牌，才把新的写回原处（不写回，那份登录以后就刷新不了）；
写之前核对原处还是读出来的那份，被别人改过就不动。2026-11-26 实测这家公司的刷新令牌不会换。

结果并进账号池状态文件：每格带读取时间，读不到的记下原因。
每 10 分钟刷新一次，页面上也能点「刷新」。读额度不花额度。
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import i18n
import pool_state
import keychain
import kiro_api
import profile_picker

INTERVAL = 600
MARGIN = 300            # 访问令牌还剩不到 5 分钟就当它过期了
TOKEN_KEY = keychain.SERVICE_TOKEN
DEVREG_KEY = keychain.SERVICE_DEVREG


def no_kiro_msg():
    """没开通 Kiro 的说明文字，按后台语言出。"""
    return i18n.t("pool_credits.no_kiro")


NO_KIRO_KIND = "no_kiro"

_TIME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.\d+)?(?:Z|\+00:00)?$")


def parse_time(text):
    """kiro-cli 记的过期时间（例如 2026-11-26T07:05:30.01101Z）-> 秒。认不出返回 None。"""
    m = _TIME_RE.match(text) if isinstance(text, str) else None
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S").replace(
            tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def format_time(seconds):
    return datetime.fromtimestamp(seconds, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _loads(text):
    try:
        obj = json.loads(text or "")
    except ValueError:
        return {}
    return obj if isinstance(obj, dict) else {}


def _digest(text):
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


class ErrorText(str):
    """带 ApiError.kind 的错误文字；按普通字符串使用，不靠中文文案判断类型。"""

    def __new__(cls, text, kind=""):
        obj = super().__new__(cls, text)
        obj.kind = kind
        return obj


class _Creds:
    """一个账号的登录：从哪读的、令牌那一行的原文和解析结果、这一轮换过令牌没有。"""

    def __init__(self, rows, source):
        self.source = source                    # None = kiro-cli 数据库；否则是备份名
        self.raw = rows.get(TOKEN_KEY) or ""
        self.token = _loads(self.raw)
        self.devreg = _loads(rows.get(DEVREG_KEY))
        self.refreshed = False


class PoolCredits:
    def __init__(self, store, pool_state, api=kiro_api, clock=time.time):
        self.store = store
        self.pool_state = pool_state
        self.api = api
        self.clock = clock
        self.lock = threading.Lock()
        self.fresh_lock = threading.Lock()
        self.thread = None
        self._fresh = {}       # 换来的访问令牌：{刷新令牌的哈希: (访问令牌, 过期时间)}，只在内存里

    # ---------- 刷新全部 ----------
    def refresh_all(self):
        """把池子里每个账号的每个区域都读一遍，结果记下来。同一时间只跑一次，在跑就返回 None。

        各账号之间用小线程池并行（默认最多 4 个），每个账号内部保持串行；
        顺序不影响结果，record_pool 按账号并回状态文件。
        """
        if not self.lock.acquire(blocking=False):
            return None
        try:
            now = self.clock()
            with self.fresh_lock:
                self._fresh = {k: v for k, v in self._fresh.items() if v[1] - now > MARGIN}
            known = pool_state.load(self.pool_state.root)["profiles"]
            accounts = self._accounts()
            workers = min(4, max(1, len(accounts)))
            if workers == 1:
                results = [self._one(acc, known.get(acc["email"].lower()) or [])
                           for acc in accounts]
            else:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    results = list(pool.map(
                        lambda acc: self._one(acc, known.get(acc["email"].lower()) or []),
                        accounts))
            return self.pool_state.record_pool(results, self.clock())
        finally:
            self.lock.release()

    def refresh_in_background(self):
        """马上在后台刷新一次。已经在刷了就不再开，返回 False。"""
        if self.lock.locked():
            return False
        threading.Thread(target=self._quiet_refresh, daemon=True).start()
        return True

    def _quiet_refresh(self):
        try:
            self.refresh_all()
        except Exception:
            pass

    # ---------- kiro-cli 现在这一格 ----------
    def read_current(self):
        """kiro-cli 现在这个账号、这个区域的额度。直接问 Kiro 的接口，几秒就好，不开 kiro-cli。

        返回 (ok, 说明, 读数)，读数和账号池的一个样子。"""
        email = self.store.current_for_display().get("email") or ""
        arn = self.store.current_profile()["arn"]
        if not email or not arn:
            return False, i18n.t("pool_credits.not_logged_in"), None
        try:
            creds = _Creds(self.store.login_rows(None), None)
            access = self._access(creds)
            try:
                reading, got = self.api.get_usage(access, arn)
            except kiro_api.ApiError as e:
                # 没过期的访问令牌也可能被提前作废：换一个再试一次
                if e.kind != "auth" or creds.refreshed:
                    raise
                reading, got = self.api.get_usage(self._access(creds, force=True), arn)
        except kiro_api.ApiError as e:
            return False, ErrorText(e.msg, e.kind), None
        except Exception:
            return False, ErrorText(i18n.t("pool_credits.read_failed")), None
        # 回包里带了邮箱，就核对它真是 kiro-cli 现在这个账号的
        if got and got.lower() != email.lower():
            return False, ErrorText(i18n.t("pool_credits.other_account", got=got), "other"), None
        if isinstance(reading, dict) and profile_picker.region_of(arn):
            reading = dict(reading, region=profile_picker.region_of(arn))   # 账号池按「账号 + 区域」记额度
        return True, "", reading

    def start(self, interval=INTERVAL, first_delay=5):
        if self.thread is not None:
            return

        def loop():
            time.sleep(first_delay)
            while True:
                self._quiet_refresh()
                time.sleep(interval)
        self.thread = threading.Thread(target=loop, daemon=True)
        self.thread.start()

    # ---------- 池子里有谁 ----------
    def _accounts(self):
        listing = self.store.list_accounts()
        out = []
        for acc in listing.get("accounts", []):
            if acc.get("duplicate_of") or acc.get("no_region") or not acc.get("email"):
                continue
            live = bool(acc.get("same_login"))
            own = self.store.current_profile()["arn"] if live else ""
            out.append({"name": acc["name"], "email": acc["email"], "live": live,
                        "own": own or self.store.backup_profile(acc["name"])["arn"]})
        # kiro-cli 现在登着、还没备份的账号也读：页面顶部要显示它的额度
        email = listing.get("current_email") or ""
        if email and not any(a["live"] for a in out):
            out.append({"name": "", "email": email, "live": True,
                        "own": self.store.current_profile()["arn"]})
        return out

    # ---------- 一个账号 ----------
    def _one(self, acc, known):
        arns = list(known)
        if acc["own"] and acc["own"] not in arns:
            arns.insert(0, acc["own"])
        out = {"email": acc["email"], "profiles": None, "readings": {}, "errors": {}}
        source = None if acc["live"] else acc["name"]
        try:
            creds = _Creds(self.store.login_rows(source), source)
            self._read_account(out, creds, arns)
        except kiro_api.ApiError as e:
            self._fail(out, list(dict.fromkeys((out["profiles"] or []) + arns)), ErrorText(e.msg, e.kind))
        except Exception:
            self._fail(out, list(dict.fromkeys((out["profiles"] or []) + arns)),
                       ErrorText(i18n.t("pool_credits.read_failed")))
        return out

    @staticmethod
    def _fail(out, arns, error):
        """给没读到的每格记下错误文字与类型；NO_KIRO 这类说明没有具体类型。"""
        for arn in arns:
            if arn not in out["readings"]:
                out["errors"][arn] = error if isinstance(error, ErrorText) else ErrorText(str(error))

    def _read_account(self, out, creds, known):
        access = self._access(creds)
        try:
            arns = self._profiles(access, known)
        except kiro_api.ApiError as e:
            # 没过期的访问令牌也可能被提前作废：换一个再试一次
            if e.kind != "auth" or creds.refreshed:
                raise
            access = self._access(creds, force=True)
            arns = self._profiles(access, known)
        out["profiles"] = arns
        if not arns:
            self._fail(out, known, ErrorText(no_kiro_msg(), NO_KIRO_KIND))
            return
        for arn in arns:
            try:
                reading, email = self.api.get_usage(access, arn)
            except kiro_api.ApiError as e:
                if e.kind != "auth" or creds.refreshed:
                    out["errors"][arn] = ErrorText(e.msg, e.kind)
                    continue
                access = self._access(creds, force=True)
                try:
                    reading, email = self.api.get_usage(access, arn)
                except kiro_api.ApiError as e2:
                    out["errors"][arn] = ErrorText(e2.msg, e2.kind)
                    continue
            # 回包里带了邮箱，就核对它真是这个账号的，对不上就不记
            if email and email.lower() != out["email"].lower():
                out["errors"][arn] = ErrorText(
                    i18n.t("pool_credits.other_account_kept", email=email), "other")
                continue
            out["readings"][arn] = reading

    def _profiles(self, access, known):
        """这个账号在各区域的 Kiro 配置。有区域没列出来，就先留着上次知道的那个区域的。"""
        found, failed, last = [], [], None
        for region in self.api.REGIONS:
            try:
                items = self.api.list_profiles(access, region)
            except kiro_api.ApiError as e:
                if e.kind == "auth":
                    raise
                failed.append(region)
                last = e
                continue
            found += [it["arn"] for it in items if it["arn"] not in found]
        if last is not None and len(failed) == len(self.api.REGIONS):
            raise last
        keep = [a for a in known if profile_picker.region_of(a) in failed and a not in found]
        return found + keep

    # ---------- 访问令牌 ----------
    def _access(self, creds, force=False):
        tok = creds.token
        if not tok.get("access_token") and not tok.get("refresh_token"):
            raise kiro_api.ApiError("auth", i18n.t("pool_credits.no_token", next=kiro_api.relogin_msg()))
        now = self.clock()
        key = _digest(tok.get("refresh_token"))
        if not force:
            expires = parse_time(tok.get("expires_at"))
            if tok.get("access_token") and expires and expires - now > MARGIN:
                return tok["access_token"]
            with self.fresh_lock:
                hit = self._fresh.get(key)
            if hit and hit[1] - now > MARGIN:
                return hit[0]
        got = self.api.refresh(tok.get("region") or creds.devreg.get("region"),
                               creds.devreg.get("client_id"), creds.devreg.get("client_secret"),
                               tok.get("refresh_token"))
        creds.refreshed = True
        with self.fresh_lock:
            self._fresh[key] = (got["access_token"], now + got["expires_in"])
        self._save_refreshed(creds, got, now)
        return got["access_token"]

    def _save_refreshed(self, creds, got, now):
        """续期成功就写回原处（备份或 kiro-cli 库）：访问令牌和过期时间总是更新，
        AWS 换了刷新令牌时也一起更新；原处没被别人改过（CAS）才写。返回写没写成。"""
        tok = dict(creds.token)
        tok["access_token"] = got["access_token"]
        tok["expires_at"] = format_time(now + got["expires_in"])
        if got.get("refresh_token"):
            tok["refresh_token"] = got["refresh_token"]
        text = json.dumps(tok, ensure_ascii=False, separators=(",", ":"))
        try:
            saved = self.store.replace_login_row(creds.source, TOKEN_KEY, creds.raw, text)
        except OSError:
            saved = False
        if saved:
            creds.raw, creds.token = text, tok
            with self.fresh_lock:
                self._fresh[_digest(tok.get("refresh_token"))] = (
                    got["access_token"], now + got["expires_in"])
        return saved
