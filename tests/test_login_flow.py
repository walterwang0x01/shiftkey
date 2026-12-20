"""登录流程：只测解析与状态机，永远不真的跑 logout / login。"""
from __future__ import annotations

import io
import os
import threading
import time
import unittest

import _support
from _support import WHOAMI, FakeProc, TempCase

import login_flow

ORIGINAL_EMAIL = "test.user@example.com"
NEW_EMAIL = "new.person@example.com"

REAL_OUTPUT = (
    "Opening this URL in your browser:\n"
    "https://device.sso.us-east-1.amazonaws.com/\n\n"
    "Then enter the code: ABCD-EFGH\n"
)

ANSI_OUTPUT = "\x1b[1;32mVisit \x1b[0mhttps://example.com/device?x=1\x1b[0m\ncode: WXYZ-1234\n"

# kiro-cli 2.37 没有终端时的真实输出（2026-11-03 实测，验证码和网址换成了假的）
KIRO_CLI_OUTPUT = (
    "\n"
    "Confirm the following code in the browser\n"
    "Code: QRST-5678\n"
    "\n"
    "Open this URL: https://d-1234567890.awsapps.com/start/#/device?user_code=QRST-5678\n"
    "\x1b[?25l\r\u25b0\u25b1\u25b1\u25b1\u25b1\u25b1\u25b1 Logging in...\r"
    "\u25b0\u25b0\u25b1\u25b1\u25b1\u25b1\u25b1 Logging in...\n"
)

# 带 --license 又没有终端时，kiro-cli 2.37 打出这一行就退出（2026-11-03 实测）
LICENSE_ERROR = ("error: No region was given. To sign in without a terminal, pass "
                 "--identity-provider and --region, and leave out --license.\n")

# 网络断了，kiro-cli 2.37 去拿登录验证码时打出这一行就退出（2026-11-04 用户截图原文）
NETWORK_ERROR = ("error: dispatch failure (io error): an i/o error occurred: error sending "
                 "request for url (https://oidc.us-east-1.amazonaws.com/client/register)\n")


def whoami_for(email):
    return (
        '{"accountType":"IamIdentityCenter",'
        '"startUrl":"https://d-1234567890.awsapps.com/start/",'
        f'"region":"us-east-1","email":"{email}"}}\n'
        "\n"
        "Profile:\n"
        "KiroProfile-eu-central-1\n"
        "arn:aws:codewhisperer:eu-central-1:123456789012:profile/ABCDEF123456\n"
    )


class SwitchableCli:
    """假的 kiro-cli：whoami 跟着当前登录的邮箱走。"""

    def __init__(self, email):
        self.email = email
        self.calls = []

    def __call__(self, args, inp=None):
        self.calls.append(list(args))
        return _support.Proc(0, whoami_for(self.email))


