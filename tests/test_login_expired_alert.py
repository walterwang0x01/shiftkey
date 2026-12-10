"""登录过期提醒：同一个账号一天只提一次，文字里只有备份名，不出现邮箱。"""
from __future__ import annotations

import datetime
import json
import os
import shutil
import tempfile
import unittest

import _support  # noqa: F401  把 backend 加进 sys.path
from test_pool_state import EU, US, FakePicker, FakeStore

import i18n
import pool_state
import settings


DAY0 = int(datetime.datetime(2026, 11, 25, 12, 0, 0).timestamp())
DAY1 = DAY0 + 86400


class LoginExpiredAlertTests(unittest.TestCase):
    """用假时钟、假铃铛、假系统通知、假飞书跑账号池刷新。"""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.now = DAY0
        self.store = FakeStore()
        self.pushes = []
        self.notes = []
        self.feishu = []
        self.push_ok = True
        self.state = pool_state.PoolState(
            self.store, "kiro-cli", FakePicker(self.store), root=self.root,
            clock=lambda: self.now,
            today=datetime.date.fromtimestamp(DAY0).isoformat(),
            notifier=self.notes.append, pusher=self.push,
            feishu_sender=self.send_feishu)

    def push(self, app, text, key, url):
        """假铃铛：记下 key 和文字，成功与否由 push_ok 决定。"""
        self.pushes.append({"key": key, "text": text})
        return (True, "") if self.push_ok else (False, "no gateway")

    def send_feishu(self, text, webhook, secret=None):
        """假飞书：记下文字。"""
        self.feishu.append(text)
        return True, ""

    def refresh(self, cells=None, errors=None):
        """像账号池刷新那样把读数与错误并进来；cells: {(email, arn): (used, limit)}。"""
        results = {}

        def bucket(email):
            return results.setdefault(email, {"email": email, "profiles": [US, EU],
                                              "readings": {}, "errors": {}})

        for (email, arn), (used, limit) in (cells or {}).items():
            bucket(email)["readings"][arn] = {
                "used": used, "limit": limit, "remaining": max(0.0, limit - used),
                "percentage": round(used / limit * 100, 2), "resets": "2026-12-01",
                "plan": "KIRO PRO", "overage": "disabled"}
        for (email, arn), kind in (errors or {}).items():
            bucket(email)["errors"][arn] = {"text": "expired", "kind": kind}
        return self.state.record_pool(list(results.values()), now=self.now)

    def log_text(self):
        """最近记录拼成一段。"""
        return "\n".join(entry["text"] for entry in pool_state.load(self.root)["log"])

    def test_backup_login_expired_pushes_once_and_logs(self):
        self.store.email = "b@example.com"
        self.refresh(errors={("a@example.com", US): "auth"})
        self.assertEqual(len(self.pushes), 1)
        text = self.pushes[0]["text"]
        self.assertIn("「a」登录过期了", text)
        self.assertIn("重新登录", text)
        self.assertNotIn("@", text)
        self.assertIn("「a」登录过期了", self.log_text())
        self.assertNotIn("@", self.log_text())

    def test_same_day_is_quiet_and_next_day_pushes_again(self):
        self.store.email = "b@example.com"
        self.refresh(errors={("a@example.com", US): "auth"})
        self.assertEqual(len(self.pushes), 1)
        self.refresh(errors={("a@example.com", US): "auth"})
        self.assertEqual(len(self.pushes), 1)
        self.now = DAY1
        self.refresh(errors={("a@example.com", US): "auth"})
        self.assertEqual(len(self.pushes), 2)

    def test_current_login_expired_uses_the_current_wording(self):
        self.store.email = "a@example.com"
        self.refresh(errors={("a@example.com", US): "auth"})
        self.assertEqual(len(self.pushes), 1)
        expect = i18n.t("pool_state.login_expired_current", name="a")
        self.assertIn(expect, self.pushes[0]["text"])

    def test_push_failure_falls_back_to_a_notification_and_logs_it(self):
        self.push_ok = False
        self.store.email = "b@example.com"
        self.refresh(errors={("a@example.com", US): "auth"})
        self.assertEqual(self.pushes and len(self.pushes), 1)
        self.assertEqual(len(self.notes), 1)
        self.assertIn("「a」登录过期了", self.notes[0])
        self.assertIn("「a」登录过期了", self.log_text())
        self.assertIn("通知没推出去", self.log_text())

    def test_feishu_gets_the_login_alert_without_an_email(self):
        settings.save({"feishu": {"webhook": "https://example.test/hook",
                                 "secret": ""}}, self.root)
        self.store.email = "b@example.com"
        self.refresh(errors={("a@example.com", US): "auth"})
        self.assertEqual(len(self.feishu), 1)
        self.assertIn("「a」登录过期了", self.feishu[0])
        self.assertNotIn("@", self.feishu[0])

    def test_a_credit_alert_and_a_login_alert_both_push_in_one_round(self):
        self.store.email = "b@example.com"
        self.refresh(cells={("b@example.com", US): (96, 100)},
                     errors={("a@example.com", US): "auth"})
        self.assertEqual(len(self.pushes), 2)

    def test_two_expired_accounts_push_two_alerts_with_their_own_keys(self):
        """同一轮两个账号都过期：各一条，各用各的备份名，铃铛 key 不一样。"""
        self.store.email = "c@example.com"
        self.refresh(errors={("a@example.com", US): "auth", ("b@example.com", US): "auth"})
        self.assertEqual(len(self.pushes), 2)
        texts = "\n".join(p["text"] for p in self.pushes)
        self.assertIn("「a」登录过期了", texts)
        self.assertIn("「b」登录过期了", texts)
        self.assertNotIn("@", texts)
        keys = [p["key"] for p in self.pushes]
        self.assertEqual(len(set(keys)), 2, "两个账号的铃铛 key 要不一样")

    def test_yesterdays_daily_entries_are_dropped(self):
        """daily_alerts 里只有今天留下的项，昨天的被清掉。"""
        today = datetime.date.fromtimestamp(self.now).isoformat()
        yesterday = (datetime.date.fromtimestamp(self.now)
                     - datetime.timedelta(days=1)).isoformat()
        data = pool_state.load(self.root)
        data["daily_alerts"] = {"login|old@example.com": yesterday,
                                "login|a@example.com": today}
        pool_state.save(data, self.root)
        self.store.email = "b@example.com"
        self.refresh(errors={("a@example.com", US): "auth"})
        kept = pool_state.load(self.root)["daily_alerts"]
        self.assertEqual(kept, {"login|a@example.com": today})

    def test_old_pool_json_without_daily_alerts_still_loads(self):
        path = os.path.join(self.root, "pool.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"threshold": 95, "readings": {}, "profiles": {}, "errors": {},
                       "alerts": {}, "log": [], "pool_refreshed": 0,
                       "status": "", "detail": "", "last_check": 0}, handle)
        self.store.email = "b@example.com"
        self.refresh(errors={("a@example.com", US): "auth"})
        self.assertEqual(len(self.pushes), 1)
        self.assertIn("daily_alerts", pool_state.load(self.root))


if __name__ == "__main__":
    unittest.main()