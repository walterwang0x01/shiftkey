"""core.mjs 里那份 CSS 的结构测试：花括号配平、没有不带选择器的声明、同一环境里选择器不重复。

1.6.0 把四代叠加的样式合成一份。合并时只允许「同一个选择器、同一个属性，前面那次
被后面那次盖掉而删掉」这一类删减，所以合并后还有几条同一选择器的规则，是因为某个
属性挪到最后会出现「中间有别的规则也写同一族属性」的情况，只能留在原处。
"""
from __future__ import annotations

import collections
import os
import re
import unittest

import _support  # noqa: F401  把 backend 加进 sys.path

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.join(os.path.dirname(HERE), "ui", "dist", "core.mjs")
COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
DECL_RE = re.compile(r"^[-A-Za-z]+\s*:")

# 合并后仍然出现两次（.kf-card-label 三次）的选择器：每条后面的原因，是「哪个属性挪不动、
# 夹在中间的是哪个选择器」。清单外的选择器一条都不许重复。
# 侧边栏 v2 重写 CSS 后，同一个选择器在同一个环境里只写一次，没有例外。
EXCEPTIONS: dict = {}


def css_text():
    """core.mjs 里 CSS 模板字符串的内容（注释已去掉）。"""
    with open(CORE, encoding="utf-8") as f:
        src = f.read()
    start = src.index("const CSS = `") + len("const CSS = `")
    end = src.index("`;", start)
    return COMMENT_RE.sub("", src[start:end])


def scan(text):
    """按花括号层级切规则。返回 (规则列表, 问题列表)。

    规则：{"env": None 或 @media 条件, "selector": 选择器原文, "body": 规则体原文,
           "media": 顶层 @media 块时为条件，里面是它的 children}
    问题：(种类, 片段)，种类有 unbalanced / trailing / selectorless。
    """
    items, problems = [], []
    i, n = 0, len(text)
    while True:
        while i < n and text[i].isspace():
            i += 1
        if i >= n:
            break
        brace = text.find("{", i)
        if brace < 0:
            problems.append(("trailing", text[i:]))
            break
        prelude = text[i:brace].strip()
        depth, j = 1, brace + 1
        while j < n and depth:
            if text[j] == "{":
                depth += 1
            elif text[j] == "}":
                depth -= 1
            j += 1
        if depth:
            problems.append(("unbalanced", prelude))
            body, j = text[brace + 1:], n
        else:
            body = text[brace + 1:j - 1]
        if prelude.startswith("@media"):
            children, inner = scan(body)
            items.append({"media": prelude, "env": prelude, "selector": None,
                          "body": body, "children": children})
            problems.extend(inner)
        else:
            items.append({"env": None, "selector": prelude, "body": body, "media": None})
            if (not prelude or ";" in prelude or "}" in prelude
                    or DECL_RE.match(prelude)):
                problems.append(("selectorless", prelude + "{" + body[:40]))
        i = j
    return items, problems


def rules():
    """摊平后的规则：[{env, selector, body}]（@media 里的带 env）。"""
    items, _problems = scan(css_text())
    out = []

    def walk(nodes, env=None):
        for node in nodes:
            if node["media"]:
                walk(node["children"], node["media"])
            else:
                out.append({"env": env, "selector": node["selector"], "body": node["body"]})

    walk(items)
    return out


def effective():
    """(env, 单个选择器) -> {属性: 值}，同一属性取最后一次的值。"""
    table = {}
    for rule in rules():
        for sel in [s.strip() for s in rule["selector"].split(",")]:
            props = table.setdefault((rule["env"], sel), {})
            for chunk in rule["body"].split(";"):
                if ":" not in chunk:
                    continue
                prop, value = chunk.split(":", 1)
                props[prop.strip()] = value.strip()
    return table


class BracesTest(unittest.TestCase):
    def test_braces_are_balanced(self):
        """花括号配平，CSS 不会提前结束。"""
        text = css_text()
        self.assertEqual(text.count("{"), text.count("}"))
        _items, problems = scan(text)
        self.assertEqual([p for p in problems if p[0] in ("unbalanced", "trailing")], [])


class SelectorlessTest(unittest.TestCase):
    def test_no_declaration_without_selector(self):
        """没有不带选择器的声明（以前 core.mjs 第 44、45 行就是这么丢掉的）。"""
        _items, problems = scan(css_text())
        self.assertEqual([p for p in problems if p[0] == "selectorless"], [])