class ParseTests(unittest.TestCase):
    def test_finds_url_and_code(self):
        parsed = login_flow.parse_device_flow(REAL_OUTPUT)
        self.assertEqual(parsed["url"], "https://device.sso.us-east-1.amazonaws.com/")
        self.assertEqual(parsed["code"], "ABCD-EFGH")

    def test_strips_ansi(self):
        parsed = login_flow.parse_device_flow(ANSI_OUTPUT)
        self.assertEqual(parsed["url"], "https://example.com/device?x=1")
        self.assertEqual(parsed["code"], "WXYZ-1234")
        self.assertNotIn("\x1b", "".join(parsed["raw"]))

    def test_unparseable_keeps_raw_lines(self):
        parsed = login_flow.parse_device_flow("something went sideways\nno url here")
        self.assertEqual(parsed["url"], "")
        self.assertEqual(parsed["code"], "")
        self.assertEqual(parsed["raw"], ["something went sideways", "no url here"])

    def test_real_kiro_cli_output(self):
        parsed = login_flow.parse_device_flow(KIRO_CLI_OUTPUT)
        self.assertEqual(parsed["url"],
                         "https://d-1234567890.awsapps.com/start/#/device?user_code=QRST-5678")
        self.assertEqual(parsed["code"], "QRST-5678")
        self.assertNotIn("\x1b", "".join(parsed["raw"]))

    def test_raw_is_capped_at_twenty_lines(self):
        parsed = login_flow.parse_device_flow("\n".join(f"line {i}" for i in range(50)))
        self.assertEqual(len(parsed["raw"]), 20)
        self.assertEqual(parsed["raw"][-1], "line 49")

    def test_spinner_frames_collapse_to_one_line(self):
        parsed = login_flow.parse_device_flow(KIRO_CLI_OUTPUT)
        self.assertEqual(parsed["raw"], [
            "Confirm the following code in the browser",
            "Code: QRST-5678",
            "Open this URL: https://d-1234567890.awsapps.com/start/#/device?user_code=QRST-5678",
            "Logging in...",
        ])

    def test_an_error_after_a_long_spinner_stays_in_view(self):
        frames = "".join("\r" + "\u25b0" * (i % 7 + 1) + "\u25b1" * (6 - i % 7) + " Fetching profiles..."
                         for i in range(60))
        parsed = login_flow.parse_device_flow(
            KIRO_CLI_OUTPUT + frames + "\nerror: No profiles available for IdC user\n")
        self.assertEqual(parsed["raw"][-2:], ["Fetching profiles...",
                                              "error: No profiles available for IdC user"])
        self.assertLessEqual(len(parsed["raw"]), 6, "转圈的每一帧不能各占一行")
        self.assertEqual(parsed["code"], "QRST-5678")


class NetworkFailureTests(unittest.TestCase):
    """认出「连不上网」的报错，并说出连不上的是哪台服务器。"""

    def test_names_the_server_kiro_cli_could_not_reach(self):
        self.assertEqual(login_flow.network_failure_host(NETWORK_ERROR.splitlines()),
                         "oidc.us-east-1.amazonaws.com")

    def test_names_the_failing_server_not_the_login_link(self):
        lines = (KIRO_CLI_OUTPUT + "error: dispatch failure (io error): error sending request "
                 "for url (https://oidc.us-east-1.amazonaws.com/token)\n").splitlines()
        self.assertEqual(login_flow.network_failure_host(lines), "oidc.us-east-1.amazonaws.com")

    def test_without_an_address_still_says_aws(self):
        self.assertEqual(login_flow.network_failure_host(["error: dispatch failure (timeout)"]),
                         "AWS")

    def test_other_output_is_not_a_network_failure(self):
        self.assertEqual(login_flow.network_failure_host(KIRO_CLI_OUTPUT.splitlines()), "")
        self.assertEqual(login_flow.network_failure_host(LICENSE_ERROR.splitlines()), "")
        self.assertEqual(login_flow.network_failure_host(
            ["error: No profiles available for IdC user"]), "")


class FakePicker:
    """假的 profile_picker：accept_default 时像 kiro-cli 那样，在单独 HOME 里选上一个 Kiro 区域。"""

    def __init__(self, case):
        self.case = case
        self.calls = []
        self.result = (True, "", _support.EU_ARN)

    def accept_default(self, cli_path, home=None, **kw):
        self.calls.append(home)
        ok, _, arn = self.result
        if ok:
            _support.set_profile(self.case.store.staged_db_path(home), arn)
            self.case.staged_who[0] = _support.whoami_text(self.case.staged_email, arn)
        return self.result


