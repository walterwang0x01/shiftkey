"""同一个号的长期令牌同一时刻只有一边在刷新：token_refresh 任务、relogin_guard.verify_account（含 renew 触发的验证）共用。
AWS 如果在刷新时换了长期令牌，两边各刷一次会让库里留下已被作废的那个。
shortcut: 锁只在这一个进程里有效，号池是单进程；以后多进程部署要换成库里的锁。"""
import threading

_guard = threading.Lock()
_locks: dict = {}


def of(aid: str) -> threading.Lock:
    """按号的锁：with account_lock.of(aid): 读令牌、刷新、写回都放在里面。"""
    with _guard:
        return _locks.setdefault(aid, threading.Lock())
