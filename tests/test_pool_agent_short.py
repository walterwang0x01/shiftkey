"""J：借来的号只有短期令牌。过期时 kiro-cli 会把整条登录行删掉，下一轮续租要把整行写回。"""
from __future__ import annotations

import json
import subprocess
from unittest import mock

import _support  # noqa: F401
from _support import US_ARN, read_kv, whoami_text

import pool_agent
import test_pool_agent as tpa
from poolsvc import kiro_login, short_token
from test_pool_agent import ACQUIRE, EMAIL_A, EMAIL_B, RENEW1, SWITCH1, lease

SESS = {"region": "us-east-1", "start_url": "https://d-1234567890.awsapps.com/start/", "client_id": "CID",
        "client_secret": "CSEC", "client_secret_expires_at": 1900000000}
PROFILE = {"email": EMAIL_A, "name": "KiroProfile-us-east-1", "arn": US_ARN}
ROW = "kirocli:odic:token"


def setUpModule():
    tpa.setUpModule()


def tearDownModule():
    tpa.tearDownModule()


def server_credential(access, expires_at, version):
    """服务端发给设备的短期令牌包（号池存完整的，发出去前去掉长期令牌）。"""
    tokens = {"access_token": access, "refresh_token": "REFRESH-LONG-" + access, "expires_at": expires_at}
    stored = dict(kiro_login.credential_of("srcA", kiro_login.build_files(SESS, tokens, PROFILE)), version=1)
    cred = short_token.short_of(stored)
    return {"kind": "short", "data_b64": cred["data_b64"], "version": version}


