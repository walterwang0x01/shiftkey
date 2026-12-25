"""crew_vault：把 kiro-cli 当前登录同步进 Crew 自有库（全部用假库，绝不碰真 vault）。"""
from __future__ import annotations

import contextlib
import json
import time
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock

import _support  # noqa: F401  (先改 HOME，再 import server)
import crew_vault
import server

NOW = 1_800_000_000.0
EU_ARN = "arn:aws:codewhisperer:eu-central-1:123456789012:profile/AAAA"
US_ARN = "arn:aws:codewhisperer:us-east-1:123456789012:profile/BBBB"


def iso(epoch):
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def make_tok(access="at-1", exp=NOW + 3000, refresh="rt-1", start_url="https://d-123.awsapps.com/start/"):
    return {
        "access_token": access,
        "expires_at": iso(exp),
        "refresh_token": refresh,
        "region": "us-east-1",
        "start_url": start_url,
        "oauth_flow": "PKCE",
        "telemetry_generation": "tg-1",
    }


class FakeStore:
    """只模拟 crew_vault 用到的 AccountStore 接口。"""

    def __init__(self, tok=None, arn=EU_ARN, devreg=None):
        self.tok = tok if tok is not None else make_tok()
        self.rows = {
            crew_vault.TOKEN_KEY: json.dumps(self.tok, separators=(",", ":")),
            crew_vault.DEVREG_KEY: json.dumps(devreg or {
                "client_id": "cid", "client_secret": "sec", "region": "us-east-1",
            }),
        }
        self.profile = {"arn": arn, "region": "eu-central-1"} if arn else {"arn": ""}
        self.cas_calls = []
        self.cas_fails_with_external = None

    def login_rows(self, name=None):
        assert name is None
        return dict(self.rows)

    def current_profile(self):
        return dict(self.profile)

    def replace_login_row(self, name, key, old_text, new_text):
        self.cas_calls.append((name, key, old_text, new_text))
        if self.cas_fails_with_external is not None:
            self.rows[key] = json.dumps(self.cas_fails_with_external, separators=(",", ":"))
            return False
        if name is not None or self.rows.get(key) != old_text:
            return False
        self.rows[key] = new_text
        return True


class FakeKasToken:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class FakeCrewVault:
    """模拟 Crew TokenStore 的锁、save/load/delete 和 signin_generation。"""

    def __init__(self):
        self.data = {}
        self.saves = 0
        self.bumps = 0
        self.locked_runs = 0

    @contextlib.contextmanager
    def _noop(self):
        yield

    def with_signout_lock(self, action):
        self.locked_runs += 1
        return action()

    def bump_signin_generation(self):
        self.bumps += 1

    def load(self, identity):
        return self.data.get(identity)

    def save(self, tok):
        self.saves += 1
        self.data[tok.identity] = tok

    def delete(self, identity):
        self.data.pop(identity, None)


class BuildFieldsTests(unittest.TestCase):
    def test_idc_token_has_no_refresh_token_and_records_start_url(self):
        f = crew_vault.build_fields(make_tok(), {"arn": EU_ARN})
        self.assertEqual(f["identity"], "identity_center")
        self.assertEqual(f["provider"], "Enterprise")
        self.assertIsNone(f["refresh_token"])
        self.assertIsNone(f["client_id"])
        self.assertEqual(f["profile_arn"], EU_ARN)
        self.assertEqual(f["extra"], {"start_url": "https://d-123.awsapps.com/start/"})
        self.assertEqual(f["expires_at"].tzinfo, timezone.utc)

    def test_missing_profile_arn_or_access_token_refused(self):
        self.assertIsNone(crew_vault.build_fields(make_tok(), {"arn": ""}))
        self.assertIsNone(crew_vault.build_fields({"expires_at": iso(NOW + 100)}, {"arn": EU_ARN}))
        self.assertIsNone(crew_vault.build_fields(None, {"arn": EU_ARN}))

    def test_builder_id_start_url_uses_builder_slot(self):
        f = crew_vault.build_fields(
            make_tok(start_url="https://view.awsapps.com/start"), {"arn": ""})
        self.assertEqual(f["identity"], "builder_id")
        self.assertEqual(f["provider"], "BuilderId")
        self.assertIsNone(f["profile_arn"])


