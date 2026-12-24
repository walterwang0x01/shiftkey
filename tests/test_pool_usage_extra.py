"""号池：读 Loop 等其他 HOME 里的 kiro 用量，并按各 HOME 登录的令牌指纹归号。
目录布局照 infra01 的 diag3：conversations/shared/<hash>/home 和 workspaces/run-<id>/.agentflow/private-home/<agent>。"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import unittest
from unittest import mock

import _support
from _support import TempCase

import pool_agent
import pool_usage
from test_pool_usage import T0, make_v3, sha, v3_line

A, B = "acct_aaaaaa111111", "acct_bbbbbb222222"
SEGS = [(T0 - 3_600_000, A), (T0 + 600_000, B)]      # B 从 T0+10 分钟起
TOK_A, TOK_B = "token-of-account-A", "token-of-account-B"


def fp(tok):
    return hashlib.sha256(tok.encode()).hexdigest()[:12]


FPS = {fp(TOK_A): A, fp(TOK_B): B}


def make_login(home, tok, with_row=True, with_table=True):
    d = os.path.join(home, ".local", "share", "kiro-cli")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "data.sqlite3")
    conn = sqlite3.connect(path)
    if with_table:
        conn.execute("CREATE TABLE auth_kv (key TEXT PRIMARY KEY, value TEXT)")
        if with_row:
            conn.execute("INSERT INTO auth_kv VALUES (?, ?)", ("kirocli:odic:token", json.dumps(
                {"access_token": tok, "expires_at": "2026-12-23T08:00:00Z", "region": "us-east-1"} if tok else {"expires_at": "x"})))
    conn.commit()
    conn.close()
    return path


class ExtraBase(TempCase):
    def setUp(self):
        super().setUp()
        self.data = os.path.join(self.tmp, "LoopForge", ".data")
        self.me = os.path.join(self.tmp, "me")
        os.makedirs(self.me)
        self.cursor = os.path.join(self.tmp, "cursor.json")

    def shared(self, name, tok, turns, **kw):
        h = os.path.join(self.data, "conversations", "shared", name, "home")
        return self.fill(h, tok, turns, **kw)

    def private(self, run, agent, tok, turns, **kw):
        h = os.path.join(self.data, "workspaces", run, ".agentflow", "private-home", agent)
        return self.fill(h, tok, turns, **kw)

    def fill(self, h, tok, turns, sess="s1", hashdir="aaaa1111", login=True, **kw):
        make_v3(h, sess, [v3_line(t, [c], ms) for t, c, ms in turns], h=hashdir)
        if login:
            make_login(h, tok, **kw)
        return h

    def globs(self):
        return [os.path.join(self.data, "conversations", "shared", "*", "home"),
                os.path.join(self.data, "workspaces", "run-*", ".agentflow", "private-home", "*")]

    def extra(self):
        found = pool_usage.find_extra_homes(self.globs(), home=self.me)
        homes = [h for _g, h in found]
        home_fps = {}
        for h in homes:
            fingerprint = pool_usage.home_fp(h)
            if fingerprint:
                home_fps[os.path.realpath(h)] = [[T0 - 7_200_000, fingerprint]]
        return {"homes": homes, "globs": [g for g, _h in found], "fps": FPS, "home_fps": home_fps}

    def credit_by_account(self, report):
        return {i["account_id"]: (i["credit"], i["turns"]) for i in report["items"]}


class DiscoveryTests(ExtraBase):
    def test_no_dirs_means_nothing_found(self):
        self.assertEqual(pool_usage.find_extra_homes(self.globs(), home=self.me), [])
        self.assertEqual(pool_usage.find_extra_homes([], home=self.me), [])

    def test_extra_env_unset_uses_default_globs(self):
        g = pool_usage.extra_globs({})
        self.assertEqual(len(g), 2)
        self.assertIn("conversations/shared/*/home", g[0])
        self.assertIn("workspaces/run-*/.agentflow/private-home/*", g[1])

    def test_extra_env_replaces_default_globs(self):
        env = {pool_usage.EXTRA_ENV: os.pathsep.join(["/a/*", "/b/*"])}
        self.assertEqual(pool_usage.extra_globs(env), ["/a/*", "/b/*"])

    def test_extra_env_empty_disables_scanning(self):
        self.assertEqual(pool_usage.extra_globs({pool_usage.EXTRA_ENV: ""}), [])

    def test_finds_both_layouts_skips_dirs_without_sessions_and_own_home(self):
        s = self.shared("h1", TOK_B, [("t1", 1.0, T0)])
        p = self.private("run-1", "kiro-coder", TOK_B, [("t2", 1.0, T0)])
        os.makedirs(os.path.join(self.data, "conversations", "shared", "empty", "home"))
        mine = self.data and os.path.join(self.data, "conversations", "shared", "h1", "home")
        found = [h for _g, h in pool_usage.find_extra_homes(self.globs(), home=self.me)]
        self.assertEqual(sorted(found), sorted([s, p]))
        self.assertEqual([h for _g, h in pool_usage.find_extra_homes(self.globs(), home=mine)], [p])


class HomeFingerprintTests(ExtraBase):
    def test_token_fp_is_sha256_12_of_access_token(self):
        self.assertEqual(pool_usage.token_fp(json.dumps({"access_token": "abc"})),
                         hashlib.sha256(b"abc").hexdigest()[:12])
        self.assertEqual(pool_usage.token_fp("not json"), hashlib.sha256(b"not json").hexdigest()[:12])
        self.assertIsNone(pool_usage.token_fp(json.dumps({"expires_at": "x"})))
        self.assertIsNone(pool_usage.token_fp(""))
        self.assertIsNone(pool_usage.token_fp(None))

    def test_reads_fingerprint_without_touching_the_db(self):
        h = self.shared("h1", TOK_B, [("t1", 1.0, T0)])
        db = os.path.join(h, ".local", "share", "kiro-cli", "data.sqlite3")
        before, mt = sha(db), os.stat(db).st_mtime_ns
        self.assertEqual(pool_usage.home_fp(h), fp(TOK_B))
        self.assertEqual((sha(db), os.stat(db).st_mtime_ns), (before, mt))
        self.assertEqual(sorted(os.listdir(os.path.dirname(db))), ["data.sqlite3"])      # 没有留下 -journal、-wal

    def test_missing_db_no_token_and_no_table_give_none(self):
        self.assertIsNone(pool_usage.home_fp(self.shared("m", TOK_B, [("t1", 1.0, T0)], login=False)))
        self.assertIsNone(pool_usage.home_fp(self.shared("n", None, [("t1", 1.0, T0)])))
        self.assertIsNone(pool_usage.home_fp(self.shared("o", TOK_B, [("t1", 1.0, T0)], with_row=False)))
        self.assertIsNone(pool_usage.home_fp(self.shared("p", TOK_B, [("t1", 1.0, T0)], with_table=False)))

    def test_garbage_db_gives_none(self):
        h = self.shared("g", TOK_B, [("t1", 1.0, T0)], login=False)
        d = os.path.join(h, ".local", "share", "kiro-cli")
        os.makedirs(d)
        with open(os.path.join(d, "data.sqlite3"), "wb") as f:
            f.write(b"this is not sqlite" * 50)
        self.assertIsNone(pool_usage.home_fp(h))


class AttributionTests(ExtraBase):
    def layout(self):
        """diag3 的情形：新拷的（和 /root 同指纹）、换号后没重拷的旧令牌、没有库、库里没令牌。"""
        self.shared("fresh", TOK_B, [("f1", 2.0, T0 + 700_000)], hashdir="aa01")
        self.shared("stale", TOK_A, [("s1", 4.0, T0 + 700_000)], hashdir="aa02")
        self.private("run-9", "agent1", TOK_B, [("p1", 8.0, T0 + 800_000)], hashdir="aa03")
        self.shared("nodb", None, [("n1", 16.0, T0 + 700_000)], hashdir="aa04", login=False)
        self.shared("notoken", None, [("k1", 32.0, T0 + 100_000)], hashdir="aa05")
        self.shared("unknown", "token-from-elsewhere", [("u1", 64.0, T0 + 100_000)], hashdir="aa06")

    def test_timeline_uses_historical_fingerprint_and_falls_back_to_segment(self):
        h = os.path.join(self.tmp, "timeline-home")
        history = {os.path.realpath(h): [[T0 - 1_000, fp(TOK_A)], [T0 + 1_000, fp(TOK_B)],
                                         [T0 + 2_000, "unknown-fingerprint"]]}
        turns = [("before", T0 - 2_000, 1.0, h), ("old", T0, 2.0, h),
                 ("new", T0 + 1_500, 4.0, h), ("unknown", T0 + 3_000, 8.0, h)]
        got = pool_usage.attribute_extra(turns, FPS, SEGS, history)
        self.assertEqual([(acc, rule) for _tid, _at, _credit, acc, rule in got],
                         [(A, "segment"), (A, "fp"), (B, "fp"), (B, "segment")])

    def test_collect_attributes_by_fingerprint_then_by_time(self):
        self.layout()
        rep = pool_usage.collect(None, self.cursor, SEGS, None, extra=self.extra())
        self.assertEqual(set(rep), {"report_id", "period_start", "period_end", "items"})
        self.assertEqual(set(rep["items"][0]), {"account_id", "start_at", "end_at", "credit", "turns"})
        got = self.credit_by_account(rep)
        # B：fresh 2 + private 8 按令牌；nodb 16 按时间（T0+700s 在 B 段）
        # A：stale 4 按令牌（按时间会错归给 B）；notoken 32、unknown 64 按时间（T0+100s 在 A 段）
        self.assertEqual(got, {A: (4.0 + 32.0 + 64.0, 3), B: (2.0 + 8.0 + 16.0, 3)})

    def test_second_collect_counts_nothing_twice(self):
        self.layout()
        rep = pool_usage.collect(None, self.cursor, SEGS, None, extra=self.extra())
        pool_usage.commit(self.cursor, rep["report_id"])
        self.assertIsNone(pool_usage.collect(None, self.cursor, SEGS, None, extra=self.extra()))

    def test_new_turn_in_known_home_is_a_delta_only(self):
        h = self.shared("fresh", TOK_B, [("f1", 2.0, T0 + 700_000)])
        rep = pool_usage.collect(None, self.cursor, SEGS, None, extra=self.extra())
        pool_usage.commit(self.cursor, rep["report_id"])
        make_v3(h, "s1", [v3_line("f1", [2.0], T0 + 700_000), v3_line("f2", [1.5], T0 + 900_000)], h="aaaa1111")
        f = os.path.join(h, ".kiro", "sessions", "aaaa1111", "s1", "messages.jsonl")
        os.utime(f, ((T0 + 900_000) / 1000, (T0 + 900_000) / 1000))       # 追加后文件时间前移，像真文件
        rep = pool_usage.collect(None, self.cursor, SEGS, None, extra=self.extra())
        self.assertEqual(self.credit_by_account(rep), {B: (1.5, 1)})

    def test_same_session_copied_into_two_homes_counts_once(self):
        self.shared("c1", TOK_B, [("t1", 3.0, T0 + 700_000)])
        self.shared("c2", TOK_B, [("t1", 3.0, T0 + 700_000)])
        rep = pool_usage.collect(None, self.cursor, SEGS, None, extra=self.extra())
        self.assertEqual(self.credit_by_account(rep), {B: (3.0, 1)})

    def test_turn_already_in_own_home_is_not_counted_again_from_a_copy(self):
        make_v3(self.me, "s1", [v3_line("t1", [3.0], T0 + 700_000)], h="aaaa1111")
        self.shared("c1", TOK_A, [("t1", 3.0, T0 + 700_000)])
        rep = pool_usage.collect(None, self.cursor, SEGS, pool_usage.sessions_dir(self.me), extra=self.extra())
        self.assertEqual(self.credit_by_account(rep), {B: (3.0, 1)})        # 本机那份按时间段归，拷贝不再算

    def test_turn_before_first_segment_and_unknown_login_is_dropped(self):
        self.shared("old", "token-from-elsewhere", [("o1", 5.0, T0 - 7_200_000)])
        self.assertIsNone(pool_usage.collect(None, self.cursor, SEGS, None, extra=self.extra()))

    def test_without_extra_nothing_changes(self):
        self.layout()
        make_v3(self.me, "s1", [v3_line("t1", [3.0], T0 + 700_000)])
        rep = pool_usage.collect(None, self.cursor, SEGS, pool_usage.sessions_dir(self.me))
        self.assertEqual(self.credit_by_account(rep), {B: (3.0, 1)})
        self.assertNotIn("extra", pool_usage.probe(None, pool_usage.sessions_dir(self.me), SEGS, home=self.me))

    def test_old_homes_are_skipped_by_file_time(self):
        h = self.shared("fresh", TOK_B, [("f1", 2.0, T0 + 700_000)])
        rep = pool_usage.collect(None, self.cursor, SEGS, None, extra=self.extra())
        pool_usage.commit(self.cursor, rep["report_id"])
        stats = {}
        cur = pool_usage.load_cursor(self.cursor)
        pool_usage.read_extra_turns([h], cur["since"] + 600_000, stats)
        self.assertEqual((stats["sessions"], stats["homes_read"]), (0, 0))      # 文件早于游标，没打开

    def test_probe_counts_turns_per_rule(self):
        self.layout()
        p = pool_usage.probe(None, None, SEGS, home=self.me, extra=self.extra(), now_ms=T0 + 900_000)
        e = p["extra"]
        self.assertEqual((e["homes"], e["homes_read"], e["rows"]), (6, 6, 6))
        self.assertEqual((e["by_fp"], e["by_segment"], e["dropped"]), (3, 3, 0))
        self.assertEqual(sorted(r["homes"] for r in e["roots"]), [1, 5])

    def test_probe_window_ignores_old_files(self):
        self.layout()
        p = pool_usage.probe(None, None, SEGS, home=self.me, extra=self.extra(), now_ms=T0 + 3 * 86_400_000)
        self.assertEqual(p["extra"]["rows"], 0)

    def test_probe_has_no_token_or_conversation_text(self):
        self.layout()
        p = pool_usage.probe(None, None, SEGS, home=self.me, extra=self.extra(), now_ms=T0 + 900_000)
        text = json.dumps(p)
        for bad in (TOK_A, TOK_B, "token-from-elsewhere", fp(TOK_A), fp(TOK_B), "access_token"):
            self.assertNotIn(bad, text)

    def test_report_has_no_token_or_fingerprint(self):
        self.layout()
        text = json.dumps(pool_usage.collect(None, self.cursor, SEGS, None, extra=self.extra()))
        for bad in (TOK_A, TOK_B, fp(TOK_A), fp(TOK_B)):
            self.assertNotIn(bad, text)


class _FakeStore:
    def __init__(self, rows):
        self.rows = rows

    def login_rows(self, name=None):
        if isinstance(self.rows, Exception):
            raise self.rows
        return self.rows.get(name, {})


class AgentFingerprintTests(TempCase):
    def test_note_fp_records_fingerprint_not_token(self):
        state = {"fps": []}
        store = _FakeStore({"pool-x": {"kirocli:odic:token": json.dumps({"access_token": TOK_B})}})
        pool_agent._note_fp(store, state, "pool-x", B)
        self.assertEqual(state["fps"], [[fp(TOK_B), B]])
        self.assertNotIn(TOK_B, json.dumps(state))
        pool_agent._note_fp(store, state, "pool-x", B)             # 同一个令牌不重复记
        self.assertEqual(len(state["fps"]), 1)

    def test_note_fp_keeps_only_the_latest_and_survives_bad_input(self):
        state = {"fps": []}
        for i in range(pool_agent.KEEP_FPS + 5):
            store = _FakeStore({"n": {"kirocli:odic:token": json.dumps({"access_token": "t%d" % i})}})
            pool_agent._note_fp(store, state, "n", A)
        self.assertEqual(len(state["fps"]), pool_agent.KEEP_FPS)
        before = list(state["fps"])
        pool_agent._note_fp(_FakeStore(RuntimeError("x")), state, "n", A)
        pool_agent._note_fp(_FakeStore({}), state, "n", A)
        pool_agent._note_fp(_FakeStore({"n": {}}), state, "n", "")
        self.assertEqual(state["fps"], before)

    def test_state_roundtrip_keeps_fps_and_drops_junk(self):
        root = self.tmp
        s = pool_agent.load_state(root)
        self.assertEqual(s["fps"], [])
        s["fps"] = [[fp(TOK_A), A], "junk", [1, 2], ["a"]]
        pool_agent.save_state(s, root)
        self.assertEqual(pool_agent.load_state(root)["fps"], [[fp(TOK_A), A]])

    def test_old_state_file_without_fps_loads(self):
        with open(os.path.join(self.tmp, pool_agent.STATE_FILE), "w") as f:
            json.dump({"lease": None, "borrowed": [], "segments": []}, f)
        self.assertEqual(pool_agent.load_state(self.tmp)["fps"], [])


class AgentHomeTimelineTests(TempCase):
    def make_tick(self, now):
        return pool_agent._Tick(lambda _line: None, self.tmp, None, _FakeStore({}), None, clock=lambda: now[0])

    def test_extra_scan_persists_bounded_timelines_without_tokens(self):
        now = [T0 / 1000]
        home = os.path.join(self.tmp, "home")
        tick = self.make_tick(now)
        with mock.patch.object(pool_usage, "find_extra_homes", return_value=[("g", home)]), \
             mock.patch.object(pool_usage, "home_fp_info") as info:
            for i in range(pool_agent.KEEP_HOME_FPS + 1):
                info.return_value = ("fingerprint-%d" % i, T0 + i)
                tick.extra_roots()
        state = pool_agent.load_state(self.tmp)
        self.assertEqual(len(state["home_fps"][os.path.realpath(home)]), pool_agent.KEEP_HOME_FPS)
        self.assertEqual(state["home_fps"][os.path.realpath(home)][0][1], "fingerprint-1")

        homes = [os.path.join(self.tmp, "home-%d" % i) for i in range(pool_agent.KEEP_HOME_FP_HOMES + 1)]
        with mock.patch.object(pool_usage, "find_extra_homes", return_value=[("g", h) for h in homes]), \
             mock.patch.object(pool_usage, "home_fp_info", side_effect=lambda h: ("fp-" + h, T0)):
            tick.extra_roots()
        state = pool_agent.load_state(self.tmp)
        self.assertEqual(len(state["home_fps"]), pool_agent.KEEP_HOME_FP_HOMES)
        with open(os.path.join(self.tmp, pool_agent.STATE_FILE), encoding="utf-8") as f:
            self.assertNotIn(TOK_A, f.read())

    def test_extra_scan_start_is_earlier_seen_or_mtime_clamped_to_previous(self):
        now = [T0 / 1000 + 10]
        home = os.path.join(self.tmp, "home")
        tick = self.make_tick(now)
        with mock.patch.object(pool_usage, "find_extra_homes", return_value=[("g", home)]), \
             mock.patch.object(pool_usage, "home_fp_info", return_value=(fp(TOK_A), T0 + 5_000)):
            tick.extra_roots()
        now[0] = T0 / 1000 + 20
        with mock.patch.object(pool_usage, "find_extra_homes", return_value=[("g", home)]), \
             mock.patch.object(pool_usage, "home_fp_info", return_value=(fp(TOK_B), T0 + 1_000)):
            tick.extra_roots()
        timeline = pool_agent.load_state(self.tmp)["home_fps"][os.path.realpath(home)]
        self.assertEqual(timeline, [[T0 + 5_000, fp(TOK_A)], [T0 + 5_000, fp(TOK_B)]])


class ServerCleanTests(unittest.TestCase):
    def test_extra_is_kept_as_counts_only(self):
        from poolsvc import usage_probe
        out = usage_probe.clean({"v": 1, "extra": {"homes": 243, "homes_read": 40, "sessions": 90, "rows": 120,
                                                 "by_fp": 100, "by_segment": 20, "dropped": 0, "token": "SECRET",
                                                 "roots": [{"glob": "/x/*", "homes": 194, "path": "SECRET2"}, "junk"]}})
        e = out["extra"]
        self.assertEqual((e["homes"], e["by_fp"], e["by_segment"], e["rows"]), (243, 100, 20, 120))
        self.assertEqual(e["roots"][0], {"glob": "/x/*", "homes": 194})
        self.assertNotIn("SECRET", json.dumps(out))

    def test_no_extra_or_bad_extra(self):
        from poolsvc import usage_probe
        self.assertNotIn("extra", usage_probe.clean({"v": 1}))
        self.assertNotIn("extra", usage_probe.clean({"v": 1, "extra": "x"}))
        e = usage_probe.clean({"v": 1, "extra": {"homes": -5, "rows": "9", "error": "bad error!"}})["extra"]
        self.assertEqual((e["homes"], e["rows"], e["error"]), (0, 0, ""))


if __name__ == "__main__":
    unittest.main()
