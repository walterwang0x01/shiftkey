"""切换没生效就换回：留底、核对、写回，以及自动切换那一条提醒。

所有数据都在临时目录里：数据库用 make_db 建的真文件，钥匙串是假的，
kiro-cli 的 whoami 按数据库里现在那一行令牌回（cli_from_db）。
"""
from __future__ import annotations

import json
import os
import subprocess
import unittest
from unittest import mock

import _support
from _support import (
    EU_ARN, Proc, ServerCase, TempCase, US_ARN, cli_from_db, read_kv, read_state,
    save_backup as store_backup, set_profile, set_token, whoami_text,
)

import auto_switch
import i18n
import pool_state
import server
import settings
import switch_check

EMAIL_A = "test.user@example.com"
EMAIL_B = "b.user@example.com"
EMAIL_C = "c.user@example.com"
UNKNOWN = "elsewhere.user@example.com"
TODAY = "2026-11-25"


class Picker:
    """假的区域选择：直接改数据库里那一行，和真 kiro-cli 一样。"""

    def __init__(self, db, fail=False):
        self.db = db
        self.fail = fail
        self.text = "按键失败"
        self.selected = []

    def list_profiles(self, cli):
        return True, "", [{"arn": US_ARN}]

    def select_profile(self, cli, arn):
        self.selected.append(arn)
        if self.fail:
            return False, self.text
        set_profile(self.db, arn)
        return True, ""


class FailSecondRewrite:
    """真的跑 sqlite3，但第二次整表重写 auth_kv 失败（就是换回那一次）。"""

    def __init__(self):
        self.rewrites = 0

    def __call__(self, args, inp=None):
        if "DELETE FROM auth_kv" in (inp or ""):
            self.rewrites += 1
            if self.rewrites >= 2:
                return Proc(1, "")
        return subprocess.run(args, capture_output=True, text=True, input=inp)


class SwitchCase(TempCase):
    """当前登录是 a，备份里有 b；whoami 按数据库里现在的令牌回。"""

    def setUp(self):
        super().setUp()
        self.who = {}
        set_profile(self.db, US_ARN)
        self.add("a", "TOKEN-A", EMAIL_A)
        self.add("b", "TOKEN-B", EMAIL_B)
        self.picker = Picker(self.db)
        self.notes = []
        self.state = pool_state.PoolState(self.store, "/fake/kiro-cli", self.picker,
                                          root=self.tmp, clock=lambda: 1000,
                                          today=TODAY, notifier=self.notes.append)

    def add(self, name, token, email):
        """存一份备份：备份里记着 email，令牌一出现就读出这份 whoami。"""
        text = whoami_text(email, US_ARN)
        store_backup(self.store, self.db, name, token, text)
        self.who[token] = text
        self.store.cli_runner = cli_from_db(self.db, self.who)

    def slot(self, name, email=EMAIL_B):
        return {"name": name, "email": email, "arn": US_ARN}

    def files(self):
        """临时目录里每个文件的内容，用来钉住「take 不写任何文件」。"""
        out = {}
        for current, _dirs, names in os.walk(self.tmp):
            for name in names:
                path = os.path.join(current, name)
                with open(path, "rb") as f:
                    out[os.path.relpath(path, self.tmp)] = f.read()
        return out

    def log_text(self):
        return "\n".join(entry["text"] for entry in pool_state.load(self.tmp)["log"])

    def reverted(self, name, why_key):
        """换回那一句，按键拼出来（不拿翻译后的文字比）。"""
        return i18n.t("switch_check.reverted",
                      where=i18n.t("pool_state.where", name=name,
                                   region=pool_state._region(US_ARN)),
                      why=i18n.t(why_key))


