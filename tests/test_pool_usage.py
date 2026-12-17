"""账号池 T17：本机用量读取。库一律是测试里临时建的，不提交二进制。"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import unittest

import _support
from _support import TempCase

import pool_usage

T0 = 1_800_000_000_000  # 毫秒


def make_usage_db(path, rows):
    """rows: [(key, continuation_id, [credit...], updated_at_ms)]，列和 kiro-cli 的一样。"""
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE conversations_v2 (key TEXT, conversation_id TEXT, value TEXT, "
                 "created_at INTEGER, updated_at INTEGER, PRIMARY KEY (key, conversation_id))")
    for key, cont, credits, upd in rows:
        put_row(conn, key, cont, credits, upd)
    conn.commit()
    conn.close()


def put_row(conn, key, cont, credits, upd):
    value = json.dumps({"conversation_id": key, "user_turn_metadata": {
        "continuation_id": cont,
        "usage_info": [{"value": c, "unit": "credit", "unit_plural": "credits"} for c in credits]}})
    conn.execute("INSERT OR REPLACE INTO conversations_v2 VALUES (?,?,?,?,?)", (key, key, value, T0, upd))


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def iso(ms):
    import datetime
    d = datetime.datetime.fromtimestamp(ms / 1000, datetime.timezone.utc)
    return d.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (ms % 1000)


def v3_line(turn, credits, ms, kind="usage_summary"):
    return json.dumps({"id": turn + "-usage", "timestamp": iso(ms), "payload": {
        "type": kind, "turnId": turn,
        "promptTurnSummaries": [{"unit": "credit", "unitPlural": "credits", "usage": c} for c in credits]}})


def make_v3(root, sess, lines, h="bfa63d507d27e2a9"):
    """在 root/.kiro/sessions/<h>/<sess>/messages.jsonl 写 V3 会话；返回会话根目录。"""
    d = os.path.join(root, ".kiro", "sessions", h, sess)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "messages.jsonl"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.utime(os.path.join(d, "messages.jsonl"), (T0 / 1000 + 100, T0 / 1000 + 100))  # 文件时间晚于所有行，像真文件
    return os.path.join(root, ".kiro", "sessions")


class UsageCase(TempCase):
    def setUp(self):
        super().setUp()
        self.db = os.path.join(self.tmp, "data.sqlite3")
        self.cur = os.path.join(self.tmp, "pool_usage_cursor.json")

    def total(self, report):
        return sum(i["credit"] for i in report["items"])


class TestReport(UsageCase):
    def test_total_equals_db_total(self):
        make_usage_db(self.db, [("a", "c1", [0.5, 0.25], T0 + 1000), ("b", "c2", [1.0, 0.125, 0.125], T0 + 2000)])
        rep = pool_usage.collect(self.db, self.cur, [(T0, "acc1")])
        self.assertAlmostEqual(self.total(rep), 2.0)
        self.assertEqual(rep["items"][0]["turns"], 2)
        self.assertEqual(set(rep), {"report_id", "period_start", "period_end", "items"})
        self.assertEqual(set(rep["items"][0]), {"account_id", "start_at", "end_at", "credit", "turns"})
        self.assertRegex(rep["period_start"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertLessEqual(len(rep["report_id"]), 64)

    def test_split_by_switch_time(self):
        make_usage_db(self.db, [("a", "c", [1.0], T0 + 1000), ("b", "c", [2.0], T0 + 5000), ("c", "c", [4.0], T0 + 9000)])
        segs = [(T0, "old"), (T0 + 5000, "new")]  # 恰在换号时刻的轮次归新号
        rep = pool_usage.collect(self.db, self.cur, segs)
        got = {i["account_id"]: i["credit"] for i in rep["items"]}
        self.assertEqual(got, {"old": 1.0, "new": 6.0})

    def test_turn_before_first_segment_is_skipped(self):
        make_usage_db(self.db, [("a", "c", [1.0], T0 + 1000)])
        self.assertIsNone(pool_usage.collect(self.db, self.cur, [(T0 + 2000, "acc")]))


class TestCursor(UsageCase):
    def test_failure_resends_same_package_no_loss_no_dup(self):
        make_usage_db(self.db, [("a", "c", [1.0], T0 + 1000)])
        segs = [(T0, "acc")]
        first = pool_usage.collect(self.db, self.cur, segs)
        # 上报失败：不 commit。这时库里又来了新轮次
        conn = sqlite3.connect(self.db)
        put_row(conn, "b", "c", [2.0], T0 + 2000)
        conn.commit()
        conn.close()
        again = pool_usage.collect(self.db, self.cur, segs)
        self.assertEqual(again, first)  # 同一个包、同一个 report_id
        self.assertTrue(pool_usage.commit(self.cur, first["report_id"]))
        second = pool_usage.collect(self.db, self.cur, segs)
        self.assertEqual(self.total(second), 2.0)  # 只带新增，不重复
        self.assertNotEqual(second["report_id"], first["report_id"])
        self.assertTrue(pool_usage.commit(self.cur, second["report_id"]))
        self.assertIsNone(pool_usage.collect(self.db, self.cur, segs))

    def test_unfinished_turn_reports_only_the_difference(self):
        make_usage_db(self.db, [("a", "c", [1.0], T0 + 1000)])
        segs = [(T0, "acc")]
        r1 = pool_usage.collect(self.db, self.cur, segs)
        pool_usage.commit(self.cur, r1["report_id"])
        conn = sqlite3.connect(self.db)
        put_row(conn, "a", "c", [1.0, 0.5], T0 + 3000)  # 同一轮又多了 0.5
        conn.commit()
        conn.close()
        r2 = pool_usage.collect(self.db, self.cur, segs)
        self.assertAlmostEqual(self.total(r2), 0.5)

    def test_cursor_survives_restart_and_stale_commit_ignored(self):
        make_usage_db(self.db, [("a", "c", [1.0], T0 + 1000)])
        r = pool_usage.collect(self.db, self.cur, [(T0, "acc")])
        self.assertFalse(pool_usage.commit(self.cur, "not-this-one"))
        self.assertEqual(pool_usage.collect(self.db, self.cur, [(T0, "acc")]), r)


class TestMissing(UsageCase):
    def test_no_db_or_no_table_means_no_usage(self):
        self.assertIsNone(pool_usage.collect(os.path.join(self.tmp, "nope.sqlite3"), self.cur, [(T0, "a")]))
        self.assertIsNone(pool_usage.collect(None, self.cur, [(T0, "a")]))
        conn = sqlite3.connect(self.db)
        conn.execute("CREATE TABLE other (x)")
        conn.commit()
        conn.close()
        self.assertIsNone(pool_usage.collect(self.db, self.cur, [(T0, "a")]))

    def test_bad_json_rows_are_ignored(self):
        make_usage_db(self.db, [("a", "c", [1.0], T0 + 1000)])
        conn = sqlite3.connect(self.db)
        conn.execute("INSERT INTO conversations_v2 VALUES ('x','x','not json',1,?)", (T0 + 2000,))
        conn.commit()
        conn.close()
        rep = pool_usage.collect(self.db, self.cur, [(T0, "acc")])
        self.assertEqual(self.total(rep), 1.0)

    def test_db_path_none_when_missing(self):
        self.assertIsNone(pool_usage.db_path(env={}, home=self.tmp))


class TestReadOnly(UsageCase):
    def test_db_file_unchanged(self):
        make_usage_db(self.db, [("a", "c", [1.0], T0 + 1000)])
        before = sha(self.db)
        r = pool_usage.collect(self.db, self.cur, [(T0, "acc")])
        pool_usage.commit(self.cur, r["report_id"])
        pool_usage.collect(self.db, self.cur, [(T0, "acc")])
        self.assertEqual(sha(self.db), before)
        self.assertEqual([f for f in os.listdir(self.tmp) if f.startswith("data.sqlite3-")], [])


if __name__ == "__main__":
    unittest.main()


class TestV3(UsageCase):
    def test_v3_normal_turns_summed_and_split_by_time(self):
        sd = make_v3(self.tmp, "sess_a", [
            '{"id":"u","payload":{"type":"user"}}',
            v3_line("t1", [0.25, 0.25], T0 + 1000),
            v3_line("t2", [1.0], T0 + 5000),
            v3_line("t3", [], T0 + 6000)])
        rep = pool_usage.collect(None, self.cur, [(T0, "old"), (T0 + 5000, "new")], sd)
        got = {i["account_id"]: i["credit"] for i in rep["items"]}
        self.assertEqual(got, {"old": 0.5, "new": 1.0})
        self.assertEqual(sum(i["turns"] for i in rep["items"]), 2)

    def test_v2_and_v3_together_counted_once_each(self):
        make_usage_db(self.db, [("a", "c1", [1.0], T0 + 1000)])
        sd = make_v3(self.tmp, "sess_a", [v3_line("t1", [2.0], T0 + 2000)])
        rep = pool_usage.collect(self.db, self.cur, [(T0, "acc")], sd)
        self.assertAlmostEqual(self.total(rep), 3.0)
        pool_usage.commit(self.cur, rep["report_id"])
        self.assertIsNone(pool_usage.collect(self.db, self.cur, [(T0, "acc")], sd))

    def test_same_turn_same_id_in_two_sessions_not_merged(self):
        sd = make_v3(self.tmp, "sess_a", [v3_line("t1", [1.0], T0 + 1000)])
        r = pool_usage.collect(None, self.cur, [(T0, "a")], sd)
        pool_usage.commit(self.cur, r["report_id"])
        make_v3(self.tmp, "sess_b", [v3_line("t1", [1.0], T0 + 1000)])
        self.assertAlmostEqual(self.total(pool_usage.collect(None, self.cur, [(T0, "a")], sd)), 1.0)

    def test_reread_after_commit_adds_nothing_and_new_line_is_picked(self):
        lines = [v3_line("t1", [1.0], T0 + 1000)]
        sd = make_v3(self.tmp, "sess_a", lines)
        r = pool_usage.collect(None, self.cur, [(T0, "acc")], sd)
        pool_usage.commit(self.cur, r["report_id"])
        self.assertIsNone(pool_usage.collect(None, self.cur, [(T0, "acc")], sd))
        make_v3(self.tmp, "sess_a", lines + [v3_line("t2", [0.5], T0 + 2000)])
        r2 = pool_usage.collect(None, self.cur, [(T0, "acc")], sd)
        self.assertAlmostEqual(self.total(r2), 0.5)

    def test_bad_lines_are_skipped_and_counted(self):
        sd = make_v3(self.tmp, "sess_a", [
            "not json {\"usage_summary\"",
            '{"timestamp":"bad","payload":{"type":"usage_summary","turnId":"x","promptTurnSummaries":[]}}',
            '{"timestamp":"%s","payload":{"type":"usage_summary","turnId":"y","promptTurnSummaries":"oops"}}' % iso(T0),
            v3_line("t1", [1.0], T0 + 1000),
            v3_line("tool", [9.0], T0 + 1000, kind="tool_call")])
        stats = {}
        turns = pool_usage.read_v3_turns(sd, 0, stats)
        self.assertEqual([t[2] for t in turns], [1.0])
        self.assertEqual(stats["skipped"], 3)
        self.assertAlmostEqual(self.total(pool_usage.collect(None, self.cur, [(T0, "a")], sd)), 1.0)

    def test_empty_missing_or_unreadable_dirs(self):
        empty = os.path.join(self.tmp, ".kiro", "sessions")
        os.makedirs(os.path.join(empty, "h1", "sess_x"))
        self.assertEqual(pool_usage.read_v3_turns(empty), [])
        self.assertEqual(pool_usage.read_v3_turns(os.path.join(self.tmp, "nope")), [])
        self.assertEqual(pool_usage.read_v3_turns(None), [])
        self.assertIsNone(pool_usage.collect(None, self.cur, [(T0, "a")], empty))
        self.assertEqual(pool_usage.sessions_dir(home=self.tmp), empty)
        self.assertIsNone(pool_usage.sessions_dir(home=os.path.join(self.tmp, "none")))

    def test_window_boundary_is_inclusive_at_since(self):
        sd = make_v3(self.tmp, "sess_a", [
            v3_line("a", [1.0], T0 + 999), v3_line("b", [2.0], T0 + 1000), v3_line("c", [4.0], T0 + 1001)])
        got = [t[2] for t in pool_usage.read_v3_turns(sd, T0 + 1000)]
        self.assertEqual(got, [2.0, 4.0])

    def test_v3_files_unchanged(self):
        sd = make_v3(self.tmp, "sess_a", [v3_line("t1", [1.0], T0 + 1000)])
        f = os.path.join(sd, "bfa63d507d27e2a9", "sess_a", "messages.jsonl")
        before = sha(f)
        pool_usage.collect(None, self.cur, [(T0, "acc")], sd)
        self.assertEqual(sha(f), before)
