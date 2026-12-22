"""钉住页面里「不许变」的东西：test id、接口路径、按钮顺序、两张卡。

1.6.0 只整理样式，行为一个都不改。这些值现在是对的，但以前没有测试管着，
整理 CSS 和按钮属性时很容易被顺手碰坏，所以先用只读源码的测试固定下来。
"""
from __future__ import annotations

import collections
import os
import re
import unittest

import _support  # noqa: F401  把 backend 加进 sys.path

HERE = os.path.dirname(os.path.abspath(__file__))
DIST = os.path.join(os.path.dirname(HERE), "ui", "dist")

# main 上全部静态 test id（含 pick.mjs 通过第三个参数传进去的两个）。
STATIC_TEST_IDS = {
    "account-details", "account-expand", "account-filters", "account-menu",
    "account-name", "account-note", "account-row", "account-search", "accounts-table",
    "alerts-card", "alerts-log", "alerts-toggle", "amount-line-error", "amount-line-input", "amount-line-near-total", "amount-line-save",
    "app-version", "auto-card",
    "auto-check",
    "auto-reminder", "auto-result", "auto-slot", "auto-slot-error", "auto-switch-toggle",
    "auto-toggle", "backup-locked", "crew-account-card", "crew-account-credits",
    "crew-account-email", "crew-account-mismatch", "crew-account-settings-link",
    "crew-confirm-cancel", "crew-confirm-force", "current-card", "current-crew-same",
    "current-meta", "current-prediction", "current-remaining", "curve-30", "curve-7",
    "curve-close", "curve-empty", "curve-error", "curve-legend", "curve-mi", "curve-table",
    "diagnose-item", "diagnose-open", "drift-reminder", "expired-more", "expired-reminder",
    "feishu-block", "feishu-clear", "feishu-form", "feishu-save", "feishu-secret",
    "feishu-state", "feishu-test", "feishu-webhook", "hidden-attention", "hidden-tag", "hide-mi", "language-row",
    "language-select", "list-error", "list-retry",
    "current-empty", "current-empty-login", "current-empty-save", "empty-login", "empty-save", "empty-import",
    "login-company-link-clear", "login-company-link-input", "login-expired", "login-new",
    "manual-switch-gate", "more-tools", "more-toggle",
    "line-near-total", "next-bar", "next-card", "next-empty", "next-gap", "next-line", "next-meta", "next-remaining", "next-switch",
    "note-cancel", "note-clear", "note-input", "note-mi", "note-save", "order-drag-hint",
    "order-full-hint", "order-list", "order-next", "order-now", "order-reset",
    "order-ring-hint", "overage-reminder", "pick-mode", "pick-most", "pick-order",
    "pool-counts", "pool-refresh", "pool-summary", "region-switch", "relogin",
    "relogin-row", "reminders", "running-reminder", "slot-current", "slot-prediction",
    "show-hidden", "slot-switch", "slot-usage-24h", "tools", "update-card", "update-check",
    "update-check-toggle", "update-commands", "update-copy", "update-details",
    "pin-open", "pin-open-settings", "pin-panel",
    "unhide-row", "update-line", "update-link", "usage-export-open", "usage-export-path",
    "usage-export-range",
}

# 前缀加一个变量拼出来的 10 个（后缀运行时才有）。
SUFFIX_TEST_IDS = {
    "detail-", "filter-", "order-down-", "order-full-", "order-handle-", "order-row-",
    "order-skip-", "order-up-", "pin-", "relogin-reminder-",
}

# main 上 ui/dist 里以 / 开头的字符串字面量和出现次数，按源码原样数。
ROUTES = {
    "/apps/shiftkey/api": 1, "/auto-switch": 1, "/auto-switch/check": 1, "/credits": 1,
    "/crew-account": 1, "/diagnose": 1, "/export": 1, "/import": 1, "/list": 1,
    "/login/cancel": 2, "/login/company-link": 1, "/login/company-link/forget": 1,
    "/login/open-private": 1, "/login/start": 2, "/login/status?id=": 1, "/note": 1,
    "/pool": 2, "/pool/refresh": 1, "/profile": 3, "/profiles": 1, "/regions": 1,
    "/remove": 1, "/rename": 2, "/running": 1, "/save": 2, "/settings": 4,
    "/settings/agent?highlight=agent.kiro-sign-in": 2, "/settings/feishu": 1,
    "/settings/feishu/clear": 1, "/settings/feishu/test": 1, "/update": 1,
    "/update/check": 1, "/usage": 1, "/usage-curve?name=": 1, "/usage-export": 1,
    "/use-slot": 1,
}

# 按钮行能放的 8 个工具（page.mjs 的 toolButtons，顺序固定）。哪些常驻、哪些收进「更多」
# 由设置 pinned_tools 决定，渲染在 tools.mjs。
TOOLBAR_KEYS = ["p039", "p041", "p042", "p040", "usage_export.open", "p043", "xp05", "xp06"]
TOOLBAR_TEST_IDS = ["usage-export-open", "diagnose-open", "auto-toggle", "alerts-toggle"]