class ApplyTests(SwitchCase):
    """PoolState._apply：切一半就换回，数据库、钥匙串、last-switch.json 都回到原样。"""

    def test_a_switch_that_does_not_take_puts_everything_back(self):
        self.who["TOKEN-B"] = whoami_text(UNKNOWN, US_ARN)      # 切完 whoami 是别人
        self.store.cli_runner = cli_from_db(self.db, self.who)
        kv_before, state_before = read_kv(self.db), read_state(self.db)
        keychain_before = dict(self.kc.items)

        ok, msg = self.state._apply(self.slot("b"))

        self.assertFalse(ok)
        self.assertEqual(msg.kind, switch_check.REVERTED)
        self.assertEqual(read_kv(self.db), kv_before)
        self.assertEqual(read_state(self.db), state_before)
        self.assertEqual(self.kc.items, keychain_before)
        self.assertEqual(self.store.last_switch(), {})
        self.assertNotIn("@", msg)
        self.assertNotIn("arn:", msg)

    def test_a_state_key_written_by_the_switch_is_deleted_again(self):
        subprocess.run(["sqlite3", self.db,
                        "DELETE FROM state WHERE key='auth.idc.start-url';"], check=True)
        self.who["TOKEN-B"] = whoami_text(UNKNOWN, US_ARN)
        self.store.cli_runner = cli_from_db(self.db, self.who)
        self.assertNotIn("auth.idc.start-url", read_state(self.db))

        ok, msg = self.state._apply(self.slot("b"))

        self.assertFalse(ok)
        self.assertEqual(msg.kind, switch_check.REVERTED)
        self.assertNotIn("auth.idc.start-url", read_state(self.db))

    def test_a_last_switch_file_that_was_not_there_is_gone_again(self):
        self.who["TOKEN-B"] = whoami_text(UNKNOWN, US_ARN)
        self.store.cli_runner = cli_from_db(self.db, self.who)
        path = self.store.last_switch_path()
        self.assertFalse(os.path.exists(path))

        ok, _msg = self.state._apply(self.slot("b"))

        self.assertFalse(ok)
        self.assertFalse(os.path.exists(path))

    def test_a_failing_database_write_on_the_way_back_is_revert_failed(self):
        self.who["TOKEN-B"] = whoami_text(UNKNOWN, US_ARN)
        self.store.cli_runner = cli_from_db(self.db, self.who)
        self.store.sql_runner = FailSecondRewrite()

        ok, msg = self.state._apply(self.slot("b"))

        self.assertFalse(ok)
        self.assertEqual(msg.kind, switch_check.REVERT_FAILED)

    def test_a_backup_that_cannot_be_read_is_not_restored(self):
        os.unlink(os.path.join(self.root, "b", "token.hex"))
        kv_before, state_before = read_kv(self.db), read_state(self.db)
        keychain_before = dict(self.kc.items)
        spy = mock.patch.object(switch_check, "restore", wraps=switch_check.restore)
        spy.start()
        self.addCleanup(spy.stop)

        ok, msg = self.state._apply(self.slot("b"))

        self.assertFalse(ok)
        self.assertFalse(hasattr(msg, "kind"), msg)
        self.assertEqual(read_kv(self.db), kv_before)
        self.assertEqual(read_state(self.db), state_before)
        self.assertEqual(self.kc.items, keychain_before)
        self.assertNotIn(i18n.t("switch_check.no_snapshot"), msg)
        switch_check.restore.assert_not_called()

    def test_the_note_is_added_when_the_login_could_not_be_kept(self):
        """没留底（take 返回 None）又切失败：说明后面接「没能留底」那半句，不换回。"""
        os.unlink(os.path.join(self.root, "b", "token.hex"))
        spy = mock.patch.object(switch_check, "restore", wraps=switch_check.restore)
        spy.start()
        self.addCleanup(spy.stop)

        with mock.patch.object(switch_check, "take", return_value=None):
            ok, msg = self.state._apply(self.slot("b"))

        self.assertFalse(ok)
        self.assertIn(i18n.t("switch_check.no_snapshot"), msg)
        self.assertIn(i18n.t("account_store.token_broken", name="b"), msg)
        switch_check.restore.assert_not_called()

    def test_a_switch_that_takes_is_left_alone(self):
        ok, msg = self.state._apply(self.slot("b"))

        self.assertTrue(ok, msg)
        self.assertEqual(self.store.current()["email"], EMAIL_B)
        self.assertEqual(self.store.last_switch().get("name"), "b")
        self.assertEqual(bytes.fromhex(read_kv(self.db)["kirocli:odic:token"]).decode(),
                         "TOKEN-B")

    def test_take_writes_no_file(self):
        before = self.files()

        switch_check.take(self.store)

        self.assertEqual(self.files(), before)


class LoggedOutTests(SwitchCase):
    """Linux：短期令牌过期后 kiro-cli 把 auth_kv 删光。这时切号失败要退回「未登录」，不能留半截登录。"""

    def test_a_logged_out_database_is_still_taken_and_a_failed_switch_goes_back_to_logged_out(self):
        subprocess.run(["sqlite3", self.db, "DELETE FROM auth_kv;"], check=True)
        self.assertEqual(read_kv(self.db), {})
        self.who["TOKEN-B"] = whoami_text(UNKNOWN, US_ARN)      # 切完 whoami 是别人：核对不过
        self.store.cli_runner = cli_from_db(self.db, self.who)

        ok, msg, reverted = __import__("manual_switch").use_account_checked(self.store, "b")

        self.assertFalse(ok)
        self.assertTrue(reverted)
        self.assertEqual(read_kv(self.db), {})

    def test_an_unreadable_database_is_not_taken_so_it_is_never_wiped_on_the_way_back(self):
        def broken(args, inp=None):
            return Proc(1, "")
        self.store.sql_runner = broken
        self.assertIsNone(switch_check.take(self.store))


