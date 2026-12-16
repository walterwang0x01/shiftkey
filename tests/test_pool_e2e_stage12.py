"""账号池端到端验收（T29）：v8 第 14 节阶段 1（服务、入池、飞书登录）和阶段 2（租约和调度）。

用例名里 s<阶段>_<条号> 对应 v8 第 14 节「各阶段验收」的条目。服务是真起的（本机 HTTPS、临时库、假时钟），
设备是多台假设备（各自数据目录、HOME、假钥匙串），飞书和 Kiro 额度是替身。
"""
import base64
import datetime
import json
import os
import subprocess
import sys
import threading

import _support  # noqa: F401  整进程防护
import test_pool_e2e_harness as H
from test_pool_e2e_harness import E2ECase

import pool_client
from poolsvc import db

HERE = os.path.dirname(os.path.abspath(__file__))
TTL, GRACE = 7200, 1800


def _ts(y, mo, d, h=0, mi=0):
    return datetime.datetime(y, mo, d, h, mi, tzinfo=datetime.timezone.utc).timestamp()


class Stage1(E2ECase):
    """阶段 1：服务、入池和飞书登录。"""

    def test_s1_1_database_holds_only_token_cipher(self):
        acc = self.pool_account("a", used=100)
        carl = self.new_device("carl-mac", "carl", own_account=False)
        self.assertTrue(carl.call(pool_client.lease_acquire).ok)
        raw = self.server.db_bytes()
        cred_b64 = H.pool_agent.pack_credential(self.seed.store, "src-a")
        device_token = pool_client.load_token(carl.root)
        # 库文件里找不到账号令牌包、令牌明文、设备令牌明文
        self.assertNotIn(cred_b64.encode(), raw)
        self.assertNotIn(acc.token.encode(), raw)
        self.assertNotIn(acc.token.encode().hex().encode(), raw)
        self.assertNotIn(device_token.encode(), raw)
        # 存的是真密文：能用密钥解开，解开就是入池时那份令牌包
        conn = self.server.conn()
        try:
            plain = json.loads(db.read_account_token(conn, self.server.key_bytes, acc.id))
            cipher = conn.execute("SELECT token_cipher FROM accounts WHERE id=?", (acc.id,)).fetchone()[0]
        finally:
            conn.close()
        # 令牌包里带 exported_at（真实时钟，整秒），两次打包可能差 1 秒，所以比账号文件本身
        self.assertEqual(json.loads(base64.b64decode(plain["data_b64"]))["accounts"],
                         json.loads(base64.b64decode(cred_b64))["accounts"])
        self.assertNotIn(b"data_b64", bytes(cipher))
        # 设备令牌只存哈希
        hashes = [r[0] for r in self.server.sql("SELECT token_hash FROM devices")]
        self.assertTrue(hashes)
        self.assertNotIn(device_token, hashes)

    def test_s1_2_join_gives_token_bound_to_the_person(self):
        carl = self.new_device("carl-mac", "carl", own_account=False)
        dan = self.new_device("dan-mac", "dan", own_account=False)
        text = "\n".join(carl.join_out)
        self.assertIn("https://accounts.feishu.cn/open-apis/authen/v1/authorize", text)
        token = pool_client.load_token(carl.root)
        self.assertNotIn(token, text)                                   # 设备令牌不打印
        path = pool_client.token_path(carl.root)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        # 令牌绑在本人身上：拿它问「我是谁」得到 Carl，不是 Dan
        st, me, _h, _ = self.http("GET", "/api/v1/me", token=token)
        self.assertEqual((st, me["person"]["name"], me["person"]["role"]), (200, "Carl", "member"))
        self.assertEqual(me["person"]["person_id"], carl.person_id)
        self.assertNotEqual(carl.person_id, dan.person_id)
        # 同一个人再加一台设备：还是同一个人，令牌不同
        carl2 = self.new_device("carl-pc", "carl", own_account=False)
        self.assertEqual(carl2.person_id, carl.person_id)
        self.assertNotEqual(pool_client.load_token(carl2.root), token)
        # 令牌文件不在别的设备的数据目录里
        self.assertFalse(pool_client.has_token(self.seed.root))

    def test_s1_3_disabled_in_feishu_revokes_devices_next_day(self):
        a = self.pool_account("a", used=100)
        carl = self.new_device("carl-mac", "carl")
        dan = self.new_device("dan-mac", "dan")
        carl.tick()
        dan.tick()
        self.assertEqual(len(carl.borrowed()), 1)
        self.feishu.disabled.add("ou_carl")               # 飞书里停用 Carl
        self.clock.advance(86400)                          # 次日
        self.assertIn("feishu_sync", self.server.runner.run_due())
        rows = dict(self.server.sql("SELECT id, revoked FROM devices"))
        self.assertEqual(rows[carl.device_id], 1)
        self.assertEqual(rows[dan.device_id], 0)           # 别人不受影响
        self.assertEqual(self.server.sql("SELECT status FROM people WHERE id=?", (carl.person_id,))[0][0],
                         "disabled")
        self.assertEqual(self.server.sql("SELECT COUNT(*) FROM leases WHERE person_id=? AND revoked_at IS NULL",
                                         (carl.person_id,))[0][0], 0)
        self.assertEqual(self.server.sql("SELECT status FROM accounts WHERE id=?", (a.id,))[0][0], "relogin")
        # 设备下次周期：服务明确说不是你的，本机借来的号被删，自己的号还在
        carl.tick()
        self.assertEqual(carl.borrowed(), [])
        self.assertEqual(carl.names(), ["mine"])
        res = carl.call(pool_client.lease_acquire)
        self.assertEqual((res.kind, res.code), (pool_client.NOT_YOURS, "device_revoked"))

    def test_s1_4_group_changes_change_roles(self):
        carl = self.new_device("carl-mac", "carl", own_account=False)
        admin = self.admin
        self.new_device("bob-mac", "bob", own_account=False)       # 第二个管理员也要真在库里（最少 2 个管理员）

        def role_of(pid):
            people = admin.call(pool_client.admin_people).data["items"]
            return next(p["role"] for p in people if p["person_id"] == pid)

        self.assertEqual(role_of(carl.person_id), "member")
        self.assertEqual(carl.call(pool_client.admin_devices).code, "forbidden")      # 普通人看不了
        self.feishu.viewers.add("ou_carl")
        self.server.runner.run_now("feishu_sync")
        self.assertEqual(role_of(carl.person_id), "viewer")
        self.assertTrue(carl.call(pool_client.admin_devices).ok)                      # 查看者能看
        self.feishu.viewers.discard("ou_carl")
        self.feishu.admins.add("ou_carl")
        self.server.runner.run_now("feishu_sync")
        self.assertEqual(role_of(carl.person_id), "admin")
        self.feishu.admins.discard("ou_carl")
        self.server.runner.run_now("feishu_sync")
        self.assertEqual(role_of(carl.person_id), "member")
        # 登录时也现查一次群：先进查看者群再第一次加入，一上来就是查看者
        self.feishu.viewers.add("ou_dan")
        dan = self.new_device("dan-mac", "dan", own_account=False)
        self.assertEqual(role_of(dan.person_id), "viewer")


