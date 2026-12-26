"""账号池：每个账号 × 每个 Kiro 区域的额度。接口用假的，账号备份和 kiro-cli 数据库用临时的真文件。"""
from __future__ import annotations

import json
import os
import time
import unittest
from unittest import mock

import _support
from _support import EU_ARN, START_URL, US_ARN, ServerCase, TempCase, make_db, read_kv, whoami_text

import pool_state
import kiro_api
import pool_credits
import profile_picker
import server
import usage_history

NOW = 1_800_000_000
A = "test.user@example.com"          # kiro-cli 现在登着的（假 whoami 就是它，欧洲）
B = "other.user@example.com"
TOKEN = pool_credits.TOKEN_KEY
DEVREG = pool_credits.DEVREG_KEY
FRESH = pool_credits.format_time(NOW + 3600)
EXPIRED = pool_credits.format_time(NOW - 60)


def token_text(access, refresh, expires):
    return json.dumps({"access_token": access, "expires_at": expires, "oauth_flow": "PKCE",
                       "refresh_token": refresh, "region": "us-east-1",
                       "scopes": ["codewhisperer:completions"], "start_url": START_URL},
                      separators=(",", ":"))


def devreg_text(client):
    return json.dumps({"client_id": client, "client_secret": "S-" + client,
                       "oauth_flow": "PKCE", "region": "us-east-1"}, separators=(",", ":"))


def reset_db(path, token, devreg):
    """kiro-cli 数据库换成只有这两行登录信息的（区域那几行照旧）。"""
    if os.path.exists(path):
        os.remove(path)
    make_db(path, auth_rows=[(TOKEN, token), (DEVREG, devreg)])


def write_backup(root, name, email, arn, token, devreg):
    d = os.path.join(root, name)
    os.makedirs(d)
    with open(os.path.join(d, "whoami.json"), "w", encoding="utf-8") as f:
        f.write(whoami_text(email, arn).strip())
    with open(os.path.join(d, "auth_kv.tsv"), "w", encoding="utf-8") as f:
        f.write(f"{TOKEN}\t{token.encode().hex().upper()}\n{DEVREG}\t{devreg.encode().hex().upper()}\n")
    with open(os.path.join(d, "state.tsv"), "w", encoding="utf-8") as f:
        f.write(f"api.codewhisperer.profile\thex:{arn.encode().hex()}\n")
    with open(os.path.join(d, "token.hex"), "w", encoding="utf-8") as f:
        f.write(token.encode().hex())
    with open(os.path.join(d, "devreg.hex"), "w", encoding="utf-8") as f:
        f.write(devreg.encode().hex())


def backup_token(root, name):
    with open(os.path.join(root, name, "auth_kv.tsv"), encoding="utf-8") as f:
        for line in f:
            key, _, value = line.strip().partition("\t")
            if key == TOKEN:
                return json.loads(bytes.fromhex(value).decode())
    return None


def read_files(root, name):
    d = os.path.join(root, name)
    out = {}
    for fn in sorted(os.listdir(d)):
        with open(os.path.join(d, fn), "rb") as f:
            out[fn] = f.read()
    return out


