"""旧库升级：用 v1 的建表语句建库、放数据，再用新版 init_db 打开，数据都还在。

v1 的建表语句存在 tests/fixtures/pool_schema_v1.sql（取自 182930c 的 poolsvc/db.py）。
"""
import json
import os
import stat
import sqlite3
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from poolsvc import crypto, db

V1_SQL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "pool_schema_v1.sql")
NOW = 1_700_000_000.0


def build_v1(path: str, key: bytes) -> None:
    """一个预览上那样的老库：1 个号（已用超上限）、1 个人 3 台设备、一条挂 3 台设备的租约、
    一条没挂设备的老租约、用量和对账各一行。"""
    conn = sqlite3.connect(path, isolation_level=None)
    with open(V1_SQL, encoding="utf-8") as f:
        conn.executescript(f.read())
    conn.execute("PRAGMA user_version=1")
    cred = json.dumps({"kind": "full", "data_b64": "c2VjcmV0", "version": 1})
    cipher = crypto.encrypt(key, cred, b"account:acc-1")
    conn.execute("INSERT INTO accounts(id, alias, tags, token_cipher, status, used, quota_limit, overage, "
                 "reset_day, read_at, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                 ("acc-1", "user-a", "[]", cipher, "available", 10012.0, 10000.0, 12.0, "2099-01-01",
                  NOW - 60, NOW - 86400, NOW - 60))
    conn.execute("INSERT INTO people(id, name, status, role, created_at) VALUES ('p1','Person A','active','admin',?)",
                 (NOW,))
    for i, last in ((1, NOW - 30), (2, NOW - 10), (3, None)):
        conn.execute("INSERT INTO devices(id, person_id, name, os, token_hash, last_renew_at, created_at) "
                     "VALUES (?,?,?,?,?,?,?)", ("d%d" % i, "p1", "mac%d" % i, "darwin",
                                                crypto.hash_token("tok%d" % i), last, NOW))
    conn.execute("INSERT INTO leases(id, account_id, person_id, expires_at, created_at) VALUES (7,'acc-1','p1',?,?)",
                 (NOW + 3600, NOW - 600))
    conn.execute("INSERT INTO lease_devices VALUES (7,'d1')")
    conn.execute("INSERT INTO lease_devices VALUES (7,'d2')")
    conn.execute("INSERT INTO lease_devices VALUES (7,'d3')")
    conn.execute("INSERT INTO leases(id, account_id, person_id, expires_at, created_at) VALUES (8,'acc-1','p1',?,?)",
                 (NOW + 3600, NOW - 600))
    conn.execute("INSERT INTO usage VALUES ('p1|r#0', ?, ?, 'p1', 'd1', 'acc-1', 5.5)", (NOW - 100, NOW - 50))
    conn.execute("INSERT INTO used_delta VALUES ('2023-11-13', 'acc-1', 42.0)")
    conn.execute("INSERT INTO recon VALUES ('2023-11-13', 'acc-1', 42.0, 5.5, 36.5)")
    conn.close()


class UpgradeTest(unittest.TestCase):
    def setUp(self):
        self.dir = S.make_tmp_dir()
        self.path = os.path.join(self.dir, "pool.db")
        _kp, self.key = S.make_key_file(self.dir)
        build_v1(self.path, self.key)
        self.conn = S.open_db(self.path)
        db.init_db(self.conn)

    def tearDown(self):
        self.conn.close()

    def q(self, sql, *args):
        return self.conn.execute(sql, args).fetchall()

    def test_v1_data_survives_upgrade(self):
        self.assertEqual(self.q("PRAGMA user_version"), [(db.SCHEMA_VERSION,)])
        self.assertEqual(self.q("SELECT id, alias, status FROM accounts"), [("acc-1", "user-a", "available")])
        self.assertEqual(json.loads(db.read_account_token(self.conn, self.key, "acc-1"))["data_b64"], "c2VjcmV0")
        self.assertEqual(self.q("SELECT COUNT(*) FROM devices"), [(3,)])
        self.assertEqual(self.q("SELECT report_id, credit, region FROM usage"), [("p1|r#0", 5.5, "")])
        self.assertEqual(self.q("SELECT day, account_id, delta, region FROM used_delta"),
                         [("2023-11-13", "acc-1", 42.0, "")])
        self.assertEqual(self.q("SELECT day, account_id, diff, region FROM recon"),
                         [("2023-11-13", "acc-1", 36.5, "")])

    def test_v1_reading_becomes_region_unknown_slot(self):
        self.assertEqual(self.q("SELECT region, used, quota_limit, overage, reset_day, read_at FROM account_slots"),
                         [("", 10012.0, 10000.0, 12.0, "2099-01-01", NOW - 60)])

    def test_v1_lease_split_one_per_device_keeping_id_for_latest(self):
        """B：挂 3 台设备的租约 7 拆成三条；原号 7 留给最近续租的 d2。没挂设备的租约 8 不动。"""
        rows = self.q("SELECT id, device_id, expires_at, revoked_at FROM leases ORDER BY id")
        self.assertEqual(rows[0], (7, "d2", NOW + 3600, None))
        self.assertEqual(rows[1], (8, None, NOW + 3600, None))
        self.assertEqual([r[1:] for r in rows[2:]], [("d1", NOW + 3600, None), ("d3", NOW + 3600, None)])
        self.assertEqual(self.q("SELECT COUNT(*) FROM lease_devices"), [(0,)])

    def test_split_over_cap_is_not_revoked(self):
        """拆完这个号有 4 条有效租约（上限 3）：一条都不撤销，只拦新借。"""
        self.assertEqual(self.q("SELECT COUNT(*) FROM leases WHERE revoked_at IS NULL"), [(4,)])

    def test_backup_written_before_upgrade(self):
        bak = self.path + ".v1-backup"
        self.assertTrue(os.path.isfile(bak))
        self.assertEqual(stat.S_IMODE(os.stat(bak).st_mode), 0o600)       # 不跟 umask（库本身也是 0600）
        old = sqlite3.connect(bak)
        try:
            self.assertEqual(old.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertNotIn("region", {r[1] for r in old.execute("PRAGMA table_info(leases)")})
        finally:
            old.close()

    def test_init_again_is_noop(self):
        db.init_db(self.conn)
        self.assertEqual(self.q("SELECT COUNT(*) FROM account_slots"), [(1,)])
        self.assertEqual(self.q("SELECT COUNT(*) FROM used_delta"), [(1,)])
        self.assertEqual(self.q("SELECT COUNT(*) FROM leases"), [(4,)])
        self.assertFalse(os.path.exists(self.path + ".v1-backup.1"))     # 已是新版，不再备份

    def test_new_columns_indexed_after_add(self):
        names = {r[1] for r in self.q("PRAGMA index_list(leases)")}
        self.assertIn("idx_leases_slot", names)

    def test_devices_get_revoke_and_delete_columns_with_old_rows_untouched(self):
        cols = {r[1] for r in self.q("PRAGMA table_info(devices)")}
        self.assertTrue({"revoked_at", "revoked_by", "deleted_at", "deleted_by"} <= cols)
        self.assertEqual(self.q("SELECT COUNT(*) FROM devices WHERE deleted_at IS NOT NULL"), [(0,)])
        self.assertEqual(self.q("SELECT COUNT(*) FROM devices"), [(3,)])


if __name__ == "__main__":
    unittest.main()
