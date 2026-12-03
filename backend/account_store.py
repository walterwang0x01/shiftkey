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

import backup_crypto
import i18n
import keychain
import kiro_api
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
_HEX_RE = re.compile(r"^[0-9a-fA-F]*$")
_KEY_RE = re.compile(r"^[A-Za-z0-9._:-]{1,120}$")
_UIN_RE = re.compile(r"arn:aws:[a-z-]+:[a-z0-9-]+:(\d{12}):")
_ARN_REGION_RE = re.compile(r"^arn:aws:codewhisperer:([a-z0-9-]+):\d{12}:profile/[A-Za-z0-9]+$")

EMPTY_PROFILE = {"arn": "", "name": "", "region": ""}

# 这三个文件里是登录令牌或等价的登录材料，落盘时加密；
# state.tsv（STATE_KEYS 已确认无令牌）和 whoami.json 不含令牌，保持明文。
ENCRYPTED_FILES = ("token.hex", "devreg.hex", "auth_kv.tsv")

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


def _sql_quote(text):
    return text.replace("'", "''")


def _replace_file(path, text):
    """整个文件换成 text：先写临时文件再改名，写到一半断了也不会留下半个文件。权限 0600。"""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".kf-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def ensure_private_dir(path):
    """建好目录并确保只有自己能进：已经存在的目录也会改成 0700。"""
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)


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

    def _sqlite(self, script, db_path=None):
        """整段脚本一次执行，调用方自己写 BEGIN/COMMIT。失败返回空串。

        db_path 不给就是真实的 kiro-cli 数据库；add 模式读单独 HOME 里的那份。
        """
        try:
            p = self._run([self.sqlite_bin, "-bail", db_path or self.db_path],
                          inp=script, runner=self.sql_runner)
        except Exception:
            return ""
        return p.stdout or ""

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
        切换、登录这些要改东西的地方仍然用 current()，每次都现跑 whoami。
        """
        with self._display_lock:
            fingerprint = self.login_fingerprint()
            with self._who_lock:
                seen_fingerprint, seen_text = self._who_seen
            if fingerprint and fingerprint == seen_fingerprint:
                return parse_whoami(seen_text)
            return self.current()

    def _read_text(self, path):
        try:
            with open(path, encoding="utf-8") as f:
                return f.read()
        except Exception:
            return ""

    # ---------- 备份文件加解密（读写都走这一对） ----------

    def _backup_key(self):
        """备份加密钥匙。返回 (key bytes 或 None, 状态)。"""
        return backup_crypto.get_key(runner=self.keychain_runner, accounts_dir=self.root)

    def _read_backup_file(self, d, filename):
        """读一份备份文件。SKENC1 开头就解密，不是就当明文。

        返回 (text, state)：state "" = 正常；missing / unavailable = 加密文件
        在但钥匙现在拿不到（text 是 None）；"undecryptable" = 解不开（钥匙
        不对或文件被改过，text 是 None）。"""
        try:
            with open(os.path.join(d, filename), "rb") as f:
                blob = f.read()
        except Exception:
            return "", ""
        if not blob:
            return "", ""
        if not blob.startswith(backup_crypto.MAGIC):
            return blob.decode("utf-8", "surrogateescape"), ""
        key, state = self._backup_key()
        if key is None:
            return None, state
        try:
            raw = backup_crypto.decrypt(blob, filename, key)
        except backup_crypto.DecryptError:
            return None, "undecryptable"
        return raw.decode("utf-8", "surrogateescape"), ""

    def _write_backup_file(self, d, filename, text):
        """写一份备份文件：有钥匙就加密，拿不到钥匙就照旧写明文。原子替换，0600。"""
        raw = text.encode("utf-8")
        key, _state = self._backup_key()
        if key is not None:
            raw = backup_crypto.encrypt(raw, filename, key)
        path = os.path.join(d, filename)
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".bk-")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(raw)
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def read_backup_raw(self, name, filename):
        """导出用：读一份备份文件的明文内容（原始字节）。解不开返回 None。"""
        text, _state = self._read_backup_file(self.acct_dir(name), filename)
        if text is None:
            return None
        return text.encode("utf-8", "surrogateescape")

    def write_backup_raw(self, name, filename, raw):
        """导入用：把一段明文内容写进备份文件（有钥匙就加密）。"""
        self._write_backup_file(self.acct_dir(name), filename,
                                raw.decode("utf-8", "surrogateescape"))

    def backup_locked(self, name):
        """这份备份的 token.hex 是加密的、而钥匙现在解不开它。

        返回 (锁没锁, 状态)：状态 missing = 钥匙没了；unavailable = 钥匙串暂时读不到。"""
        try:
            with open(os.path.join(self.acct_dir(name), "token.hex"), "rb") as f:
                head = f.read(len(backup_crypto.MAGIC))
        except OSError:
            return False, ""
        if not head.startswith(backup_crypto.MAGIC):
            return False, ""
        _key, state = self._backup_key()
        if state == backup_crypto.MISSING:
            return True, backup_crypto.MISSING
        if state == backup_crypto.UNAVAILABLE:
            return True, backup_crypto.UNAVAILABLE
        return False, ""

    def _is_plaintext_backup(self, path):
        """文件存在、非空、还不是加密格式。"""
        try:
            with open(path, "rb") as f:
                head = f.read(len(backup_crypto.MAGIC))
        except OSError:
            return False
        return bool(head) and not head.startswith(backup_crypto.MAGIC)

    def migrate_backups_to_encrypted(self):
        """把还是明文的备份文件加密迁移。一次一个文件：先写加密的临时文件，
        读回来解密和原文逐字节比，一样才原子替换；不一样或任何一步失败都
        保住原文件，留着明文。返回 [(备份名, 文件名, 换没换成, 原因)]，
        原因是 i18n 键或钥匙状态（missing / unavailable）。"""
        out = []
        if not os.path.isdir(self.root):
            return out
        key, state = self._backup_key()
        if key is None:
            # 这次不动任何文件：把还没迁移的列出来，交给调用方记最近记录
            for name in self.names():
                for filename in ENCRYPTED_FILES:
                    if self._is_plaintext_backup(os.path.join(self.acct_dir(name), filename)):
                        out.append((name, filename, False, state))
            return out
        for name in self.names():
            d = self.acct_dir(name)
            for filename in ENCRYPTED_FILES:
                path = os.path.join(d, filename)
                try:
                    with open(path, "rb") as f:
                        raw = f.read()
                except FileNotFoundError:
                    continue
                except OSError:
                    out.append((name, filename, False, "account_store.migrate_failed"))
                    continue
                if not raw or not self._is_plaintext_backup(path):
                    continue
                blob = backup_crypto.encrypt(raw, filename, key)
                tmp = path + ".migrating"
                try:
                    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                    with os.fdopen(fd, "wb") as f:
                        f.write(blob)
                    os.chmod(tmp, 0o600)
                    with open(tmp, "rb") as f:
                        check = f.read()
                    decrypted = backup_crypto.decrypt(check, filename, key)
                    if decrypted != raw:
                        raise backup_crypto.DecryptError("verify")
                    os.replace(tmp, path)
                    out.append((name, filename, True, ""))
                except Exception:
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
                    out.append((name, filename, False, "account_store.migrate_verify_failed"))
        return out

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
    def _backup_infos(self):
        infos = []
        for name in self.names():
            path = os.path.join(self.acct_dir(name), "whoami.json")
            who = parse_whoami(self._read_text(path))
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
        """token.hex / devreg.hex：同一对读写函数，有钥匙就加密。"""
        self._write_backup_file(d, filename, (raw or b"").hex())

    def save_account(self, name, whoami_text=None):
        """把当前登录状态整套备份成 <name>。"""
        if not self.valid_user_name(name):
            return False, i18n.t("account_store.bad_name_with_dot")
        who = whoami_text if whoami_text is not None else self.current_whoami()
        if not (who or "").strip():
            return False, i18n.t("account_store.not_logged_in_save")

        token = keychain.read_secret(keychain.SERVICE_TOKEN, self.keychain_runner)
        if not token:
            return False, i18n.t("account_store.no_token_keychain")
        devreg = keychain.read_secret(keychain.SERVICE_DEVREG, self.keychain_runner)

        d = self.acct_dir(name)
        os.makedirs(d, exist_ok=True)
        try:
            os.chmod(d, 0o700)
        except Exception:
            pass

        self._write_hex(d, "token.hex", token)
        self._write_hex(d, "devreg.hex", devreg)

        kv, st = self._db_rows()
        self._write_rows(d, kv, st)

        _replace_file(os.path.join(d, "whoami.json"), who.strip())

        info = parse_whoami(who)
        return True, i18n.t("account_store.saved_backup", name=name,
                            email=info["email"] or i18n.t("account_store.unknown_email"))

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
        kv = []
        for line in self._sqlite("SELECT key, hex(value) FROM auth_kv;", db_path).splitlines():
            if "|" not in line:
                continue
            k, v = line.split("|", 1)
            if _KEY_RE.match(k) and _HEX_RE.match(v or ""):
                kv.append((k, v))
        st = []
        script = ("SELECT key, hex(value) FROM state WHERE key IN ("
                  + ",".join(f"'{_sql_quote(k)}'" for k in STATE_KEYS) + ");")
        for line in self._sqlite(script, db_path).splitlines():
            if "|" not in line:
                continue
            k, v = line.split("|", 1)
            if _KEY_RE.match(k) and _HEX_RE.match(v or ""):
                st.append((k, v))
        return kv, st

    def _write_rows(self, d, kv, st):
        self._write_backup_file(d, "auth_kv.tsv", "".join(f"{k}\t{v}\n" for k, v in kv))
        _replace_file(os.path.join(d, "state.tsv"),
                      "".join(f"{k}\thex:{v}\n" for k, v in st))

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
        self._write_backup_file(d, "auth_kv.tsv", "\n".join(lines) + "\n")
        # token.hex 是同一个令牌的另一份（切换时写进钥匙串），一样只在它还是旧的时才换
        if key == keychain.SERVICE_TOKEN:
            token_text, token_state = self._read_backup_file(d, "token.hex")
            if (token_state == "" and token_text is not None
                    and token_text.strip().lower() == old_hex):
                self._write_backup_file(d, "token.hex", new_hex)
        return True

    @staticmethod
    def staged_db_path(home):
        """单独 HOME 里 kiro-cli 的数据库位置。"""
        return os.path.join(home, "Library", "Application Support", "kiro-cli", "data.sqlite3")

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
        try:
            os.chmod(d, 0o700)
        except Exception:
            pass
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

    def _restore_auth_kv(self, d):
        text, state = self._read_backup_file(d, "auth_kv.tsv")
        if text is None or state:
            return False     # 解不开：不写数据库，调用方在上面已经报错了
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
        self._sqlite("\n".join(stmts))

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
        self._sqlite("\n".join(stmts))

    def use_account(self, name):
        """把备份整套写回。返回 (ok, msg)。"""
        if not self.exists(name):
            return False, i18n.t("login_flow.no_backup", name=name)
        d = self.acct_dir(name)
        profile = self.backup_profile(name)
        if not profile["arn"]:
            return False, (i18n.t("account_store.no_region_use_1", name=name)
                           + i18n.t("account_store.no_region_use_2"))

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

        self._restore_auth_kv(d)
        self._restore_state(d)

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