class FakeApi:
    """假的 Kiro 接口：哪个访问令牌是谁的、各区域有什么、各格用了多少，都能改。"""

    REGIONS = kiro_api.REGIONS

    def __init__(self):
        self.who = {"LIVE-ACCESS": A, "NEW-A": A, "NEW-B": B}
        self.regions_of = {A: {"us-east-1": [US_ARN], "eu-central-1": [EU_ARN]},
                           B: {"us-east-1": [US_ARN], "eu-central-1": [EU_ARN]}}
        self.pct = {}
        self.refresh_ok = {"A-REFRESH": {"access_token": "NEW-A", "expires_in": 3600, "refresh_token": "A-REFRESH"},
                           "B-REFRESH": {"access_token": "NEW-B", "expires_in": 3600, "refresh_token": "B-REFRESH"}}
        self.refresh_fail = {}
        self.fail_list = {}
        self.fail_usage = {}
        self.reject = set()
        self.email_override = {}
        self.calls = []
        self.refresh_calls = []

    def refresh(self, region, client_id, client_secret, refresh_token):
        self.refresh_calls.append((region, client_id, client_secret, refresh_token))
        if refresh_token in self.refresh_fail:
            raise self.refresh_fail[refresh_token]
        return dict(self.refresh_ok[refresh_token])

    def list_profiles(self, access, region):
        self.calls.append(("list", access, region))
        if access in self.reject:
            raise kiro_api.ApiError("auth", kiro_api.relogin_msg())
        email = self.who[access]
        if (email, region) in self.fail_list:
            raise self.fail_list[(email, region)]
        return [{"arn": a, "name": "", "region": profile_picker.region_of(a)}
                for a in self.regions_of[email].get(region, [])]

    def get_usage(self, access, arn):
        self.calls.append(("usage", access, arn))
        if access in self.reject:
            raise kiro_api.ApiError("auth", kiro_api.relogin_msg())
        email = self.who[access]
        if (email, arn) in self.fail_usage:
            raise self.fail_usage[(email, arn)]
        pct = self.pct.get((email, arn), 10.0)
        return ({"used": pct * 100, "limit": 10000.0, "remaining": 10000.0 - pct * 100,
                 "percentage": pct, "resets": "2026-12-01", "plan": "KIRO POWER",
                 "overage": "disabled", "overage_used": 0.0},
                self.email_override.get(access, email))

    def used_tokens(self, kind=None):
        return {c[1] for c in self.calls if kind is None or c[0] == kind}


class PoolCase(TempCase):
    def setUp(self):
        super().setUp()
        self.now = NOW
        reset_db(self.db, token_text("LIVE-ACCESS", "A-REFRESH", FRESH), devreg_text("CID-A"))
        write_backup(self.root, "test.user", A, EU_ARN,
                     token_text("OLD-A-ACCESS", "A-REFRESH", EXPIRED), devreg_text("CID-A"))
        write_backup(self.root, "other.user", B, US_ARN,
                     token_text("OLD-B-ACCESS", "B-REFRESH", EXPIRED), devreg_text("CID-B"))
        self.api = FakeApi()
        self.notes = []
        self.pool_state = pool_state.PoolState(self.store, "kiro-cli", None, root=self.tmp,
                                           clock=lambda: self.now, today="2026-11-25",
                                           notifier=self.notes.append)
        self.pool = pool_credits.PoolCredits(self.store, self.pool_state, api=self.api,
                                             clock=lambda: self.now)

    def data(self):
        return pool_state.load(self.tmp)

    def reading(self, email, arn):
        return self.data()["readings"].get(pool_state.slot_key(email, arn))

    def error(self, email, arn):
        e = self.data()["errors"].get(pool_state.slot_key(email, arn))
        return e["text"] if e else ""

    def error_kind(self, email, arn):
        e = self.data()["errors"].get(pool_state.slot_key(email, arn))
        return e.get("kind", "") if isinstance(e, dict) else ""

    def seed(self, email, arn, pct, seen_at):
        data = self.data()
        data["readings"][pool_state.slot_key(email, arn)] = {"used": pct * 100, "limit": 10000.0,
                                                               "percentage": pct, "seen_at": seen_at}
        pool_state.save(data, self.tmp)


class NotifyGuardTests(TempCase):
    """默认 notifier 必须是「构造时再取」，否则测试换不掉真的 osascript。"""

    def test_default_notifier_is_resolved_at_construction_time(self):
        auto = pool_state.PoolState(self.store, "kiro-cli", None, root=self.tmp)
        try:
            with self.assertRaises(AssertionError):
                auto.notifier("额度提醒：测试")
        finally:
            # 这条用例是故意验证守门的，清掉它主动留下的记录。
            _support.FORBIDDEN_NOTIFY_CALLS.clear()