class FlowCase(TempCase):
    def setUp(self):
        super().setUp()
        self.cli = SwitchableCli(ORIGINAL_EMAIL)
        self.store.cli_runner = self.cli
        self.spawned = []
        self.clock_now = [1000.0]
        self.picker = FakePicker(self)
        self.staged_email = ""

        # 真钥匙串被 use_account 换掉后，whoami 会跟着报那个账号的邮箱
        real_use = self.store.use_account

        def use(name):
            result = real_use(name)
            if result[0]:
                self.cli.email = self.store.backup_email(name)
            return result

        self.store.use_account = use

        self.spawn_envs = []
        self.staged_who = ['{"account":null}\n']    # 单独 HOME 里还没登录
        self.cli_calls = []

        self.spawn_output = [REAL_OUTPUT]

        def spawn(args, env=None):
            proc = FakeProc(self.spawn_output[0])
            self.spawned.append((args, proc))
            self.spawn_envs.append(env)
            return proc

        def runner(args, inp=None, env=None):
            self.cli_calls.append((list(args), env))
            if env is not None:                     # 单独 HOME 里的 whoami
                return _support.Proc(0, self.staged_who[0])
            return _support.Proc(0, WHOAMI)

        # 假的「关掉无痕窗口」：只记下关了哪个窗口号（不跑真的 osascript）
        self.closed = []

        self.flow = login_flow.LoginFlow(
            self.store, "/fake/kiro-cli", spawn=spawn, runner=runner,
            clock=lambda: self.clock_now[0], window_closer=self.closed.append,
            picker=self.picker,
        )

    def wait_lines(self, sid):
        for _ in range(40):
            session = self.flow.poll(sid)
            if session["url"] or session["raw"]:
                return session
            time.sleep(0.01)
        return self.flow.poll(sid)

    def staging(self, sid):
        return self.flow._sessions[sid]["_staging"]

    def stage_login(self, sid, email, token="NEW-TOKEN", devreg="NEW-DEVREG", region=True):
        """模拟 kiro-cli 在单独 HOME 里登录完成：写那里的数据库，whoami 报新邮箱。

        region=False：登上了，但 kiro-cli 还没选 Kiro 区域（数据库里没有那一行，whoami 没有 Profile）。
        """
        db = self.store.staged_db_path(self.staging(sid))
        os.makedirs(os.path.dirname(db), exist_ok=True)
        rows = []
        if token:
            rows.append(("kirocli:odic:token", token))
        if devreg:
            rows.append(("kirocli:odic:device-registration", devreg))
        state = None if region else [r for r in _support.STATE_ROWS
                                     if r[0] != "api.codewhisperer.profile"]
        _support.make_db(db, auth_rows=rows, state_rows=state)
        self.staged_email = email
        self.staged_who[0] = whoami_for(email) if region else _support.whoami_text(email)


class StartTests(FlowCase):
    def test_start_passes_the_login_region_and_leaves_out_license(self):
        ok, msg, session = self.flow.start(region="ap-southeast-1",
                                           start_url="https://d-1.awsapps.com/start/")
        self.assertTrue(ok, msg)
        self.assertEqual(session["status"], "waiting")
        args, _ = self.spawned[0]
        self.assertIn("--use-device-flow", args)
        self.assertEqual(args[args.index("--region") + 1], "ap-southeast-1")
        self.assertEqual(args[args.index("--identity-provider") + 1],
                         "https://d-1.awsapps.com/start/")
        self.assertNotIn("--license", args, "没有终端时带 --license，kiro-cli 会直接退出")

    def test_second_start_is_refused_while_waiting(self):
        self.flow.start()
        ok, msg, _ = self.flow.start()
        self.assertFalse(ok)
        self.assertIn("已经有一个", msg)

    def test_starting_does_not_wait_for_another_whoami(self):
        self.store.current_for_display()             # 页面打开时已经查过当前账号
        before = len(self.cli.calls)
        ok, msg, _ = self.flow.start(mode="add")
        self.assertTrue(ok, msg)
        self.assertEqual(len(self.cli.calls), before, "登录没变，开始登录不用再等一次 whoami")

    def test_unknown_mode_is_refused(self):
        # 原来的「换区域」（退出当前账号、换登录区域重登）已经去掉
        for mode in ("whatever", "region"):
            ok, msg, session = self.flow.start(mode=mode)
            self.assertFalse(ok, mode)
            self.assertIn("模式", msg)
            self.assertIsNone(session)
        self.assertEqual(self.spawned, [])
        self.assertNotIn("logout", [a[-1] for a, _ in self.cli_calls])