TESTID_RE = re.compile(r'"data-testid":\s*"([^"]*)"\s*(\+)?')
PICK_OPTION_RE = re.compile(r'option\(\s*"[^"]*"\s*,\s*"[^"]*"\s*,\s*"([^"]+)"\s*\)')
ROUTE_RE = re.compile(r'"/[A-Za-z0-9/_?=&.\-]*')
BTN_RE = re.compile(r"h\(Btn,\s*")
T_KEY_RE = re.compile(r'(?<![A-Za-z0-9_$])t\("([^"]+)"')


def read(name):
    """读 ui/dist 下一个文件。"""
    with open(os.path.join(DIST, name), encoding="utf-8") as f:
        return f.read()


def sources():
    """ui/dist 里所有 .mjs 的 {文件名: 源码}。"""
    out = {}
    for name in sorted(os.listdir(DIST)):
        if name.endswith(".mjs"):
            out[name] = read(name)
    return out


def body_after(src, marker, stop):
    """marker 之后到 stop 之前的一段源码（都找不到就返回整段）。"""
    start = src.find(marker)
    if start < 0:
        return ""
    end = src.find(stop, start + len(marker))
    return src[start:end if end >= 0 else len(src)]


def statement_after(src, marker):
    """marker 处的这一条语句（到第一个行首的 }; 为止）。"""
    start = src.find(marker)
    if start < 0:
        return ""
    end = src.find("\n  };", start)
    return src[start:end + len("\n  };") if end >= 0 else len(src)]


def balanced_call(src, marker):
    """marker 处开始的一次调用，按括号配平取到调用结束（含右括号）。"""
    start = src.find(marker)
    if start < 0:
        return ""
    depth = 0
    for i in range(start, len(src)):
        ch = src[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return src[start:i + 1]
    return src[start:]


class TestIdsTest(unittest.TestCase):
    def test_static_and_suffix_ids_are_pinned(self):
        """静态 test id 和带后缀的前缀，一个不多一个不少。"""
        static, suffix = set(), set()
        for name, src in sources().items():
            for value, plus in TESTID_RE.findall(src):
                (suffix if plus else static).add(value)
            if name == "pick.mjs":
                # pick.mjs 的 test id 是 option(...) 第三个参数传进去的
                static.update(PICK_OPTION_RE.findall(src))
        self.assertEqual(static, STATIC_TEST_IDS)
        self.assertEqual(suffix, SUFFIX_TEST_IDS)


class RoutesTest(unittest.TestCase):
    def test_route_literals_are_pinned(self):
        """每个以 / 开头的字面量出现几次都要和 main 一样。"""
        found = collections.Counter()
        for src in sources().values():
            for literal in ROUTE_RE.findall(src):
                found[literal[1:]] += 1
        self.assertEqual(dict(found), ROUTES)


class ToolbarTest(unittest.TestCase):
    def toolbar(self):
        """tools 那一块（表格下面那排按钮）的源码。"""
        page = read("page.mjs")
        start = page.find("const toolButtons = {")
        self.assertGreaterEqual(start, 0, "toolButtons 那一块找得到")
        block = page[start:]
        return block[:block.find("\n  };\n")]

    def test_button_order_and_labels_are_pinned(self):
        """9 个按钮的顺序、第一个 t(...) 的键、带 test id 的那几个的顺序。"""
        block = self.toolbar()
        keys = []
        for chunk in BTN_RE.split(block)[1:]:
            hit = T_KEY_RE.search(chunk)
            keys.append(hit.group(1) if hit else "")
        self.assertEqual(keys, TOOLBAR_KEYS)
        self.assertEqual([value for value, _ in TESTID_RE.findall(block)], TOOLBAR_TEST_IDS)


class CardsTest(unittest.TestCase):
    def test_current_card_has_no_button(self):
        """「现在」卡上一个按钮都没有。"""
        body = body_after(read("cards.mjs"), "function CurrentCard", "function NextCard")
        self.assertTrue(body, "CurrentCard 找得到")
        # 没登录时的空状态是例外：顶卡里放「登录新账号」「备份当前」两个按钮（在最后一个分支里）。
        normal = body.split(": !data.current_email")[0]
        self.assertNotIn("Btn", normal)
        self.assertIn("Btn", body.split(": !data.current_email")[1])
        self.assertNotIn('"button"', body)

    def test_next_card_switch_still_asks_first(self):
        """「下一个」卡的切换按钮照旧，点了走确认框。"""
        cards = read("cards.mjs")
        body = body_after(cards, "function NextCard", "function CrewLine")
        self.assertIn('"next-switch"', body)
        self.assertIn('t("c090")', body)
        self.assertIn("onSwitch(next)", body)

        page = read("page.mjs")
        self.assertIn("onSwitch: requestSwitch", balanced_call(page, "h(NextCard"))
        self.assertIn('type: "switch"', statement_after(page, "const requestSwitch"))


if __name__ == "__main__":
    unittest.main()