class ReadTests(PoolCase):
    def test_every_account_and_every_region_gets_a_reading(self):
        self.api.pct[(B, EU_ARN)] = 97.5
        self.pool.refresh_all()
        for email in (A, B):
            for arn in (US_ARN, EU_ARN):
                r = self.reading(email, arn)
                self.assertIsNotNone(r, (email, arn))
                self.assertEqual(r["seen_at"], NOW)
        self.assertEqual(self.reading(B, EU_ARN)["percentage"], 97.5)
        self.assertEqual(self.data()["profiles"][B], [US_ARN, EU_ARN])
        self.assertEqual(self.data()["pool_refreshed"], NOW)
        view = self.pool_state.view()
        cells = {(s["email"], s["arn"]): s for s in view["slots"]}
        self.assertEqual(len(cells), 4)
        self.assertTrue(cells[(A, EU_ARN)]["current"])
        self.assertTrue(cells[(B, EU_ARN)]["full"])
        self.assertTrue(all(s["reading"] for s in view["slots"]))

    def test_current_account_uses_kiro_clis_own_fresh_token(self):
        self.pool.refresh_all()
        mine = [c for c in self.api.calls if self.api.who[c[1]] == A]
        self.assertTrue(mine)
        self.assertEqual({c[1] for c in mine}, {"LIVE-ACCESS"})
        self.assertNotIn("A-REFRESH", [c[3] for c in self.api.refresh_calls])

    def test_expired_backup_token_is_refreshed_and_saved_back(self):
        self.pool.refresh_all()
        self.assertEqual(self.api.refresh_calls, [("us-east-1", "CID-B", "S-CID-B", "B-REFRESH")])
        self.assertIn("NEW-B", self.api.used_tokens("usage"))
        self.assertNotIn("OLD-B-ACCESS", self.api.used_tokens())
        tok = backup_token(self.root, "other.user")
        self.assertEqual(tok["access_token"], "NEW-B")
        self.assertEqual(tok["refresh_token"], "B-REFRESH")
        self.assertEqual(pool_credits.parse_time(tok["expires_at"]), NOW + 3600)
        with open(os.path.join(self.root, "other.user", "token.hex"), encoding="utf-8") as f:
            self.assertEqual(json.loads(bytes.fromhex(f.read()).decode())["access_token"], "NEW-B")

    def test_refreshed_token_is_reused_until_it_runs_out(self):
        b_refreshes = lambda: [c[3] for c in self.api.refresh_calls].count("B-REFRESH")  # noqa: E731
        self.pool.refresh_all()
        self.now += 600
        self.pool.refresh_all()
        self.assertEqual(b_refreshes(), 1)
        self.now += 3600
        self.pool.refresh_all()
        self.assertEqual(b_refreshes(), 2)

    def test_reading_of_another_account_is_not_recorded(self):
        self.api.email_override["NEW-B"] = "intruder@example.com"
        self.pool.refresh_all()
        self.assertIsNone(self.reading(B, US_ARN))
        self.assertIn("另一个账号", self.error(B, US_ARN))
        self.assertIsNotNone(self.reading(A, US_ARN))

    def test_relogin_needed_marks_its_cells_and_keeps_old_readings(self):
        self.seed(B, US_ARN, 40.0, NOW - 7200)
        self.api.refresh_fail["B-REFRESH"] = kiro_api.ApiError("auth", kiro_api.relogin_msg())
        self.pool.refresh_all()
        self.assertEqual(self.reading(B, US_ARN)["seen_at"], NOW - 7200)
        self.assertEqual(self.error(B, US_ARN), kiro_api.relogin_msg())
        self.assertEqual(self.error_kind(B, US_ARN), "auth")
        self.assertIsNotNone(self.reading(A, EU_ARN))
        self.assertEqual(self.error(A, EU_ARN), "")

    def test_success_clears_the_old_error(self):
        self.api.refresh_fail["B-REFRESH"] = kiro_api.ApiError("auth", kiro_api.relogin_msg())
        self.pool.refresh_all()
        self.assertTrue(self.error(B, US_ARN))
        del self.api.refresh_fail["B-REFRESH"]
        self.pool.refresh_all()
        self.assertEqual(self.error(B, US_ARN), "")
        self.assertIsNotNone(self.reading(B, US_ARN))

    def test_one_unreachable_region_keeps_what_we_knew(self):
        data = self.data()
        data["profiles"][B] = [US_ARN, EU_ARN]
        pool_state.save(data, self.tmp)
        self.api.fail_list[(B, "eu-central-1")] = kiro_api.ApiError("network", kiro_api.offline_msg())
        self.pool.refresh_all()
        self.assertEqual(self.data()["profiles"][B], [US_ARN, EU_ARN])
        self.assertIsNotNone(self.reading(B, EU_ARN))

    def test_nothing_listed_keeps_profiles_and_says_why(self):
        data = self.data()
        data["profiles"][B] = [US_ARN, EU_ARN]
        pool_state.save(data, self.tmp)
        for region in kiro_api.REGIONS:
            self.api.fail_list[(B, region)] = kiro_api.ApiError("network", kiro_api.offline_msg())
        self.pool.refresh_all()
        self.assertEqual(self.data()["profiles"][B], [US_ARN, EU_ARN])
        self.assertEqual(self.error(B, US_ARN), kiro_api.offline_msg())
        self.assertEqual(self.error_kind(B, US_ARN), "network")
        self.assertEqual(self.error(B, EU_ARN), kiro_api.offline_msg())

    def test_early_rejected_token_is_replaced_once(self):
        self.api.reject.add("LIVE-ACCESS")
        self.pool.refresh_all()
        self.assertEqual([c[3] for c in self.api.refresh_calls].count("A-REFRESH"), 1)
        self.assertIsNotNone(self.reading(A, EU_ARN))

    def test_account_without_kiro_says_so(self):
        self.api.regions_of[B] = {}
        self.pool.refresh_all()
        self.assertEqual(self.error(B, US_ARN), pool_credits.no_kiro_msg())
        self.assertEqual(self.data()["profiles"][B], [])
        self.assertEqual(self.error_kind(B, US_ARN), "no_kiro")

    def test_other_errors_are_not_marked_no_kiro(self):
        for region in kiro_api.REGIONS:
            self.api.fail_list[(B, region)] = kiro_api.ApiError("network", kiro_api.offline_msg())
        self.pool.refresh_all()
        self.assertNotEqual(self.error_kind(B, US_ARN), "no_kiro")

    def test_one_failing_cell_does_not_hide_the_others(self):
        self.api.fail_usage[(B, EU_ARN)] = kiro_api.ApiError("other", "读额度被拒绝（HTTP 403）")
        self.pool.refresh_all()
        self.assertIsNotNone(self.reading(B, US_ARN))
        self.assertIn("403", self.error(B, EU_ARN))
        self.assertEqual(self.error_kind(B, EU_ARN), "other")

    def test_current_login_without_a_backup_is_still_read(self):
        import shutil
        shutil.rmtree(os.path.join(self.root, "test.user"))
        self.pool.refresh_all()
        self.assertIsNotNone(self.reading(A, EU_ARN))
        self.assertEqual({c[1] for c in self.api.calls if self.api.who[c[1]] == A}, {"LIVE-ACCESS"})

    def test_only_one_refresh_at_a_time(self):
        with self.pool.lock:
            self.assertIsNone(self.pool.refresh_all())
        self.assertEqual(self.api.calls, [])

    def test_tokens_never_land_in_the_saved_state(self):
        self.api.refresh_fail["B-REFRESH"] = kiro_api.ApiError("auth", kiro_api.relogin_msg())
        self.pool.refresh_all()
        with open(os.path.join(self.tmp, "pool.json"), encoding="utf-8") as f:
            text = f.read()
        for secret in ("LIVE-ACCESS", "NEW-A", "A-REFRESH", "B-REFRESH", "S-CID"):
            self.assertNotIn(secret, text)