class PollTests(FlowCase):
    def test_parses_url_and_code_from_process_output(self):
        ok, _, session = self.flow.start()
        self.assertTrue(ok)
        session = self.wait_lines(session["id"])
        self.assertEqual(session["url"], "https://device.sso.us-east-1.amazonaws.com/")
        self.assertEqual(session["code"], "ABCD-EFGH")

    def test_poll_unknown_session(self):
        self.assertIsNone(self.flow.poll("999"))

    def test_public_payload_has_no_secret_fields(self):
        ok, _, session = self.flow.start()
        self.assertEqual(set(session),
                         {"id", "status", "mode", "region", "start_url", "original_email",
                          "email", "saved_as", "message", "url", "code", "raw"})


class ProcessExitTests(FlowCase):
    """登录进程退出但没登上。"""

    def test_kiro_cli_error_is_kept_for_the_page(self):
        self.spawn_output[0] = LICENSE_ERROR
        ok, _, session = self.flow.start(mode="add")
        self.assertTrue(ok)
        self.spawned[0][1].alive = False
        for _ in range(40):                       # 等读输出的线程读完
            if self.flow._sessions[session["id"]]["_lines"]:
                break
            time.sleep(0.01)
        result = self.flow.poll(session["id"])
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["code"], "")
        self.assertIn("leave out --license", "\n".join(result["raw"]))

    def test_add_mode_leaves_current_account_alone(self):
        ok, _, session = self.flow.start(mode="add")
        self.assertTrue(ok)
        home = self.staging(session["id"])
        self.spawned[0][1].alive = False
        result = self.flow.poll(session["id"])
        self.assertEqual(result["status"], "failed")
        self.assertIn("没受影响", result["message"])
        self.assertFalse(os.path.exists(home), "单独 HOME 里可能有令牌，必须删掉")
        self.assertEqual(self.kc.writes, [])
        self.assertEqual(self.store.names(), [])
        self.assertEqual(self.store.current()["email"], ORIGINAL_EMAIL)


