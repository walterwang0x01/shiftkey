"""按租约区域发令牌包：槽记着区域的配置 ARN，出借时换进包里，设备端 _match_region 就不再选配置。"""
import base64
import json
import os
import sqlite3

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
import test_poolsvc_jobs_quota as TQ
import test_poolsvc_migrate as TM
import test_poolsvc_short_token as TS
from poolsvc import db, short_token

US, EU = "us-east-1", "eu-central-1"
ARN_US = TS.PROFILE["arn"]
ARN_EU = "arn:aws:codewhisperer:eu-central-1:123456789012:profile/EUEUEU"


def files_of(cred):
    return json.loads(base64.b64decode(cred["data_b64"]))["accounts"]["srcA"]


def state_profile(cred):
    for line in base64.b64decode(files_of(cred)["state.tsv"]).decode().splitlines():
        key, _, val = line.partition("\t")
        if key == "api.codewhisperer.profile":
            return json.loads(bytes.fromhex(val[4:]).decode())
    raise AssertionError("no profile row")


def whoami_lines(cred):
    return base64.b64decode(files_of(cred)["whoami.json"]).decode().splitlines()


class ShortOfTests(S.PoolCase):
    def stored(self):
        return TS.stored_bundle(self.clock.now() + 3000)

    def test_same_region_is_byte_identical_to_today(self):
        stored = self.stored()
        base = short_token.short_of(stored)
        self.assertEqual(json.dumps(short_token.short_of(stored, (ARN_US, "P")), sort_keys=True),
                         json.dumps(base, sort_keys=True))
        self.assertEqual(json.dumps(short_token.short_of(stored, None), sort_keys=True), json.dumps(base, sort_keys=True))

    def test_cross_region_swaps_profile_in_state_and_whoami_only(self):
        stored = self.stored()
        base, out = short_token.short_of(stored), short_token.short_of(stored, (ARN_EU, "EuName"))
        self.assertEqual(state_profile(out), {"arn": ARN_EU, "profile_name": "EuName", "device_code_disabled": False})
        self.assertEqual(whoami_lines(out)[-3:], ["Profile:", "EuName", ARN_EU])
        self.assertEqual(whoami_lines(out)[:-3], whoami_lines(base)[:-3])
        fo, fb = files_of(out), files_of(base)
        for k in ("token.hex", "auth_kv.tsv", "devreg.hex"):        # 令牌相关文件一个字节不变
            self.assertEqual(fo[k], fb[k])
        self.assertNotIn("refresh_token", json.dumps(out) + base64.b64decode(fo["token.hex"]).decode())
        self.assertEqual((out["kind"], out["version"]), (base["kind"], base["version"]))

    def test_bad_arn_is_ignored(self):
        stored = self.stored()
        for bad in (("not-an-arn", "x"), ("", ""), (None, "")):
            self.assertEqual(json.dumps(short_token.short_of(stored, bad), sort_keys=True),
                             json.dumps(short_token.short_of(stored), sort_keys=True))


class SlotProfileDbTests(S.PoolCase):
    def test_set_and_read_back_per_region(self):
        db.upsert_account(self.conn, self.key, "a1", "x", json.dumps(TS.stored_bundle(1.9e9)), now=self.clock.now())
        for r in (US, EU):
            db.update_account_usage(self.conn, "a1", used=1, quota_limit=10, overage=0, reset_day=None,
                                    read_at=1.0, region=r)
        self.assertIsNone(db.slot_profile(self.conn, "a1", EU))      # 没记过 = 不知道
        db.set_slot_profile(self.conn, "a1", EU, ARN_EU, "N")
        self.assertEqual(db.slot_profile(self.conn, "a1", EU), (ARN_EU, "N"))
        self.assertIsNone(db.slot_profile(self.conn, "a1", US))
        db.update_account_usage(self.conn, "a1", used=1, quota_limit=10, overage=0, reset_day=None, read_at=1.0)
        db.set_slot_profile(self.conn, "a1", "", ARN_EU, "N")        # 「区域未读到」的槽即使记了也不用
        self.assertIsNone(db.slot_profile(self.conn, "a1", ""))
        self.assertIsNone(db.slot_profile(self.conn, "nobody", EU))
        db.update_account_usage(self.conn, "a1", used=2, quota_limit=10, overage=0, reset_day=None,
                                read_at=2.0, region=EU)              # 再写读数不清掉配置
        self.assertEqual(db.slot_profile(self.conn, "a1", EU), (ARN_EU, "N"))