class ShortTokenAgentTests(tpa.AgentCase):
    def row_json(self):
        return json.loads(bytes.fromhex(read_kv(self.db)[ROW]).decode())

    def install(self, access="ACCESS-1", version=100):
        cred = server_credential(access, 1_800_003_600, version)
        tok = json.loads(bytes.fromhex(read_kv_from(cred)).decode())
        self.who[json.dumps(tok, separators=(",", ":"))] = whoami_text(EMAIL_A, US_ARN)
        self.pool.responses[ACQUIRE] = (200, {"lease": lease(), "credential": cred, "reading_stale": False}, {})
        self.tick()
        self.pool.requests.clear()
        return cred

    def renew_body(self):
        return json.loads(self.calls(RENEW1)[-1]["body"])

    def delete_login_rows(self):
        subprocess.run(["sqlite3", self.db, "DELETE FROM auth_kv;"], check=True)
        self.assertEqual(read_kv(self.db), {})

    def test_installed_row_has_all_fields_and_no_long_token(self):
        self.install()
        row = self.row_json()
        self.assertNotIn("refresh_token", row)
        self.assertEqual(row["access_token"], "ACCESS-1")
        self.assertTrue({"region", "start_url", "scopes", "expires_at", "oauth_flow"} <= set(row))
        self.assertEqual(pool_agent.load_state()["lease"]["cred_version"], 100)

    def test_row_deleted_by_kiro_cli_is_written_back_whole_on_next_renew(self):
        self.install()
        before = self.row_json()
        self.delete_login_rows()
        newer = server_credential("ACCESS-2", 1_800_007_200, 101)
        tok = json.loads(bytes.fromhex(read_kv_from(newer)).decode())
        self.who[json.dumps(tok, separators=(",", ":"))] = whoami_text(EMAIL_A, US_ARN)
        self.respond(RENEW1, 200, {"action": "keep", "lease": lease(), "credential": newer})
        self.tick()
        self.assertEqual(self.renew_body()["credential_version"], 0)        # 告诉服务端：我这里没有令牌
        row = self.row_json()                                               # 整行写回，不是只改令牌值
        self.assertEqual(row["access_token"], "ACCESS-2")
        self.assertEqual({k: v for k, v in row.items() if k not in ("access_token", "expires_at")},
                         {k: v for k, v in before.items() if k not in ("access_token", "expires_at")})
        self.assertEqual(self.store.current()["email"], EMAIL_A)
        self.assertEqual(pool_agent.load_state()["lease"]["cred_version"], 101)

    def test_user_switched_to_own_account_is_not_pulled_back_by_a_new_token(self):
        """借着号时用户手动切到自己的号：新令牌只更新借来那份备份，当前登录不动。"""
        from _support import set_token
        self.install()
        self.who["TOKEN-MINE-OWN"] = whoami_text("mine.user@example.com", US_ARN)
        set_token(self.db, "TOKEN-MINE-OWN")                              # 用户切走了
        newer = server_credential("ACCESS-2", 1_800_007_200, 101)
        tok = json.loads(bytes.fromhex(read_kv_from(newer)).decode())
        self.who[json.dumps(tok, separators=(",", ":"))] = whoami_text(EMAIL_A, US_ARN)   # 真切过去的话是能切成的
        self.respond(RENEW1, 200, {"action": "keep", "lease": lease(), "credential": newer})
        self.tick()
        self.assertEqual(bytes.fromhex(read_kv(self.db)[ROW]).decode(), "TOKEN-MINE-OWN")     # 没被切回
        self.assertEqual(self.store.current()["email"], "mine.user@example.com")
        name = pool_agent.load_state()["lease"]["local_name"]
        self.assertEqual(json.loads(self.store.login_rows(name)[ROW])["access_token"], "ACCESS-2")   # 备份换成新令牌
        self.assertEqual(pool_agent.load_state()["lease"]["cred_version"], 101)

    def test_new_token_is_switched_in_when_the_borrowed_account_is_the_current_login(self):
        self.install()
        newer = server_credential("ACCESS-2", 1_800_007_200, 101)
        tok = json.loads(bytes.fromhex(read_kv_from(newer)).decode())
        self.who[json.dumps(tok, separators=(",", ":"))] = whoami_text(EMAIL_A, US_ARN)
        self.respond(RENEW1, 200, {"action": "keep", "lease": lease(), "credential": newer})
        self.tick()
        self.assertEqual(self.row_json()["access_token"], "ACCESS-2")

    def test_row_still_there_keeps_normal_version_and_server_failure_leaves_things_alone(self):
        self.install()
        self.respond(RENEW1, 200, {"action": "keep", "lease": lease()})
        self.tick()
        self.assertEqual(self.renew_body()["credential_version"], 100)
        self.delete_login_rows()
        self.err(RENEW1, 503, "service_unavailable")                        # 服务没答上：不乱写，下一轮再说
        self.tick()
        self.assertEqual(self.renew_body()["credential_version"], 0)
        self.assertEqual(read_kv(self.db), {})
        self.assertEqual(pool_agent.load_state()["lease"]["lease_id"], "L1")

    def test_expired_short_token_row_counts_as_lost_but_users_own_login_does_not(self):
        self.install()
        old = dict(self.row_json(), expires_at="2020-01-01T00:00:00.000000000Z")
        subprocess.run(["sqlite3", self.db, "UPDATE auth_kv SET value=CAST('%s' AS BLOB) WHERE key='%s';"
                        % (json.dumps(old).replace("'", "''"), ROW)], check=True)
        again = server_credential("ACCESS-1", 1_800_003_600, 100)
        tok = json.loads(bytes.fromhex(read_kv_from(again)).decode())
        self.who[json.dumps(tok, separators=(",", ":"))] = whoami_text(EMAIL_A, US_ARN)
        self.respond(RENEW1, 200, {"action": "keep", "lease": lease(), "credential": again})
        self.tick()
        self.assertEqual(self.renew_body()["credential_version"], 0)
        own = dict(old, refresh_token="OWN-LONG")                           # 带长期令牌的是用户自己的登录，kiro-cli 会自己刷新
        subprocess.run(["sqlite3", self.db, "UPDATE auth_kv SET value=CAST('%s' AS BLOB) WHERE key='%s';"
                        % (json.dumps(own).replace("'", "''"), ROW)], check=True)
        self.tick()
        self.assertEqual(self.renew_body()["credential_version"], 100)

    def test_lost_login_and_nothing_written_back_is_not_reported_as_kept(self):
        """Linux 实测：号过期被 kiro-cli 删了登录，服务端没有把令牌发回来，不能再报「续租成功」，下个周期要申请换号。"""
        self.install()
        self.delete_login_rows()
        self.respond(RENEW1, 200, {"action": "keep", "lease": lease()})
        self.lines.clear()
        self.tick()
        self.assertEqual(read_kv(self.db), {})
        self.assertTrue(pool_agent.load_state()["install_failed"])
        self.assertFalse(any("续租成功" in x or "renewed" in x for x in self.lines), self.lines)
        self.pool.responses[SWITCH1] = self.grant("srcB", lease_id="L2")
        self.tick()
        self.assertTrue(self.calls(SWITCH1))
        body = json.loads(self.calls(SWITCH1)[0]["body"])
        self.assertEqual(body["reason"], "manual")
        self.assertEqual(self.store.current()["email"], EMAIL_B)
        self.assertFalse(pool_agent.load_state()["install_failed"])

    def test_lost_login_and_write_back_that_does_not_take_is_not_reported_as_kept(self):
        self.install()
        self.delete_login_rows()
        newer = server_credential("ACCESS-2", 1_800_007_200, 101)       # 没登记 whoami：写进去也读不到登录
        self.respond(RENEW1, 200, {"action": "keep", "lease": lease(), "credential": newer})
        self.lines.clear()
        self.tick()
        self.assertEqual(read_kv(self.db), {})                           # 回到写之前的样子，没留半截登录
        self.assertTrue(pool_agent.load_state()["install_failed"])
        self.assertFalse(any("续租成功" in x or "renewed" in x for x in self.lines), self.lines)

    def test_lease_that_was_never_installed_asks_for_a_switch_when_server_says_keep(self):
        """装的时候读不到登录，服务端核对号没问题回 keep：不能一直停在没登录上，自己申请换一个。"""
        self.pool.responses[ACQUIRE] = self.grant("srcA")
        dead = (False, "切到x没有生效（切完读不到 kiro-cli 的登录信息），已换回原来的账号。", False)
        with mock.patch.object(pool_agent.manual_switch, "use_account_checked", return_value=dead):
            self.tick()
        self.assertEqual(pool_agent.load_state()["lease"]["local_name"], "")
        self.respond(RENEW1, 200, {"action": "keep", "lease": lease()})
        self.pool.responses[SWITCH1] = self.grant("srcB", lease_id="L2")
        self.tick()
        self.assertTrue(self.calls(SWITCH1))
        self.assertEqual(json.loads(self.calls(SWITCH1)[-1]["body"])["reason"], "manual")
        self.assertEqual(pool_agent.load_state()["lease"]["lease_id"], "L2")
        self.assertFalse(pool_agent.load_state()["login_failed"])
        self.assertEqual(self.store.current()["email"], EMAIL_B)


def read_kv_from(cred):
    """令牌包里 token.hex 的内容（令牌 JSON 的十六进制）。"""
    import base64
    files = json.loads(base64.b64decode(cred["data_b64"]))["accounts"]["srcA"]
    return base64.b64decode(files["token.hex"]).decode()
