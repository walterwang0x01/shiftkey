"""后台给人看的文字：按 ui_lang 出中文或英文。

中文是原文（和 1.1.0 一字不差），英文是翻译。各模块在给人看的出口处调
t("key")；注释和 docstring 保持中文。ui_lang 由页面打开时和改语言时用
POST /api/settings 通知（server.py 里调 set_ui_lang），从没存过用中文。
"""
from __future__ import annotations

_LANG = {"ui_lang": "zh"}

_ZH = {}
_EN = {}

try:
    from i18n_zh import ZH as _ZH
    from i18n_en import EN as _EN
except ImportError:      # 文案还没拆出来时，直接用下面的兜底表
    pass


# 号池文案表：键都以 "pool." 开头，第一次要用到时才导入，号池关着时一个都不加载。
# 每对表各归一个任务（见执行计划第 3 节），表文件缺了不报错。
_POOL_TABLES = ("seam", "client", "join", "agent", "guard", "admin", "upgrade")
_POOL = {"loaded": False}


def _load_pool():
    """把 i18n_pool_*_zh / _en 合进当前表（合成新字典，不改 i18n_zh / i18n_en 里的原表）。"""
    global _ZH, _EN
    _POOL["loaded"] = True
    import importlib
    zh, en = dict(_ZH), dict(_EN)
    for name in _POOL_TABLES:
        for lang, table in (("zh", zh), ("en", en)):
            try:
                mod = importlib.import_module(f"i18n_pool_{name}_{lang}")
            except ImportError:
                continue
            table.update(getattr(mod, lang.upper(), {}))
    _ZH, _EN = zh, en


def set_ui_lang(lang):
    """后台回复和提醒用的语言；只认 zh / en，别的当中文。"""
    _LANG["ui_lang"] = "en" if lang == "en" else "zh"


def get_ui_lang():
    """当前后台语言。"""
    return _LANG["ui_lang"]


def t(key, /, **params):
    """取一条文案。英文缺哪条就用中文补，中文再缺就用键本身，保证永远有字。

    key 只能按位置传：文案里的 {key} 由调用方用 key= 塞进 params，不被首个参数吃掉。
    """
    if not _POOL["loaded"] and key.startswith("pool."):
        _load_pool()
    if _LANG["ui_lang"] == "en":
        text = _EN.get(key)
        if text is None:
            text = _ZH.get(key, key)
    else:
        text = _ZH.get(key, key)
    if params:
        try:
            text = text.format(**params)
        except (KeyError, IndexError, ValueError):
            pass
    return text