class MigrateTests(TM.UpgradeTest):
    def test_old_db_gets_profile_columns_with_null_values(self):
        cols = {r[1] for r in self.q("PRAGMA table_info(account_slots)")}
        self.assertTrue({"profile_arn", "profile_name"} <= cols)
        self.assertEqual(self.q("SELECT COUNT(*) FROM account_slots WHERE profile_arn IS NOT NULL"), [(0,)])
        self.assertIsNone(db.slot_profile(self.conn, "acc-1", ""))
        db.init_db(self.conn)           # 再来一次不报错


class AddColumnMigrationTests(S.PoolCase):
    def test_db_with_old_slot_table_gets_the_two_columns_and_keeps_rows(self):
        db.upsert_account(self.conn, self.key, "a1", "x", json.dumps(TS.stored_bundle(1.9e9)), now=self.clock.now())
        db.update_account_usage(self.conn, "a1", used=5, quota_limit=10, overage=0, reset_day=None, read_at=1.0, region=EU)
        for col in ("profile_arn", "profile_name"):
            self.conn.execute("ALTER TABLE account_slots DROP COLUMN %s" % col)
        self.assertNotIn("profile_arn", db._cols(self.conn, "account_slots"))
        db.init_db(self.conn)
        self.assertTrue({"profile_arn", "profile_name"} <= db._cols(self.conn, "account_slots"))
        self.assertEqual(self.conn.execute("SELECT used, profile_arn, profile_name FROM account_slots").fetchall(),
                         [(5.0, None, None)])


class QuotaJobWritesProfile(TQ.QuotaCase):
    def test_read_writes_arn_and_name_into_each_regions_slot(self):
        self.account("a1")
        self.run_job()
        self.assertEqual(db.slot_profile(self.conn, "a1", US), (TQ.ARN % US, "P"))
        self.assertEqual(db.slot_profile(self.conn, "a1", EU), (TQ.ARN % EU, "P"))

    def test_lower_reading_is_ignored_but_profile_still_recorded(self):
        self.account("a1")
        self.run_job()
        self.conn.execute("UPDATE account_slots SET profile_arn=NULL, profile_name=NULL")
        self.used[US] = 1.0
        self.run_job(advance=10 * 3600)
        self.assertEqual(self.slot("a1", US)["used"], 100.0)
        self.assertEqual(db.slot_profile(self.conn, "a1", US), (TQ.ARN % US, "P"))


class LeaseCredentialTests(TS.ShortCase):
    def setUp(self):
        super().setUp()
        self.person("p1", devices=("d1", "d2", "d3"))
        self.account("a1")
        for r in (US, EU):
            db.update_account_usage(self.conn, "a1", used=0, quota_limit=10000, overage=0, reset_day=None,
                                    read_at=self.clock.now(), region=r)

    def cred(self, js):
        self.assertIn("credential", js, js)
        return js["credential"]

    def test_same_region_lend_is_byte_identical_to_today(self):
        db.set_slot_profile(self.conn, "a1", US, ARN_US, "P")
        st, js = self.acquire("p1-d1", region=US)
        self.assertEqual(st, 200, js)
        want = short_token.short_of(json.loads(db.read_account_token(self.conn, self.key, "a1")))
        self.assertEqual(self.cred(js)["data_b64"], want["data_b64"])

    def test_cross_region_acquire_swaps_arn(self):
        db.set_slot_profile(self.conn, "a1", EU, ARN_EU, "EuName")
        st, js = self.acquire("p1-d1", region=EU)
        self.assertEqual(st, 200, js)
        self.assertEqual(js["lease"]["region"], EU)
        self.assertEqual(state_profile(self.cred(js))["arn"], ARN_EU)

    def test_slot_without_arn_falls_back_to_todays_package(self):
        st, js = self.acquire("p1-d1", region=EU)
        self.assertEqual(st, 200, js)
        self.assertEqual(state_profile(self.cred(js))["arn"], ARN_US)

    def test_renew_and_switch_use_lease_region(self):
        db.set_slot_profile(self.conn, "a1", EU, ARN_EU, "EuName")
        st, js = self.acquire("p1-d1", region=EU)
        lid = js["lease"]["lease_id"]
        st, js = self.renew("p1-d1", lid, credential_version=0)
        self.assertEqual(state_profile(self.cred(js))["arn"], ARN_EU)
        self.account("a2")
        for r in (US, EU):
            db.update_account_usage(self.conn, "a2", used=0, quota_limit=10000, overage=0, reset_day=None,
                                    read_at=self.clock.now(), region=r)
        db.set_slot_profile(self.conn, "a2", EU, ARN_EU, "EuName")
        st, js = self.switch("p1-d1", lid, reason="manual")
        self.assertEqual(st, 200, js)
        self.assertEqual(js["lease"]["region"], EU)
        self.assertEqual(state_profile(self.cred(js))["arn"], ARN_EU)
