"""每个备份可以写一句备注：存在这份备份目录里的 note.txt（UTF-8，权限 600）。

备注跟着备份目录走：改名时整个目录挪走，备注跟着走；删掉备份时备注一起删。
这里不 import account_store（会循环引用），原子写自己写一份。
"""
from __future__ import annotations

import os
import tempfile
import unicodedata

import i18n
import os_select

FILE = "note.txt"
MAX_LEN = 30


def read(store, name):
    """读这份备份的备注；没有、读不到就是空串。"""
    try:
        with open(os.path.join(store.acct_dir(name), FILE), encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return ""
    return text.strip()


def check(text):
    """备注合不合格。合格返回 (整理好的备注, "")；不合格返回 ("", 说明)。

    去掉首尾空白；最多 MAX_LEN 个字（按 Python 的 len 算）；不能有换行和控制字符
    （Unicode 分类是 Cc 或 Cf 的都不行）。
    """
    note = (text or "").strip()
    if len(note) > MAX_LEN:
        return "", i18n.t("notes.bad")
    if any(unicodedata.category(ch) in ("Cc", "Cf") for ch in note):
        return "", i18n.t("notes.bad")
    return note, ""


def write(store, name, text):
    """写备注；整理完是空的就删掉 note.txt。返回 (ok, 说明)。"""
    note, why = check(text)
    if why:
        return False, why
    path = os.path.join(store.acct_dir(name), FILE)
    try:
        if not note:
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass
            return True, i18n.t("notes.cleared")
        _replace(path, note)
    except OSError:
        return False, i18n.t("notes.write_failed")
    return True, i18n.t("notes.saved")


def _replace(path, text):
    """同目录临时文件写好再改名，权限 0600；写到一半断了也不会留下半个文件。"""
    OS = os_select.current()
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".kf-note-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        OS.chmod_private(tmp, 0o600)
        OS.replace_file(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