class AddModeTests(FlowCase):
    """登录新账号：在单独的 HOME 里登录，当前账号自始至终不动。"""

    def setUp(self):
        super().setUp()
        self.original_kc = dict(self.kc.items)
        self.original_kv = _support.read_kv(self.db)
        self.use_calls = []
        real_use = self.store.use_account

        def use(name):
            self.use_calls.append(name)
            return real_use(name)

        self.store.use_account = use

    def start_add(self):
        ok, msg, session = self.flow.start(mode="add", region="us-east-1",
                                           start_url="https://d-1.awsapps.com/start/")
        self.assertTrue(ok, msg)
        return session

    def assert_current_untouched(self):
        self.assertEqual(self.kc.writes, [], "不许写钥匙串")
        self.assertEqual(self.kc.items, self.original_kc)
        self.assertEqual(_support.read_kv(self.db), self.original_kv, "不许动真实数据库")
        self.assertEqual(self.use_calls, [], "不许切换账号")
        self.assertEqual(self.store.current()["email"], ORIGINAL_EMAIL)

    def test_start_does_not_back_up_or_log_out(self):
        session = self.start_add()
        self.assertEqual(session["status"], "waiting")
        self.assertEqual(self.store.names(), [], "登录新账号不备份当前账号")
        self.assertNotIn("logout", [a[-1] for a, _ in self.cli_calls])

        args, _ = self.spawned[0]
        self.assertIn("--use-device-flow", args)
        self.assertEqual(args[args.index("--identity-provider") + 1],
                         "https://d-1.awsapps.com/start/")
        home = self.staging(session["id"])
        self.assertEqual(self.spawn_envs[0]["HOME"], home)
        self.assertEqual(os.path.dirname(home), self.flow.staging_root)
        if os.name != "nt":
            self.assertEqual(os.stat(home).st_mode & 0o777, 0o700)
        self.assert_current_untouched()

    def test_waiting_until_the_staged_login_finishes(self):
        session = self.start_add()
        self.assertEqual(self.flow.poll(session["id"])["status"], "waiting")
        staged_whoami = [env for _, env in self.cli_calls if env is not None]
        self.assertTrue(staged_whoami, "要在单独 HOME 里查 whoami")
        self.assertEqual(staged_whoami[0]["HOME"], self.staging(session["id"]))

    def test_saves_new_account_and_keeps_current(self):
        session = self.start_add()
        home = self.staging(session["id"])
        self.stage_login(session["id"], NEW_EMAIL)
        result = self.flow.poll(session["id"])

        self.assertEqual(result["status"], "added", result["message"])
        self.assertEqual(result["saved_as"], "new.person")
        self.assertIn("new.person", result["message"])
        self.assertIn("没变", result["message"])
        self.assertTrue(self.store.exists("new.person"))
        self.assertEqual(self.store.backup_email("new.person"), NEW_EMAIL)
        self.assertEqual(self.store.read_token_bytes("new.person"), b"NEW-TOKEN")
        self.assertEqual(self.store.read_devreg_bytes("new.person"), b"NEW-DEVREG")
        self.assertFalse(os.path.exists(home), "单独 HOME 用完要删掉")
        self.assertTrue(self.spawned[0][1].terminated)
        self.assert_current_untouched()

    def test_switching_to_the_added_account_later_works(self):
        session = self.start_add()
        self.stage_login(session["id"], NEW_EMAIL)
        self.assertEqual(self.flow.poll(session["id"])["status"], "added")
        ok, msg = self.store.use_account("new.person")
        self.assertTrue(ok, msg)
        self.assertEqual(_support.read_kv(self.db)["kirocli:odic:token"],
                         b"NEW-TOKEN".hex().upper())

    def test_same_account_is_not_saved_again(self):
        session = self.start_add()
        home = self.staging(session["id"])
        self.stage_login(session["id"], ORIGINAL_EMAIL)
        result = self.flow.poll(session["id"])
        self.assertEqual(result["status"], "failed")
        self.assertIn("无痕窗口", result["message"])
        self.assertIn("切换区域", result["message"])
        self.assertEqual(self.store.names(), [])
        self.assertFalse(os.path.exists(home))
        self.assert_current_untouched()

    def test_email_of_an_existing_backup_is_not_saved_again(self):
        self.store.save_account("someone", whoami_text=whoami_for(NEW_EMAIL))
        session = self.start_add()
        self.stage_login(session["id"], NEW_EMAIL)
        result = self.flow.poll(session["id"])
        self.assertEqual(result["status"], "failed")
        self.assertIn("已经存过了", result["message"])
        self.assertIn("「someone」", result["message"])
        self.assertEqual(self.store.names(), ["someone"])

    def test_same_account_in_another_region_is_not_waited_for_or_saved(self):
        # 美国、欧洲是同一个账号的两个区域：一看出是同一个账号就停，不用等它选区域
        session = self.start_add()
        self.stage_login(session["id"], ORIGINAL_EMAIL, region=False)
        result = self.flow.poll(session["id"])
        self.assertEqual(result["status"], "failed")
        self.assertIn("切换区域", result["message"])
        self.assertEqual(self.picker.calls, [])
        self.assertEqual(self.store.names(), [])
        self.assert_current_untouched()

    def test_logged_in_but_no_region_yet_keeps_waiting(self):
        session = self.start_add()
        self.stage_login(session["id"], NEW_EMAIL, region=False)
        result = self.flow.poll(session["id"])
        self.assertEqual(result["status"], "waiting")
        self.assertEqual(result["email"], NEW_EMAIL, "页面要能显示「已登上，正在选区域」")
        self.assertEqual(self.store.names(), [], "没选区域的登录不存")
        self.assertFalse(self.spawned[0][1].terminated, "kiro-cli 还在选区域，不能停")
        self.assertEqual(self.picker.calls, [])

    def test_kiro_cli_exits_without_a_region_then_its_default_is_taken(self):
        session = self.start_add()
        home = self.staging(session["id"])
        self.stage_login(session["id"], NEW_EMAIL, region=False)
        self.spawned[0][1].alive = False
        result = self.flow.poll(session["id"])
        self.assertEqual(result["status"], "added", result["message"])
        self.assertEqual(self.picker.calls, [home], "在单独 HOME 里选，不碰当前账号")
        self.assertEqual(self.store.backup_profile("new.person")["arn"], _support.EU_ARN)
        self.assertIn("欧洲 eu-central-1", result["message"])
        self.assertFalse(os.path.exists(home))
        self.assert_current_untouched()

    def test_waiting_too_long_for_a_region_takes_the_default(self):
        session = self.start_add()
        self.stage_login(session["id"], NEW_EMAIL, region=False)
        self.assertEqual(self.flow.poll(session["id"])["status"], "waiting")
        self.clock_now[0] += login_flow.PROFILE_WAIT + 1
        result = self.flow.poll(session["id"])
        self.assertEqual(result["status"], "added", result["message"])
        self.assertTrue(self.spawned[0][1].terminated)
        self.assertEqual(len(self.picker.calls), 1)

    def test_no_region_in_the_end_saves_nothing(self):
        self.picker.result = (False, "kiro-cli 没列出区域", "")
        session = self.start_add()
        home = self.staging(session["id"])
        self.stage_login(session["id"], NEW_EMAIL, region=False)
        self.spawned[0][1].alive = False
        result = self.flow.poll(session["id"])
        self.assertEqual(result["status"], "failed")
        self.assertIn("没能选好 Kiro 区域", result["message"])
        self.assertIn("kiro-cli 没列出区域", result["message"])
        self.assertEqual(self.store.names(), [])
        self.assertFalse(os.path.exists(home))
        self.assert_current_untouched()

    def test_added_message_names_the_region(self):
        session = self.start_add()
        self.stage_login(session["id"], NEW_EMAIL)
        result = self.flow.poll(session["id"])
        self.assertIn("「new.person」（欧洲 eu-central-1）", result["message"])
        self.assertEqual(self.picker.calls, [], "kiro-cli 自己选好了，不用补")

    def test_save_failure_leaves_no_backup(self):
        session = self.start_add()
        self.stage_login(session["id"], NEW_EMAIL, token="")     # 新登录里没有令牌
        result = self.flow.poll(session["id"])
        self.assertEqual(result["status"], "failed")
        self.assertIn("保存失败", result["message"])
        self.assertEqual(self.store.names(), [])
        self.assert_current_untouched()

    def test_email_mismatch_removes_backup(self):
        real_save = self.store.save_from_home

        def save(name, home, whoami_text):
            result = real_save(name, home, whoami_text)
            with open(os.path.join(self.store.acct_dir(name), "whoami.json"),
                      "w", encoding="utf-8") as f:
                f.write(whoami_for("someone.else@example.com"))
            return result

        self.store.save_from_home = save
        session = self.start_add()
        self.stage_login(session["id"], NEW_EMAIL)
        result = self.flow.poll(session["id"])
        self.assertEqual(result["status"], "failed")
        self.assertIn("邮箱对不上", result["message"])
        self.assertEqual(self.store.names(), [])

    def test_cancel_keeps_current_and_cleans_up(self):
        session = self.start_add()
        home = self.staging(session["id"])
        result = self.flow.cancel(session["id"])
        self.assertEqual(result["status"], "cancelled")
        self.assertIn("没受影响", result["message"])
        self.assertFalse(os.path.exists(home))
        self.assertTrue(self.spawned[0][1].terminated)
        self.assert_current_untouched()

    def test_timeout_keeps_current_and_cleans_up(self):
        session = self.start_add()
        home = self.staging(session["id"])
        self.clock_now[0] += self.flow.timeout + 1
        result = self.flow.poll(session["id"])
        self.assertEqual(result["status"], "timeout")
        self.assertIn("没受影响", result["message"])
        self.assertFalse(os.path.exists(home))
        self.assert_current_untouched()

    def test_leftover_staging_from_a_crash_is_cleared(self):
        os.makedirs(os.path.join(self.flow.staging_root, "add-old"), mode=0o700)
        session = self.start_add()
        self.assertEqual(os.listdir(self.flow.staging_root),
                         [os.path.basename(self.staging(session["id"]))])

    def test_add_mode_success_is_final(self):
        session = self.start_add()
        self.stage_login(session["id"], NEW_EMAIL)
        self.flow.poll(session["id"])
        self.assertEqual(self.flow.poll(session["id"])["status"], "added")