class LinuxReadTests(SwitchCase):
    """Linux 上令牌从库里的 auth_kv 读：留底后没动要判没变，换了令牌要判变了。"""

    def setUp(self):
        super().setUp()
        import os_linux
        import os_select
        patcher = mock.patch.object(os_select, "current", lambda: os_linux)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.snap = switch_check.take(self.store)

    def test_take_holds_the_token_from_the_database(self):
        self.assertEqual(self.snap["token"], b"TOKEN-IN-DB")

    def test_an_untouched_login_is_not_changed(self):
        self.assertFalse(switch_check.changed(self.store, self.snap))

    def test_an_untouched_login_is_verified(self):
        self.assertEqual(switch_check._verified(self.store, self.snap), (True, ""))

    def test_another_token_is_changed_and_not_verified(self):
        _support.set_token(self.db, "TOKEN-B")
        self.assertTrue(switch_check.changed(self.store, self.snap))
        ok, _msg = switch_check._verified(self.store, self.snap)
        self.assertFalse(ok)


class OutcomeTests(unittest.TestCase):
    """给人看的那句话里不带邮箱、ARN 和账号数字。"""

    DIRTY = ("kiro-cli 说 arn:aws:codewhisperer:us-east-1:123456789012:profile/ABCDEFGHIJKL "
             "不在，登录的是 test.user@example.com，账号 123456789012")

    def test_email_arn_and_account_id_are_taken_out(self):
        where = i18n.t("pool_state.where", name="b", region=pool_state._region(US_ARN))

        out = switch_check.outcome(switch_check.REVERTED, where, self.DIRTY)

        self.assertEqual(out.kind, switch_check.REVERTED)
        self.assertNotIn("@", out)
        self.assertNotIn("arn:", out)
        self.assertNotIn("123456789012", out)
        self.assertIn("kiro-cli 说", out)
        self.assertIn(where, out)

    def test_the_same_for_a_failed_revert(self):
        where = i18n.t("pool_state.where", name="b", region=pool_state._region(US_ARN))

        out = switch_check.outcome(switch_check.REVERT_FAILED, where, self.DIRTY)

        self.assertEqual(out.kind, switch_check.REVERT_FAILED)
        self.assertNotIn("@", out)
        self.assertNotIn("arn:", out)
        self.assertNotIn("123456789012", out)
        self.assertIn(where, out)


class RevertTextTests(SwitchCase):
    """自动切换换回时：推出去的提醒和「最近记录」里都不带邮箱、ARN 和账号数字。"""

    DIRTY = OutcomeTests.DIRTY

    def setUp(self):
        super().setUp()
        data = pool_state.load(self.tmp)
        data["profiles"][EMAIL_B] = [US_ARN, EU_ARN]   # b 多一个欧洲格，就是这次要切的
        pool_state.save(data, self.tmp)
        self.picker.text = self.DIRTY
        self.picker.fail = True
        self.pushed = []
        # b 的美国格跳过，这样切完账号就去换区域，失败说明里带着那一串
        settings.save({"auto_switch": True,
                       "skip": [pool_state.slot_key(EMAIL_B, US_ARN)]}, self.tmp)
        self.auto = auto_switch.AutoSwitch(
            self.state, self.read, terminal=lambda: "", crew=lambda: "",
            clock=lambda: 1000, today=TODAY, notifier=lambda text: None,
            pusher=self.push)

    def read(self):
        return True, "", {"used": 960.0, "limit": 1000.0, "percentage": 96.0,
                          "resets": "2026-12-01", "plan": "KIRO PRO", "overage": "disabled"}

    def push(self, app, text, key, url):
        self.pushed.append(text)
        return True, ""

    def test_the_notice_and_the_log_hide_them(self):
        with mock.patch.object(pool_state, "REGION_RECHECK_TRIES", 1), \
                mock.patch.object(pool_state, "REGION_RECHECK_SECS", 0):
            data = self.auto.check_once()

        self.assertEqual(data["status"], "error")
        self.assertTrue(self.picker.selected, "换区域那一步确实失败过")
        self.assertEqual(self.picker.selected, [EU_ARN] * len(self.picker.selected))
        self.assertEqual(len(self.pushed), 1)
        texts = [data["detail"], self.pushed[0], self.log_text()]
        for text in texts:
            self.assertNotIn("@", text)
            self.assertNotIn("arn:", text)
            self.assertNotIn("123456789012", text)
            self.assertIn("kiro-cli 说", text)


