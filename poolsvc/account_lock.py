"""同机多进程的账号刷新锁。

锁文件在 <data_dir>/locks 下。它保护长期令牌的读、刷新和条件写回，避免两个进程
同时刷新后把已失效的长期令牌覆盖回数据库。它只支持同一台机器；多个主机共用同一
SQLite 库仍不受此锁保护。jobs_quota 的内存退避、relogin_recover_next_at 和登录限流仍是
已知单进程状态：它们最多多做一次读取或放松限流，不会写坏令牌。
"""
from __future__ import annotations

import fcntl
import os
import re
import threading
import time

_guard = threading.Lock()
_locks: dict[str, threading.Lock] = {}
_SAFE = re.compile(r"[^A-Za-z0-9_-]")


class LockTimeout(TimeoutError):
    """同一账号正在刷新且在限定时间内没有释放锁。"""


def _path(data_dir: str, aid: str) -> str:
    safe = _SAFE.sub("_", str(aid)) or "account"
    root = os.path.join(data_dir, "locks")
    os.makedirs(root, mode=0o700, exist_ok=True)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass
    return os.path.join(root, safe + ".lock")


class _Lock:
    def __init__(self, data_dir: str, aid: str, timeout: float):
        self.path = _path(data_dir, aid)
        self.timeout = max(0.0, float(timeout))
        with _guard:
            self.local = _locks.setdefault(self.path, threading.Lock())
        self.file = None

    def __enter__(self):
        if not self.local.acquire(timeout=self.timeout):
            raise LockTimeout(self.path)
        deadline = time.monotonic() + self.timeout
        try:
            self.file = open(self.path, "a+", encoding="utf-8")
            os.chmod(self.path, 0o600)
            while True:
                try:
                    fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return self
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise LockTimeout(self.path)
                    time.sleep(min(0.02, max(0.0, deadline - time.monotonic())))
        except BaseException:
            if self.file is not None:
                self.file.close()
                self.file = None
            self.local.release()
            raise

    def __exit__(self, exc_type, exc, tb):
        try:
            if self.file is not None:
                fcntl.flock(self.file.fileno(), fcntl.LOCK_UN)
                self.file.close()
        finally:
            self.file = None
            self.local.release()


def of(data_dir: str, aid: str, timeout: float = 60) -> _Lock:
    """返回同机多进程安全的账号锁。"""
    return _Lock(data_dir, aid, timeout)