class DuplicateTest(unittest.TestCase):
    def test_no_duplicate_selector_text(self):
        """同一个 @media 环境里，同一个选择器文字只出现一次（例外清单除外）。"""
        counts = collections.Counter(
            (rule["env"], rule["selector"]) for rule in rules())
        extra = {key: n for key, n in counts.items()
                 if n > 1 and key[1] not in EXCEPTIONS}
        self.assertEqual(extra, {})
        self.assertEqual(sorted(k[1] for k, n in counts.items() if n > 1),
                         sorted(EXCEPTIONS))


if __name__ == "__main__":
    unittest.main()


FONT_STEPS = {11, 12, 13, 16, 20, 28, 38}  # 38 只给「现在」卡的大数字
FONT_SIZE_RE = re.compile(r"font-size:\s*([0-9.]+)px")
FONT_SHORT_RE = re.compile(r"font:\s*([0-9.]+)px/")
FONT_JS_RE = re.compile(r'fontSize:\s*"([0-9.]+)px"')


def font_sizes():
    """ui/dist 下所有 .mjs 里写死 px 的字号：font-size、font: 简写、JS 里的 fontSize。"""
    dist = os.path.dirname(CORE)
    found = []
    for name in sorted(os.listdir(dist)):
        if not name.endswith(".mjs"):
            continue
        with open(os.path.join(dist, name), encoding="utf-8") as f:
            src = f.read()
        for pattern in (FONT_SIZE_RE, FONT_SHORT_RE, FONT_JS_RE):
            found.extend(pattern.findall(src))
    return found


class FontSizeTest(unittest.TestCase):
    def test_sizes_are_six_steps(self):
        """字号只许是 11 / 12 / 13 / 16 / 20 / 28 / 38。"""
        bad = sorted({s for s in font_sizes() if s not in {str(v) for v in FONT_STEPS}})
        self.assertEqual(bad, [])

    def test_every_step_is_used(self):
        """七档每档都至少有一处在用（防止表和代码脱节）。"""
        used = {int(float(s)) for s in font_sizes()}
        self.assertEqual(used, FONT_STEPS)


PAGE = os.path.join(os.path.dirname(CORE), "page.mjs")
BTN_RE = re.compile(r"h\(Btn,\s*")
T_KEY_RE = re.compile(r'(?<![A-Za-z0-9_$])t\("([^"]+)"')
CLASSNAME_RE = re.compile(r'className:\s*"([^"]*)"')

# main 上 ui/dist 里 className 的字符串字面量（拼出来的只收字面量前缀）。
CLASS_NAMES = {
    "kf", "kf-account", "kf-account-actions", "kf-account-details", "kf-account-head",
    "kf-account-id", "kf-account-name", "kf-account-row", "kf-actions", "kf-auto-head",
    "kf-autolog", "kf-badge", "kf-bar", "kf-bar-fill", "kf-big", "kf-btn", "kf-card",
    "kf-card kf-alerts", "kf-card kf-auto", "kf-card kf-next", "kf-card kf-now",
    "kf-card kf-update", "kf-card-label", "kf-cards kf-overview", "kf-cell-act",
    "kf-cell-current", "kf-cell-left", "kf-cell-mid", "kf-cell-rg", "kf-cell-switch",
    "kf-cell-text", "kf-cells", "kf-chev", "kf-code", "kf-count", "kf-credit-over",
    "kf-crew-credits", "kf-crew-main", "kf-cur", "kf-detail-error", "kf-detail-identity",
    "kf-detail-region", "kf-detail-title", "kf-diag-advice", "kf-diag-label", "kf-diag-row",
    "kf-diag-text", "kf-dot", "kf-dot on", "kf-empty", "kf-empty-ring", "kf-empty-ring bad",
    "kf-err", "kf-expander", "kf-feishu", "kf-field", "kf-fields", "kf-file", "kf-filters",
    "kf-fine", "kf-fine kf-hero-note", "kf-fine kf-pick", "kf-foot", "kf-head", "kf-hero-name",
    "kf-hint", "kf-ico", "kf-input", "kf-input kf-search", "kf-lg ", "kf-line",
    "kf-linecard kf-crew-line", "kf-link", "kf-mail", "kf-mask", "kf-menu", "kf-mi",
    "kf-mi danger", "kf-callout", "kf-nologin", "kf-nologin-dash", "kf-iconbadge ", "kf-mi-sep", "kf-mini-bar", "kf-modal", "kf-mono", "kf-name", "kf-name-button",
    "kf-next-empty", "kf-next-sub", "kf-order-handle", "kf-order-list", "kf-order-name",
    "kf-order-row", "kf-order-skip", "kf-pick-label", "kf-pick-option", "kf-pick-text",
    "kf-pill", "kf-pill ", "kf-pill bad", "kf-pill good", "kf-pill warn", "kf-pills",
    "kf-pool-line", "kf-raw", "kf-region", "kf-reminder ", "kf-reminder info",
    "kf-reminder-body", "kf-reminder-note", "kf-reminders", "kf-rowend", "kf-rowstart",
    "kf-search-wrap", "kf-sec", "kf-sec-title", "kf-seg", "kf-select", "kf-skel", "kf-skel lg",
    "kf-spin", "kf-sub", "kf-table", "kf-table-heading", "kf-table-note", "kf-table-section",
    "kf-tag", "kf-title", "kf-toast ", "kf-toolbar", "kf-toolbar kf-more", "kf-update-cmds",
    "kf-url", "kf-wait", "kf-warn", "kf-warn kf-hero-note", "kf-who", "kf-who-name",
}


