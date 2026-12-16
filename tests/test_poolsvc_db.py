"""poolsvc.db 和 poolsvc.audit：建表、令牌不落明文、占名额并发、审计不含令牌和邮箱。"""
import sqlite3
import threading
import unittest

import _support  # noqa: F401  整进程防护（test_support_guard 要求每个测试文件都有）
import _poolsvc_support as S
from poolsvc import audit, crypto, db

TOKEN = "aoaAAAAAH-super-secret-token-9f8e7d6c5b4a"
EMAIL = "alice.example@corp-mail.example.com"


class SchemaTest(S.PoolCase):
    def test_all_tables_exist_and_wal(self):
        names = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for t in ("accounts", "people", "devices", "leases", "lease_devices", "usage", "recon",
                  "audit", "alerts", "config", "device_auth", "web_sessions"):
            self.assertIn(t, names)
        self.assertEqual(self.conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        self.assertEqual(self.conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)

    def test_init_twice_is_safe(self):
        db.init_db(self.conn)
        db.init_db(self.conn)

    def test_accounts_table_has_no_email_column(self):
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(accounts)")}
        self.assertNotIn("email", cols)
        self.assertIn("token_cipher", cols)
        self.assertNotIn("token", cols)


class TokenAtRestTest(S.PoolCase):
    def test_token_plaintext_not_in_db_bytes(self):
        db.upsert_account(self.conn, self.key, "acc1", "号一", TOKEN, now=self.clock.now())
        self.assertNotIn(TOKEN.encode(), self.db_bytes())          # 含 -wal，检查点前
        self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.assertNotIn(TOKEN.encode(), self.db_bytes())          # 检查点后

    def test_token_reads_back(self):
        db.upsert_account(self.conn, self.key, "acc1", "号一", TOKEN, now=self.clock.now())
        self.assertEqual(db.read_account_token(self.conn, self.key, "acc1"), TOKEN)

    def test_cipher_is_bound_to_account_id(self):
        db.upsert_account(self.conn, self.key, "acc1", "a", TOKEN, now=self.clock.now())
        db.upsert_account(self.conn, self.key, "acc2", "b", "other", now=self.clock.now())
        c1 = self.conn.execute("SELECT token_cipher FROM accounts WHERE id='acc1'").fetchone()[0]
        self.conn.execute("UPDATE accounts SET token_cipher=? WHERE id='acc2'", (c1,))
        with self.assertRaises(crypto.DecryptError):
            db.read_account_token(self.conn, self.key, "acc2")

    def test_upsert_updates_not_duplicates(self):
        self.assertTrue(db.upsert_account(self.conn, self.key, "acc1", "a", "t1", now=1, tags=["x"]))
        db.set_account_status(self.conn, "acc1", "relogin", now=2)
        self.assertFalse(db.upsert_account(self.conn, self.key, "acc1", "a2", "t2", now=3))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0], 1)
        row = self.conn.execute("SELECT alias, status, tags FROM accounts WHERE id='acc1'").fetchone()
        self.assertEqual(row, ("a2", "available", '["x"]'))
        self.assertEqual(db.read_account_token(self.conn, self.key, "acc1"), "t2")

    def test_device_token_stored_as_hash_only(self):
        db.add_person(self.conn, "p1", "甲", now=1)
        dev_token = crypto.new_token()
        db.add_device(self.conn, "d1", "p1", dev_token, now=1)
        self.assertNotIn(dev_token.encode(), self.db_bytes())
        found = db.find_device_by_token(self.conn, dev_token)
        self.assertEqual((found["id"], found["person_id"], found["revoked"]), ("d1", "p1", False))
        self.assertIsNone(db.find_device_by_token(self.conn, dev_token + "x"))


