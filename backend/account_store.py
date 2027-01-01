"""账号备份的存取层：一个账号 = 两条钥匙串凭证 + auth_kv 表 + state 身份键。

磁盘布局（每个备份一个目录）：

    <root>/<name>/token.hex      `security -w` 原始字节的十六进制，不去尾
    <root>/<name>/devreg.hex     同上
    <root>/<name>/auth_kv.tsv    key<TAB>hex(value)
    <root>/<name>/state.tsv      key<TAB>hex:<hex(value)>；老格式是 key<TAB>原文
    <root>/<name>/whoami.json    whoami -f json 的完整输出（首行 JSON + Profile/arn 行）

所有二进制值都走「原始字节 ↔ 十六进制」，不做 strip，保证备份与还原逐字节一致。

「一个账号」= 同一个邮箱 + 同一个公司登录地址（login_key）。同一个账号可以有好几个
Kiro 区域（Kiro 配置，state 表的 api.codewhisperer.profile），各算各的额度；区域是
这个账号的一个开关，不是另一个账号。所以同一个账号只存一份备份。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timezone

import atomic
import backup_crypto   # use_account 里的钥匙状态判断还要用
import backup_files
import i18n
import keychain
import kiro_db
import notes
import kiro_api
import os_select
import regions

PROFILE_KEY = "api.codewhisperer.profile"

STATE_KEYS = [
    "auth.idc.region",
    "auth.idc.start-url",
    PROFILE_KEY,
    "desktop.auth-watcher.logged-in",
]

# 账号名白名单：挡命令注入和路径穿越；"." 和 ".." 会指到别处，单独挡掉。
# 点开头的内部临时名（.relogin-…）不受影响。
NAME_RE = re.compile(r"^(?!\.{1,2}$)[A-Za-z0-9._-]{1,40}$")
# 这两个正则和转义搬进了 kiro_db.py，这里留着原来的名字（文件里别处还在用）。
_HEX_RE = kiro_db.HEX_RE
_KEY_RE = kiro_db.KEY_RE
_UIN_RE = re.compile(r"arn:aws:[a-z-]+:[a-z0-9-]+:(\d{12}):")
_ARN_REGION_RE = re.compile(r"^arn:aws:codewhisperer:([a-z0-9-]+):\d{12}:profile/[A-Za-z0-9]+$")

EMPTY_PROFILE = {"arn": "", "name": "", "region": ""}

# 落盘时加密的备份文件清单和加解密读写都在 backup_files.py（1.2.0 搬过去的）。
ENCRYPTED_FILES = backup_files.ENCRYPTED_FILES

# 切换前提前多久续期访问令牌（秒）。kiro-cli 自己也会续，但备份里的访问令牌过期后
# 直接写进库里，whoami 可能来不及续期就被判成没登上；这里先换好再切。
TOKEN_REFRESH_MARGIN = 300
_TOKEN_TIME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.\d+)?(?:Z|\+00:00)?$")


def _token_expiry(tok):
    """令牌 JSON 的 expires_at -> epoch 秒；认不出返回 None。"""
    text = tok.get("expires_at") if isinstance(tok, dict) else None
    if not isinstance(text, str):
        return None
    m = _TOKEN_TIME_RE.match(text)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S").replace(
            tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def _format_expiry(epoch):
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def no_region_msg():
    """当前登录没选区域时备份的提示，按后台语言出。"""
    return i18n.t("account_store.no_region_msg")


def user_name_ok(name):
    """用户自己起的备份名：不能以点开头。

    点开头的目录留给内部临时备份（.relogin-…），names() 会跳过它们；
    用户起一个点开头的名字，备份存下来却在列表里看不到、也删不掉。
    """
    return bool(NAME_RE.match(name or "")) and not (name or "").startswith(".")


def parse_profile(value):
    """state 表 api.codewhisperer.profile 的值 -> {"arn", "name", "region"}。

    kiro-cli 3.x 存的是 JSON：{"arn": …, "profile_name": …, …}；更老的只存 ARN 本身。
    认不出来返回全空。
    """
    text = (value or "").strip()
    arn, name = text, ""
    try:
        obj = json.loads(text)
    except Exception:
        obj = None
    if isinstance(obj, dict):
        arn, name = str(obj.get("arn") or ""), str(obj.get("profile_name") or "")
    elif isinstance(obj, str):
        arn = obj
    m = _ARN_REGION_RE.match(arn)
    if not m:
        return dict(EMPTY_PROFILE)
    return {"arn": arn, "name": name, "region": m.group(1)}


def login_key(info):
    """同一个账号 = 同一个邮箱 + 同一个公司登录地址。没有邮箱返回 None。"""
    email = (info.get("email") or "").strip().lower()
    if not email:
        return None
    start = (info.get("startUrl") or info.get("start_url") or "").strip().rstrip("/").lower()
    return email, start


def parse_whoami(text):
    """从 whoami 输出里取字段。首行是 JSON，后面是 Profile / arn 行。

    region 是登录区域；kiro_region 是 Kiro 区域（从 Profile 的 ARN 里取），选区域前为空。
    """
    out = {"email": "", "region": "", "startUrl": "", "accountType": "",
           "profile": "", "arn": "", "uin": "", "kiro_region": ""}
    lines = (text or "").splitlines()
    if not lines:
        return out
    try:
        head = json.loads(lines[0])
        if isinstance(head, dict):
            for k in ("email", "region", "startUrl", "accountType"):
                v = head.get(k)
                if isinstance(v, str):
                    out[k] = v
    except Exception:
        # 老备份只有一行 JSON 或格式变了，退回正则
        m = re.search(r'"email"\s*:\s*"([^"]*)"', text or "")
        if m:
            out["email"] = m.group(1)
        m = re.search(r'"region"\s*:\s*"([^"]*)"', text or "")
        if m:
            out["region"] = m.group(1)
    for i, line in enumerate(lines):
        s = line.strip()
        low = s.lower()
        if s.startswith("arn:"):
            out["arn"] = s
        elif low.startswith("profile:"):
            rest = s.split(":", 1)[1].strip()
            if rest:
                out["profile"] = rest
            elif i + 1 < len(lines):
                out["profile"] = lines[i + 1].strip()
    m = _UIN_RE.search(out["arn"])
    if m:
        out["uin"] = m.group(1)
    out["kiro_region"] = parse_profile(out["arn"])["region"]
    return out


_sql_quote = kiro_db.sql_quote


def _replace_file(path, text):
    """整个文件换成 text：先写临时文件再改名，写到一半断了也不会留下半个文件。权限 0600。"""
    atomic.write_text(path, text, 0o600)


def ensure_private_dir(path):
    """建好目录并确保只有自己能进：已经存在的目录也会改成 0700。"""
    os.makedirs(path, mode=0o700, exist_ok=True)
    os_select.current().chmod_private(path, 0o700)


class AccountStore:
    def __init__(self, root, db_path, cli_path, cli_runner=None,
                 keychain_runner=None, sql_runner=None, sqlite_bin="sqlite3", timeout=30):
        self.root = root
        self.db_path = db_path
        self.cli_path = cli_path
        self.cli_runner = cli_runner          # 测试注入假 kiro-cli
        self.keychain_runner = keychain_runner
        self.sql_runner = sql_runner          # 测试注入假 sqlite3
        self.sqlite_bin = sqlite_bin
        self.timeout = timeout
        # 上一次拿到邮箱的 whoami：(登录指纹, whoami 原文)。只给页面显示用。
        self._who_seen = ("", "")
        self._who_lock = threading.Lock()
        self._display_lock = threading.Lock()
        # whoami 网络失败时的后台重试：同一时间只起一个
        self._refresh_lock = threading.Lock()
        self._refreshing = False
        # whoami.json 的解析缓存：{(路径, mtime, 大小): 解析结果}，文件没变就不重读
        self._whoami_cache = {}

    # ---------- 进程 ----------
    def _run(self, args, inp=None, runner=None):
        if runner is not None:
            return runner(args, inp)
        return subprocess.run(args, capture_output=True, text=True,
                              timeout=self.timeout, input=inp)

    def kiro_cli(self, *args):
        try:
            p = self._run([self.cli_path, *args], runner=self.cli_runner)
            return p.stdout or ""
        except Exception:
            return ""

    def _sqlite_ok(self, script, db_path=None):
        """整段脚本一次执行，返回 (ok, out)：写库没写成这次看得见，不用再猜。"""
        return kiro_db.run(script, db_path or self.db_path, runner=self.sql_runner,
                           sqlite_bin=self.sqlite_bin, timeout=self.timeout)

    def _sqlite(self, script, db_path=None):
        """整段脚本一次执行，调用方自己写 BEGIN/COMMIT。失败返回空串。

        db_path 不给就是真实的 kiro-cli 数据库；add 模式读单独 HOME 里的那份。
        要分得出「没有结果」和「失败了」的调用方用 _sqlite_ok。
        """
        _ok, out = self._sqlite_ok(script, db_path)
        return out

    # ---------- 路径 ----------
    def acct_dir(self, name):
        return os.path.join(self.root, name)

    def exists(self, name):
        return self.valid_name(name) and os.path.isdir(self.acct_dir(name))

    def valid_name(self, name):
        """内部用的名字检查：点开头的临时目录也算合法。"""
        return bool(NAME_RE.match(name or ""))

    def valid_user_name(self, name):
        """用户自己起的名字：不能以点开头（点开头是内部临时目录）。"""
        return user_name_ok(name)

    def names(self):
        if not os.path.isdir(self.root):
            return []
        # 点开头的目录是重新登录时还没换好的临时备份，不算一份账号。
        return sorted(n for n in os.listdir(self.root)
                      if not n.startswith(".") and self.exists(n))

    def recover_relogin_leftovers(self):
        """把重新登录时两次改名之间留下的旧备份改回原名；只改名，不删目录。

        目录名是 .relogin-old-<名字>-<随机>，随机部分由 tempfile.mkdtemp 生成、不含减号，
        所以从最后一个减号分开。原名已存在或名字不合法时不动。
        """
        if not os.path.isdir(self.root):
            return []
        recovered = []
        for entry in sorted(os.listdir(self.root)):
            prefix = ".relogin-old-"
            if not entry.startswith(prefix):
                continue
            source = os.path.join(self.root, entry)
            if not os.path.isdir(source):
                continue
            name, sep, _suffix = entry[len(prefix):].rpartition("-")
            if not sep or not name or not user_name_ok(name):
                continue
            target = self.acct_dir(name)
            if os.path.exists(target):
                continue
            try:
                os.rename(source, target)
            except OSError:
                continue
            recovered.append(name)
        return recovered

    @staticmethod
    def name_from_email(email):
        """从邮箱本地部分生成备份名；字符串不像邮箱时退回 account。"""
        text = str(email or "")
        local = text.split("@", 1)[0] if "@" in text else "account"
        base = re.sub(r"[^A-Za-z0-9._-]", "", local)[:40]
        # 邮箱本地部分可能以点开头，但备份名不能：去掉开头的点。
        return base.lstrip(".") or "account"

    def unique_name(self, base):
        if not self.exists(base):
            return base
        n = 2
        while self.exists(f"{base}-{n}"):
            n += 1
        return f"{base}-{n}"

    def last_switch_path(self):
        return os.path.join(os.path.dirname(self.root.rstrip(os.sep)), "last-switch.json")

    # ---------- 读 ----------
    def login_fingerprint(self):
        """当前登录那几行（auth_kv 全部 + state 身份键，和备份存的一样）的哈希。

        换号、登录、退出、刷新令牌都会让它变。没有数据库、读不到或没登录返回 ""。
        """
        if not os.path.isfile(self.db_path):
            return ""
        kv, st = self._db_rows()
        if not kv:
            return ""
        blob = "\n".join(f"{k}={v}" for k, v in sorted(kv) + sorted(st))
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def current_whoami(self):
        """跑一次 whoami。拿到了邮箱、且登录那几行在它跑的前后没变，就记下来给页面显示用。"""
        before = self.login_fingerprint()
        text = self.kiro_cli("whoami", "-f", "json")
        if before and parse_whoami(text)["email"] and self.login_fingerprint() == before:
            with self._who_lock:
                self._who_seen = (before, text)
        return text

    def current(self):
        return parse_whoami(self.current_whoami())

    def current_for_display(self):
        """页面显示用的当前账号。登录那几行和上次 whoami 时一样，就直接用上次的结果。

        whoami 每次都要联网，慢的时候要 20 秒；登录没变，它的结果也不会变。
        换号、登录、刷新令牌后那几行会变，这时才重新跑。几个请求同时来，只跑一次。
        whoami 这一步网络失败时，回上一次的结果（stale-while-revalidate）并起后台
        线程重试，不让页面列表干等网络。切换、登录这些要改东西的地方仍然用
        current()，每次都现跑 whoami。
        """
        with self._display_lock:
            fingerprint = self.login_fingerprint()
            with self._who_lock:
                seen_fingerprint, seen_text = self._who_seen
            if fingerprint and fingerprint == seen_fingerprint:
                return parse_whoami(seen_text)
            try:
                who = self.current()
            except Exception:
                who = {}
            if who.get("email"):
                return who
            stale = parse_whoami(seen_text)
            if stale.get("email"):
                self._refresh_seen_async()
                return stale
            return who

    def _refresh_seen_async(self):
        """后台重跑一次 whoami，把 _who_seen 追上新登录；同一时间只跑一个。"""
        with self._refresh_lock:
            if self._refreshing:
                return
            self._refreshing = True

        def _work():
            try:
                self.current()
            finally:
                with self._refresh_lock:
                    self._refreshing = False

        threading.Thread(target=_work, daemon=True).start()

    def _read_text(self, path):
        try:
            with open(path, encoding="utf-8") as f:
                return f.read()
        except Exception:
            return ""

    # ---------- 备份文件加解密：实现在 backup_files.py，这里只转发 ----------

    def _backup_key(self):
        """备份加密钥匙。返回 (key bytes 或 None, 状态)。"""
        return backup_files._backup_key(self)

    def _read_backup_file(self, d, filename):
        """读一份备份文件（SKENC1 开头就解密），见 backup_files._read_backup_file。"""
        return backup_files._read_backup_file(self, d, filename)

    def _write_backup_file(self, d, filename, text):
        """写一份备份文件（有钥匙就加密），见 backup_files._write_backup_file。"""
        return backup_files._write_backup_file(self, d, filename, text)

    def read_backup_raw(self, name, filename):
        """导出用：读一份备份文件的明文内容（原始字节）。解不开返回 None。"""
        return backup_files.read_backup_raw(self, name, filename)

    def write_backup_raw(self, name, filename, raw):
        """导入用：把一段明文内容写进备份文件（有钥匙就加密）。"""
        return backup_files.write_backup_raw(self, name, filename, raw)

    def backup_locked(self, name):
        """这份备份的 token.hex 是加密的、而钥匙现在解不开它，见 backup_files。"""
        return backup_files.backup_locked(self, name)

    def _is_plaintext_backup(self, path):
        """文件存在、非空、还不是加密格式。"""
        return backup_files._is_plaintext_backup(path)

    def migrate_backups_to_encrypted(self):
        """把还是明文的备份文件加密迁移，见 backup_files.migrate_backups_to_encrypted。"""
        return backup_files.migrate_backups_to_encrypted(self)

    def read_token_bytes(self, name):
        """返回备份里的凭证原始字节；缺失、解不开或不是合法十六进制返回 None。"""
        text, _state = self._read_backup_file(self.acct_dir(name), "token.hex")
        if text is None:
            return None
        txt = text.strip()
        if not txt or not _HEX_RE.match(txt):
            return None
        try:
            return bytes.fromhex(txt)
        except ValueError:
            return None

    def backup_email(self, name):
        """备份里 whoami.json 记录的邮箱（保存那一刻的 whoami 结果）。"""
        return parse_whoami(self._read_text(os.path.join(self.acct_dir(name), "whoami.json")))["email"]

    def backup_whoami(self, name):
        """返回一份备份记录的完整身份信息，供重新登录前核对邮箱、入口和区域。"""
        return parse_whoami(self._read_text(os.path.join(self.acct_dir(name), "whoami.json")))

    def read_devreg_bytes(self, name):
        text, _state = self._read_backup_file(self.acct_dir(name), "devreg.hex")
        if text is None:
            return b""
        txt = text.strip()
        if not txt or not _HEX_RE.match(txt):
            return b""
        try:
            return bytes.fromhex(txt)
        except ValueError:
            return b""

    # ---------- Kiro 区域 ----------
    def current_profile(self):
        """现在用的 Kiro 区域：直接读 kiro-cli 数据库里那一行，不联网。没选过返回全空。"""
        if not os.path.isfile(self.db_path):
            return dict(EMPTY_PROFILE)
        out = self._sqlite(f"SELECT hex(value) FROM state WHERE key='{PROFILE_KEY}';").strip()
        if not out or not _HEX_RE.match(out):
            return dict(EMPTY_PROFILE)
        try:
            return parse_profile(bytes.fromhex(out).decode("utf-8", "replace"))
        except ValueError:
            return dict(EMPTY_PROFILE)

    def set_profile_state(self, arn):
        """直接写 state 表的 Kiro profile（Windows 无 PTY 时选区域用）。返回 (ok, why)。

        保留原 JSON 里的 profile_name 等其余字段，只更新 arn；原子事务写入并核对。
        """
        arn = str(arn or "").strip()
        if not arn or parse_profile(arn)["arn"] != arn:
            return False, i18n.t("profile_picker.unknown_region")
        obj = {}
        raw = self._sqlite(f"SELECT hex(value) FROM state WHERE key='{PROFILE_KEY}';").strip()
        if raw and _HEX_RE.match(raw):
            try:
                parsed = json.loads(bytes.fromhex(raw).decode("utf-8", "replace"))
                if isinstance(parsed, dict):
                    obj = dict(parsed)
            except ValueError:
                obj = {}
        obj["arn"] = arn
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
        hex_text = text.encode("utf-8").hex()
        script = (
            "BEGIN IMMEDIATE;\n"
            f"INSERT INTO state(key,value) VALUES('{_sql_quote(PROFILE_KEY)}', "
            f"CAST(x'{hex_text}' AS TEXT)) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value;\n"
            "COMMIT;"
        )
        ok = self._sqlite_ok(script)[0]
        if not ok:
            return False, i18n.t("pool_state.region_not_changed")
        for _ in range(10):
            if self.current_profile()["arn"] == arn:
                return True, ""
            time.sleep(0.2)
        return self.current_profile()["arn"] == arn, ""

    def current_login_region(self):
        """现在登录用的 IDC 区域（state 表的 auth.idc.region），只读、不跑命令、不联网。

        真实 kiro-cli 把这里存成 JSON 字符串（值是带双引号的 "us-east-1"），所以先按
        JSON 解析，解析出字符串就用它，解析不了再用原文；最后还得像一个区域名，
        否则返回空串，免得自检去连一个拼错的登录服务器。
        """
        if not os.path.isfile(self.db_path):
            return ""
        out = self._sqlite("SELECT hex(value) FROM state WHERE key='auth.idc.region';").strip()
        if not out or not _HEX_RE.match(out):
            return ""
        try:
            text = bytes.fromhex(out).decode("utf-8", "replace").strip()
        except ValueError:
            return ""
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = None
        region = (parsed if isinstance(parsed, str) else text).strip()
        return region if kiro_api._IDC_REGION_RE.match(region) else ""

    def backup_profile(self, name):
        """备份里的 Kiro 区域：先看 state.tsv 那一行（切换时写回的就是它），没有再看 whoami.json。"""
        d = self.acct_dir(name)
        for line in self._read_text(os.path.join(d, "state.tsv")).splitlines():
            key, _, value = line.partition("\t")
            if key != PROFILE_KEY:
                continue
            value = value.strip()
            if value.startswith("hex:"):
                try:
                    value = bytes.fromhex(value[4:]).decode("utf-8", "replace")
                except ValueError:
                    break
            prof = parse_profile(value)
            if prof["arn"]:
                return prof
            break
        who = parse_whoami(self._read_text(os.path.join(d, "whoami.json")))
        prof = parse_profile(who["arn"])
        if prof["arn"] and not prof["name"]:
            prof["name"] = who["profile"]
        return prof

    # ---------- 同一个账号的几份备份 ----------
    def _whoami_cached(self, path):
        """读并解析 whoami.json，按（路径, mtime, 大小）缓存；读不到返回空解析。"""
        try:
            st = os.stat(path)
            key = (path, st.st_mtime, st.st_size)
        except OSError:
            key = None
        if key is not None:
            with self._who_lock:
                hit = self._whoami_cache.get(key)
            if hit is not None:
                return hit
        who = parse_whoami(self._read_text(path))
        if key is not None:
            with self._who_lock:
                self._whoami_cache[key] = who
                if len(self._whoami_cache) > 256:
                    self._whoami_cache.clear()
        return who

    def _backup_infos(self):
        infos = []
        for name in self.names():
            path = os.path.join(self.acct_dir(name), "whoami.json")
            who = self._whoami_cached(path)
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                mtime = 0.0
            infos.append({"name": name, "who": who, "key": login_key(who),
                          "profile": self.backup_profile(name), "mtime": mtime})
        return infos

    @staticmethod
    def _group_key(info):
        # 看不出邮箱的备份各算各的，不和别人凑成「重复」
        return info["key"] or ("#", info["name"])

    @staticmethod
    def _primary(members, prefer=""):
        """同一个账号存了好几份时算哪一份：上次切换到的那份；否则选了区域的里面最新的。"""
        for m in members:
            if prefer and m["name"] == prefer:
                return m
        pool = [m for m in members if m["profile"]["arn"]] or members
        return max(pool, key=lambda m: (m["mtime"], m["name"]))

    def primary_backup(self, key):
        """这个账号算哪一份备份，没有返回 ""。"""
        if key is None:
            return ""
        members = [i for i in self._backup_infos() if i["key"] == key]
        if not members:
            return ""
        return self._primary(members, self.last_switch().get("name", ""))["name"]

    def list_accounts(self):
        cur = self.current_for_display()
        cur_key = login_key(cur)
        cur_prof = dict(EMPTY_PROFILE)
        if cur_key is not None:
            cur_prof = self.current_profile()
            if not cur_prof["arn"]:
                cur_prof = parse_profile(cur["arn"])
                if cur_prof["arn"] and not cur_prof["name"]:
                    cur_prof["name"] = cur["profile"]
        prefer = self.last_switch().get("name", "")
        infos = self._backup_infos()
        groups = {}
        for info in infos:
            groups.setdefault(self._group_key(info), []).append(info)

        items = []
        for info in infos:
            primary = self._primary(groups[self._group_key(info)], prefer)
            mine = cur_key is not None and info["key"] == cur_key
            current = mine and info is primary
            # 正在用的那一行显示现在真正用的区域；别的行显示备份里存的区域
            prof = cur_prof if current and cur_prof["arn"] else info["profile"]
            who = info["who"]
            m = _UIN_RE.search(prof["arn"])
            items.append({
                "name": info["name"],
                "email": who["email"],
                "region": who["region"],                 # 登录区域，页面不显示
                "kiro_region": prof["region"],
                "kiro_label": regions.kiro_label(prof["region"]),
                "profile": prof["name"] or who["profile"],
                "uin": m.group(1) if m else who["uin"],
                "current": current,
                "same_login": mine,
                # 和正在用的登录是同一个账号时，后台会拒绝重新登录（那样会顶掉现在这份登录），
                # 页面据此不显示那一项；别的被拒原因仍让用户点进去看具体说明。
                "can_relogin": not mine,
                "duplicate_of": "" if info is primary else primary["name"],
                "no_region": not prof["arn"],
                "note": notes.read(self, info["name"]),
            })
            locked, locked_state = self.backup_locked(info["name"])
            items[-1]["backup_locked"] = locked
            items[-1]["backup_state"] = locked_state
        return {"current_email": cur["email"], "current_region": cur["region"],
                "current_kiro_region": cur_prof["region"],
                "current_kiro_label": regions.kiro_label(cur_prof["region"]),
                "accounts": items}

    def switch_state(self):
        """上次切换生没生效："ok" / "drift" / ""（没切换过、或现在看不出来）。

        比的是账号，不比区域：切完账号再换区域是正常的。老版本记的没有登录地址，就只比邮箱。
        """
        last = self.last_switch()
        if not last.get("email"):
            return ""
        cur_key = login_key(self.current_for_display())
        if cur_key is None:
            return ""
        last_key = login_key({"email": last.get("email"), "startUrl": last.get("start_url", "")})
        if not last.get("start_url"):
            return "ok" if last_key[0] == cur_key[0] else "drift"
        return "ok" if last_key == cur_key else "drift"

    # ---------- 写 ----------
    def _write_hex(self, d, filename, raw):
        """token.hex / devreg.hex：同一对读写函数，有钥匙就加密。返回写没写成。"""
        return self._write_backup_file(d, filename, (raw or b"").hex())

    def save_account(self, name, whoami_text=None):
        """把当前登录状态整套备份成 <name>。"""
        if not self.valid_user_name(name):
            return False, i18n.t("account_store.bad_name_with_dot")
        who = whoami_text if whoami_text is not None else self.current_whoami()
        if not (who or "").strip():
            return False, i18n.t("account_store.not_logged_in_save")

        db_existed = os.path.exists(self.db_path)   # 读库的命令会顺手建出空库，先记下
        rows = self._db_rows()[0]
        token = keychain.read_secret(keychain.SERVICE_TOKEN, self.keychain_runner, kv_rows=rows)
        if not token:
            if os_select.current().__name__ == "os_mac":
                return False, i18n.t("account_store.no_token_keychain")
            return False, self._no_token_db_msg(db_existed)
        devreg = keychain.read_secret(keychain.SERVICE_DEVREG, self.keychain_runner, kv_rows=rows)

        d = self.acct_dir(name)
        os.makedirs(d, exist_ok=True)
        os_select.current().chmod_private(d, 0o700)

        # 钥匙拿不到、目标文件又是加密的时候，写下去会把密文换成明文（备份就
        # 再也解不开了）：先探一下，绝不把已有的加密备份降级成明文
        key, _key_state = self._backup_key()
        if key is None and backup_files.has_encrypted_target(self, d):
            return False, i18n.t("account_store.save_needs_key")

        # 三个要加密落盘的文件只要有一个没写进去，整个保存就算失败，报同一句话；
        # 不然页面会说「已备份」，备份里却缺了一块。
        if not self._write_hex(d, "token.hex", token):
            return False, i18n.t("account_store.save_needs_key")
        if not self._write_hex(d, "devreg.hex", devreg):
            return False, i18n.t("account_store.save_needs_key")

        kv, st = self._db_rows()
        if not self._write_rows(d, kv, st):
            return False, i18n.t("account_store.save_needs_key")

        _replace_file(os.path.join(d, "whoami.json"), who.strip())

        info = parse_whoami(who)
        return True, i18n.t("account_store.saved_backup", name=name,
                            email=info["email"] or i18n.t("account_store.unknown_email"))

    def _no_token_db_msg(self, db_existed):
        """令牌读不到时说清是哪一种：库文件不在、读库的工具没有、库里没这一行。"""
        if not db_existed:
            return i18n.t("account_store.no_token_db_missing", path=self.db_path)
        if (self.sql_runner is None and not shutil.which(self.sqlite_bin)
                and not self._sqlite_ok("SELECT 1;")[0]):
            key = ("account_store.no_token_sqlite_windows"
                   if getattr(os_select.current(), "PLATFORM", "") == "win32"
                   else "account_store.no_token_sqlite")
            return i18n.t(key, path=self.db_path)
        return i18n.t("account_store.no_token_db", path=self.db_path,
                      key=keychain.SERVICE_TOKEN)

    def _current_for_save(self):
        """备份前现查一次当前登录。返回 (whoami 原文, 解析结果, 不能备份的原因)。"""
        text = self.current_whoami()
        info = parse_whoami(text)
        if not info["email"]:
            return text, info, i18n.t("account_store.not_logged_in_current")
        if not (self.current_profile()["arn"] or info["arn"]):
            return text, info, no_region_msg()
        return text, info, ""

    def save_current(self):
        """「备份当前」：这个账号存过就更新那一份，没存过才新建。返回 (ok, 说明, 名字)。"""
        text, info, err = self._current_for_save()
        if err:
            return False, err, ""
        name = self.primary_backup(login_key(info))
        if name:
            ok, msg = self.save_account(name, text)
            return ok, (i18n.t("account_store.updated_existing", name=name) if ok else msg), name
        name = self.unique_name(self.name_from_email(info["email"]))
        ok, msg = self.save_account(name, text)
        return ok, msg, name

    def update_backup(self, name):
        """「更新备份」：只能用同一个账号的当前登录去更新它。"""
        if not self.exists(name):
            return False, i18n.t("login_flow.no_backup", name=name)
        text, info, err = self._current_for_save()
        if err:
            return False, err
        theirs = parse_whoami(self._read_text(os.path.join(self.acct_dir(name), "whoami.json")))
        if login_key(theirs) != login_key(info):
            return False, (i18n.t("account_store.wrong_account_1", name=name,
                              email=theirs["email"] or i18n.t("account_store.unknown_email"))
                           + i18n.t("account_store.wrong_account_2"))
        ok, msg = self.save_account(name, text)
        return ok, (i18n.t("account_store.backup_updated", name=name) if ok else msg)

    def _db_rows(self, db_path=None):
        """读 auth_kv 全部行和 state 里的身份键，返回 ([(key, hex)], [(key, hex)])。"""
        return kiro_db.read_login_rows(self._sqlite, STATE_KEYS, db_path)

    def _write_rows(self, d, kv, st):
        """auth_kv.tsv 走加密读写；state.tsv 已确认无令牌，保持明文。

        返回写没写成：auth_kv 被拒（目标加密、钥匙拿不到）就一行都不写。"""
        if not self._write_backup_file(d, "auth_kv.tsv",
                                       "".join(f"{k}\t{v}\n" for k, v in kv)):
            return False
        _replace_file(os.path.join(d, "state.tsv"),
                      "".join(f"{k}\thex:{v}\n" for k, v in st))
        return True

    # ---------- 登录那几行（给读额度用） ----------
    def login_rows(self, name=None):
        """auth_kv 那几行的原文 {key: 文字}。name 不给就读 kiro-cli 数据库（现在登着的），
        给了就读那份备份。只读。"""
        if name is None:
            kv, _ = self._db_rows()
        else:
            if not self.exists(name):
                return {}
            kv = []
            text, _state = self._read_backup_file(self.acct_dir(name), "auth_kv.tsv")
            if text is None:
                return {}
            for line in text.splitlines():
                k, sep, v = line.partition("\t")
                v = v.strip()
                if sep and _KEY_RE.match(k) and v and _HEX_RE.match(v):
                    kv.append((k, v))
        out = {}
        for k, v in kv:
            try:
                out[k] = bytes.fromhex(v).decode("utf-8")
            except (ValueError, UnicodeDecodeError):
                continue
        return out

    def replace_login_row(self, name, key, old_text, new_text):
        """把一行登录信息从 old_text 换成 new_text。它现在还是 old_text 才换，返回换没换成。

        name 不给就是 kiro-cli 数据库，给了就是那份备份。只在 AWS 换了刷新令牌时用：
        不写回去，原来那份登录以后就刷新不了了。
        """
        if not _KEY_RE.match(key or "") or not old_text or not new_text:
            return False
        old_hex, new_hex = old_text.encode("utf-8").hex(), new_text.encode("utf-8").hex()
        if name is None:
            out = self._sqlite(
                "BEGIN IMMEDIATE;\n"
                f"UPDATE auth_kv SET value=CAST(x'{new_hex}' AS TEXT) WHERE key='{_sql_quote(key)}' "
                f"AND value=CAST(x'{old_hex}' AS TEXT);\n"
                "SELECT changes();\nCOMMIT;")
            return out.strip().splitlines()[-1:] == ["1"]
        if not self.exists(name):
            return False
        d = self.acct_dir(name)
        text, state = self._read_backup_file(d, "auth_kv.tsv")
        if text is None or state:
            return False     # 解不开或钥匙串暂时读不到：不动它
        lines, hit = [], False
        for line in text.splitlines():
            k, sep, v = line.partition("\t")
            if sep and k == key:
                if v.strip().lower() != old_hex:
                    return False
                line, hit = f"{k}\t{new_hex}", True
            lines.append(line)
        if not hit:
            return False
        # token.hex 是同一个令牌的另一份（切换时写进钥匙串），一样只在它还是旧的时才换
        writes = ["auth_kv.tsv"]
        if key == keychain.SERVICE_TOKEN:
            token_text, token_state = self._read_backup_file(d, "token.hex")
            if (token_state == "" and token_text is not None
                    and token_text.strip().lower() == old_hex):
                writes.append("token.hex")
        # 两个目标先都确认能写，再动手：有一个不能写（加密的、钥匙又拿不到），
        # 就两个都不写，返回失败，免得写了一个、另一个被拒。
        if not all(backup_files.can_write(self, d, filename) for filename in writes):
            return False
        if not self._write_backup_file(d, "auth_kv.tsv", "\n".join(lines) + "\n"):
            return False
        if "token.hex" in writes:
            if not self._write_backup_file(d, "token.hex", new_hex):
                return False
        return True

    @staticmethod
    def staged_db_path(home):
        """单独 HOME 里 kiro-cli 的数据库位置。"""
        return os_select.current().staged_db_path(home)

    def save_from_home(self, name, home, whoami_text):
        """把单独 HOME 里刚登录好的账号存成备份 <name>，不碰真实登录和钥匙串。

        kiro-cli 现在只用 data.sqlite3 的 auth_kv（钥匙串那两条是旧版本留下的），
        所以 token.hex / devreg.hex 取 auth_kv 里同名的两行。备份格式不变，
        use_account 照常整套写回。
        """
        if not NAME_RE.match(name or ""):
            return False, i18n.t("route.bad_account_name")
        info = parse_whoami(whoami_text)
        if not info["email"]:
            return False, i18n.t("account_store.no_login_detected")
        kv, st = self._db_rows(self.staged_db_path(home))
        values = dict(kv)
        token = values.get(keychain.SERVICE_TOKEN, "")
        if not token:
            return False, i18n.t("account_store.no_token_in_new_login")

        d = self.acct_dir(name)
        os.makedirs(d, exist_ok=True)
        os_select.current().chmod_private(d, 0o700)
        self._write_hex(d, "token.hex", bytes.fromhex(token))
        self._write_hex(d, "devreg.hex",
                        bytes.fromhex(values.get(keychain.SERVICE_DEVREG, "")))
        self._write_rows(d, kv, st)
        _replace_file(os.path.join(d, "whoami.json"), whoami_text.strip())
        return True, i18n.t("account_store.saved_backup_home", name=name, email=info["email"])

    def replace_from_home(self, name, home, whoami_text, expected_email, expected_arn):
        """重新登录成功后事务式覆盖备份：先完整写临时目录，验证身份和区域，再换掉旧目录。

        任一步失败都删掉临时备份并保留旧目录；名字不变，不碰真实 HOME、钥匙串或数据库。
        """
        if not self.exists(name):
            return False, i18n.t("login_flow.no_backup", name=name)
        if not expected_arn:
            return False, i18n.t("login_flow.relogin_no_region")
        temp_dir = tempfile.mkdtemp(prefix=".relogin-", dir=self.root)
        temp_name = os.path.basename(temp_dir)
        try:
            ok, msg = self.save_from_home(temp_name, home, whoami_text)
            if not ok:
                return False, i18n.t("account_store.relogin_save_failed", msg=msg)
            needed = ("token.hex", "devreg.hex", "auth_kv.tsv", "state.tsv", "whoami.json")
            if any(not os.path.isfile(os.path.join(temp_dir, item)) for item in needed):
                return False, i18n.t("account_store.relogin_incomplete")
            got_email = self.backup_email(temp_name)
            if (got_email or "").lower() != (expected_email or "").strip().lower():
                return False, (i18n.t("account_store.relogin_email_mismatch_1",
                              email=got_email or i18n.t("account_store.unknown_email"))
                               + i18n.t("account_store.relogin_email_mismatch_2"))
            if self.backup_profile(temp_name)["arn"] != expected_arn:
                return False, i18n.t("account_store.relogin_missing_region")

            old_dir, fresh_dir = self.acct_dir(name), temp_dir
            # 以点开头：进程要是在两步 rename 之间被杀，留下的目录也不会被当成一份账号。
            backup_dir = os.path.join(
                self.root, f".relogin-old-{name}-{temp_name[len('.relogin-'):]}")
            os.rename(old_dir, backup_dir)
            try:
                os.rename(fresh_dir, old_dir)
            except OSError:
                try:
                    os.rename(backup_dir, old_dir)
                except OSError:
                    shutil.copytree(backup_dir, old_dir)
                shutil.rmtree(backup_dir, ignore_errors=True)
                return False, i18n.t("account_store.swap_failed_restored")
            shutil.rmtree(backup_dir, ignore_errors=True)
            return True, i18n.t("account_store.relogin_updated", name=name)
        except OSError:
            return False, i18n.t("account_store.relogin_save_error")
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def _restore_auth_kv(self, d, text):
        lines = text.splitlines()
        stmts = ["BEGIN IMMEDIATE;", "DELETE FROM auth_kv;"]
        for line in lines:
            if "\t" not in line:
                continue
            k, v = line.split("\t", 1)
            v = v.strip()
            if not _KEY_RE.match(k) or not _HEX_RE.match(v) or not v:
                continue
            stmts.append(
                f"INSERT INTO auth_kv(key,value) VALUES('{_sql_quote(k)}', CAST(x'{v}' AS TEXT));"
            )
        stmts.append("COMMIT;")
        return self._sqlite_ok("\n".join(stmts))[0]

    def _restore_state(self, d):
        lines = self._read_text(os.path.join(d, "state.tsv")).splitlines()
        stmts = ["BEGIN IMMEDIATE;"]
        for line in lines:
            if "\t" not in line:
                continue
            k, v = line.split("\t", 1)
            if not _KEY_RE.match(k):
                continue
            if v.startswith("hex:"):
                hv = v[4:].strip()
                if not _HEX_RE.match(hv):
                    continue
                expr = f"CAST(x'{hv}' AS TEXT)"
            else:
                expr = f"'{_sql_quote(v)}'"
            stmts.append(
                f"INSERT INTO state(key,value) VALUES('{_sql_quote(k)}', {expr}) "
                f"ON CONFLICT(key) DO UPDATE SET value=excluded.value;"
            )
        stmts.append("COMMIT;")
        return self._sqlite_ok("\n".join(stmts))[0]

    def _restore_and_verify(self, d, kv_text):
        """把备份写进库、再读回来核对，返回写进去了没有（脚本和筛选都不许变）。"""
        # 备份里一行合格的登录都没有：写下去就是把库里的 auth_kv 清空，不能算切成了
        if not kiro_db.backup_kv_rows(kv_text):
            return False
        ok_kv = self._restore_auth_kv(d, kv_text)
        ok_state = self._restore_state(d)
        state_text = self._read_text(os.path.join(d, "state.tsv"))
        return bool(ok_kv and ok_state
                    and kiro_db.wrote_backup(kv_text, state_text, STATE_KEYS, self._db_rows()))

    def _refresh_backup_token(self, name, now=None):
        """切换前确保备份里的访问令牌可用：过期或快过期时用刷新令牌续期并写回备份。

        返回 (ok, 说明)。令牌不是 JSON、没有过期时间、或还没到刷新窗口时直接放行
        （老备份和测试里的假令牌不受影响）。短期令牌（没有 refresh_token）真过期时
        返回明确原因，让调用方提示重新登录，而不是写进库里再被回滚。
        """
        rows = self.login_rows(name)
        raw = rows.get(keychain.SERVICE_TOKEN) or ""
        if not raw:
            return True, ""
        try:
            tok = json.loads(raw)
        except (TypeError, ValueError):
            return True, ""
        if not isinstance(tok, dict):
            return True, ""
        expiry = _token_expiry(tok)
        now = time.time() if now is None else now
        if expiry is None or expiry - now > TOKEN_REFRESH_MARGIN:
            return True, ""
        if not tok.get("access_token") and not tok.get("refresh_token"):
            return True, ""
        refresh_token = tok.get("refresh_token")
        if not refresh_token:
            return False, i18n.t("account_store.short_token_expired")
        try:
            dev = json.loads(rows.get(keychain.SERVICE_DEVREG) or "")
        except (TypeError, ValueError):
            dev = {}
        if not isinstance(dev, dict):
            dev = {}
        region = str(tok.get("region") or dev.get("region") or "us-east-1")
        client_id = dev.get("client_id") or ""
        client_secret = dev.get("client_secret") or ""
        if not (client_id and client_secret):
            return False, i18n.t("account_store.token_refresh_missing")
        try:
            got = kiro_api.refresh(region, client_id, client_secret, refresh_token)
        except Exception as exc:   # noqa: BLE001 - 续期失败按类型给原因
            if expiry > now:
                return True, ""     # 还没真过期，让 kiro-cli 自己再试
            if getattr(exc, "kind", "") == "auth":
                return False, i18n.t("account_store.token_refresh_auth")
            return False, i18n.t("account_store.token_refresh_failed")
        nt = dict(tok)
        nt["access_token"] = got["access_token"]
        nt["expires_at"] = _format_expiry(now + float(got.get("expires_in") or 3600))
        if got.get("refresh_token"):
            nt["refresh_token"] = got["refresh_token"]
        new_raw = json.dumps(nt, ensure_ascii=False, separators=(",", ":"))
        if new_raw == raw:
            return True, ""
        if self.replace_login_row(name, keychain.SERVICE_TOKEN, raw, new_raw):
            return True, ""
        # CAS 没写成：可能另一个线程刚刷新过，重读一次，新鲜就放行
        rows2 = self.login_rows(name)
        try:
            tok2 = json.loads(rows2.get(keychain.SERVICE_TOKEN) or "")
        except (TypeError, ValueError):
            tok2 = {}
        exp2 = _token_expiry(tok2) if isinstance(tok2, dict) else None
        if exp2 is not None and exp2 > now:
            return True, ""
        return False, i18n.t("account_store.token_refresh_not_saved")

    def use_account(self, name):
        """把备份整套写回。返回 (ok, msg)。"""
        if not self.exists(name):
            return False, i18n.t("login_flow.no_backup", name=name)
        d = self.acct_dir(name)
        profile = self.backup_profile(name)
        if not profile["arn"]:
            return False, (i18n.t("account_store.no_region_use_1", name=name)
                           + i18n.t("account_store.no_region_use_2"))

        # 库不在了、或者里面还没有登录表：写钥匙串之前就停下（原来会悄悄返回已切换）
        # 查询本身失败（被锁、超时）是另一回事：库说不准是好的，别说成「找不到数据库」
        ready = kiro_db.login_table_ready(self._sqlite_ok, self.db_path)
        if ready is None:
            return False, i18n.t("account_store.switch_not_applied", name=name)
        if not ready:
            return False, i18n.t("account_store.db_missing")

        fresh, why = self._refresh_backup_token(name)
        if not fresh:
            return False, why

        token = self.read_token_bytes(name)
        if token is None:
            # 加密备份但钥匙现在拿不到时，按状态给专门的话；明文损坏才说令牌坏了
            _text, state = self._read_backup_file(d, "token.hex")
            if state == backup_crypto.MISSING:
                return False, i18n.t("account_store.backup_locked")
            if state == backup_crypto.UNAVAILABLE:
                why = backup_crypto.unavailable_reason(self.keychain_runner)
                return False, i18n.t("account_store.keychain_unreachable", why=why)
            return False, i18n.t("account_store.token_broken", name=name)
        if not keychain.write_secret(keychain.SERVICE_TOKEN, token, self.keychain_runner):
            return False, i18n.t("account_store.write_token_failed")

        devreg = self.read_devreg_bytes(name)
        if devreg:
            keychain.write_secret(keychain.SERVICE_DEVREG, devreg, self.keychain_runner)

        # 备份的登录表解不开时不能往下写：否则会先把库里的行删光再「核对成功」
        kv_text, kv_state = self._read_backup_file(d, "auth_kv.tsv")
        if kv_text is None or kv_state:
            return False, i18n.t("account_store.switch_not_applied", name=name)
        if not self._restore_and_verify(d, kv_text):
            return False, i18n.t("account_store.switch_not_applied", name=name)

        info = parse_whoami(self._read_text(os.path.join(d, "whoami.json")))
        try:
            _replace_file(self.last_switch_path(), json.dumps(
                {"name": name, "email": info["email"], "region": info["region"],
                 "start_url": info["startUrl"], "arn": profile["arn"]}, ensure_ascii=False))
        except Exception:
            pass
        return True, i18n.t("account_store.switched_to_backup", name=name)

    def remove_account(self, name):
        if not self.exists(name):
            return False, i18n.t("login_flow.no_backup", name=name)
        shutil.rmtree(self.acct_dir(name), ignore_errors=True)
        return True, i18n.t("account_store.removed_backup", name=name)

    def rename_account(self, old, new):
        if not self.exists(old):
            return False, i18n.t("login_flow.no_backup", name=old)
        if not self.valid_user_name(new):
            return False, i18n.t("account_store.bad_new_name")
        if self.exists(new):
            return False, i18n.t("account_store.name_taken", new=new)
        os.rename(self.acct_dir(old), self.acct_dir(new))
        # 上次切换到的就是它：跟着改名，「使用中」才不会跳到同一账号的另一份上
        last = self.last_switch()
        if last.get("name") == old:
            last["name"] = new
            try:
                _replace_file(self.last_switch_path(), json.dumps(last, ensure_ascii=False))
            except Exception:
                pass
        return True, i18n.t("account_store.renamed", new=new)

    def last_switch(self):
        try:
            with open(self.last_switch_path(), encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
