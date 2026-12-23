"""号池客户端：借着号期间的轮次归到这个号上报；借号前、别的号的轮次不算；没有换号记录的老租约也能归。"""
from __future__ import annotations

import json
import os
import unittest
from unittest import mock

import _support  # noqa: F401  整进程防护

import pool_agent
import pool_usage
from test_pool_agent import AgentCase, NOW, RENEW1, lease, setUpModule, tearDownModule  # noqa: F401
from test_pool_usage import T0, iso, make_v3, v3_line

ACCT = "acct_aaaaaa111111"


class AttribCase(AgentCase):
    def sessions(self, lines):
        home = os.path.join(self.tmp, "home")
        root = make_v3(home, "s1", lines)
        p = mock.patch.object(pool_usage, "sessions_dir", return_value=root)
        p.start()
        self.addCleanup(p.stop)

    def legacy_state(self):
        """借到号后把状态改成「老客户端留下的」样子：有租约、号装好了，但没有换号记录。"""
        self.borrow()
        st = pool_agent.load_state()
        st["segments"] = []
        pool_agent.save_state(st)

    def renew_with(self, started_at=None):
        body = lease()
        if started_at is not None:
            body["started_at"] = started_at
        self.respond(RENEW1, 200, {"action": "keep", "lease": body})

    def reports(self):
        out = []
        for r in self.calls(RENEW1):
            rep = json.loads(r["body"]).get("usage_report")
            if rep:
                out.append(rep)
        return out


class LegacyLeaseTests(AttribCase):
    def test_lease_without_segments_reports_turns_after_it(self):
        self.legacy_state()
        self.sessions([v3_line("before", [1.0], T0 - 60_000), v3_line("after", [2.0], T0 + 60_000)])
        self.renew_with()
        self.tick()      # 没有换号记录、号池也没说借号时间：先等一轮，不把轮次丢掉
        self.tick()
        reps = self.reports()
        self.assertEqual(len(reps), 1, self.lines)
        self.assertEqual([(i["account_id"], i["credit"]) for i in reps[0]["items"]], [(ACCT, 2.0)])

    def test_started_at_from_pool_backfills_turns_already_read_but_not_reported(self):
        self.legacy_state()
        self.sessions([v3_line("old", [1.0], T0 - 300_000), v3_line("in1", [3.0], T0 - 60_000),
                       v3_line("after", [2.0], T0 + 60_000)])
        # 老客户端已经把前两轮读过并跳过了（没有换号记录，归不到号）
        cur = {"since": T0 - 60_000, "turns": {"v3|bfa63d507d27e2a9|s1|old": {"credit": 1.0, "at": T0 - 300_000},
                                                "v3|bfa63d507d27e2a9|s1|in1": {"credit": 3.0, "at": T0 - 60_000}},
               "pending": None}
        with open(os.path.join(self.tmp, pool_agent.CURSOR_FILE), "w", encoding="utf-8") as f:
            json.dump(cur, f)
        self.renew_with(started_at=iso(T0 - 120_000))
        self.tick()
        self.tick()
        reps = self.reports()
        self.assertEqual(len(reps), 1, self.lines)
        self.assertEqual([(i["account_id"], i["credit"], i["turns"]) for i in reps[0]["items"]], [(ACCT, 5.0, 2)])
        self.assertEqual(pool_agent.load_state()["segments"][0][1], ACCT)

    def test_no_double_count_after_backfill(self):
        self.legacy_state()
        self.sessions([v3_line("in1", [3.0], T0 - 60_000), v3_line("after", [2.0], T0 + 60_000)])
        self.renew_with(started_at=iso(T0 - 120_000))
        for _ in range(4):
            self.tick()
        self.assertEqual(sum(i["credit"] for r in self.reports() for i in r["items"]), 5.0)
        self.assertEqual(len(self.reports()), 1)

    def test_turns_before_a_known_segment_still_not_counted(self):
        self.borrow()     # 正常借号：换号记录从借号这一刻起
        self.sessions([v3_line("before", [1.0], T0 - 60_000), v3_line("after", [2.0], T0 + 60_000)])
        self.renew_with(started_at=iso(T0 - 600_000))    # 号池说的借号时间更早，也不能改写已有记录
        self.tick()
        self.assertEqual([i["credit"] for r in self.reports() for i in r["items"]], [2.0])


if __name__ == "__main__":
    unittest.main()
