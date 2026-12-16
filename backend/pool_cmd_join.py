"""sk pool join（空壳，归 T16）：先只报「未实现」。"""
from __future__ import annotations

import i18n


def run(args, out=print):
    """join 的入口，返回退出码。T16 在这里填。"""
    out(i18n.t("cli.failed", why=i18n.t("pool.not_implemented")))
    return 1