class PrivateWindowTests(FlowCase):
    """为登录新账号开的无痕窗口：只给还在等批准的 add 登录开，登录一结束就关掉。"""

    start_add = AddModeTests.start_add

    def test_only_a_waiting_add_login_can_open_one(self):
        self.assertFalse(self.flow.can_open_private("999"))
        session = self.start_add()
        self.assertTrue(self.flow.can_open_private(session["id"]))
        self.flow.cancel(session["id"])
        self.assertFalse(self.flow.can_open_private(session["id"]), "结束了就不再开")

    def test_window_opened_after_the_login_ended_is_closed_at_once(self):
        session = self.start_add()
        self.flow.cancel(session["id"])
        self.flow.remember_private_window(session["id"], 9)
        self.assertEqual(self.closed, [9])

    def test_no_window_id_means_nothing_to_remember(self):
        session = self.start_add()
        self.flow.remember_private_window(session["id"], None)
        self.flow.cancel(session["id"])
        self.assertEqual(self.closed, [])

    def test_every_ending_closes_the_window(self):
        def approve_new(sid):
            self.stage_login(sid, NEW_EMAIL)
            return self.flow.poll(sid)

        def approve_same(sid):                       # 登上的还是现在这个号
            self.stage_login(sid, ORIGINAL_EMAIL)
            return self.flow.poll(sid)

        def time_out(sid):
            self.clock_now[0] += self.flow.timeout + 1
            return self.flow.poll(sid)

        def cli_exits(sid):                          # 登录进程自己退出了，没登上
            self.spawned[-1][1].alive = False
            return self.flow.poll(sid)

        endings = [("added", approve_new), ("failed", approve_same), ("timeout", time_out),
                   ("failed", cli_exits), ("cancelled", self.flow.cancel)]
        for status, end in endings:
            with self.subTest(ending=end.__name__):
                self.closed.clear()
                self.staged_who[0] = '{"account":null}\n'
                for name in self.store.names():      # 每一轮都从「没有备份」开始
                    self.store.remove_account(name)
                session = self.start_add()
                home = self.staging(session["id"])
                self.flow.remember_private_window(session["id"], 41)
                self.assertEqual(end(session["id"])["status"], status)
                self.assertEqual(self.closed, [41], "登录结束要关掉无痕窗口")
                self.assertFalse(os.path.exists(home))
                self.assertEqual(self.flow._sessions[session["id"]]["_windows"], [])

    def test_nothing_to_close_when_no_window_was_opened(self):
        session = self.start_add()
        self.flow.cancel(session["id"])
        self.assertEqual(self.closed, [])