class LeaseTest(S.PoolCase):
    def setUp(self):
        super().setUp()
        self.now = self.clock.now()
        db.upsert_account(self.conn, self.key, "acc1", "a", "t", now=self.now)
        for i in range(5):
            db.add_person(self.conn, "p%d" % i, "人%d" % i, now=self.now)

    def claim(self, person, **kw):
        return db.claim_lease(self.conn, "acc1", person, now=self.clock.now(), ttl=7200, **kw)

    def test_max_three_users(self):
        ids = [self.claim("p%d" % i) for i in range(5)]
        self.assertTrue(all(ids[:3]))
        self.assertEqual(ids[3:], [None, None])
        self.assertEqual(db.active_lease_count(self.conn, "acc1", now=self.clock.now()), 3)

    def test_same_person_reuses_lease(self):
        a = self.claim("p0")
        b = self.claim("p0")
        self.assertEqual(a, b)
        self.assertEqual(db.active_lease_count(self.conn, "acc1", now=self.clock.now()), 1)

    def test_full_account_still_returns_existing_lease_to_holder(self):
        ids = [self.claim("p%d" % i) for i in range(3)]
        self.assertEqual(self.claim("p1"), ids[1])

    def test_expired_and_revoked_free_the_slot(self):
        first = [self.claim("p%d" % i) for i in range(3)]
        self.assertIsNone(self.claim("p3"))
        db.revoke_lease(self.conn, first[0], now=self.clock.now())
        self.assertTrue(self.claim("p3"))
        self.clock.advance(7201)                       # 其余全部到期
        self.assertTrue(self.claim("p4"))
        self.assertEqual(db.active_lease_count(self.conn, "acc1", now=self.clock.now()), 1)

    def test_unavailable_account_cannot_be_claimed(self):
        db.set_account_status(self.conn, "acc1", "relogin", now=self.now)
        self.assertIsNone(self.claim("p0"))
        db.set_account_status(self.conn, "acc1", "disabled", now=self.now)
        self.assertIsNone(self.claim("p0"))
        self.assertIsNone(db.claim_lease(self.conn, "no-such", "p0", now=self.now, ttl=1))

    def test_renew_only_while_valid(self):
        lid = self.claim("p0")
        self.clock.advance(3600)
        self.assertTrue(db.renew_lease(self.conn, lid, now=self.clock.now(), ttl=7200))
        self.clock.advance(7201)
        self.assertFalse(db.renew_lease(self.conn, lid, now=self.clock.now(), ttl=7200))

    def test_revoke_by_account_and_person(self):
        for i in range(3):
            self.claim("p%d" % i)
        self.assertEqual(db.revoke_leases_of_person(self.conn, "p0", now=self.clock.now()), 1)
        self.assertEqual(db.revoke_leases_of_account(self.conn, "acc1", now=self.clock.now()), 2)
        self.assertEqual(db.active_lease_count(self.conn, "acc1", now=self.clock.now()), 0)

    def test_concurrent_20_threads_one_slot_only_one_wins(self):
        # 先占满 2 个，只剩 1 个名额，20 个人同时抢
        self.claim("p0")
        self.claim("p1")
        for i in range(20):
            db.add_person(self.conn, "c%d" % i, "抢%d" % i, now=self.now)
        barrier = threading.Barrier(20)
        results, errors = [], []
        lock = threading.Lock()

        def worker(pid):
            conn = S.open_db(self.db_path)             # 每个线程自己的连接
            try:
                barrier.wait(timeout=10)
                r = db.claim_lease(conn, "acc1", pid, now=self.now, ttl=7200, max_users=3)
                with lock:
                    results.append(r)
            except Exception as e:                      # noqa: BLE001
                with lock:
                    errors.append(repr(e))
            finally:
                conn.close()

        threads = [threading.Thread(target=worker, args=("c%d" % i,)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 20)
        self.assertEqual(sum(1 for r in results if r), 1)
        self.assertEqual(db.active_lease_count(self.conn, "acc1", now=self.now), 3)

    def test_concurrent_20_threads_one_slot_total(self):
        # 上限 1：20 个人抢，只有 1 个成功
        barrier = threading.Barrier(20)
        results = []
        lock = threading.Lock()
        for i in range(20):
            db.add_person(self.conn, "c%d" % i, "抢%d" % i, now=self.now)

        def worker(pid):
            conn = S.open_db(self.db_path)
            try:
                barrier.wait(timeout=10)
                r = db.claim_lease(conn, "acc1", pid, now=self.now, ttl=7200, max_users=1)
                with lock:
                    results.append(r)
            finally:
                conn.close()

        threads = [threading.Thread(target=worker, args=("c%d" % i,)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        self.assertEqual(sum(1 for r in results if r), 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM leases WHERE account_id='acc1'").fetchone()[0], 1)

    def test_tx_rolls_back_on_error(self):
        with self.assertRaises(RuntimeError):
            with db.tx(self.conn):
                self.conn.execute("INSERT INTO config(key, value) VALUES ('k','v')")
                raise RuntimeError("boom")
        self.assertIsNone(self.conn.execute("SELECT 1 FROM config WHERE key='k'").fetchone())
        with db.tx(self.conn):
            self.conn.execute("INSERT INTO config(key, value) VALUES ('k','v')")
        self.assertIsNotNone(self.conn.execute("SELECT 1 FROM config WHERE key='k'").fetchone())

    def test_foreign_key_enforced(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("INSERT INTO leases(account_id, person_id, expires_at, created_at) "
                              "VALUES ('acc1','ghost',1,1)")


class AuditTest(S.PoolCase):
    def test_write_and_query(self):
        audit.write(self.conn, "admin1", "account.push", "acc1",
                    before=None, after={"alias": "号一", "status": "available"}, now=10)
        audit.write(self.conn, "admin1", "account.remove", "acc1",
                    before={"status": "available"}, after=None, now=20)
        rows = audit.query(self.conn)
        self.assertEqual([r["action"] for r in rows], ["account.remove", "account.push"])
        self.assertEqual(rows[1]["after"], {"alias": "号一", "status": "available"})
        self.assertEqual(len(audit.query(self.conn, action="account.push")), 1)
        self.assertEqual(len(audit.query(self.conn, since=15)), 1)

    def test_no_token_or_email_in_audit_rows(self):
        audit.write(self.conn, "admin1", "account.push", "acc1",
                    before={"token": TOKEN, "refresh_token": TOKEN, "note": "owner " + EMAIL},
                    after={"token_cipher": b"x".hex(), "list": [EMAIL, {"password": "pw"}],
                           "alias": "ok", "Authorization": "Bearer " + TOKEN}, now=1)
        audit.write(self.conn, EMAIL, "login", "x " + EMAIL, now=2)
        dump = repr(self.conn.execute("SELECT * FROM audit").fetchall())
        self.assertNotIn(TOKEN, dump)
        self.assertNotIn(EMAIL, dump)
        self.assertNotIn("corp-mail.example.com", dump)
        self.assertNotIn(TOKEN.encode(), self.db_bytes())
        self.assertNotIn(EMAIL.encode(), self.db_bytes())
        self.assertIn("ok", dump)                       # 普通字段保留

    def test_purge_keeps_one_year(self):
        now = 400 * 86400.0
        audit.write(self.conn, "a", "old", now=now - 366 * 86400)
        audit.write(self.conn, "a", "new", now=now - 364 * 86400)
        self.assertEqual(audit.purge(self.conn, now=now), 1)
        self.assertEqual([r["action"] for r in audit.query(self.conn)], ["new"])


if __name__ == "__main__":
    unittest.main()