class Stage2(E2ECase):
    """阶段 2：租约和调度。"""

    def people(self, *keys, own_account=False):
        return [self.new_device(k + "-mac", k, own_account=own_account) for k in keys]

    def test_s2_1_two_devices_race_for_last_slot_only_one_wins(self):
        a = self.pool_account("a", used=100)
        carl, dan, eve, fay = self.people("carl", "dan", "eve", "fay")
        self.assertTrue(carl.call(pool_client.lease_acquire).ok)
        self.assertTrue(dan.call(pool_client.lease_acquire).ok)       # 3 个名额用掉 2 个
        barrier, results = threading.Barrier(2), {}

        def go(dev):
            barrier.wait()
            results[dev.name] = dev.call(pool_client.lease_acquire)

        threads = [threading.Thread(target=go, args=(d,)) for d in (eve, fay)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        wins = [n for n, r in results.items() if r.ok]
        losers = [r for r in results.values() if not r.ok]
        self.assertEqual(len(wins), 1, {n: (r.kind, r.code) for n, r in results.items()})
        self.assertEqual((losers[0].status, losers[0].code), (409, "no_available_account"))
        self.assertEqual(len(self.leases(a.id)), 3)

    def test_s2_2_one_person_two_devices_take_one_slot(self):
        a = self.pool_account("a", used=100)
        carl1 = self.new_device("carl-mac", "carl", own_account=False)
        carl2 = self.new_device("carl-pc", "carl", own_account=False)
        dan, eve, fay = self.people("dan", "eve", "fay")
        first = carl1.call(pool_client.lease_acquire)
        second = carl2.call(pool_client.lease_acquire)
        self.assertTrue(first.ok and second.ok)
        self.assertEqual(first.data["lease"]["lease_id"], second.data["lease"]["lease_id"])
        self.assertEqual(len(self.leases(a.id)), 1)                     # 两台设备，只占 1 个名额
        self.assertEqual(self.server.sql("SELECT COUNT(*) FROM lease_devices")[0][0], 2)
        # 另一台设备也能用同一份租约续租
        renew = carl2.call(pool_client.lease_renew, first.data["lease"]["lease_id"], None)
        self.assertTrue(renew.ok, renew)
        # 还剩 2 个名额：Dan、Eve 能借，Fay 借不到
        self.assertTrue(dan.call(pool_client.lease_acquire).ok)
        self.assertTrue(eve.call(pool_client.lease_acquire).ok)
        self.assertEqual(fay.call(pool_client.lease_acquire).code, "no_available_account")

    def test_s2_3_fourth_person_is_refused(self):
        a = self.pool_account("a", used=100)
        carl, dan, eve, fay = self.people("carl", "dan", "eve", "fay")
        for dev in (carl, dan, eve):
            self.assertTrue(dev.call(pool_client.lease_acquire).ok)
        res = fay.call(pool_client.lease_acquire)
        self.assertEqual((res.status, res.code), (409, "no_available_account"))
        self.assertEqual(len(self.leases(a.id)), 3)
        self.assertNotIn(fay.person_id, self.holders(a.id))
        # 被拒时记了「池快空」告警
        self.assertIn("pool_low", [r[0] for r in self.server.sql("SELECT type FROM alerts")])
        # 有第二个号时，第 4 个人借到的是第二个号
        b = self.pool_account("b", used=100)
        got = fay.call(pool_client.lease_acquire)
        self.assertTrue(got.ok)
        self.assertEqual(got.data["lease"]["account_id"], b.id)

    def test_s2_4_all_holders_switch_within_ten_minutes_at_9500(self):
        a = self.pool_account("a", used=100)
        devs = self.people("carl", "dan", "eve", own_account=True)
        for d in devs:
            d.tick()                                    # 三个人都借到 A
            self.assertEqual(d.current_email(), a.email)
        self.assertEqual(len(self.leases(a.id)), 3)
        b = self.pool_account("b", used=100)            # 池里新来一个号
        # 9499：没到线，续租继续用
        self.set_reading(a, 9499)
        self.clock.advance(600)
        lines = devs[0].tick()
        self.assertTrue(any("续租成功" in x for x in lines), lines)
        self.assertEqual(devs[0].current_email(), a.email)
        # 9500：到线。三台设备在 10 分钟内各自续租一次，都换到 B
        self.set_reading(a, 9500)
        started = self.clock.now()
        for d in devs:
            self.clock.advance(150)
            lines = d.tick()
            self.assertTrue(any("已换到号 " + b.alias in x for x in lines), lines)
        self.assertLessEqual(self.clock.now() - started, 600)
        for d in devs:
            self.assertEqual(d.current_email(), b.email)
            self.assertEqual(len(d.borrowed()), 1)      # 旧号副本已删
        self.assertEqual(len(self.leases(a.id)), 0)
        self.assertEqual(len(self.leases(b.id)), 3)

    def test_s2_5_over_limit_account_borrowable_until_stop_line_and_returns_after_reset(self):
        a = self.pool_account("a", used=7411, limit=5000, reset=None)       # 超套餐上限但没到停借线
        c = self.pool_account("c", used=15110, limit=5000, reset="2027-02-01")
        carl, dan, eve, fay = self.people("carl", "dan", "eve", "fay")
        for dev in (carl, dan, eve):
            res = dev.call(pool_client.lease_acquire)
            self.assertTrue(res.ok)
            self.assertEqual(res.data["lease"]["account_id"], a.id)         # 7411 能借
        res = fay.call(pool_client.lease_acquire)
        self.assertEqual(res.code, "no_available_account")                  # 15110 不借
        self.assertEqual(len(self.leases(c.id)), 0)
        # 到重置日：读数作废，自动放回，借到后要求设备立即读一次真实额度
        self.clock.set(_ts(2027, 2, 1, 0, 30))
        res = fay.call(pool_client.lease_acquire)
        self.assertTrue(res.ok, res)
        self.assertEqual(res.data["lease"]["account_id"], c.id)
        self.assertIs(res.data["reading_stale"], True)

    def test_s2_6_pool_down_thirty_minutes_devices_keep_login(self):
        a = self.pool_account("a", used=100)
        carl = self.new_device("carl-mac", "carl")
        carl.tick()
        lease_id = carl.lease_id()
        self.assertEqual(carl.current_email(), a.email)
        before = carl.names()
        self.server.stop()
        for _ in range(3):                              # 30 分钟里三个周期都连不上
            self.clock.advance(600)
            lines = carl.tick()
            self.assertTrue(any("连不上号池" in x for x in lines), lines)
            self.assertEqual(carl.names(), before)      # 没删号
            self.assertEqual(carl.current_email(), a.email)   # 没掉登录
            self.assertEqual(carl.lease_id(), lease_id)
        self.server.start()
        self.clock.advance(60)
        lines = carl.tick()
        self.assertTrue(any("续租成功" in x for x in lines), lines)
        self.assertEqual(carl.lease_id(), lease_id)
        self.assertEqual(carl.current_email(), a.email)

    def test_s2_7_slot_not_given_away_within_thirty_minutes_after_expiry(self):
        a = self.pool_account("a", used=100)
        carl, dan, eve, fay = self.people("carl", "dan", "eve", "fay")
        ids = {}
        for dev in (carl, dan, eve):
            ids[dev.name] = dev.call(pool_client.lease_acquire).data["lease"]["lease_id"]
        self.assertEqual(fay.call(pool_client.lease_acquire).code, "no_available_account")
        self.clock.advance(TTL + GRACE - 100)           # 租约到期，宽限期还剩 100 秒
        self.assertEqual(fay.call(pool_client.lease_acquire).code, "no_available_account")
        self.clock.advance(101)                         # 宽限期过了
        got = fay.call(pool_client.lease_acquire)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.data["lease"]["account_id"], a.id)
        # 过了宽限期的老租约：服务明确说不是你的（设备会据此删借来的号）
        res = carl.call(pool_client.lease_renew, ids["carl-mac"], None)
        self.assertEqual((res.kind, res.code), (pool_client.NOT_YOURS, "lease_mismatch"))

    def test_s2_7_renew_inside_grace_keeps_the_slot(self):
        a = self.pool_account("a", used=100)
        carl, dan, eve, fay = self.people("carl", "dan", "eve", "fay")
        leases = {}
        for dev in (carl, dan, eve):
            leases[dev.name] = dev.call(pool_client.lease_acquire).data["lease"]["lease_id"]
        self.clock.advance(TTL + 600)                   # 已到期，在宽限期里
        res = carl.call(pool_client.lease_renew, leases["carl-mac"], None)
        self.assertTrue(res.ok, res)                    # 宽限期里续得上
        self.clock.advance(GRACE)                       # Dan、Eve 的宽限期过了，Carl 刚续过
        got = fay.call(pool_client.lease_acquire)
        self.assertTrue(got.ok)
        self.assertEqual(self.holders(a.id), {carl.person_id, fay.person_id})

    def test_s2_8_pool_sync_off_is_same_as_193(self):
        """关着时和 1.9.3 一样：直接重跑 T22 的黄金对照（test_pool_off_same_as_193）。"""
        args = [sys.executable] + (["-s"] if sys.flags.no_user_site else []) + \
               ["-m", "unittest", "test_pool_off_same_as_193"]
        proc = subprocess.run(args, capture_output=True, text=True, cwd=HERE, timeout=900)
        self.assertEqual(proc.returncode, 0, proc.stderr[-1500:])
        self.assertIn("OK", proc.stderr.strip().splitlines()[-1])
        ran = [ln for ln in proc.stderr.splitlines() if ln.startswith("Ran ")]
        self.assertTrue(ran and not ran[0].startswith("Ran 0 "), proc.stderr[-500:])


if __name__ == "__main__":
    import unittest
    unittest.main()