class ReadCurrentTests(PoolCase):
    """账号池读 kiro-cli 现在这一格：直接问接口，用 kiro-cli 自己的登录，不开 kiro-cli。"""

    def test_reads_the_current_cell_with_kiro_clis_own_token(self):
        self.api.pct[(A, EU_ARN)] = 42.0
        ok, why, reading = self.pool.read_current()
        self.assertTrue(ok, why)
        self.assertEqual(reading["percentage"], 42.0)
        self.assertEqual(reading["overage"], "disabled")
        self.assertEqual(reading["region"], "eu-central-1")      # 账号池按「账号 + 区域」记额度
        self.assertEqual(self.api.calls, [("usage", "LIVE-ACCESS", EU_ARN)])
        self.assertEqual(self.api.refresh_calls, [])

    def test_expired_token_is_refreshed_and_saved_back(self):
        reset_db(self.db, token_text("LIVE-ACCESS", "A-REFRESH", EXPIRED), devreg_text("CID-A"))
        ok, why, _ = self.pool.read_current()
        self.assertTrue(ok, why)
        self.assertEqual([c[3] for c in self.api.refresh_calls], ["A-REFRESH"])
        self.assertEqual(self.api.used_tokens("usage"), {"NEW-A"})
        row = json.loads(bytes.fromhex(read_kv(self.db)[TOKEN]).decode())
        self.assertEqual(row["access_token"], "NEW-A")
        self.assertEqual(row["refresh_token"], "A-REFRESH")
        self.assertEqual(pool_credits.parse_time(row["expires_at"]), NOW + 3600)

    def test_rejected_token_is_replaced_once(self):
        self.api.reject.add("LIVE-ACCESS")
        ok, why, _ = self.pool.read_current()
        self.assertTrue(ok, why)
        self.assertEqual([c[3] for c in self.api.refresh_calls], ["A-REFRESH"])

    def test_reading_of_another_account_is_refused(self):
        self.api.email_override["LIVE-ACCESS"] = "intruder@example.com"
        ok, why, reading = self.pool.read_current()
        self.assertFalse(ok)
        self.assertIsNone(reading)
        self.assertIn("另一个账号", why)

    def test_api_failure_says_why(self):
        self.api.fail_usage[(A, EU_ARN)] = kiro_api.ApiError("network", kiro_api.offline_msg())
        self.assertEqual(self.pool.read_current(), (False, kiro_api.offline_msg(), None))

    def test_not_signed_in_reads_nothing(self):
        self.store.cli_runner = _support.fake_cli("")
        ok, why, reading = self.pool.read_current()
        self.assertFalse(ok)
        self.assertIn("没有登录", why)
        self.assertEqual(self.api.calls, [])


