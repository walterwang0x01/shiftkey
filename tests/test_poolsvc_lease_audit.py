"""借出、换号、释放、过期各写一条审计，并记下租约怎么结束的（leases.end_reason）。续租不写审计。

只加记录，不改借号、续租、换号的结果；这里每条用例同时看接口结果没变。
"""
import json
import sqlite3
import types
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
import test_poolsvc_lease as L
from poolsvc import audit, config, db, jobs_lease_expire, scheduler

TTL, GRACE = L.TTL, L.GRACE


class LeaseAuditCase(L.LeaseCase):
    def rows(self, action=None):
        return audit.query(self.conn, action=action, limit=500)

    def lease_of(self, lid):
        return self.conn.execute("SELECT revoked_at, end_reason FROM leases WHERE id=?", (int(lid),)).fetchone()

    def run_expire(self):
        ctx = types.SimpleNamespace(conn=self.conn, now=self.clock.now(), app=types.SimpleNamespace(cfg=self.cfg))
        return jobs_lease_expire.mark_expired(ctx)


class AcquireAuditTest(LeaseAuditCase):
    def test_acquire_writes_one_entry_with_device_and_account(self):
        self.person("p1")
        self.account("a1")
        st, js = self.acquire("p1-d1", region="us-east-1")
        self.assertEqual(st, 200)
        (r,) = self.rows("lease_acquire")
        self.assertEqual((r["actor"], r["target"]), ("p1", "p1-d1"))
        self.assertIsNone(r["before"])
        self.assertEqual(r["after"], {"lease_id": int(js["lease"]["lease_id"]), "account_id": "a1",
                                      "alias": "别名-a1", "region": "us-east-1", "device": ""})

    def test_acquire_again_and_renew_write_nothing(self):
        self.person("p1")
        self.account("a1")
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        for _ in range(3):
            self.clock.advance(600)
            self.assertEqual(self.renew("p1-d1", lid)[0], 200)
            self.assertEqual(self.acquire("p1-d1")[0], 200)     # 沿用旧租约，等于续租
        self.assertEqual(len(self.rows()), 1)                    # 只有最初那一条借出

    def test_failed_acquire_writes_nothing(self):
        self.person("p1")                                         # 池里没有号
        st, js = self.acquire("p1-d1")
        self.assertEqual((st, js["code"]), (409, "no_available_account"))
        self.assertEqual(self.rows(), [])

    def test_no_token_in_audit(self):
        self.person("p1")
        self.account("a1")
        self.acquire("p1-d1")
        dump = json.dumps(self.rows(), ensure_ascii=False)
        self.assertNotIn(L.ACCT_SECRET, dump)
        self.assertNotIn("ACCESS-a1", dump)


class SwitchAuditTest(LeaseAuditCase):
    def test_switch_writes_before_and_after_and_marks_old_lease(self):
        self.person("p1")
        self.account("a1")
        old = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        self.account("a2")
        st, js = self.switch("p1-d1", old, reason="manual")
        self.assertEqual((st, js["lease"]["account_id"]), (200, "a2"))
        (r,) = self.rows("lease_switch")
        self.assertEqual(r["target"], "p1-d1")
        self.assertEqual((r["before"]["lease_id"], r["before"]["account_id"]), (int(old), "a1"))
        self.assertEqual((r["after"]["lease_id"], r["after"]["account_id"], r["after"]["why"]),
                         (int(js["lease"]["lease_id"]), "a2", "manual"))
        self.assertEqual(self.lease_of(old)[1], "switched")
        self.assertIsNone(self.lease_of(js["lease"]["lease_id"])[1])

    def test_switch_without_other_account_writes_nothing_and_keeps_lease(self):
        self.person("p1")
        self.account("a1")
        old = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        n = len(self.rows())
        st, js = self.switch("p1-d1", old)
        self.assertEqual((st, js["code"]), (409, "no_available_account"))
        self.assertEqual(len(self.rows()), n)
        self.assertEqual(self.lease_of(old), (None, None))

    def test_switch_of_someone_elses_lease_is_refused_without_audit(self):
        self.person("p1")
        self.person("p2")
        self.account("a1")
        self.account("a2")
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        n = len(self.rows())
        st, js = self.switch("p2-d1", lid)
        self.assertEqual((st, js["code"]), (409, "lease_mismatch"))
        self.assertEqual(len(self.rows()), n)


