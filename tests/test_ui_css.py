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
EXCEPTIONS = {
    # margin / font 被中间写同一族的 .kf-title 挡住，color 被 .kf-sub 挡住
    ".kf": "margin、font 被中间的 .kf-title 挡住，color 被 .kf-sub 挡住",
    # display / flex-wrap 被 .kf-pills 挡住，justify-content 被 .kf-region 挡住
    ".kf-head": "display、flex-wrap 被 .kf-pills 挡住，justify-content 被 .kf-region 挡住",
    # margin 被 .kf-sub 挡住，line-height 被 .kf-tag 挡住
    ".kf-title": "margin 被 .kf-sub 挡住，line-height 被 .kf-tag 挡住",
    # color 被 .kf-pill 挡住
    ".kf-sub": "color 被 .kf-pill 挡住",
    # display / align-items / gap 被 .kf-pill 挡住，flex-wrap 被 .kf-toolbar 挡住
    ".kf-pills": "display、align-items、gap 被 .kf-pill 挡住，flex-wrap 被 .kf-toolbar 挡住",
    # display / align-items / gap 被 .kf-actions 挡住，flex-wrap 被 .kf-toolbar .grow 挡住
    ".kf-toolbar": "display、align-items、gap 被 .kf-actions 挡住，flex-wrap 被 .kf-toolbar .grow 挡住",
    # font / font-size / border / color 被 .kf-btn.solid 挡住，padding 被 .kf-btn.quiet、
    # background 被 .kf-btn:hover、cursor 被 .kf-btn[disabled]、white-space 被 .kf-busy 挡住
    ".kf-btn": "font、font-size、border、color 被 .kf-btn.solid 挡住，padding、background、cursor、white-space 被别的 .kf-btn 变体挡住",
    # display / align-items 被 .kf-cur 挡住，justify-content 被 .kf-cellacts 挡住，border-bottom 被 .kf-region:last-child 挡住
    ".kf-region": "display、align-items 被 .kf-cur 挡住，justify-content 被 .kf-cellacts 挡住，border-bottom 被 .kf-region:last-child 挡住",
    # text-align 被 .kf-code 挡住，color / font-size 被 .kf-foot 挡住
    ".kf-empty": "text-align 被 .kf-code 挡住，color、font-size 被 .kf-foot 挡住",
    # color 被 .kf-toast 挡住，font-size 被 .kf-foot code 挡住
    ".kf-foot": "color 被 .kf-toast 挡住，font-size 被 .kf-foot code 挡住",
    # background / border / width / box-shadow 都被 .kf-input,.kf-select 挡住
    ".kf-modal": "background、border、width、box-shadow 都被中间的 .kf-input,.kf-select 挡住",
    # font-weight 被 .kf-modal 挡住
    ".kf-modal h3": "font-weight 被中间的 .kf-modal 挡住",
    # font-size / color 被 .kf-field 挡住
    ".kf-modal p": "font-size、color 被中间的 .kf-field 挡住",
    # display 被 .kf-card-label 挡住
    ".kf-cards": "display 被中间的 .kf-card-label 挡住",
    # border / background 被 .kf-badge 挡住
    ".kf-card": "border、background 被中间的 .kf-badge 挡住",
    # color / display 被 .kf-badge 挡住，align-items 被 .kf-head、gap 被 .kf-stats、line-height 被 .kf-foot 挡住
    ".kf-card-label": "color、display 被 .kf-badge 挡住，align-items、gap、line-height 被别处写同一族的规则挡住",
    # font-variant-numeric 被中间的 .kf-big 自己那条（后面一条 .kf-big 之后）挡住
    ".kf-big": "font-variant-numeric 在中间还有别的 .kf-big 规则写同一族，挪不过去",
    # color / margin-left 被 .kf-stats 挡住
    ".kf-big small": "color、margin-left 被中间的 .kf-stats 挡住",
    # font-size / color 在中间还有别的 .kf-stats 规则写同一族
    ".kf-stats": "font-size、color 在中间还有别的 .kf-stats 规则写同一族，挪不过去",
    # font-size 被 .kf-modal,.kf-toast 挡住，color 被 .kf-link 挡住
    ".kf-fine": "font-size 被 .kf-modal,.kf-toast 挡住，color 被 .kf-link 挡住",
    # background 被 .kf-bar-fill 挡住
    ".kf-bar": "background 被中间的 .kf-bar-fill 挡住",
    # height 被 .kf-head>.kf-btn 挡住
    ".kf-bar-fill": "height 被中间的 .kf-head>.kf-btn 挡住",
    # border-bottom 被 .kf-acc:first-child 挡住
    ".kf-acc:last-child": "border-bottom 被中间的 .kf-acc:first-child 挡住",
}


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


FONT_STEPS = {11, 12, 13, 16, 20, 28}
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
        """字号只许是 11 / 12 / 13 / 16 / 20 / 28。"""
        bad = sorted({s for s in font_sizes() if s not in {str(v) for v in FONT_STEPS}})
        self.assertEqual(bad, [])

    def test_every_step_is_used(self):
        """六档每档都至少有一处在用（防止表和代码脱节）。"""
        used = {int(float(s)) for s in font_sizes()}
        self.assertEqual(used, FONT_STEPS)


