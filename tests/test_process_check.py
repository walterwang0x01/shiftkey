"""process_check：用 /usr/bin/pgrep 看终端里有没有开着 kiro-cli 聊天。

沙箱里 /bin/ps 跑不了（Operation not permitted），pgrep 能跑。看得到、没开着、
看不到三种结果分开说；看不到时自动切换照旧等，但说法要如实。
"""
from __future__ import annotations

import subprocess
import tempfile
import shutil
import unittest
from unittest import mock

import _support
from _support import Proc, ROOT

import auto_switch
import i18n
import os_mac
import pool_state
import process_check
import settings
from test_auto_switch import EU, US, FakePicker, FakeStore


def fake_run(code=0, out="", raises=None):
    """假的 pgrep：记下参数，按给定退出码和输出回话。"""
    calls = []

    def runner(args, timeout):
        calls.append((list(args), timeout))
        if raises is not None:
            raise raises
        return Proc(code, out)

    runner.calls = calls
    return runner


class ZhCase(unittest.TestCase):
    """中文断言要稳定：每个用例前后把后台语言固定成中文。"""

    def setUp(self):
        self._lang = i18n.get_ui_lang()
        i18n.set_ui_lang("zh")
        self.addCleanup(i18n.set_ui_lang, self._lang)


class ScanTests(ZhCase):
    """退出码和解析：0 有、1 一个都没有、别的都算看不到。"""

    def test_exit_zero_parses_the_lines(self):
        out = ("101 /Users/test/.local/bin/kiro-cli acp --agent-engine v2\n"
               "102 /Users/test/.local/bin/kiro-cli whoami\n"
               "103 grep kiro-cli chat\n")
        result = process_check.scan(runner=fake_run(0, out))
        self.assertTrue(result.seen)
        self.assertIs(process_check.chat_running(result), False)
        self.assertEqual(process_check.counts(result), (1, 0))
        # 多一行终端里的聊天就算开着
        result = process_check.scan(runner=fake_run(0, out + "104 /Users/test/.local/bin/kiro-cli chat\n"))
        self.assertIs(process_check.chat_running(result), True)
        self.assertEqual(process_check.counts(result), (1, 1))

    def test_exit_one_with_no_output_means_nothing_is_running(self):
        result = process_check.scan(runner=fake_run(1, ""))
        self.assertTrue(result.seen)
        self.assertIs(process_check.chat_running(result), False)
        self.assertEqual(process_check.counts(result), (0, 0))
        self.assertEqual(process_check.why(result), "")

    def test_other_exit_codes_are_unseen_with_the_code(self):
        for code in (2, 3):
            result = process_check.scan(runner=fake_run(code))
            self.assertFalse(result.seen)
            self.assertIsNone(process_check.chat_running(result))
            self.assertIsNone(process_check.counts(result))
            self.assertIn(str(code), process_check.why(result))

    def test_timeout_is_unseen(self):
        result = process_check.scan(
            runner=fake_run(raises=subprocess.TimeoutExpired(["pgrep"], 5)))
        self.assertFalse(result.seen)
        self.assertIsNone(process_check.chat_running(result))
        self.assertIn("超时", process_check.why(result))

    def test_runner_that_cannot_start_is_unseen(self):
        result = process_check.scan(runner=fake_run(raises=OSError("no such file")))
        self.assertFalse(result.seen)
        self.assertIsNone(process_check.chat_running(result))
        self.assertIn("跑不起来", process_check.why(result))

    def test_pgrep_is_called_with_the_fixed_arguments(self):
        runner = fake_run(1, "")
        process_check.scan(runner=runner)
        self.assertEqual(runner.calls[0][0], ["/usr/bin/pgrep", "-lf", "kiro-cli"])