class SyncOnceTests(unittest.TestCase):
    def _sync(self, st, vault, **kw):
        kw.setdefault("now", NOW)
        kw.setdefault("kas_token_cls", FakeKasToken)
        return crew_vault.sync_once(st, vault, **kw)

    def test_first_sync_writes_slot_and_removes_other_identities(self):
        st = FakeStore()
        vault = FakeCrewVault()
        vault.data["external_idp"] = SimpleNamespace(access_token="old-ext", identity="external_idp")
        ok, why = self._sync(st, vault)
        self.assertTrue(ok)
        self.assertEqual(why, "saved")
        self.assertIn("identity_center", vault.data)
        self.assertNotIn("external_idp", vault.data)
        self.assertIsNone(vault.data["identity_center"].refresh_token)
        self.assertEqual(vault.bumps, 1)
        self.assertEqual(vault.locked_runs, 1)

    def test_unchanged_token_does_not_rewrite_or_bump_generation(self):
        st = FakeStore()
        vault = FakeCrewVault()
        self.assertEqual(self._sync(st, vault), (True, "saved"))
        saves, bumps = vault.saves, vault.bumps
        self.assertEqual(self._sync(st, vault), (True, "unchanged"))
        self.assertEqual((vault.saves, vault.bumps), (saves, bumps))
        self.assertEqual(vault.cas_calls if hasattr(vault, "cas_calls") else st.cas_calls, [])

    def test_force_account_bumps_generation_even_with_same_profile_arn(self):
        st = FakeStore(tok=make_tok(access="at-A"))
        vault = FakeCrewVault()
        self._sync(st, vault)
        bumps = vault.bumps
        # 同公司另一个账号：profile_arn 相同，access_token 不同且手动切换强制同步
        st.tok = make_tok(access="at-B")
        st.rows[crew_vault.TOKEN_KEY] = json.dumps(st.tok, separators=(",", ":"))
        self.assertEqual(self._sync(st, vault, force_account=True), (True, "saved"))
        self.assertEqual(vault.bumps, bumps + 1)
        self.assertEqual(vault.data["identity_center"].access_token, "at-B")

    def test_near_expiry_refreshes_kiro_cli_db_via_cas_and_syncs_new_access_token(self):
        st = FakeStore(tok=make_tok(access="at-old", exp=NOW + 120, refresh="rt-old"))
        vault = FakeCrewVault()
        seen = {}

        def fake_refresh(region, cid, sec, rt):
            seen.update(region=region, cid=cid, sec=sec, rt=rt)
            return {"access_token": "at-new", "expires_in": 3600, "refresh_token": None}

        ok, why = self._sync(st, vault, refresh_fn=fake_refresh)
        self.assertEqual((ok, why), (True, "saved"))
        self.assertEqual(seen, {"region": "us-east-1", "cid": "cid", "sec": "sec", "rt": "rt-old"})
        db_tok = json.loads(st.rows[crew_vault.TOKEN_KEY])
        self.assertEqual(db_tok["access_token"], "at-new")
        self.assertEqual(db_tok["refresh_token"], "rt-old")   # AWS 没换刷新令牌时保留原值
        self.assertEqual(db_tok["telemetry_generation"], "tg-1")
        crew_tok = vault.data["identity_center"]
        self.assertEqual(crew_tok.access_token, "at-new")
        self.assertIsNone(crew_tok.refresh_token)              # 永远不把 refresh_token 交给 Crew

    def test_cas_race_uses_newer_db_token_not_losing_ours(self):
        st = FakeStore(tok=make_tok(access="at-old", exp=NOW + 120))
        st.cas_fails_with_external = make_tok(access="at-from-kiro-cli", exp=NOW + 3600)
        vault = FakeCrewVault()
        called = []
        ok, why = self._sync(
            st, vault,
            refresh_fn=lambda *a: called.append(a) or {"access_token": "at-ours", "expires_in": 3600})
        self.assertEqual((ok, why), (True, "saved"))
        self.assertEqual(len(called), 1)
        self.assertEqual(vault.data["identity_center"].access_token, "at-from-kiro-cli")

    def test_missing_kiro_cli_token_never_clears_crew_vault(self):
        st = FakeStore()
        st.rows.pop(crew_vault.TOKEN_KEY)
        vault = FakeCrewVault()
        vault.data["identity_center"] = SimpleNamespace(access_token="keep-me")
        ok, why = self._sync(st, vault)
        self.assertFalse(ok)
        self.assertEqual(why, "no_kiro_cli_token")
        self.assertEqual(vault.data["identity_center"].access_token, "keep-me")
        self.assertEqual(vault.saves, 0)

    def test_store_without_login_rows_attr_is_safe(self):
        vault = FakeCrewVault()
        self.assertEqual(self._sync(SimpleNamespace(), vault), (False, "no_reader"))
        self.assertEqual(vault.saves, 0)

    def test_callable_store_factory_is_accepted(self):
        st = FakeStore()
        vault = FakeCrewVault()
        ok, why = self._sync(lambda: st, vault)
        self.assertEqual((ok, why), (True, "saved"))
        self.assertIn("identity_center", vault.data)


class TriggerFileTests(unittest.TestCase):
    def test_request_sync_writes_and_reads_trigger_file(self):
        import tempfile
        import shutil
        tmp = tempfile.mkdtemp(prefix="cv-trig-")
        self.addCleanup(shutil.rmtree, tmp, True)
        with mock.patch.object(crew_vault, "_last_req_at", 0.0):
            crew_vault.request_sync(force_account=True, root=tmp)
        ts, force = crew_vault._read_trigger(root=tmp)
        self.assertIsInstance(ts, float)
        self.assertTrue(force)


class ServerHookTests(unittest.TestCase):

    def test_crew_account_state_requests_sync_when_crew_signed_out(self):
        with mock.patch.object(server.crew_account, "fetch", return_value={
                "available": True, "signed_in": False, "email": "", "region": ""}), \
                mock.patch.object(server, "store") as fake_store_fn, \
                mock.patch.object(crew_vault, "request_sync") as req:
            fake_store_fn.return_value.current_for_display.return_value = {
                "email": "a@example.com"}
            fake_store_fn.return_value.current_profile.return_value = {"arn": EU_ARN}
            fake_store_fn.return_value.last_switch.return_value = {}
            server.crew_account_state()
            req.assert_called_once_with(force_account=False)

    def test_crew_account_state_force_account_when_emails_differ(self):
        with mock.patch.object(server.crew_account, "fetch", return_value={
                "available": True, "signed_in": True, "email": "b@example.com",
                "region": "eu-central-1", "used": 1, "limit": 10}), \
                mock.patch.object(server, "store") as fake_store_fn, \
                mock.patch.object(crew_vault, "request_sync") as req:
            fake_store_fn.return_value.current_for_display.return_value = {
                "email": "a@example.com"}
            fake_store_fn.return_value.current_profile.return_value = {"arn": EU_ARN}
            fake_store_fn.return_value.last_switch.return_value = {}
            server.crew_account_state()
            req.assert_called_once_with(force_account=True)


if __name__ == "__main__":
    unittest.main()