class AddModeExitTests(FlowCase):
    """登录新账号时 kiro-cli 自己退出：已经登上的不能误判成失败；真没登上要给出它自己说的话。"""

    start_add = AddModeTests.start_add

    def test_login_finishing_while_whoami_runs_is_not_a_failure(self):
        session = self.start_add()
        sid = session["id"]
        proc = self.spawned[-1][1]
        real = self.flow._runner

        def whoami_during_which_login_finishes(args, inp=None, env=None):
            result = real(args, inp, env)
            if env is not None and proc.alive:       # 这次 whoami 还没看到登录……
                self.stage_login(sid, NEW_EMAIL)      # ……登录就在它跑的时候写好并退出了
                proc.alive = False
            return result

        self.flow._runner = whoami_during_which_login_finishes
        self.assertEqual(self.flow.poll(sid)["status"], "waiting", "这一轮还不能下结论")
        result = self.flow.poll(sid)
        self.assertEqual(result["status"], "added", result["message"])
        self.assertEqual(result["saved_as"], "new.person")

    def test_real_exit_shows_what_kiro_cli_said(self):
        last_words = threading.Event()

        class LateStdout:
            """kiro-cli 的最后一句（报错）要到进程退出、查过 whoami 之后才读到。"""

            def __iter__(self):
                yield from io.StringIO(REAL_OUTPUT)
                last_words.wait(5)
                yield "error: something went wrong after approval\n"

        def spawn(args, env=None):
            proc = FakeProc("")
            proc.stdout = LateStdout()
            self.spawned.append((args, proc))
            return proc

        real = self.flow._runner

        def runner(args, inp=None, env=None):
            last_words.set()
            return real(args, inp, env)

        self.flow._spawn = spawn
        self.flow._runner = runner
        session = self.start_add()
        self.spawned[-1][1].alive = False
        result = self.flow.poll(session["id"])
        self.assertEqual(result["status"], "failed")
        self.assertIn("error: something went wrong after approval", result["raw"])

    def test_account_without_kiro_is_explained(self):
        self.spawn_output[0] = (KIRO_CLI_OUTPUT + "\u25b0\u25b1 Fetching profiles...\n"
                                "error: No profiles available for IdC user\n")
        session = self.start_add()
        self.spawned[-1][1].alive = False
        result = self.flow.poll(session["id"])
        self.assertEqual(result["status"], "failed")
        self.assertIn("没开通 Kiro", result["message"])
        self.assertIn("没受影响", result["message"])
        self.assertEqual(result["raw"][-1], "error: No profiles available for IdC user")

    def test_other_exits_keep_the_plain_message(self):
        self.spawn_output[0] = KIRO_CLI_OUTPUT + "error: something else\n"
        session = self.start_add()
        self.spawned[-1][1].alive = False
        result = self.flow.poll(session["id"])
        self.assertEqual(result["status"], "failed")
        self.assertIn("登录进程已退出", result["message"])
        self.assertNotIn("没开通 Kiro", result["message"])
        self.assertNotIn("连不上", result["message"])

    def test_network_failure_is_explained(self):
        self.spawn_output[0] = NETWORK_ERROR
        session = self.start_add()
        self.spawned[-1][1].alive = False
        result = self.flow.poll(session["id"])
        self.assertEqual(result["status"], "failed")
        self.assertIn("连不上", result["message"])
        self.assertIn("oidc.us-east-1.amazonaws.com", result["message"])
        self.assertIn("不是账号的问题", result["message"])
        self.assertIn("没受影响", result["message"])
        self.assertIn("重新开始", result["message"])
        self.assertIn(NETWORK_ERROR.strip(), result["raw"], "kiro-cli 的原话还要留给页面看")

    def test_same_account_failure_hides_the_raw_output(self):
        session = self.start_add()
        self.stage_login(session["id"], ORIGINAL_EMAIL)
        result = self.flow.poll(session["id"])
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["raw"], [])


if __name__ == "__main__":
    unittest.main()
