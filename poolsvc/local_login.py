"""用户名和密码登录（不经飞书）。目前只有 init 建的一个管理员账号 admin。

密码只存 scrypt 哈希（n=2^14, r=8, p=1，16 字节随机盐），格式 scrypt$n$r$p$盐hex$哈希hex。
连续输错 MAX_FAILS 次锁 LOCK_SECS 秒；锁着时密码对也不让进。
本地账号对应 people 表里 feishu_id 为空的一行，飞书同步任务只管有 feishu_id 的人，不会改它的角色。

初始密码：init 第一次建 admin 时随机生成，打印一次，并写进 <data_dir>/admin-initial-password（0600）。
管理员改密码后这个文件会被删掉。忘了密码在服务器上运行 reset-admin-password 重新生成。
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets

ADMIN_USERNAME = "admin"
ADMIN_PERSON_ID = "p_local_admin"
ADMIN_NAME = "管理员（本地账号）"
INITIAL_FILE = "admin-initial-password"
MIN_LEN, MAX_LEN = 10, 128
MAX_FAILS, LOCK_SECS = 5, 15 * 60
_N, _R, _P = 2 ** 14, 8, 1
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"   # 去掉了 0O1lI 这些易混字符
_DUMMY = None

_DDL = """
CREATE TABLE IF NOT EXISTS local_logins (
  username TEXT PRIMARY KEY,
  person_id TEXT NOT NULL UNIQUE REFERENCES people(id),
  pw_hash TEXT NOT NULL,                  -- 只存 scrypt 哈希
  must_change INTEGER NOT NULL DEFAULT 1, -- 1 = 还在用生成的密码，要改
  failed INTEGER NOT NULL DEFAULT 0,      -- 连续输错次数
  locked_until REAL,
  updated_at REAL NOT NULL
)
"""


class LoginError(Exception):
    """用户名或密码不对、被锁。消息给用户看，不区分「没这个人」和「密码错」。"""

    def __init__(self, code: str, message: str):
        super().__init__(code)
        self.code, self.message = code, message


def ensure_table(conn) -> None:
    """旧库没有这张表时补建。用 execute 不用 executescript，免得提交调用方的事务。"""
    conn.execute(_DDL)


def generate_password(length: int = 20) -> str:
    return "".join(secrets.choice(_ALPHABET) for _ in range(length))


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return "scrypt$%d$%d$%d$%s$%s" % (_N, _R, _P, salt.hex(), dk.hex())


def verify_password(password: str, stored: str) -> bool:
    try:
        kind, n, r, p, salt, want = stored.split("$")
        if kind != "scrypt":
            return False
        dk = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p),
                            dklen=len(want) // 2)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(dk.hex(), want)


def check_new_password(password) -> str:
    """新密码的规则。不合格抛 ValueError，消息里不带密码。"""
    if not isinstance(password, str):
        raise ValueError("新密码必须是字符串")
    if not (MIN_LEN <= len(password) <= MAX_LEN):
        raise ValueError("新密码长度要在 %d 到 %d 个字符之间" % (MIN_LEN, MAX_LEN))
    if password != password.strip() or any(ord(c) < 32 or ord(c) == 127 for c in password):
        raise ValueError("新密码首尾不能有空格，也不能含换行或控制字符")
    if len(set(password)) < 4:
        raise ValueError("新密码太简单")
    return password


def _initial_path(data_dir: str) -> str:
    return os.path.join(data_dir, INITIAL_FILE)


def _write_initial(data_dir: str, password: str) -> str:
    path = _initial_path(data_dir)
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(password + "\n")
    return path


def drop_initial_file(data_dir: str) -> None:
    try:
        os.unlink(_initial_path(data_dir))
    except FileNotFoundError:
        pass


def ensure_admin(conn, data_dir: str, *, now: float):
    """init 调：没有 admin 账号就建一个，返回 (密码, 文件路径)；已有就返回 None，什么都不动。"""
    ensure_table(conn)
    if conn.execute("SELECT 1 FROM local_logins WHERE username=?", (ADMIN_USERNAME,)).fetchone():
        return None
    password = generate_password()
    conn.execute("BEGIN IMMEDIATE")
    try:
        if not conn.execute("SELECT 1 FROM people WHERE id=?", (ADMIN_PERSON_ID,)).fetchone():
            conn.execute("INSERT INTO people(id, name, feishu_id, status, role, created_at) "
                         "VALUES (?,?,NULL,'active','admin',?)", (ADMIN_PERSON_ID, ADMIN_NAME, now))
        conn.execute("INSERT INTO local_logins(username, person_id, pw_hash, must_change, updated_at) "
                     "VALUES (?,?,?,1,?)", (ADMIN_USERNAME, ADMIN_PERSON_ID, hash_password(password), now))
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return password, _write_initial(data_dir, password)


def reset_admin(conn, data_dir: str, *, now: float):
    """忘了密码时在服务器上用：重新生成 admin 密码、解锁、踢掉它的网页会话、确保它是在用的管理员。
    返回 (密码, 文件路径)。admin 账号不存在就先建。"""
    created = ensure_admin(conn, data_dir, now=now)
    if created:
        return created
    password = generate_password()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("UPDATE local_logins SET pw_hash=?, must_change=1, failed=0, locked_until=NULL, updated_at=? "
                     "WHERE username=?", (hash_password(password), now, ADMIN_USERNAME))
        conn.execute("UPDATE people SET status='active', role='admin' WHERE id=?", (ADMIN_PERSON_ID,))
        conn.execute("DELETE FROM web_sessions WHERE person_id=?", (ADMIN_PERSON_ID,))
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return password, _write_initial(data_dir, password)


def _row(conn, username: str):
    return conn.execute("SELECT l.person_id, l.pw_hash, l.failed, l.locked_until, p.status "
                        "FROM local_logins l JOIN people p ON p.id = l.person_id WHERE l.username=?",
                        (username,)).fetchone()


def _fail(conn, username: str, failed: int, *, now: float) -> bool:
    """记一次输错，返回这次是否刚好锁上。"""
    failed += 1
    locked = failed >= MAX_FAILS
    conn.execute("UPDATE local_logins SET failed=?, locked_until=? WHERE username=?",
                 (0 if locked else failed, now + LOCK_SECS if locked else None, username))
    return locked


def _dummy_hash() -> str:
    global _DUMMY
    if _DUMMY is None:
        _DUMMY = hash_password(secrets.token_hex(8))
    return _DUMMY


def authenticate(conn, username, password, *, now: float) -> tuple[str, bool]:
    """校验用户名密码，返回 (person_id, 本次是否刚把账号锁上)。不对抛 LoginError。
    调用方要在事务里调（会改 failed 计数）。"""
    ensure_table(conn)
    if not isinstance(username, str) or not isinstance(password, str) or not username or not password:
        raise LoginError("invalid_credentials", "用户名或密码不对")
    row = _row(conn, username.strip())
    if row is None:
        verify_password(password, _dummy_hash())     # 让「没这个人」和「密码错」耗时差不多
        raise LoginError("invalid_credentials", "用户名或密码不对")
    person_id, pw_hash, failed, locked_until, status = row
    if locked_until and locked_until > now:
        raise LoginError("locked", "输错次数太多，账号已锁定，请 %d 分钟后再试" % (LOCK_SECS // 60))
    if not verify_password(password, pw_hash):
        just_locked = _fail(conn, username.strip(), failed, now=now)
        raise LoginError("locked" if just_locked else "invalid_credentials",
                         "输错次数太多，账号已锁定，请 %d 分钟后再试" % (LOCK_SECS // 60) if just_locked
                         else "用户名或密码不对")
    if status != "active":
        raise LoginError("person_disabled", "这个账号已停用")
    conn.execute("UPDATE local_logins SET failed=0, locked_until=NULL WHERE username=?", (username.strip(),))
    return person_id, False


def info_for_person(conn, person_id: str):
    """这个人有本地账号就返回 {"username", "must_change"}，没有返回 None。"""
    ensure_table(conn)
    row = conn.execute("SELECT username, must_change FROM local_logins WHERE person_id=?", (person_id,)).fetchone()
    return {"username": row[0], "must_change": bool(row[1])} if row else None


def change_password(conn, person_id: str, current: str, new: str, *, now: float) -> None:
    """改自己的密码。当前密码错也算一次输错。调用方在事务里调。
    当前密码不对抛 LoginError；新密码不合规抛 ValueError。"""
    ensure_table(conn)
    row = conn.execute("SELECT username, pw_hash, failed, locked_until FROM local_logins WHERE person_id=?",
                       (person_id,)).fetchone()
    if row is None:
        raise LoginError("no_local_login", "你是用飞书登录的，没有本地密码")
    username, pw_hash, failed, locked_until = row
    if locked_until and locked_until > now:
        raise LoginError("locked", "输错次数太多，账号已锁定，请 %d 分钟后再试" % (LOCK_SECS // 60))
    if not isinstance(current, str) or not verify_password(current, pw_hash):
        just_locked = _fail(conn, username, failed, now=now)
        raise LoginError("locked" if just_locked else "wrong_password",
                         "输错次数太多，账号已锁定" if just_locked else "当前密码不对")
    check_new_password(new)
    if new == current:
        raise ValueError("新密码不能和当前密码一样")
    conn.execute("UPDATE local_logins SET pw_hash=?, must_change=0, failed=0, locked_until=NULL, updated_at=? "
                 "WHERE person_id=?", (hash_password(new), now, person_id))
