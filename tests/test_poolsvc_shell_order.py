"""管理页外壳（App.jsx 的 Shell）：用到的局部常量必须先声明再用。
const 在声明之前读会抛 ReferenceError（暂时性死区），整个页面登录后变成空白，浏览器控制台才看得到。"""
import re
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_web_src as W

NAMES = ("person", "isAdmin", "kp", "kpEnabled", "cur0", "cur", "forced", "route", "go")


class ShellDeclarationOrderTest(unittest.TestCase):
    def setUp(self):
        src = W.src("App.jsx")
        start = src.index("function Shell(")
        self.body = src[start:src.index("\nexport default function App(", start)]

    def test_locals_are_declared_before_first_use(self):
        for name in NAMES:
            m = re.search(r"\bconst (?:\[\s*)?%s\b" % re.escape(name), self.body)
            self.assertIsNotNone(m, name)
            first_use = re.search(r"(?<![\w.'\"])%s\b(?!\s*[:=](?!=))" % re.escape(name), self.body[:m.start()])
            self.assertIsNone(first_use, "%s 在声明前就被用了：%r" % (
                name, self.body[max(0, first_use.start() - 40):first_use.end() + 20] if first_use else ""))


if __name__ == "__main__":
    unittest.main()
