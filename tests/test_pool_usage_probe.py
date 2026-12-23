"""号池客户端：每次续租带 usage_probe，说明本机读用量读到了什么（不带令牌、不带对话内容）。"""
from __future__ import annotations

import json
import os
import unittest
from unittest import mock

import _support
from _support import TempCase

import pool_usage
from test_pool_usage import T0, make_usage_db, make_v3, v3_line

SEG = [(T0 - 3_600_000, "acct_aaaaaa111111")]


class ProbeReadTests(TempCase):
    def home(self):
        h = os.path.join(self.tmp, "home")
        os.makedirs(h, exist_ok=True)
        return h

    def probe(self, home, segments=SEG, db=None, error=""):
        return pool_usage.probe(db, pool_usage.sessions_dir(home), segments, home=home, error=error)

    def test_no_sessions_dir(self):
        h = self.home()
        p = self.probe(h)
        self.assertEqual(p["home"], h)
        self.assertFalse(p["v3_dir"])
        self.assertFalse(p["v2_db"])
        self.assertEqual((p["sessions"], p["rows"], p["dropped"]), (0, 0, 0))
        self.assertIsNone(p["last_turn_at"])
        self.assertTrue(p["user"])

    def test_dir_without_usage_summary(self):
        h = self.home()
        make_v3(h, "s1", [json.dumps({"id": "m1", "payload": {"type": "message", "text": "hi"}})])
        p = self.probe(h)
        self.assertTrue(p["v3_dir"])
        self.assertEqual((p["sessions"], p["rows"], p["dropped"]), (1, 0, 0))
        self.assertIsNone(p["last_turn_at"])

    def test_turns_that_belong_to_no_account_are_counted_as_dropped(self):
        h = self.home()
        make_v3(h, "s1", [v3_line("t1", [1.0], T0), v3_line("t2", [2.0], T0 + 1000)])
        p = self.probe(h, segments=[])
        self.assertEqual((p["sessions"], p["rows"], p["dropped"]), (1, 2, 2))
        p = self.probe(h, segments=[(T0 + 500, "acct_aaaaaa111111")])    # t1 早于第一段，归不到号
        self.assertEqual((p["rows"], p["dropped"]), (2, 1))

    def test_normal_read(self):
        h = self.home()
        make_v3(h, "s1", [v3_line("t1", [1.0], T0)])
        make_v3(h, "s2", [v3_line("t2", [2.0], T0 + 60_000)], h="aaaa")
        db = os.path.join(self.tmp, "d.sqlite3")
        make_usage_db(db, [("k1", "c1", [1.5], T0 + 120_000)])
        p = self.probe(h, db=db)
        self.assertTrue(p["v2_db"])
        self.assertEqual((p["sessions"], p["rows"], p["v2_turns"], p["dropped"]), (2, 2, 1, 0))
        self.assertEqual(p["last_turn_at"], pool_usage._iso(T0 + 120_000))

    def test_error_is_only_a_type_name(self):
        p = pool_usage.probe(None, None, [], home=self.home(), error="PermissionError")
        self.assertEqual(p["error"], "PermissionError")

    def test_probe_has_no_secret_or_conversation_text(self):
        h = self.home()
        secret_lines = [
            json.dumps({"id": "m1", "payload": {"type": "message", "text": "CONVERSATION-BODY-xyz",
                                                  "refresh_token": "REFRESH-VALUE-1", "access_token": "ACCESS-VALUE-2"}}),
            v3_line("t1", [1.0], T0)]
        make_v3(h, "s1", secret_lines)
        db = os.path.join(self.tmp, "d.sqlite3")
        make_usage_db(db, [("TOKEN-IN-KEY", "c1", [1.5], T0)])
        text = json.dumps(self.probe(h, db=db))
        for bad in ("CONVERSATION-BODY", "REFRESH-VALUE", "ACCESS-VALUE", "TOKEN-IN-KEY", "token", "refresh", "access"):
            self.assertNotIn(bad, text)
        self.assertLess(len(text), 600)


class AgentProbeTests(TempCase):
    def test_collect_exception_logs_the_type_name_and_probe_carries_it(self):
        import pool_agent
        lines = []
        agent = pool_agent._Tick.__new__(pool_agent._Tick)
        agent.state = {"segments": []}
        agent.cursor = os.path.join(self.tmp, "cursor.json")
        agent.say = lambda key, **kw: lines.append((key, kw))
        agent.probe = None
        with mock.patch.object(pool_usage, "db_path", return_value=os.path.join(self.tmp, "x")), \
                mock.patch.object(pool_usage, "sessions_dir", return_value=None), \
                mock.patch.object(pool_usage, "collect", side_effect=PermissionError("secret-path-text")):
            self.assertIsNone(agent.collect())
        self.assertEqual(agent.probe["error"], "PermissionError")
        self.assertEqual([k for k, _ in lines], ["pool.agent_usage_error"])
        self.assertEqual(lines[0][1], {"kind": "PermissionError"})
        self.assertNotIn("secret-path-text", json.dumps(lines))


if __name__ == "__main__":
    unittest.main()