def toolbar_block():
    """page.mjs 里 tools 那一块（表格下面那排按钮）的源码。"""
    with open(PAGE, encoding="utf-8") as f:
        page = f.read()
    start = page.index("const toolButtons = {")
    block = page[start:]
    return block[:block.index("\n  };\n")]


class StyleTest(unittest.TestCase):
    def test_round_corners_bars_and_pills(self):
        """卡片 14px 无边框带浅阴影、弹窗 16px、进度条 6px 高、小标签 10px 带浅底色。"""
        table = effective()

        def value(selector, prop):
            """某个选择器某个属性的生效值（没有就返回 None）。"""
            return table.get((None, selector), {}).get(prop)

        self.assertEqual(value(".kf-card", "border-radius"), "14px")
        self.assertEqual(value(".kf-card", "box-shadow"), "var(--shadow-sm)")
        self.assertEqual(value(".kf-modal", "border-radius"), "16px")
        self.assertEqual(value(".kf-bar", "height"), "6px")
        self.assertEqual(value(".kf-bar", "border-radius"), "3px")
        self.assertEqual(value(".kf-pill", "border-radius"), "10px")
        self.assertEqual(value(".kf-pill", "background"), "var(--bg-hover)")
        self.assertEqual(value(".kf-pill", "color"), "var(--muted)")
        self.assertEqual(value(".kf-pill.good", "background"), "var(--ok-subtle)")
        self.assertEqual(value(".kf-pill.bad", "background"), "var(--danger-subtle)")
        self.assertEqual(value(".kf-pill.warn", "background"), "var(--warn-subtle)")

    def test_tabular_nums_come_after_the_font_shorthand(self):
        """两条带 font: 简写的规则里，font-variant-numeric 都写在简写后面。"""
        rules = [r for r in rules_of_core() if FONT_SHORT_RE.search(r["body"])]
        self.assertEqual(sorted(r["selector"] for r in rules), [".kf", ".kf-modal,.kf-toast"])
        for rule in rules:
            body = rule["body"]
            self.assertIn("font-variant-numeric:tabular-nums", body)
            self.assertLess(body.index("font:"), body.index("font-variant-numeric"))


class ToolbarQuietTest(unittest.TestCase):
    def test_only_the_first_button_is_main(self):
        """这 8 个工具按钮里只有一个主按钮，是第 1 个（下标 0）「备份当前」。"""
        buttons = []
        for chunk in BTN_RE.split(toolbar_block())[1:]:
            head = chunk[:chunk.index("}")]
            hit = T_KEY_RE.search(chunk)
            buttons.append((hit.group(1) if hit else "", "quiet: true" in head))
        self.assertEqual(len(buttons), 8)
        self.assertEqual([key for key, _quiet in buttons[:2]], ["p039", "p041"])
        self.assertEqual([key for key, quiet in buttons if not quiet], ["p039"])
        self.assertEqual([quiet for _key, quiet in buttons[1:]], [True] * 7)


class PageSizeTest(unittest.TestCase):
    def test_page_line_count(self):
        """page.mjs 现在的行数（加「按钮显示可自定义」后）。"""
        with open(PAGE, encoding="utf-8") as f:
            self.assertEqual(len(f.read().splitlines()), 482)


class ClassNameTest(unittest.TestCase):
    def test_class_names_are_pinned(self):
        """className 的字符串值一个都不许改。"""
        dist = os.path.dirname(CORE)
        found = set()
        for name in sorted(os.listdir(dist)):
            if name.endswith(".mjs"):
                with open(os.path.join(dist, name), encoding="utf-8") as f:
                    found.update(CLASSNAME_RE.findall(f.read()))
        self.assertEqual(found, CLASS_NAMES)


def rules_of_core():
    """摊平后的规则（给上面几条用）。"""
    return rules()
