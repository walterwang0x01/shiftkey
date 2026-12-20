"""在伪终端里操作 kiro-cli 的区域选择列表。按键用一个画得一模一样的假 kiro-cli 来测，不碰真登录。"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

import _support

import profile_picker

HERE = os.path.dirname(os.path.abspath(__file__))
FAKE = [sys.executable, os.path.join(HERE, "fake_profile_tui.py")]

US = ("KiroProfile-us-east-1", _support.US_ARN)
EU = ("KiroProfile-eu-central-1", _support.EU_ARN)
OTHER_ARN = "arn:aws:codewhisperer:ap-southeast-1:123456789012:profile/NOTMINE001"

# kiro-cli 3.1.0 在伪终端里画出的一屏（2026-11-07 抓的，ARN 换成假的）
REAL_SCREEN = (
    "\x1b[?25l\r\x1b[2K\u25b0\u25b1\u25b1\u25b1\u25b1\u25b1\u25b1 Fetching profiles..."
    "\r\x1b[2K\x1b[1m?\x1b[0m Select an IAM Identity Center profile \u203a\r\n"
    f"\x1b[36m\u276f KiroProfile-us-east-1 (arn: {US[1]}) (active)\x1b[0m\r\n"
    f"  KiroProfile-eu-central-1 (arn: {EU[1]})\r\n"
)


def setUpModule():
    if os.name == "nt":
        raise unittest.SkipTest("profile picker drives a POSIX pseudo-terminal")


class ParseTests(unittest.TestCase):
    def test_real_screen(self):
        items = profile_picker.parse_menu(profile_picker.screen_text(REAL_SCREEN.encode()))
        self.assertEqual(items, [
            {"name": US[0], "arn": US[1], "region": "us-east-1", "active": True, "cursor": True},
            {"name": EU[0], "arn": EU[1], "region": "eu-central-1", "active": False, "cursor": False},
        ])
        self.assertEqual(profile_picker.cursor_index(items), 0)
        self.assertEqual(profile_picker.public(items[1])["label"], "欧洲 eu-central-1")

    def test_redraws_of_items_only_keep_the_last_screen(self):
        text = profile_picker.screen_text((REAL_SCREEN + (
            f"  KiroProfile-us-east-1 (arn: {US[1]}) (active)\r\n"
            f"\u276f KiroProfile-eu-central-1 (arn: {EU[1]})\r\n")).encode())
        items = profile_picker.parse_menu(text)
        self.assertEqual(len(items), 2)
        self.assertEqual(profile_picker.cursor_index(items), 1)

    def test_nothing_to_parse(self):
        self.assertEqual(profile_picker.parse_menu("Fetching profiles..."), [])
        self.assertEqual(profile_picker.parse_menu(profile_picker.PROMPT + "\n"), [])

    def test_lines_without_a_real_arn_are_ignored(self):
        text = (profile_picker.PROMPT + "\n\u276f Fake (arn: arn:aws:codewhisperer:us-east-1:1:profile/X)\n"
                f"  KiroProfile-eu-central-1 (arn: {EU[1]})\n")
        self.assertEqual([i["arn"] for i in profile_picker.parse_menu(text)], [EU[1]])

    def test_region_of(self):
        self.assertEqual(profile_picker.region_of(US[1]), "us-east-1")
        self.assertEqual(profile_picker.region_of("us-east-1"), "")

    def test_explain(self):
        self.assertIn("没开通 Kiro", profile_picker.explain("error: No profiles available for IdC user"))
        self.assertIn("没有登录", profile_picker.explain("error: You are not logged in"))
        self.assertIn("连不上 AWS", profile_picker.explain("dispatch failure (io error)"))
        self.assertIn("boom", profile_picker.explain("Fetching profiles...\nerror: boom"))


class DriveTests(unittest.TestCase):
    """真开伪终端，跑假的 kiro-cli。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="shiftkey-pty-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.result = os.path.join(self.tmp, "result")

    def fake(self, mode="normal", active=0, profiles=(US, EU)):
        import json
        env = mock.patch.dict(os.environ, {
            "FAKE_MODE": mode, "FAKE_ACTIVE": str(active), "FAKE_RESULT": self.result,
            "FAKE_PROFILES": json.dumps([list(p) for p in profiles]),
        })
        env.start()
        self.addCleanup(env.stop)

    def outcome(self):
        try:
            with open(self.result, encoding="utf-8") as f:
                return f.read()
        except OSError:
            return ""

    def test_list_reads_every_region_and_changes_nothing(self):
        self.fake(active=0)
        ok, msg, items = profile_picker.list_profiles("/unused", argv=FAKE)
        self.assertTrue(ok, msg)
        self.assertEqual([i["region"] for i in items], ["us-east-1", "eu-central-1"])
        self.assertEqual([i["active"] for i in items], [True, False])
        self.assertEqual(items[0]["label"], "美国 us-east-1")
        self.assertEqual(self.outcome(), "esc", "只看不选，按 Esc 退出")

    def test_select_moves_down(self):
        self.fake(active=0)
        self.assertEqual(profile_picker.select_profile("/unused", EU[1], argv=FAKE), (True, ""))
        self.assertEqual(self.outcome(), "chose " + EU[1])

    def test_select_moves_up(self):
        self.fake(active=1)
        self.assertEqual(profile_picker.select_profile("/unused", US[1], argv=FAKE), (True, ""))
        self.assertEqual(self.outcome(), "chose " + US[1])

    def test_select_the_one_already_under_the_cursor(self):
        self.fake(active=0)
        self.assertEqual(profile_picker.select_profile("/unused", US[1], argv=FAKE), (True, ""))
        self.assertEqual(self.outcome(), "chose " + US[1])

    def test_select_when_only_the_items_are_redrawn(self):
        self.fake(mode="items_only", active=0, profiles=(US, EU, ("KiroProfile-x", OTHER_ARN)))
        self.assertEqual(profile_picker.select_profile("/unused", OTHER_ARN, argv=FAKE), (True, ""))
        self.assertEqual(self.outcome(), "chose " + OTHER_ARN)

    def test_a_region_the_account_does_not_have_changes_nothing(self):
        self.fake(active=0)
        ok, msg = profile_picker.select_profile("/unused", OTHER_ARN, argv=FAKE)
        self.assertFalse(ok)
        self.assertIn("没有这个区域", msg)
        self.assertEqual(self.outcome(), "esc")

    def test_a_bad_arn_never_starts_kiro_cli(self):
        with mock.patch.object(profile_picker, "_session") as start:
            ok, _ = profile_picker.select_profile("/unused", "us-east-1; rm -rf /")
        self.assertFalse(ok)
        start.assert_not_called()

    def test_no_profiles_is_explained(self):
        self.fake(mode="no_profiles")
        ok, msg, items = profile_picker.list_profiles("/unused", argv=FAKE)
        self.assertFalse(ok)
        self.assertIn("没开通 Kiro", msg)
        self.assertEqual(items, [])

    def test_no_list_in_time_gives_up_and_stops_it(self):
        self.fake(mode="hang")
        made = []
        real = profile_picker._Pty

        class Spy(real):
            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                made.append(self)

        began = time.monotonic()
        with mock.patch.object(profile_picker, "_Pty", Spy):
            ok, _, _ = profile_picker.list_profiles("/unused", argv=FAKE, menu_timeout=1)
        self.assertFalse(ok)
        self.assertLess(time.monotonic() - began, 10)
        self.assertIsNotNone(made[0].proc.poll(), "等不到列表就要把它关掉")

    def test_accept_default_without_an_active_region_takes_the_first(self):
        self.fake(active=-1)
        self.assertEqual(profile_picker.accept_default("/unused", argv=FAKE), (True, "", US[1]))
        self.assertEqual(self.outcome(), "chose " + US[1])

    def test_accept_default_keeps_the_active_region(self):
        self.fake(active=1)
        self.assertEqual(profile_picker.accept_default("/unused", argv=FAKE), (True, "", EU[1]))

    def test_cannot_start(self):
        self.assertEqual(profile_picker.list_profiles("/unused", argv=["/nonexistent/kiro-cli"]),
                         (False, "启动不了 kiro-cli", []))


if __name__ == "__main__":
    unittest.main()
