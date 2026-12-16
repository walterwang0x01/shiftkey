"""sk pool 管理命令（空壳，归 T20）：先只报「未实现」。"""
from __future__ import annotations

import i18n


def run(sub, args, out=print):
    """push / import / list / devices / log / revoke 的入口，返回退出码。T20 在这里填。"""
    out(i18n.t("cli.failed", why=i18n.t("pool.not_implemented")))
    return 1