class AutoSwitchWiringTests(ZhCase):
    """看不到程序时，自动切换照旧等，但说明要如实写「看不到正在跑的程序」。"""

    def setUp(self):
        super().setUp()
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        store = FakeStore()
        state = pool_state.PoolState(store, "kiro-cli", FakePicker(store), root=self.root,
                                     clock=lambda: 1000, today="2026-11-25",
                                     notifier=lambda text: None)
        self.auto = auto_switch.AutoSwitch(
            state, lambda: (True, "", {"used": 960, "limit": 1000, "percentage": 96,
                                       "resets": "2026-12-01", "plan": "KIRO PRO",
                                       "overage": "disabled"}),
            terminal=auto_switch.terminal_busy, crew=lambda: "", clock=lambda: 1000,
            today="2026-11-25", notifier=lambda text: None,
            idle_sleep=lambda seconds: None)
        settings.save({"auto_switch": True}, self.root)

    def test_unseen_processes_are_named_in_the_waiting_detail(self):
        with mock.patch.object(process_check, "scan",
                               return_value=process_check.Scan(process_check.KIND_TIMEOUT)):
            data = self.auto.check_once()
        self.assertEqual(data["status"], "waiting")
        self.assertIn("看不到正在跑的程序", data["detail"])
        self.assertNotIn("终端里开着 kiro-cli", data["detail"])
        self.assertEqual(self.auto.state.store.arn, US)


class SplitTests(unittest.TestCase):
    """程序带空格的路径也要认得出：/Applications/Kiro CLI.app/... 这种。"""

    def chat(self, line):
        return process_check._is_chat(*os_mac._split(line))

    def test_path_with_spaces_counts(self):
        self.assertTrue(self.chat("4242 /Applications/Kiro CLI.app/Contents/MacOS/kiro-cli chat"))

    def test_the_same_path_with_acp_does_not_count(self):
        self.assertFalse(self.chat("4242 /Applications/Kiro CLI.app/Contents/MacOS/kiro-cli acp"))

    def test_a_plain_path_without_arguments_counts(self):
        self.assertTrue(self.chat("4242 /Users/test/.local/bin/kiro-cli"))

    def test_plain_names(self):
        self.assertTrue(self.chat("4242 kiro-cli chat"))
        self.assertFalse(self.chat("4242 kiro-cli acp"))

    def test_grep_lookalikes_do_not_count(self):
        self.assertFalse(self.chat("4242 grep kiro-cli chat"))
        self.assertFalse(self.chat("4242 /usr/bin/grep -f /Users/test/kiro-cli"))

    def test_counts_still_see_acp_and_terminal_chats(self):
        out = ("1 /Applications/Kiro CLI.app/Contents/MacOS/kiro-cli acp\n"
               "2 /Applications/Kiro CLI.app/Contents/MacOS/kiro-cli chat\n")
        result = process_check.scan(runner=fake_run(0, out))
        self.assertEqual(process_check.counts(result), (1, 1))


class ProcessGuardTests(unittest.TestCase):
    """不传 runner 就调 scan() 的测试要被记成失败，不能真跑 pgrep。"""

    def test_a_test_that_calls_real_pgrep_fails_itself(self):
        class Leak(unittest.TestCase):
            def test_calls_real_pgrep(self):
                process_check.scan()      # 守门记一笔再抛错，scan 把它当成看不到

        result = unittest.TestResult()
        Leak("test_calls_real_pgrep").run(result)
        self.assertFalse(result.wasSuccessful())
        self.assertEqual(len(result.errors), 1)
        self.assertIn(_support._KIND_TEXT["os"], result.errors[0][1])
        # 收尾已清空，不串到别的用例
        self.assertEqual(_support.FORBIDDEN_OS_CALLS, [])


class StaticTests(unittest.TestCase):
    """后台代码里不许再用 ps 看进程。"""

    def test_backend_does_not_shell_out_to_ps(self):
        run = subprocess.run(["git", "grep", "-n", "-I", "-E", '"ps"|/bin/ps|-axo',
                              "--", "backend"],
                             cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(run.stdout, "")


if __name__ == "__main__":
    unittest.main()
