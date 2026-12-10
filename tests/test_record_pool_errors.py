"""record_pool 的两处新查询出错时，不能把这一轮的读数一起丢掉。"""
from __future__ import annotations

import shutil
import tempfile
import unittest

import _support  # noqa: F401  把 backend 加进 sys.path

import pool_state
import settings

US = "arn:aws:codewhisperer:us-east-1:123456789012:profile/AAAA"


class BrokenStore:
    """账号列表正常，但查「现在登录的是谁」会抛错。"""

    def __init__(self):
        self.fail_current = True

    def current_for_display(self):
        if self.fail_current:
            raise RuntimeError("whoami 挂了")
        return {"email": "a@example.com"}

    def current_profile(self):
        return {"arn": US}

    def current_login_region(self):
        return "us-east-1"

    def backup_profile(self, name):
        return {"arn": US}

    def list_accounts(self):
        return {"accounts": [{"name": "a", "email": "a@example.com", "current": True,
                             "duplicate_of": "", "no_region": False}]}

    def use_account(self, name):
        return True, "ok"

    def update_backup(self, name):
        return True, "ok"


class FakePicker:
    def list_profiles(self, cli):
        return True, "", [{"arn": US}]

    def select_profile(self, cli, arn):
        return True, ""


class RecordPoolErrorTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.notes = []

    def make_state(self, store):
        return pool_state.PoolState(store, "kiro-cli", FakePicker(), root=self.root,
                                    clock=lambda: 1000, today="2026-11-25",
                                    notifier=self.notes.append)

    def results(self, used=800, limit=1000, error=None):
        """造一轮刷新结果：美国那一格的读数，必要时再带一条登录过期的错误。"""
        entry = {"email": "a@example.com", "profiles": [US], "readings": {}, "errors": {}}
        entry["readings"][US] = {"used": used, "limit": limit,
                                 "remaining": limit - used,
                                 "percentage": round(used / limit * 100, 2),
                                 "resets": "2026-12-01", "plan": "KIRO PRO",
                                 "overage": "disabled", "overage_used": 0}
        if error is not None:
            entry["errors"][US] = error
        return [entry]

    def test_a_failing_login_lookup_keeps_the_reading(self):
        state = self.make_state(BrokenStore())
        state.record_pool(self.results())
        data = pool_state.load(self.root)
        self.assertIn(pool_state.slot_key("a@example.com", US), data["readings"])
        self.assertEqual(self.notes, [])

    def test_a_failing_expiry_check_keeps_the_reading_and_the_credit_alert(self):
        store = BrokenStore()
        store.fail_current = False
        state = self.make_state(store)
        settings.save({"threshold": 95}, self.root)

        def boom(*args, **kwargs):
            raise RuntimeError("坏了")

        state._login_expired_alerts = boom
        state.record_pool(self.results(used=960, limit=1000,
                                      error={"text": "登录过期", "kind": "auth"}))
        data = pool_state.load(self.root)
        self.assertIn(pool_state.slot_key("a@example.com", US), data["readings"])
        self.assertEqual(len(self.notes), 1, "额度提醒照常推一条")


if __name__ == "__main__":
    unittest.main()
