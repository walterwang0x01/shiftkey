"""菜单栏状态文件：结构、状态、备注、不重写、写失败不影响别的，以及那个 SwiftBar 脚本。"""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from unittest import mock

import _support  # noqa: F401  把 backend 加进 sys.path

import account_store
import notes
import pool_state
import settings
import state_file

US = "arn:aws:codewhisperer:us-east-1:123456789012:profile/AAAA"
EU = "arn:aws:codewhisperer:eu-central-1:123456789012:profile/BBBB"
HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "extras", "swiftbar", "shiftkey.1m.sh")


class FakeStore:
    """两个账号 a、b，各自能用美国和欧洲；备注和真的一样存在备份目录里。"""

    def __init__(self, root):
        self.notes_root = os.path.join(root, "accounts")
        self.accounts = [{"name": "a", "email": "a@example.com"},
                         {"name": "b", "email": "b@example.com"}]
        for acc in self.accounts:
            os.makedirs(os.path.join(self.notes_root, acc["name"]), exist_ok=True)
        self.backups = {"a": US, "b": US}
        self.email = "a@example.com"
        self.arn = US
        self.used = []

    def acct_dir(self, name):
        return os.path.join(self.notes_root, name)

    def current_for_display(self):
        return {"email": self.email}

    def current_profile(self):
        return {"arn": self.arn}

    def current_login_region(self):
        return "us-east-1"

    def backup_profile(self, name):
        return {"arn": self.backups[name]}

    def backup_email(self, name):
        return next(a["email"] for a in self.accounts if a["name"] == name)

    def list_accounts(self):
        return {"accounts": [dict(a, current=(a["email"] == self.email), duplicate_of="",
                                  no_region=False, note=notes.read(self, a["name"]))
                             for a in self.accounts]}

    def use_account(self, name):
        self.used.append(name)
        acc = next(a for a in self.accounts if a["name"] == name)
        self.email = acc["email"]
        self.arn = self.backups[name]
        return True, "ok"

    def update_backup(self, name):
        self.backups[name] = self.arn
        return True, "ok"


class Picker:
    def __init__(self, store):
        self.store = store

    def list_profiles(self, cli):
        return True, "", [{"arn": US}, {"arn": EU}]

    def select_profile(self, cli, arn):
        self.store.arn = arn
        return True, ""


def reading(pct, resets="2026-12-15", overage="disabled"):
    return {"used": pct * 10.0, "limit": 1000.0, "remaining": 1000.0 - pct * 10.0,
            "percentage": pct, "resets": resets, "plan": "KIRO PRO", "overage": overage}


class StateFileTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="shiftkey-state-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = FakeStore(self.root)
        self.picker = Picker(self.store)
        self.state = pool_state.PoolState(self.store, "kiro-cli", self.picker,
                                          root=self.root, clock=lambda: 1000,
                                          today="2026-11-25", notifier=lambda text: None)
        self.path = os.path.join(self.root, "state.json")

    def seed(self, readings=None, errors=None, profiles=True):
        data = pool_state.load(self.root)
        if profiles:
            for acc in self.store.accounts:
                data["profiles"][acc["email"]] = [US, EU]
        for (email, arn), value in (readings or {}).items():
            data["readings"][pool_state.slot_key(email, arn)] = value
        for (email, arn), value in (errors or {}).items():
            data["errors"][pool_state.slot_key(email, arn)] = value
        pool_state.save(data, self.root)
        return data

    def read_state(self):
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def test_a_refresh_writes_the_state_file(self):
        notes.write(self.store, "a", "主力号")
        self.seed({("a@example.com", US): reading(96)})

        self.state.record_pool([])

        data = self.read_state()
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        self.assertEqual(data["version"], 1)
        self.assertIsInstance(data["updated_at"], int)
        self.assertEqual(set(data["current"]),
                         {"name", "note", "region", "region_label", "percentage",
                          "used", "limit", "resets", "status"})
        self.assertEqual(set(data["next"]), {"name", "note", "region", "region_label"})
        self.assertEqual(set(data["auto_switch"]), {"enabled", "threshold", "pick", "status"})
        self.assertEqual(set(data["slots"][0]),
                         {"name", "note", "region", "region_label", "current", "percentage",
                          "used", "limit", "resets", "status"})
        view = self.state.view()
        cur = next(s for s in view["slots"] if s["current"])
        self.assertEqual(data["current"]["name"], cur["name"])
        self.assertEqual(data["current"]["percentage"], cur["reading"]["percentage"])
        self.assertEqual(data["current"]["used"], cur["reading"]["used"])
        self.assertEqual(data["current"]["limit"], cur["reading"]["limit"])
        self.assertEqual(data["current"]["resets"], cur["reading"]["resets"])
        self.assertEqual(data["current"]["region"], "us-east-1")
        self.assertEqual(data["current"]["note"], "主力号")
        self.assertEqual(len(data["slots"]), len(view["slots"]))
        self.assertTrue(data["menu"].startswith("SK 96%"), data["menu"])
        self.assertEqual(data["menu"].split("\n")[1], "---")

    def test_the_file_carries_no_email_no_arn_and_no_token(self):
        self.seed({("a@example.com", US): reading(96)})
        token = b'{"access_token":"SK-TOKEN-MARK"}'
        self.store.token_marks = [token.decode()]

        state_file.write(self.root, state_file.build(
            self.state.view(), settings.load(self.root), pool_state.load(self.root),
            store=self.store, now=1000))

        with open(self.path, encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("@", text)
        self.assertNotIn("arn:", text)
        self.assertNotIn("SK-TOKEN-MARK", text)

    def test_a_line_in_a_note_becomes_a_slash_in_the_menu(self):
        notes.write(self.store, "a", "主力|备用")
        self.seed({("a@example.com", US): reading(10)})

        self.state.record_pool([])

        data = self.read_state()
        self.assertEqual(data["current"]["note"], "主力|备用")
        self.assertIn("主力/备用", data["menu"])
        self.assertNotIn("主力|备用", data["menu"])

    def test_an_unchanged_state_is_not_written_again(self):
        self.seed({("a@example.com", US): reading(10)})
        view, cfg, pool = self.state.view(), settings.load(self.root), pool_state.load(self.root)
        self.assertTrue(state_file.write(self.root, state_file.build(
            view, cfg, pool, store=self.store, now=1000)))

        with mock.patch.object(account_store, "_replace_file",
                               wraps=account_store._replace_file) as spy:
            wrote = state_file.write(self.root, state_file.build(
                view, cfg, pool, store=self.store, now=2000))

        self.assertFalse(wrote)
        spy.assert_not_called()

    def test_a_failing_write_does_not_break_a_refresh(self):
        self.seed({("a@example.com", US): reading(96)})

        with mock.patch.object(account_store, "_replace_file", side_effect=OSError("no space")):
            data = self.state.record_pool([])

        self.assertEqual(data["readings"][pool_state.slot_key("a@example.com", US)]["percentage"], 96)
        self.assertFalse(os.path.exists(self.path))

    def test_a_failing_write_does_not_break_a_switch(self):
        self.seed({("a@example.com", US): reading(10)})

        with mock.patch.object(account_store, "_replace_file", side_effect=OSError("no space")):
            ok, msg = self.state.use_slot("b", US)

        self.assertTrue(ok, msg)
        self.assertEqual(self.store.used, ["b"])

    def test_each_slot_gets_its_status(self):
        self.seed({("a@example.com", US): reading(96),
                   ("a@example.com", EU): reading(100),
                   ("b@example.com", US): reading(101, overage="enabled")},
                  errors={("b@example.com", EU): {"kind": "auth", "text": "expired"}})
        self.store.accounts.append({"name": "c", "email": "c@example.com"})
        os.makedirs(os.path.join(self.store.notes_root, "c"), exist_ok=True)
        self.store.backups["c"] = US
        self.seed(errors={("c@example.com", US): {"kind": "no_kiro", "text": "no kiro"}})

        data = state_file.build(self.state.view(), settings.load(self.root),
                                pool_state.load(self.root), store=self.store, now=1000)
        status = {(s["name"], s["region"]): s["status"] for s in data["slots"]}

        self.assertEqual(status[("a", "us-east-1")], "near")
        self.assertEqual(status[("a", "eu-central-1")], "full")
        self.assertEqual(status[("b", "us-east-1")], "over")
        self.assertEqual(status[("b", "eu-central-1")], "expired")
        self.assertEqual(status[("c", "us-east-1")], "no_kiro")

    def test_auth_error_reasons_remain_expired(self):
        for reason in ("token_rejected", "account_revoked", "client_invalid"):
            self.assertEqual(state_file.slot_status(
                {"error": {"kind": "auth", "reason": reason}}, 95), "expired")

    def test_a_slot_without_a_reading_is_unknown(self):
        self.seed()

        data = state_file.build(self.state.view(), settings.load(self.root),
                                pool_state.load(self.root), store=self.store, now=1000)

        self.assertEqual({s["status"] for s in data["slots"]}, {"unknown"})
        self.assertEqual(data["menu"].split("\n")[0], "SK ?")


class ScriptTests(unittest.TestCase):
    """extras/swiftbar/shiftkey.1m.sh：有 state.json 就照它打，没有就先说 SK ?。"""

    def run_script(self, home):
        env = dict(os.environ, HOME=home)
        return subprocess.run(["/bin/sh", SCRIPT], env=env, capture_output=True,
                              text=True, timeout=30)

    def test_the_script_parses(self):
        run = subprocess.run(["/bin/sh", "-n", SCRIPT], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)

    @unittest.skipUnless(os.path.exists("/usr/bin/plutil"), "SwiftBar 脚本用 Mac 的 plutil")
    def test_it_prints_the_menu_lines(self):
        home = tempfile.mkdtemp(prefix="shiftkey-sw-")
        self.addCleanup(shutil.rmtree, home, True)
        os.makedirs(os.path.join(home, ".shiftkey"), exist_ok=True)
        menu = "SK 96%\n---\n现在：a 美国 us-east-1 96%，2026-12-15 重置"
        with open(os.path.join(home, ".shiftkey", "state.json"), "w", encoding="utf-8") as f:
            json.dump({"version": 1, "menu": menu}, f, ensure_ascii=False)

        run = self.run_script(home)

        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout.strip().split("\n"), menu.split("\n"))

    def test_without_a_state_file_it_says_sk_unknown(self):
        home = tempfile.mkdtemp(prefix="shiftkey-sw-")
        self.addCleanup(shutil.rmtree, home, True)

        run = self.run_script(home)

        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout.split("\n")[0], "SK ?")


if __name__ == "__main__":
    unittest.main()
