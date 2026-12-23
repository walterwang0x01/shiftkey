"""sk pool 入口：按子命令名转给对应模块（归 T01）。模块都在用到时才导入。

    join                                  -> pool_cmd_join.run(args, out)
    push import list devices log revoke contribute leave   -> pool_cmd_admin.run(sub, args, out)

两个 run 都返回退出码（0 成功、1 失败、2 用法不对）。
"""
from __future__ import annotations

import i18n

ADMIN_SUBS = ("push", "import", "list", "devices", "log", "revoke", "contribute", "leave")


def run(args, out=print):
    """跑一条 sk pool 子命令，返回退出码；子命令不认识就打用法返回 2。"""
    sub, rest = (args[0], list(args[1:])) if args else ("", [])
    if sub == "join":
        import pool_cmd_join
        return pool_cmd_join.run(rest, out)
    if sub in ADMIN_SUBS:
        import pool_cmd_admin
        return pool_cmd_admin.run(sub, rest, out)
    out(i18n.t("pool.cmd_usage"))
    return 2