PAGE = os.path.join(os.path.dirname(CORE), "page.mjs")
BTN_RE = re.compile(r"h\(Btn,\s*")
T_KEY_RE = re.compile(r'(?<![A-Za-z0-9_$])t\("([^"]+)"')
CLASSNAME_RE = re.compile(r'className:\s*"([^"]*)"')

# main 上 ui/dist 里 className 的字符串字面量（拼出来的只收字面量前缀）。
CLASS_NAMES = {
    "kf", "kf-account", "kf-account-actions", "kf-account-details", "kf-account-name",
    "kf-account-row", "kf-actions", "kf-auto-head", "kf-autolog", "kf-badge",
    "kf-big", "kf-btn", "kf-card kf-alerts", "kf-card kf-auto", "kf-card kf-next",
    "kf-card kf-now", "kf-card kf-update", "kf-card-label", "kf-cards kf-overview",
    "kf-cell-current", "kf-cell-left", "kf-cell-switch", "kf-cell-text", "kf-code", "kf-count",
    "kf-credit-over", "kf-crew-credits", "kf-crew-main", "kf-cur", "kf-detail-error",
    "kf-detail-identity", "kf-detail-region", "kf-detail-title", "kf-diag-advice",
    "kf-diag-label", "kf-diag-row", "kf-diag-text", "kf-dot", "kf-dot on", "kf-empty", "kf-err",
    "kf-expander", "kf-feishu", "kf-field", "kf-fields", "kf-file", "kf-filters", "kf-fine",
    "kf-fine kf-pick", "kf-foot", "kf-head", "kf-hint", "kf-input", "kf-input kf-search",
    "kf-line", "kf-linecard kf-crew-line", "kf-link", "kf-mail", "kf-mask", "kf-menu", "kf-mi",
    "kf-mi danger", "kf-mini-bar", "kf-modal", "kf-mono", "kf-name", "kf-name-button",
    "kf-next-empty", "kf-order-handle", "kf-order-list", "kf-order-name",
    "kf-order-row", "kf-order-skip", "kf-pick-label", "kf-pick-option", "kf-pick-text", "kf-pill",
    "kf-pill bad", "kf-pill good", "kf-pill warn", "kf-pills", "kf-pool-line", "kf-raw",
    "kf-region", "kf-reminder bad", "kf-reminder warn", "kf-reminder-note", "kf-reminders",
    "kf-rowend", "kf-rowstart", "kf-sec-title", "kf-select", "kf-sub", "kf-table",
    "kf-table-head", "kf-table-heading", "kf-table-heading-left", "kf-table-note",
    "kf-table-section", "kf-tag", "kf-title", "kf-toast", "kf-toolbar", "kf-update-cmds",
    "kf-ring", "kf-ring-svg", "kf-ring-track", "kf-ring-fill", "kf-ring-center", "kf-pct",
    "kf-dash", "kf-dash-side", "kf-toolbar kf-more",
    "kf-updateline", "kf-url", "kf-wait", "kf-warn", "kf-pill ", "kf-reminder ",
}


def toolbar_block():
    """page.mjs 里 tools 那一块（表格下面那排按钮）的源码。"""
    with open(PAGE, encoding="utf-8") as f:
        page = f.read()
    start = page.index('"data-testid": "tools"')
    block = page[start:]
    return block[block.index("},") + 2:block.index('autoOpen ? h("section"')]


class StyleTest(unittest.TestCase):
    def test_round_corners_bars_and_pills(self):
        """容器 12px、控件 8px、进度条 6px 高、小标签带浅底色、数字等宽写在 font 之后。"""
        table = effective()

        def value(selector, prop):
            """某个选择器某个属性的生效值（没有就返回 None）。"""
            return table.get((None, selector), {}).get(prop)

        self.assertEqual(value(".kf-card", "border-radius"), "12px")
        self.assertIn("1px", value(".kf-card", "border"))
        self.assertEqual(value(".kf-modal", "border-radius"), "12px")
        self.assertEqual(value(".kf-bar", "height"), "6px")
        self.assertEqual(value(".kf-bar", "border-radius"), "3px")
        self.assertEqual(value(".kf-pill", "border-radius"), "6px")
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
        """这排 9 个按钮（含「更多」）里只有一个主按钮，是第 1 个（下标 0）「备份当前」。"""
        buttons = []
        for chunk in BTN_RE.split(toolbar_block())[1:]:
            head = chunk[:chunk.index("}")]
            hit = T_KEY_RE.search(chunk)
            buttons.append((hit.group(1) if hit else "", "quiet: true" in head))
        self.assertEqual(len(buttons), 9)
        self.assertEqual([key for key, _quiet in buttons[:2]], ["p039", "p041"])
        self.assertEqual([key for key, quiet in buttons if not quiet], ["p039"])
        self.assertEqual([quiet for _key, quiet in buttons[1:]], [True] * 8)


class PageSizeTest(unittest.TestCase):
    def test_page_has_458_lines(self):
        """page.mjs 这一版一行都不许多。"""
        with open(PAGE, encoding="utf-8") as f:
            self.assertEqual(len(f.read().splitlines()), 458)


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
