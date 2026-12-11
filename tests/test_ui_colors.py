"""页面只许用 Kiro Crew 主题定义过的颜色名，不许写备用值、不许写死颜色。

这 43 个名字出自 Kiro Crew 的 first-load-shared 样式（深色在
`:root,[data-theme=dark],[data-theme=amber-dark]`，浅色在
`[data-theme=light],[data-theme=amber-light]`，两边都有的一共 59 个，其中 16 个
--diff-* / --json-* / --search-highlight* / --lightningcss-* 页面用不到）。
"""
from __future__ import annotations

import os
import re
import unittest

import _support  # noqa: F401  把 backend 加进 sys.path
from test_ui_css import CORE, effective

HERE = os.path.dirname(os.path.abspath(__file__))
DIST = os.path.join(os.path.dirname(HERE), "ui", "dist")

ALLOWED = {
    "--accent", "--accent-fg", "--accent-glow", "--accent-hover", "--accent-subtle",
    "--aim", "--aim-fg", "--aim-subtle", "--bg", "--bg-accent", "--bg-elevated",
    "--bg-hover", "--border", "--border-hover", "--border-strong", "--card", "--card-fg",
    "--card-hl", "--chrome", "--clarify", "--clarify-subtle", "--danger", "--danger-fg",
    "--danger-subtle", "--info", "--info-fg", "--muted", "--muted-fg", "--muted-strong",
    "--ok", "--ok-fg", "--ok-subtle", "--panel", "--panel-strong", "--ring", "--shadow-lg",
    "--shadow-md", "--shadow-sm", "--text", "--text-strong", "--warn", "--warn-fg",
    "--warn-subtle",
}

OLD_NAMES = {"--text-muted", "--chip", "--shadow", "--bg-subtle", "--scrim"}

VAR_RE = re.compile(r"var\((--[a-z0-9-]+)")
VAR_FALLBACK_RE = re.compile(r"var\(--[a-z0-9-]+,")
HARD_COLOR_RE = re.compile(r"#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(")
SCRIM = "rgba(0,0,0,.34)"


def sources():
    """ui/dist 下所有 .mjs 的 {文件名: 源码}。"""
    out = {}
    for name in sorted(os.listdir(DIST)):
        if name.endswith(".mjs"):
            with open(os.path.join(DIST, name), encoding="utf-8") as f:
                out[name] = f.read()
    return out


def names():
    """源码里所有 var(--名字) 用的名字（含重复）。"""
    found = []
    for src in sources().values():
        found.extend(VAR_RE.findall(src))
    return found


class NamesTest(unittest.TestCase):
    def test_only_theme_names(self):
        """每个 var(--名字) 都在那 43 个里。"""
        self.assertEqual(sorted({n for n in names() if n not in ALLOWED}), [])
        self.assertTrue(names(), "页面确实在用主题变量")

    def test_old_undefined_names_are_gone(self):
        """--text-muted / --chip / --shadow / --bg-subtle / --scrim 这五个旧名字一个不剩。"""
        self.assertEqual(sorted({n for n in names() if n in OLD_NAMES}), [])


class FallbackTest(unittest.TestCase):
    def test_no_fallback_values(self):
        """没有 var(--名字, 备用值) 这种写法。"""
        bad = {}
        for name, src in sources().items():
            hits = VAR_FALLBACK_RE.findall(src)
            if hits:
                bad[name] = hits
        self.assertEqual(bad, {})


class HardColorTest(unittest.TestCase):
    def test_only_the_one_rgba(self):
        """不许有 #十六进制、rgb()、hsl()；只有 .kf-mask 里那一处 rgba。"""
        bad = {}
        for name, src in sources().items():
            hits = [h for h in HARD_COLOR_RE.findall(src) if h != SCRIM[:5]]
            if name == "core.mjs":
                # core.mjs 里唯一允许的是 .kf-mask 的 rgba(0,0,0,.34)
                hits = [h for h in HARD_COLOR_RE.findall(src.replace(SCRIM, ""))]
            if hits:
                bad[name] = hits
        self.assertEqual(bad, {})
        with open(CORE, encoding="utf-8") as f:
            src = f.read()
        self.assertEqual(src.count(SCRIM), 1, "core.mjs 里只有一处 rgba(0,0,0,.34)")
        self.assertEqual(effective().get((None, ".kf-mask"), {}).get("background"), SCRIM)


if __name__ == "__main__":
    unittest.main()
