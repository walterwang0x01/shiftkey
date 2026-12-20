"""登录新账号，不碰当前账号。

给 kiro-cli 一个单独的 HOME（在 ~/.shiftkey/staging/ 下面），在那里跑
`kiro-cli login --use-device-flow`（带 --identity-provider/--region，不带 --license），
登上并选好 Kiro 区域后，把那里的登录存成备份，再删掉单独目录。实测 kiro-cli 的登录
只存在 kiro-cli 的数据目录里的 data.sqlite3（具体位置由 os_select 选中的系统模块
给出；钥匙串那两条是旧版本留下的），所以换了单独 HOME 就是一个干净的、和当前账号
互不影响的登录环境。
当前账号、正在跑的对话都不受影响，所以不用先做运行检查。

kiro-cli 先存下登录，再去取这个账号能用的 Kiro 区域并选一个；没有终端时它弹不出
选择。所以要等 whoami 里出现 Kiro 配置（ARN）才算登完；它退出了、或迟迟没选，就用
`profile_picker` 在伪终端里接受它的默认项。没选区域的登录绝不存成备份。

同一个账号（同一邮箱 + 同一公司登录地址）不存第二份：美国、欧洲是这个账号的
两个 Kiro 区域，在页面上用「切换区域」换，不用重新登录。
"""
from __future__ import annotations

import itertools
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse

import i18n
import os_select
import private_browser
import profile_picker
import regions
from account_store import login_key, parse_whoami

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
URL_RE = re.compile(r"https?://[^\s<>\"']+")
CODE_RE = re.compile(r"\b[A-Z0-9]{4}-[A-Z0-9]{4}\b")

MAX_RAW_LINES = 20
DEFAULT_TIMEOUT = 600

# 登上了，但 kiro-cli 这么久还没选好 Kiro 区域：停掉它，改用伪终端接受默认项
PROFILE_WAIT = 30

# kiro-cli 转圈时每一帧开头是 ▰▱ 这样的格子（有的版本是盲文点），读进来每一帧都成了一行
SPINNER_RE = re.compile(r"^\s*[\u2580-\u259f\u25a0-\u25ff\u2800-\u28ff]+\s*")

# 登上了，但 kiro-cli 找不到这个账号能用的 Kiro 配置（管理员没给它开通 Kiro）
NO_PROFILE_MARK = "No profiles available"

# 连不上 AWS：请求没发出去，或者发出去没收到回应。kiro-cli 用的 AWS SDK 这时报
# 「dispatch failure」，后面跟着具体原因。看到这些就是网络问题，不是账号问题。
NETWORK_MARKS = ("dispatch failure", "error sending request", "dns error",
                 "connection refused", "connection reset")

MODES = ("add", "relogin")

FINISHED = ("added", "failed", "cancelled", "timeout")

def untouched():
    """「你现在的账号没受影响」，按后台语言出。"""
    return i18n.t("login_flow.untouched")


def try_another():
    """加别的账号的指引，按后台语言出。"""
    return i18n.t("login_flow.try_another")


def relogin_hint():
    """重新登录的指引，按后台语言出。"""
    return i18n.t("login_flow.relogin_hint")


def strip_ansi(text):
    return ANSI_RE.sub("", text or "")


def parse_device_flow(text):
    """从登录输出里找网址和 XXXX-XXXX 验证码，顺带留最多 20 行原文。"""
    clean = strip_ansi(text)
    lines = [line.rstrip() for line in clean.splitlines()]
    lines = [line for line in lines if line.strip()]

    url = ""
    for line in lines:
        match = URL_RE.search(line)
        if match:
            url = match.group(0).rstrip(").,;:'\"")
            break

    code = ""
    for line in lines:
        match = CODE_RE.search(line)
        if match:
            code = match.group(0)
            break

    return {"url": url, "code": code, "raw": _tidy(lines)[-MAX_RAW_LINES:]}


def _tidy(lines):
    """给人看的原文：去掉转圈的格子，连着重复的行只留一行，报错才不会被几十帧转圈挤到看不见。"""
    out = []
    for line in lines:
        line = SPINNER_RE.sub("", line)
        if line and (not out or out[-1] != line):
            out.append(line)
    return out


