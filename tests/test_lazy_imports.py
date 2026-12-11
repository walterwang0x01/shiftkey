"""后台模块顶层不许 import 只在某个系统上有的模块：Windows 上 import 本文件不该失败。"""
from __future__ import annotations

import ast
import glob
import os
import unittest

import _support

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.join(os.path.dirname(HERE), "backend")

# 这几个模块只在某个系统上有（fcntl/termios/pty 是 POSIX 的，msvcrt/winreg 是 Windows 的）
ONLY_ONE_SYSTEM = ("fcntl", "msvcrt", "termios", "pty", "winreg")


def top_level_imports(path):
    """这个文件模块 body 里的 import 了哪些模块（函数和类里面的不算）。"""
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    names = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.append(node.module)
    return names


class LazyImportTests(unittest.TestCase):
    def test_no_backend_module_imports_a_one_system_module_at_the_top(self):
        paths = sorted(glob.glob(os.path.join(BACKEND, "*.py")))
        # 扫到 0 个文件也会「通过」，所以先钉住扫了多少个
        self.assertGreater(len(paths), 30, f"只扫到 {len(paths)} 个 backend 文件")
        for path in paths:
            for name in top_level_imports(path):
                root = name.split(".", 1)[0]
                self.assertNotIn(root, ONLY_ONE_SYSTEM,
                                 f"{os.path.basename(path)} 顶层 import 了 {name}")


if __name__ == "__main__":
    unittest.main()