class ManualUseTests(ServerCase):
    """POST /api/use：切完马上核对，没生效就换回，并记进最近记录。"""

    def setUp(self):
        super().setUp()
        set_profile(self.db, US_ARN)
        self.who = {}
        self.add("a", "TOKEN-A", EMAIL_A)
        self.add("b", "TOKEN-B", EMAIL_B)

    def add(self, name, token, email):
        text = whoami_text(email, US_ARN)
        store_backup(self.store, self.db, name, token, text)
        self.who[token] = text
        self.store.cli_runner = cli_from_db(self.db, self.who)

    def patch(self, value):
        patcher = mock.patch.object(server, "RUNNING_CHECK", return_value=value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def idle(self):
        self.patch({"busy": False, "kind": "", "reason": "", "sessions": [],
                    "running": 0, "chats": 0})

    def log_text(self):
        return "\n".join(entry["text"] for entry in pool_state.load(self.tmp)["log"])

    def reverted(self, name, why_key):
        """换回那一句，按键拼出来（不拿翻译后的文字比）。"""
        return i18n.t("switch_check.reverted",
                      where=i18n.t("pool_state.where", name=name,
                                   region=pool_state._region(US_ARN)),
                      why=i18n.t(why_key))

    def test_another_login_after_the_switch_is_put_back(self):
        self.idle()
        self.who["TOKEN-B"] = whoami_text(UNKNOWN, US_ARN)
        self.store.cli_runner = cli_from_db(self.db, self.who)
        kv_before = read_kv(self.db)
        keychain_before = dict(self.kc.items)

        status, body = self.post("/api/use", {"name": "b"})

        self.assertEqual(status, 200)
        self.assertFalse(body["ok"], body)
        self.assertEqual(body["notice"], "")
        self.assertEqual(read_kv(self.db), kv_before)
        self.assertEqual(self.kc.items, keychain_before)
        self.assertEqual(body["msg"], self.reverted("b", "switch_check.why_other_login"))
        self.assertIn(body["msg"], self.log_text())
        # 手动切换不推提醒：铃铛、系统通知、飞书都没有
        self.assertEqual(_support.FORBIDDEN_NOTIFY_CALLS, [])

    def test_a_switch_that_writes_nothing_is_not_put_back(self):
        """use_account 早早就失败、什么都没写：把原来的说明回给页面，不换回。"""
        self.idle()
        os.unlink(os.path.join(self.root, "b", "token.hex"))
        kv_before, state_before = read_kv(self.db), read_state(self.db)
        keychain_before = dict(self.kc.items)
        spy = mock.patch.object(switch_check, "restore", wraps=switch_check.restore)
        spy.start()
        self.addCleanup(spy.stop)

        status, body = self.post("/api/use", {"name": "b"})

        self.assertEqual(status, 200)
        self.assertFalse(body["ok"], body)
        self.assertEqual(body["msg"], i18n.t("account_store.token_broken", name="b"))
        switch_check.restore.assert_not_called()
        self.assertEqual(read_kv(self.db), kv_before)
        self.assertEqual(read_state(self.db), state_before)
        self.assertEqual(self.kc.items, keychain_before)

    def test_a_switch_that_reads_no_email_is_put_back(self):
        """切完 whoami 读不到邮箱：换回，说明里是「读不到登录信息」那一句。"""
        self.idle()
        self.who["TOKEN-B"] = whoami_text("", US_ARN)
        self.store.cli_runner = cli_from_db(self.db, self.who)
        kv_before = read_kv(self.db)
        keychain_before = dict(self.kc.items)

        status, body = self.post("/api/use", {"name": "b"})

        self.assertEqual(status, 200)
        self.assertFalse(body["ok"], body)
        self.assertEqual(body["msg"], self.reverted("b", "switch_check.why_no_whoami"))
        self.assertIn(i18n.t("switch_check.why_no_whoami"), body["msg"])
        self.assertEqual(read_kv(self.db), kv_before)
        self.assertEqual(self.kc.items, keychain_before)

    def test_a_revert_that_fails_is_named_in_the_message(self):
        """切完登录的不是这个账号、换回又写库失败：说明是「换回也没成功」那一句。"""
        self.idle()
        self.who["TOKEN-B"] = whoami_text(UNKNOWN, US_ARN)
        self.store.cli_runner = cli_from_db(self.db, self.who)
        self.store.sql_runner = FailSecondRewrite()
        expected = i18n.t("switch_check.revert_failed",
                          where=i18n.t("pool_state.where", name="b",
                                       region=pool_state._region(US_ARN)),
                          why=i18n.t("switch_check.why_other_login"))

        status, body = self.post("/api/use", {"name": "b"})

        self.assertEqual(status, 200)
        self.assertFalse(body["ok"], body)
        self.assertEqual(body["msg"], expected)
        self.assertIn(expected, self.log_text())

    def test_a_normal_switch_answers_like_before(self):
        self.idle()

        status, body = self.post("/api/use", {"name": "b"})

        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        self.assertEqual(body["notice"], server.restart_notice())
        self.assertEqual(body["msg"], i18n.t("account_store.switched_to_backup", name="b"))
        self.assertEqual(self.store.current()["email"], EMAIL_B)


class AutoSwitchTests(SwitchCase):
    """自动切换：没生效换回就记 error，同一格同一天只推一次，这一轮不再试别的格。"""

    def setUp(self):
        super().setUp()
        self.add("c", "TOKEN-C", EMAIL_C)
        self.who["TOKEN-B"] = whoami_text(UNKNOWN, US_ARN)
        self.store.cli_runner = cli_from_db(self.db, self.who)
        self.pushed = []
        settings.save({"auto_switch": True}, self.tmp)
        self.auto = auto_switch.AutoSwitch(
            self.state, self.read, terminal=lambda: "", crew=lambda: "",
            clock=lambda: 1000, today=TODAY, notifier=self.notes.append,
            pusher=self.push)
        self.used = []
        spy = mock.patch.object(self.store, "use_account", wraps=self.store.use_account)
        self.use_account = spy.start()
        self.addCleanup(spy.stop)

    def read(self):
        return True, "", {"used": 960.0, "limit": 1000.0, "percentage": 96.0,
                          "resets": "2026-12-01", "plan": "KIRO PRO", "overage": "disabled"}

    def push(self, app, text, key, url):
        """假推送：记下内容，算推送成功。"""
        self.pushed.append(text)
        return True, ""

    def test_a_revert_is_an_error_and_one_notice(self):
        expected = self.reverted("b", "pool_state.cli_switch_failed")
        data = self.auto.check_once()

        self.assertEqual(data["status"], "error")
        self.assertEqual(data["detail"], expected)
        self.assertEqual(len(self.pushed), 1)
        self.assertIn(expected, self.pushed[0])
        self.assertIn(expected, self.log_text())
        self.assertNotIn("@", data["detail"])
        self.assertNotIn("arn:", data["detail"])

    def test_a_failed_revert_is_an_error_and_one_notice_too(self):
        """换回也失败（写库失败）时：记一笔、推一次、状态 error，这一轮不再试别的格。"""
        self.store.sql_runner = FailSecondRewrite()
        why = i18n.t("pool_state.cli_switch_failed")
        expected = i18n.t("switch_check.revert_failed",
                          where=i18n.t("pool_state.where", name="b",
                                       region=pool_state._region(US_ARN)),
                          why=why)
        with mock.patch.object(self.state, "_apply", wraps=self.state._apply) as apply:
            data = self.auto.check_once()

        self.assertEqual(data["status"], "error")
        self.assertEqual(data["detail"], expected)
        self.assertEqual(len(self.pushed), 1)
        self.assertIn(expected, self.pushed[0])
        self.assertIn(expected, self.log_text())
        self.assertEqual(apply.call_count, 1, "没去试别的格")
        tried = apply.call_args[0][0]
        self.assertEqual(tried["name"], "b")

    def test_the_same_slot_only_notices_once_a_day(self):
        self.auto.check_once()
        self.assertEqual(len(self.pushed), 1)
        self.used.clear()

        self.auto.check_once()

        self.assertEqual(len(self.pushed), 1, self.pushed)
        expected = self.reverted("b", "pool_state.cli_switch_failed")
        logs = pool_state.load(self.tmp)["log"]
        self.assertEqual(len([e for e in logs if e["text"] == expected]), 2)
        # 这一轮不再往下试别的格：两次都只试了 b
        self.assertEqual([call.args[0] for call in self.use_account.call_args_list], ["b", "b"])


if __name__ == "__main__":
    unittest.main()