def network_failure_host(lines):
    """登录输出里有连不上网的报错，就返回连不上的那台服务器（报错里没写是哪台返回 "AWS"）；没有返回 ""。"""
    low = strip_ansi("\n".join(lines)).lower()
    hits = [low.find(mark) for mark in NETWORK_MARKS if mark in low]
    if not hits:
        return ""
    # 从报错的位置往后找网址：前面那个是让人打开的登录链接，不是连不上的服务器
    match = URL_RE.search(low, min(hits))
    host = urllib.parse.urlsplit(match.group(0)).hostname if match else ""
    return host or "AWS"


def network_failure_message(host, note):
    """连不上网时给人看的话。note 说的是原账号现在怎么样。"""
    where = (i18n.t("login_flow.aws_host") if host == "AWS"
             else i18n.t("login_flow.aws_host_with", host=host))
    return (i18n.t("login_flow.network_failure", where=where, note=note)
            + i18n.t("login_flow.network_failure_retry"))


class LoginFlow:
    """同一时间只允许一个登录流程。所有状态只在内存里。"""

    def __init__(self, store, cli_path, spawn=None, runner=None,
                 timeout=DEFAULT_TIMEOUT, clock=time.monotonic, staging_root=None,
                 window_closer=None, picker=None, on_relogin=None):
        self.store = store
        # 关掉为这次登录开的 Chrome 无痕窗口（测试里换成假的）
        self._close_window = window_closer or private_browser.close_private
        # 在伪终端里替 kiro-cli 选 Kiro 区域（测试里换成假的）
        self._picker = picker or profile_picker
        # 重新登录成功后由后台触发一次账号池刷新（测试里换成假的）
        self.on_relogin = on_relogin
        self.cli_path = cli_path
        self._spawn = spawn or self._default_spawn
        self._runner = runner          # 测试注入假 kiro-cli（单独 HOME 的 whoami 用）
        self.timeout = timeout
        self.clock = clock
        # 单独 HOME 放在备份目录旁边：<root 的上一级>/staging
        self.staging_root = staging_root or os.path.join(
            os.path.dirname(store.root.rstrip(os.sep)), "staging")
        self._sessions = {}
        self._active = None
        self._ids = itertools.count(1)
        self._lock = threading.Lock()

    # ---------- 进程 ----------
    def _default_spawn(self, args, env=None):
        return subprocess.Popen(args, stdout=subprocess.PIPE, env=env,
                                stderr=subprocess.STDOUT, text=True, bufsize=1)

    def _run_cli(self, args, timeout=30, env=None):
        if self._runner is not None:
            if env is None:
                return self._runner([self.cli_path, *args], None)
            return self._runner([self.cli_path, *args], None, env)
        return subprocess.run([self.cli_path, *args], capture_output=True,
                              text=True, timeout=timeout, env=env)

    def _drain(self, proc, lines):
        try:
            for line in proc.stdout:
                lines.append(line.rstrip("\n"))
        except Exception:
            pass

    # ---------- 对外 ----------
    def start(self, region="", start_url="", mode="add", name=""):
        """开始一次 add 或 relogin 登录；返回 (ok, msg, session)。"""
        if mode not in MODES:
            return False, i18n.t("route.unknown_mode"), None
        with self._lock:
            if self._active:
                session = self._sessions.get(self._active)
                if session and session["status"] not in FINISHED:
                    return False, i18n.t("login_flow.already_running"), self._public(session)

            target = {}
            if mode == "relogin":
                ok, msg, target = self._relogin_target(name)
                if not ok:
                    return False, msg, None
                # 重新登录只用目标备份记录的入口和登录区域，不沿用当前账号的设置。
                region, start_url = target["region"], target["start_url"]

            # 用页面显示那份：登录没变就不再跑一次要联网的 whoami（慢的时候 20 秒，
            # 点了「开始登录」半天没反应，人就会再点一次）
            original_email = (self.store.current_for_display() or {}).get("email", "")
            args = self._login_args(region, start_url)
            try:
                home = self._new_staging_home()
            except Exception:
                return False, i18n.t("login_flow.cannot_prepare_dir"), None
            try:
                proc = self._spawn(args, env=os_select.current().staged_env(home))
            except Exception:
                shutil.rmtree(home, ignore_errors=True)
                return False, i18n.t("login_flow.cannot_start_login"), None
            session = self._open_session(proc, region, start_url, original_email, home,
                                         mode=mode, target=target)
            return True, "", self._public(session)

    def _relogin_target(self, name):
        """解析要重新登录的备份；没有区域、当前账号或信息不足时拒绝开始。"""
        if not self.store.exists(name):
            return False, i18n.t("login_flow.no_backup", name=name), {}
        who = self.store.backup_whoami(name)
        profile = self.store.backup_profile(name)
        if not profile["arn"]:
            return False, i18n.t("login_flow.relogin_no_region"), {}
        if not who["startUrl"]:
            return False, i18n.t("login_flow.relogin_no_link"), {}
        current_key = login_key(self.store.current_for_display() or {})
        if current_key is not None and current_key == login_key(who):
            return False, i18n.t("login_flow.relogin_current"), {}
        return True, "", {"name": name, "email": who["email"], "start_url": who["startUrl"],
                          "region": who["region"], "arn": profile["arn"]}

    def _login_args(self, region, start_url):
        # 后台没有终端。实测带 --license 时 kiro-cli 直接退出：
        # "To sign in without a terminal, pass --identity-provider and --region, and leave out --license."
        args = [self.cli_path, "login", "--use-device-flow"]
        if start_url:
            args += ["--identity-provider", start_url]
        if region:
            args += ["--region", region]
        return args

    def _open_session(self, proc, region, start_url, original_email, staging,
                      mode="add", target=None):
        """建立一次登录会话；relogin 的身份和区域只从目标备份读取。"""
        target = target or {}
        sid = str(next(self._ids))
        session = {
            "id": sid,
            "status": "waiting",
            "mode": mode,
            "region": region,
            "start_url": start_url,
            "original_email": original_email,
            "relogin_name": target.get("name", ""),
            "expected_email": target.get("email", ""),
            "expected_arn": target.get("arn", ""),
            "email": "",
            "saved_as": "",
            "message": "",
            "url": "",
            "code": "",
            "raw": [],
            "started": self.clock(),
            "_proc": proc,
            "_lines": [],
            "_staging": staging,
            "_windows": [],
            "_email_at": None,       # 第一次在单独 HOME 里看到邮箱的时刻
        }
        self._sessions[sid] = session
        self._active = sid
        reader = threading.Thread(target=self._drain, args=(proc, session["_lines"]), daemon=True)
        session["_reader"] = reader
        reader.start()
        return session

    def _new_staging_home(self):
        """建一个只有自己能读的单独 HOME；先清掉上次异常退出留下的（里面可能有令牌）。"""
        OS = os_select.current()
        os.makedirs(self.staging_root, mode=0o700, exist_ok=True)
        OS.chmod_private(self.staging_root, 0o700)
        for entry in os.listdir(self.staging_root):
            shutil.rmtree(os.path.join(self.staging_root, entry), ignore_errors=True)
        return tempfile.mkdtemp(prefix="add-", dir=self.staging_root)

    def _drop_staging(self, session):
        """登录结束：关掉为它开的无痕窗口，再删单独 HOME（里面有令牌）。"""
        windows, session["_windows"] = session.get("_windows") or [], []
        for window in windows:
            self._close_window(window)
        home = session.get("_staging") or ""
        if not home:
            return
        shutil.rmtree(home, ignore_errors=True)
        session["_staging"] = ""

    def can_open_private(self, sid):
        """只有还在等批准的登录才用无痕窗口打开。"""
        with self._lock:
            session = self._sessions.get(sid)
            return bool(session and session["status"] == "waiting" and session.get("_staging"))

    def remember_private_window(self, sid, window):
        """记下为这次登录开的无痕窗口，登录结束时关掉。开窗口那几秒里登录已经结束的，当场关掉。"""
        if window is None:
            return
        with self._lock:
            session = self._sessions.get(sid)
            if session and session["status"] == "waiting":
                session["_windows"].append(window)
                return
        self._close_window(window)

    def poll(self, sid):
        with self._lock:
            session = self._sessions.get(sid)
            if not session:
                return None
            if session["status"] in FINISHED:
                return self._public(session)
            self._refresh(session)
            return self._public(session)

    def waiting_url(self, sid):
        """还在等批准的那个登录的验证链接。没有这个流程返回 None，没在等或还没链接返回 ""。"""
        with self._lock:
            session = self._sessions.get(sid)
            if not session:
                return None
            if session["status"] != "waiting":
                return ""
            return parse_device_flow("\n".join(session["_lines"]))["url"]

    def cancel(self, sid, status="cancelled"):
        with self._lock:
            session = self._sessions.get(sid)
            if not session:
                return None
            if session["status"] in FINISHED:
                return self._public(session)
            self._stop(session)
            self._drop_staging(session)
            session["status"] = status
            session["message"] = i18n.t("login_flow.cancelled_prefix") + untouched()
            return self._public(session)

    # ---------- 内部 ----------
    def _stop(self, session):
        proc = session["_proc"]
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except Exception:
                    proc.kill()
        except Exception:
            pass

    def _capture_output(self, session):
        """登录进程退出后把剩下的输出读完，留给页面看 kiro-cli 自己说了什么。"""
        reader = session.get("_reader")
        if reader is not None:
            reader.join(timeout=1)
        session["raw"] = parse_device_flow("\n".join(session["_lines"]))["raw"]

    def _staged_whoami(self, session):
        try:
            who = self._run_cli(["whoami", "-f", "json"],
                                env=os_select.current().staged_env(session["_staging"]))
        except Exception:
            return ""
        return getattr(who, "stdout", "") or ""

    def _known_login(self, info):
        """这个登录是不是已有的账号：是某份备份就返回它的名字，是当前账号返回 ""，都不是返回 None。"""
        key = login_key(info)
        name = self.store.primary_backup(key)
        if name:
            return name
        if key is not None and key == login_key(self.store.current_for_display() or {}):
            return ""
        return None

    def _refuse_known(self, session, info, known):
        """登上的是已有的账号：不存第二份。不用等它选区域，直接告诉用户。"""
        self._stop(session)
        self._drop_staging(session)
        session["email"] = info["email"]
        session["raw"] = []          # 已经登上了，kiro-cli 的原始输出不用再给页面看
        session["status"] = "failed"
        if known:
            session["message"] = (i18n.t("login_flow.duplicate_email", email=info["email"], known=known)
                                  + i18n.t("login_flow.duplicate_email_hint")
                                  + try_another() + relogin_hint())
        else:
            session["message"] = (i18n.t("login_flow.same_as_current", email=info["email"])
                                  + i18n.t("login_flow.same_as_current_hint")
                                  + try_another())

    def _refuse_relogin(self, session, info, reason):
        """重新登录身份或区域不对：不保存，告诉用户实际登上的邮箱，旧备份保持完好。"""
        self._stop(session)
        self._drop_staging(session)
        session["email"] = info["email"]
        session["raw"] = []
        session["status"] = "failed"
        session["message"] = (i18n.t("login_flow.relogin_not_saved", reason=reason, email=info["email"])
                              + untouched() + i18n.t("login_flow.old_backup_kept"))

    def _finish_relogin(self, session, info, whoami_text):
        """验证新备份完整后覆盖目标备份，名字不变；成功后触发账号池刷新。"""
        self._stop(session)
        session["email"] = info["email"]
        session["raw"] = []
        try:
            ok, msg = self.store.replace_from_home(
                session["relogin_name"], session["_staging"], whoami_text,
                session["expected_email"], session["expected_arn"])
            if not ok:
                session["status"] = "failed"
                session["message"] = msg + untouched() + i18n.t("login_flow.old_backup_untouched")
                return
            session["saved_as"] = session["relogin_name"]
            session["status"] = "added"
            session["message"] = msg + untouched()
            if self.on_relogin:
                self.on_relogin(session["relogin_name"])
        finally:
            self._drop_staging(session)

    def _finish(self, session, info, whoami_text):
        """按模式将一次完整登录交给新增备份或事务式覆盖备份。"""
        if session["mode"] == "relogin":
            return self._finish_relogin(session, info, whoami_text)
        return self._finish_add(session, info, whoami_text)

    def _finish_add(self, session, info, whoami_text):
        """登上了，也选好了 Kiro 区域：把单独 HOME 里的登录存成备份，然后删掉单独 HOME。"""
        self._stop(session)
        new_email = info["email"]
        session["email"] = new_email
        session["raw"] = []
        try:
            name = self.store.unique_name(self.store.name_from_email(new_email))
            ok, msg = self.store.save_from_home(name, session["_staging"], whoami_text)
            if not ok:
                if self.store.exists(name):      # 不留半截备份
                    self.store.remove_account(name)
                session["status"] = "failed"
                session["message"] = i18n.t("login_flow.save_failed", msg=msg) + untouched()
                return

            if (self.store.backup_email(name) or "") != new_email:
                self.store.remove_account(name)
                session["status"] = "failed"
                session["message"] = i18n.t("login_flow.email_mismatch_deleted") + untouched()
                return

            label = regions.kiro_label(info["kiro_region"]) or i18n.t("login_flow.region_ready")
            session["saved_as"] = name
            session["status"] = "added"
            session["message"] = i18n.t("login_flow.saved_as", name=name, label=label) \
                + i18n.t("login_flow.saved_as_hint")
        finally:
            self._drop_staging(session)

    def _pick_default_region(self, session):
        """登上了，但 kiro-cli 没选 Kiro 区域：停掉它，在伪终端里接受它的默认项，再查一次。"""
        self._stop(session)
        self._capture_output(session)
        OS = os_select.current()
        if OS.profile_select_mode() == OS.PICK_PTY:
            ok, msg, _ = self._picker.accept_default(self.cli_path, home=session["_staging"])
        else:
            msg = ""
        text = self._staged_whoami(session)
        info = parse_whoami(text)
        if info["email"] and info["arn"]:
            if session["mode"] == "relogin" and info["arn"] != session["expected_arn"]:
                self._refuse_relogin(session, info, i18n.t("login_flow.relogin_missing_region"))
                return
            self._finish(session, info, text)
            return
        self._drop_staging(session)
        session["email"] = info["email"] or session["email"]
        session["status"] = "failed"
        session["message"] = (i18n.t("login_flow.region_pick_failed",
                                             msg=msg or i18n.t("login_flow.cli_did_not_pick"))
                              + untouched() + i18n.t("login_flow.try_again_hint"))

    def _refresh(self, session):
        parsed = parse_device_flow("\n".join(session["_lines"]))
        session["url"] = parsed["url"]
        session["code"] = parsed["code"]
        session["raw"] = parsed["raw"]

        # 先看登录进程退没退，再查 whoami。反过来的话，登录恰好在查 whoami 的那一会儿
        # 完成并退出，就会把已经登上的账号当成「进程退出、没登上」。
        exited = session["_proc"].poll() is not None
        text = self._staged_whoami(session)
        info = parse_whoami(text)

        if info["email"]:
            session["email"] = info["email"]
            if session["mode"] == "relogin":
                if info["email"].lower() != session["expected_email"].lower():
                    self._refuse_relogin(session, info, i18n.t("login_flow.email_mismatch"))
                    return
                if info["arn"] and info["arn"] != session["expected_arn"]:
                    self._refuse_relogin(session, info, i18n.t("login_flow.relogin_missing_region"))
                    return
                if info["arn"]:
                    self._finish_relogin(session, info, text)
                    return
            else:
                known = self._known_login(info)
                if known is not None:
                    self._refuse_known(session, info, known)
                    return
                if info["arn"]:
                    self._finish_add(session, info, text)
                    return
            # 登上了，kiro-cli 还在取或选 Kiro 区域（Fetching profiles...）：先等它
            if session["_email_at"] is None:
                session["_email_at"] = self.clock()
            if exited or self.clock() - session["_email_at"] > PROFILE_WAIT:
                self._pick_default_region(session)
                return
        elif exited:
            self._stop(session)
            self._capture_output(session)
            self._drop_staging(session)
            session["status"] = "failed"
            host = network_failure_host(session["_lines"])
            if NO_PROFILE_MARK in "\n".join(session["_lines"]):
                session["message"] = (i18n.t("login_flow.no_kiro_admin_1")
                                      + i18n.t("login_flow.no_kiro_admin_2") + untouched())
            elif host:
                session["message"] = network_failure_message(host, untouched())
            else:
                session["message"] = i18n.t("login_flow.process_exited") + untouched()
            return

        if self.clock() - session["started"] > self.timeout:
            self._stop(session)
            self._drop_staging(session)
            session["status"] = "timeout"
            session["message"] = i18n.t("login_flow.login_timeout") + untouched()

    def _public(self, session):
        return {
            "id": session["id"],
            "status": session["status"],
            "mode": session.get("mode", "add"),
            "region": session["region"],
            "start_url": session["start_url"],
            "original_email": session.get("original_email", ""),
            "email": session["email"],
            "saved_as": session.get("saved_as", ""),
            "message": session["message"],
            "url": session["url"],
            "code": session["code"],
            "raw": list(session["raw"]),
        }
