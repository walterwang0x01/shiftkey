"""探测入口：PROBE_TCP_TARGETS 为空就不测连接，有值才测，写错的项不会让 /probe 崩。"""
from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

import _support  # noqa: F401

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from loopprobe import entry  # noqa: E402


class ProbeTargets(unittest.TestCase):
    def test_empty_means_skip(self):
        with mock.patch.dict(os.environ, {"PROBE_TCP_TARGETS": ""}):
            self.assertEqual(entry._targets(), [])
        with mock.patch.dict(os.environ):
            os.environ.pop("PROBE_TCP_TARGETS", None)
            self.assertEqual(entry._targets(), [])

    def test_comma_separated_items_are_trimmed(self):
        with mock.patch.dict(os.environ, {"PROBE_TCP_TARGETS": " a.example:22 , ,b.example:443"}):
            self.assertEqual(entry._targets(), ["a.example:22", "b.example:443"])

    def test_check_uses_host_and_port(self):
        with mock.patch.object(entry, "tcp", return_value="ok") as t:
            self.assertEqual(entry._check("a.example:22"), "ok")
            t.assert_called_once_with("a.example", 22)

    def test_bad_item_does_not_raise(self):
        self.assertEqual(entry._check("no-port"), "fail: bad target")
        self.assertEqual(entry._check("a.example:x"), "fail: bad target")


if __name__ == "__main__":
    unittest.main()