class RotationTests(PoolCase):
    def test_rotated_refresh_token_is_written_back_to_the_backup(self):
        self.api.refresh_ok["B-REFRESH"] = {"access_token": "NEW-B", "expires_in": 3600,
                                            "refresh_token": "B-REFRESH-2"}
        self.pool.refresh_all()
        tok = backup_token(self.root, "other.user")
        self.assertEqual(tok["refresh_token"], "B-REFRESH-2")
        self.assertEqual(tok["access_token"], "NEW-B")
        self.assertEqual(tok["start_url"], START_URL)
        self.assertEqual(tok["scopes"], ["codewhisperer:completions"])
        self.assertEqual(pool_credits.parse_time(tok["expires_at"]), NOW + 3600)
        with open(os.path.join(self.root, "other.user", "token.hex"), encoding="utf-8") as f:
            self.assertEqual(json.loads(bytes.fromhex(f.read()).decode())["refresh_token"], "B-REFRESH-2")
        # 下一轮用写回去的新令牌，不用再换
        self.now += 600
        self.pool.refresh_all()
        self.assertEqual(len(self.api.refresh_calls), 1)

    def test_rotated_live_token_is_written_back_to_kiro_cli(self):
        reset_db(self.db, token_text("LIVE-ACCESS", "A-REFRESH", EXPIRED), devreg_text("CID-A"))
        self.api.refresh_ok["A-REFRESH"] = {"access_token": "NEW-A", "expires_in": 3600,
                                            "refresh_token": "A-REFRESH-2"}
        self.pool.refresh_all()
        row = json.loads(bytes.fromhex(read_kv(self.db)[TOKEN]).decode())
        self.assertEqual(row["refresh_token"], "A-REFRESH-2")
        self.assertEqual(row["access_token"], "NEW-A")

    def test_same_refresh_token_still_writes_new_access_token(self):
        reset_db(self.db, token_text("LIVE-ACCESS", "A-REFRESH", EXPIRED), devreg_text("CID-A"))
        self.pool.refresh_all()
        self.assertIn("A-REFRESH", [c[3] for c in self.api.refresh_calls])
        row = json.loads(bytes.fromhex(read_kv(self.db)[TOKEN]).decode())
        self.assertEqual(row["access_token"], "NEW-A")
        self.assertEqual(row["refresh_token"], "A-REFRESH")
        self.assertEqual(pool_credits.parse_time(row["expires_at"]), NOW + 3600)

    def test_a_row_someone_else_changed_is_left_alone(self):
        before = read_files(self.root, "other.user")
        self.assertFalse(self.store.replace_login_row("other.user", TOKEN, "not what is there", "new"))
        self.assertEqual(read_files(self.root, "other.user"), before)
        live = read_kv(self.db)
        self.assertFalse(self.store.replace_login_row(None, TOKEN, "not what is there", "new"))
        self.assertEqual(read_kv(self.db), live)

    def test_matching_row_is_replaced(self):
        old = token_text("LIVE-ACCESS", "A-REFRESH", FRESH)
        self.assertTrue(self.store.replace_login_row(None, TOKEN, old, "NEW-TEXT"))
        self.assertEqual(bytes.fromhex(read_kv(self.db)[TOKEN]).decode(), "NEW-TEXT")


