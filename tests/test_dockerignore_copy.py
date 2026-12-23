"""Dockerfile 里每条 COPY 的源路径，都不能被 .dockerignore 排除（否则镜像构建报 not found）。

规则按 docker：逐行从上到下，最后一条匹配的生效，以 ! 开头是放行。
"""
from __future__ import annotations

import os
import re
import unittest

import _support  # noqa: F401  测试进程防护

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _regex(pattern: str) -> "re.Pattern[str]":
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif pattern[i] == "*":
            out += "[^/]*"
            i += 1
        elif pattern[i] == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(pattern[i])
            i += 1
    return re.compile("^" + out + "$")


def _ignored(path: str, rules: list) -> bool:
    ignored = False
    for negate, rx in rules:
        if rx.match(path):
            ignored = not negate
    return ignored


def _rules() -> list:
    rules = []
    with open(os.path.join(ROOT, ".dockerignore"), encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            negate = line.startswith("!")
            rules.append((negate, _regex(line.lstrip("!").strip("/"))))
    return rules


def _copy_sources() -> list:
    sources = []
    with open(os.path.join(ROOT, "Dockerfile"), encoding="utf-8") as f:
        for line in f:
            parts = line.split()
            if parts and parts[0].upper() == "COPY":
                args = [p for p in parts[1:] if not p.startswith("--")]
                sources.extend(a.strip("/") for a in args[:-1])
    return sources


class DockerignoreCopyTest(unittest.TestCase):
    def test_copy_sources_found(self):
        self.assertTrue(_copy_sources())

    def test_no_copy_source_is_ignored(self):
        rules = _rules()
        for src in _copy_sources():
            self.assertFalse(_ignored(src, rules), f"COPY {src} 被 .dockerignore 排除")

    def test_rule_reader_catches_exclusion(self):
        rules = [(False, _regex("*")), (True, _regex("poolsvc"))]
        self.assertTrue(_ignored("backend", rules))
        self.assertFalse(_ignored("poolsvc", rules))


if __name__ == "__main__":
    unittest.main()
