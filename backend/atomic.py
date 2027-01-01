"""原子写文件的公共实现：临时文件 → 权限 → 改名，失败清掉临时文件再抛。

pool_state、notes、usage_history、account_store 的原子写都从这里走；
调用方各自决定失败要不要吞（沿用各自原来的语义，这里只负责抛）。
"""
from __future__ import annotations

import os
import tempfile

import os_select


def write_text(path, text, mode=0o600):
    """把 text 原子写进 path：同目录临时文件写好、收紧权限、再改名。

    任何一步失败都会删掉自己的临时文件并把 OSError（或 ValueError 等）
    原样抛给调用方；成功返回 None，绝不留下半截文件。
    """
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".atomic-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        OS = os_select.current()
        OS.chmod_private(tmp, mode)
        OS.replace_file(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return None