class TimeTests(unittest.TestCase):
    def test_kiro_cli_times_are_read(self):
        self.assertEqual(pool_credits.parse_time("2026-11-26T07:05:30.01101Z"), 1795676730)
        self.assertEqual(pool_credits.parse_time("2026-11-26T07:05:30Z"), 1795676730)
        for bad in (None, "", "tomorrow", "2026-13-40T00:00:00Z", 5):
            self.assertIsNone(pool_credits.parse_time(bad))

    def test_written_times_read_back(self):
        self.assertEqual(pool_credits.parse_time(pool_credits.format_time(1795676730)), 1795676730)


class _Picker:
    def list_profiles(self, cli_path, **kw):
        return True, "", [{"name": "KiroProfile-us-east-1", "arn": US_ARN, "region": "us-east-1",
                           "label": "美国 us-east-1", "active": False},
                          {"name": "KiroProfile-eu-central-1", "arn": EU_ARN, "region": "eu-central-1",
                           "label": "欧洲 eu-central-1", "active": True}]


class _BusyPool(_support.IdlePool):
    def refresh_in_background(self):
        self.started += 1
        return False


class EndpointTests(ServerCase):
    def get(self, path):
        status, raw = self.request("GET", path, headers=self.signed("GET", path))
        return status, json.loads(raw)

    def seed(self, email, arn, reading=None, error=None):
        data = pool_state.load(self.tmp)
        key = pool_state.slot_key(email, arn)
        if reading:
            data["readings"][key] = reading
        if error:
            data["errors"][key] = {"at": NOW, "text": error}
        pool_state.save(data, self.tmp)

    def test_top_card_shows_the_current_cell_of_the_pool(self):
        self.seed(A, EU_ARN, {"used": 1000.0, "limit": 2000.0, "remaining": 1000.0, "percentage": 50.0,
                              "plan": "KIRO PRO+", "resets": "2026-12-01", "overage_used": 0.0,
                              "seen_at": NOW})
        self.seed(A, US_ARN, {"used": 9999.0, "limit": 10000.0, "percentage": 99.99, "seen_at": NOW})
        status, body = self.get("/api/credits")
        self.assertEqual(status, 200)
        self.assertTrue(body["available"])
        self.assertEqual((body["used"], body["limit"], body["plan"]), (1000.0, 2000.0, "KIRO PRO+"))
        self.assertEqual(body["label"], "欧洲 eu-central-1")
        self.assertEqual(body["seen_at"], NOW)
        self.assertEqual(body["email"], A)

    def test_top_card_without_a_reading_says_why(self):
        status, body = self.get("/api/credits")
        self.assertFalse(body["available"])
        self.assertIn("正在读", body["reason"])
        self.seed(A, EU_ARN, error=kiro_api.relogin_msg())
        status, body = self.get("/api/credits")
        self.assertEqual(body["reason"], kiro_api.relogin_msg())

    def test_old_reading_with_a_new_error_shows_both(self):
        self.seed(A, EU_ARN, {"used": 1.0, "limit": 2.0, "percentage": 50.0, "seen_at": NOW},
                  error=kiro_api.offline_msg())
        _, body = self.get("/api/credits")
        self.assertTrue(body["available"])
        self.assertEqual(body["stale"], kiro_api.offline_msg())

    def test_refresh_button_starts_one_refresh(self):
        status, body = self.post("/api/pool/refresh", {})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(self.pool.started, 1)

    def test_refresh_while_refreshing_says_wait(self):
        with mock.patch.object(server, "POOL", _BusyPool()):
            _, body = self.post("/api/pool/refresh", {})
        self.assertIn("正在刷新", body["msg"])

    def test_refresh_needs_a_signature(self):
        status, _ = self.request("POST", "/api/pool/refresh", b"{}")
        self.assertEqual(status, 401)
        self.assertEqual(self.pool.started, 0)

    def test_pool_view_has_refresh_state_and_cell_errors(self):
        self.seed(A, EU_ARN, error=kiro_api.offline_msg())
        write_backup(self.root, "test.user", A, EU_ARN, token_text("a", "b", FRESH), devreg_text("c"))
        _, body = self.get("/api/pool")
        self.assertIs(body["pool_refreshing"], False)
        cell = next(s for s in body["slots"] if s["arn"] == EU_ARN)
        self.assertEqual(cell["error"]["text"], kiro_api.offline_msg())

    def test_pool_view_includes_structured_prediction(self):
        now = int(time.time())
        reading = {"used": 10.0, "limit": 100.0, "remaining": 90.0, "percentage": 10.0,
                   "resets": "2027-02-01", "plan": "KIRO PRO", "overage": "disabled",
                   "overage_used": 0.0, "seen_at": now}
        self.seed(A, EU_ARN, reading)
        usage_history.record(self.tmp, pool_state.slot_key(A, EU_ARN), reading, now)
        write_backup(self.root, "test.user", A, EU_ARN, token_text("a", "b", FRESH), devreg_text("c"))
        status, body = self.get("/api/pool")
        self.assertEqual(status, 200)
        cell = next(s for s in body["slots"] if s["arn"] == EU_ARN)
        self.assertEqual(cell["prediction"]["status"], "insufficient")
        self.assertIsNone(cell["prediction"]["estimate_at"])
        self.assertEqual(cell["prediction"]["used_24h"], 0)

    def test_pool_view_reports_estimated_overage_total(self):
        reading = {"used": 10100.0, "limit": 10000.0, "remaining": 0.0, "percentage": 101.0,
                   "resets": "2027-02-01", "plan": "KIRO PRO", "overage": "enabled",
                   "overage_used": 100.0, "seen_at": NOW}
        self.seed(A, EU_ARN, reading)
        write_backup(self.root, "test.user", A, EU_ARN, token_text("a", "b", FRESH), devreg_text("c"))
        status, body = self.get("/api/pool")
        self.assertEqual(status, 200)
        self.assertEqual(body["overage_total"], 4.0)
        cell = next(s for s in body["slots"] if s["arn"] == EU_ARN)
        self.assertEqual(cell["overage_cost"], 4.0)

    def test_region_list_shows_each_regions_pool_reading(self):
        self.seed(A, US_ARN, {"used": 10.0, "limit": 100.0, "percentage": 10.0, "seen_at": NOW})
        with mock.patch.object(server, "PROFILE_PICKER", _Picker()):
            _, body = self.get("/api/profiles")
        by_arn = {p["arn"]: p for p in body["profiles"]}
        self.assertEqual(by_arn[US_ARN]["credits"]["used"], 10.0)
        self.assertIsNone(by_arn[EU_ARN]["credits"])
        self.assertNotIn("credits_pending", by_arn[EU_ARN])

    def test_switching_account_refreshes_the_pool(self):
        token = token_text("a", "b", FRESH)
        write_backup(self.root, "other.user", B, US_ARN, token, devreg_text("c"))
        # 切过去以后 whoami 就回 B：按数据库里现在那一行令牌认人
        self.store.cli_runner = _support.cli_from_db(self.db, {token: whoami_text(B, US_ARN)})
        with mock.patch.object(server, "RUNNING_CHECK",
                               return_value={"busy": False, "reason": "", "sessions": []}):
            status, body = self.post("/api/use", {"name": "other.user"})
        self.assertTrue(body["ok"], body)
        self.assertEqual(self.pool.started, 1)

if __name__ == "__main__":
    unittest.main()