class ReleaseAuditTest(LeaseAuditCase):
    def test_release_writes_one_entry_and_marks_lease(self):
        self.person("p1")
        self.account("a1")
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        st, js = self.release("p1-d1", lid)
        self.assertEqual((st, js), (200, {"released": True}))
        (r,) = self.rows("lease_release")
        self.assertEqual((r["target"], r["before"]["account_id"], r["before"]["lease_id"]), ("p1-d1", "a1", int(lid)))
        self.assertIsNone(r["after"])
        self.assertEqual(self.lease_of(lid)[1], "released")

    def test_release_twice_writes_only_once(self):
        self.person("p1")
        self.account("a1")
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        self.release("p1-d1", lid)
        st, js = self.release("p1-d1", lid)
        self.assertEqual((st, js), (200, {"released": False}))
        self.assertEqual(len(self.rows("lease_release")), 1)

    def test_release_unknown_or_foreign_lease_writes_nothing(self):
        self.person("p1")
        self.person("p2")
        self.account("a1")
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        n = len(self.rows())
        self.assertEqual(self.release("p1-d1", 99999), (200, {"released": False}))
        st, js = self.release("p2-d1", lid)
        self.assertEqual((st, js["code"]), (409, "lease_mismatch"))
        self.assertEqual(len(self.rows()), n)


class ExpireJobTest(LeaseAuditCase):
    def test_expired_lease_is_marked_and_audited_once(self):
        self.person("p1")
        self.account("a1")
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        t0 = self.clock.now()
        self.clock.advance(TTL + GRACE + 5)
        self.assertEqual(self.run_expire(), {"expired": [int(lid)]})
        self.assertEqual(self.lease_of(lid), (None, "expired"))     # 不写 revoked_at：名额和续租的判断不变
        (r,) = self.rows("lease_expire")
        self.assertEqual((r["actor"], r["target"], r["ts"]), ("system:lease_expire", "p1-d1", t0 + TTL + GRACE))
        self.assertEqual((r["before"]["account_id"], r["before"]["lease_id"]), ("a1", int(lid)))
        self.assertEqual(self.run_expire(), {"expired": []})         # 再跑不重复
        self.assertEqual(len(self.rows("lease_expire")), 1)

    def test_lease_within_grace_or_renewed_is_not_expired(self):
        self.person("p1")
        self.account("a1")
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        self.clock.advance(TTL + GRACE - 1)                           # 差 1 秒过宽限期
        self.assertEqual(self.run_expire(), {"expired": []})
        self.assertEqual(self.renew("p1-d1", lid)[0], 200)            # 宽限期内还能续
        self.clock.advance(TTL + GRACE - 1)
        self.assertEqual(self.run_expire(), {"expired": []})
        self.assertEqual(self.rows("lease_expire"), [])

    def test_revoked_lease_is_not_marked_expired(self):
        self.person("p1")
        self.account("a1")
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        self.release("p1-d1", lid)
        self.clock.advance(TTL + GRACE + 5)
        self.assertEqual(self.run_expire(), {"expired": []})
        self.assertEqual(self.lease_of(lid)[1], "released")

    def test_old_expired_lease_is_marked_without_audit(self):
        self.person("p1")
        self.account("a1")
        lid = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        self.clock.advance(3 * 86400)
        self.assertEqual(self.run_expire(), {"expired": []})
        self.assertEqual(self.lease_of(lid), (None, "expired"))
        self.assertEqual(self.rows("lease_expire"), [])

    def test_expired_lease_name_is_free_again_and_job_registers(self):
        from poolsvc import jobs_runner
        runner = jobs_runner.JobRunner(types.SimpleNamespace(now=self.clock.now))
        jobs_lease_expire.register(runner)
        self.assertIn("lease_expire", runner.jobs)


class EndReasonTest(LeaseAuditCase):
    def test_admin_style_revokes_mark_revoked(self):
        self.person("p1", devices=("d1", "d2"))
        self.account("a1")
        l1 = self.acquire("p1-d1")[1]["lease"]["lease_id"]
        l2 = self.acquire("p1-d2")[1]["lease"]["lease_id"]
        self.assertEqual(scheduler.revoke_by_device(self.conn, "p1-d1", now=self.clock.now()), 1)
        self.assertEqual(scheduler.revoke_by_person(self.conn, "p1", now=self.clock.now()), 1)
        self.assertEqual((self.lease_of(l1)[1], self.lease_of(l2)[1]), ("revoked", "revoked"))

    def test_column_is_added_to_an_old_database(self):
        if sqlite3.sqlite_version_info < (3, 35):
            self.skipTest("sqlite too old for DROP COLUMN")
        self.conn.execute("ALTER TABLE leases DROP COLUMN end_reason")
        self.assertNotIn("end_reason", db._cols(self.conn, "leases"))
        db.init_db(self.conn)
        self.assertIn("end_reason", db._cols(self.conn, "leases"))


if __name__ == "__main__":
    unittest.main()
