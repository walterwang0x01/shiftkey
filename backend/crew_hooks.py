"""Crew 生命周期钩子：在 Crew 网关进程内运行（由 backend.hooks.on_startup / on_shutdown 调用）。

新版 Kiro Crew 的 KAS 只读 Crew 自有 vault，而 App 后端运行在 Seatbelt 沙箱里、禁止读写
~/.kiro/crew/kas。网关进程本身在沙箱外，且只要 Kiro Crew 在运行网关就在，因此把把 kiro-cli
当前登录的线程挂在网关生命周期上：App 启用/网关启动时拉起，禁用/退出时停止。
别人安装本应用后无需手动装 launchd 或另起守护进程。
"""
from __future__ import annotations

import os
import sys
import threading

_SELF_DIR = os.path.dirname(os.path.abspath(__file__))
if _SELF_DIR not in sys.path:
    sys.path.insert(0, _SELF_DIR)

import crew_vault  # noqa: E402

_guard = threading.Lock()
_stop_event = None
_thread = None


def on_startup(ctx):
    """启动 vault 同步后台线程；已在跑或已有其它实例持锁时幂等返回（macOS 与 Windows）。"""
    global _stop_event, _thread
    if sys.platform not in ("darwin", "win32"):
        return
    with _guard:
        if _thread is not None and _thread.is_alive():
            return
        ev = threading.Event()
        t = threading.Thread(
            target=crew_vault.run_daemon,
            kwargs={"stop_event": ev},
            name="shiftkey-crew-vault",
            daemon=True,
        )
        _stop_event, _thread = ev, t
        t.start()


def on_shutdown(ctx):
    """通知同步线程停止并等它释放文件锁，确保禁用/卸载后不再写 Crew vault。"""
    global _stop_event, _thread
    with _guard:
        ev, t = _stop_event, _thread
        _stop_event, _thread = None, None
    if ev is not None:
        ev.set()
    if t is not None and t.is_alive() and t is not threading.current_thread():
        t.join(timeout=15.0)
