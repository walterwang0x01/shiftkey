"""T10 每天飞书同步：停用即吊销、群成员同步角色、飞书出错不误吊销。飞书全部用替身。"""
import unittest
from unittest import mock

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from poolsvc import config, db, http_app, jobs_feishu_sync, jobs_runner
from poolsvc.feishu_client import FeishuError

ADMIN_GRP, VIEW_GRP = "oc_admin", "oc_viewer"


class FakeFeishu:
    def __init__(self):
        self.disabled = set()
        self.broken_users = set()
        self.groups = {ADMIN_GRP: {"ou_a1", "ou_a2"}, VIEW_GRP: {"ou_v"}}
        self.broken_groups = set()
        self.all_broken = False

    def get_user(self, open_id):
        if self.all_broken or open_id in self.broken_users:
            raise FeishuError("feishu_unavailable")
        return {"open_id": open_id, "name": open_id, "disabled": open_id in self.disabled}

    def list_chat_members(self, chat_id):
        if self.all_broken or chat_id in self.broken_groups:
            raise FeishuError("feishu_unavailable")
        return set(self.groups[chat_id])


class SyncCase(S.PoolCase):
    def setUp(self):
        super().setUp()
        self.cfg = config.load(overrides={"data_dir": self.tmp, "feishu_admin_group": ADMIN_GRP,
                                          "feishu_viewer_group": VIEW_GRP})
        self.fs = FakeFeishu()
        self.app = http_app.App(self.cfg, self.key, clock=self.clock.now, services={"feishu": self.fs})
        self.runner = jobs_runner.JobRunner(self.app)
        jobs_feishu_sync.register(self.runner)
        now = self.clock.now()
        for pid, oid, role in (("pa1", "ou_a1", "admin"), ("pa2", "ou_a2", "admin"), ("pv", "ou_v", "viewer"),
                               ("pu", "ou_u", "user"), ("px", "ou_x", "user")):
            db.add_person(self.conn, pid, pid, now=now, feishu_id=oid, role=role)
            db.add_device(self.conn, "d1" + pid, pid, "tok1" + pid, now=now)
            db.add_device(self.conn, "d2" + pid, pid, "tok2" + pid, now=now)
        for aid in ("acc1", "acc2"):
            db.upsert_account(self.conn, self.key, aid, aid, "secret-" + aid, now=now)

    def lend(self, person, account, device):
        now = self.clock.now()
        lid = S.claim_lease(self.conn, account, person, now=now, ttl=7200, max_users=3)
        db.link_lease_device(self.conn, lid, device)
        return lid

    def run_job(self):
        self.clock.advance(86400)
        self.runner.run_due()
        self.assertIsNone(self.runner.jobs["feishu_sync"].last_error)

    def person(self, pid):
        return self.conn.execute("SELECT status, role FROM people WHERE id=?", (pid,)).fetchone()

    def live_leases(self, pid):
        return self.conn.execute("SELECT COUNT(*) FROM leases WHERE person_id=? AND revoked_at IS NULL",
                                 (pid,)).fetchone()[0]

    def device_revoked(self, did):
        return self.conn.execute("SELECT revoked FROM devices WHERE id=?", (did,)).fetchone()[0]

    def acct_status(self, aid):
        return self.conn.execute("SELECT status FROM accounts WHERE id=?", (aid,)).fetchone()[0]

    def audit_actions(self, action):
        return self.conn.execute("SELECT target FROM audit WHERE action=? ORDER BY id", (action,)).fetchall()


class DisabledPersonTest(SyncCase):
    def test_disabled_person_loses_devices_leases_and_is_audited(self):
        self.lend("pu", "acc1", "d1pu")
        self.lend("px", "acc2", "d1px")
        self.fs.disabled.add("ou_u")
        self.run_job()
        self.assertEqual(self.person("pu")[0], "disabled")
        self.assertEqual((self.device_revoked("d1pu"), self.device_revoked("d2pu")), (1, 1))
        self.assertEqual(self.live_leases("pu"), 0)
        self.assertEqual(self.acct_status("acc1"), "available")     # 设备只有短期令牌，号不用重新登录
        self.assertEqual(self.audit_actions("person_disabled_revoke"), [("pu",)])
        self.assertEqual(len(self.audit_actions("lease_revoke")), 1)
        # 别人不受影响
        self.assertEqual(self.person("px")[0], "active")
        self.assertEqual(self.device_revoked("d1px"), 0)
        self.assertEqual(self.live_leases("px"), 1)
        self.assertEqual(self.acct_status("acc2"), "available")

    def test_second_run_does_not_repeat_audit(self):
        self.fs.disabled.add("ou_u")
        self.run_job()
        self.run_job()
        self.assertEqual(len(self.audit_actions("person_disabled_revoke")), 1)

    def test_audit_has_no_token_text(self):
        self.lend("pu", "acc1", "d1pu")
        self.fs.disabled.add("ou_u")
        self.run_job()
        rows = self.conn.execute("SELECT actor||target||COALESCE(before,'')||COALESCE(after,'') FROM audit").fetchall()
        self.assertFalse(any("tok1pu" in r[0] or "secret-acc1" in r[0] for r in rows))

    def test_disabled_person_not_given_a_role_change(self):
        self.fs.disabled.add("ou_a2")
        self.fs.groups[ADMIN_GRP] = {"ou_a1", "ou_a2", "ou_u"}
        self.run_job()
        self.assertEqual(self.person("pa2"), ("disabled", "admin"))
        self.assertEqual(self.person("pu")[1], "admin")


class ReactivateTest(SyncCase):
    def test_s5_person_disabled_then_back_in_feishu_is_reactivated_and_audited(self):
        self.fs.disabled.add("ou_u")
        self.run_job()
        self.assertEqual(self.person("pu")[0], "disabled")
        self.fs.disabled.clear()                       # 重新入职
        self.run_job()
        self.assertEqual(self.person("pu")[0], "active")
        rows = self.conn.execute("SELECT before, after FROM audit WHERE action='role_sync' AND target='pu' "
                                 "AND before LIKE '%disabled%'").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(self.device_revoked("d1pu"), 1)           # 旧设备不恢复，要重新 join

    def test_s5_still_disabled_in_feishu_stays_disabled(self):
        self.fs.disabled.add("ou_u")
        self.run_job()
        self.run_job()
        self.assertEqual(self.person("pu")[0], "disabled")

    def test_s5_lookup_error_keeps_disabled_and_alerts(self):
        self.fs.disabled.add("ou_u")
        self.run_job()
        self.fs.disabled.clear()
        self.fs.broken_users.add("ou_u")
        self.run_job()
        self.assertEqual(self.person("pu")[0], "disabled")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM alerts WHERE type='feishu_sync_failed'"
                                           ).fetchone()[0], 1)


class FeishuErrorTest(SyncCase):
    def test_user_lookup_error_revokes_nobody(self):
        self.lend("pu", "acc1", "d1pu")
        self.fs.all_broken = True
        self.run_job()
        for pid in ("pa1", "pa2", "pv", "pu", "px"):
            self.assertEqual(self.person(pid)[0], "active")
        self.assertEqual(self.device_revoked("d1pu"), 0)
        self.assertEqual(self.live_leases("pu"), 1)
        self.assertEqual(self.acct_status("acc1"), "available")
        self.assertEqual(self.audit_actions("person_disabled_revoke"), [])
        alerts = self.conn.execute("SELECT type FROM alerts").fetchall()
        self.assertEqual(alerts, [("feishu_sync_failed",)])

    def test_one_person_error_does_not_stop_others(self):
        self.fs.broken_users.add("ou_x")
        self.fs.disabled.add("ou_u")
        self.run_job()
        self.assertEqual(self.person("pu")[0], "disabled")
        self.assertEqual(self.person("px")[0], "active")

    def test_group_error_keeps_roles(self):
        self.fs.broken_groups.add(VIEW_GRP)
        self.fs.groups[ADMIN_GRP] = {"ou_u"}
        self.run_job()
        self.assertEqual([self.person(p)[1] for p in ("pa1", "pa2", "pv", "pu")],
                         ["admin", "admin", "viewer", "user"])
        self.assertEqual(self.audit_actions("role_sync"), [])


class RoleSyncTest(SyncCase):
    def test_removed_from_admin_group_loses_admin(self):
        self.fs.groups[ADMIN_GRP] = {"ou_a1", "ou_u"}      # a2 被移出，u 加入
        self.run_job()
        self.assertEqual(self.person("pa2")[1], "user")
        self.assertEqual(self.person("pu")[1], "admin")
        self.assertEqual(self.person("pa1")[1], "admin")
        self.assertEqual(sorted(self.audit_actions("role_sync")), [("pa2",), ("pu",)])

    def test_viewer_group_and_both_groups_pick_admin(self):
        self.fs.groups[VIEW_GRP] = {"ou_v", "ou_x", "ou_a1"}
        self.run_job()
        self.assertEqual(self.person("px")[1], "viewer")
        self.assertEqual(self.person("pa1")[1], "admin")

    def test_admin_group_under_two_keeps_roles_and_alerts(self):
        self.fs.groups[ADMIN_GRP] = {"ou_a1"}
        self.run_job()
        self.assertEqual(self.person("pa2")[1], "admin")
        self.assertEqual(self.person("pv")[1], "viewer")
        self.assertEqual(self.audit_actions("role_sync"), [])
        self.run_job()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM alerts WHERE type='admin_group_small'")
                         .fetchone()[0], 1)

    def test_sync_goes_through_ensure_min_admins(self):
        from poolsvc import routes_admin
        self.fs.groups[ADMIN_GRP] = {"ou_a1", "ou_u"}
        with mock.patch.object(routes_admin, "ensure_min_admins", wraps=routes_admin.ensure_min_admins) as spy:
            self.run_job()
        self.assertTrue(spy.called)
        self.assertEqual(self.person("pa2")[1], "user")

    def test_demotion_that_would_leave_one_admin_rolls_back_whole_batch(self):
        self.fs.groups[ADMIN_GRP] = {"ou_a1"}
        self.fs.groups[VIEW_GRP] = {"ou_v", "ou_u", "ou_a2"}      # u 升查看者本应生效，但整批回滚
        self.run_job()
        self.assertEqual([self.person(p)[1] for p in ("pa1", "pa2", "pu")], ["admin", "admin", "user"])
        self.assertEqual(self.audit_actions("role_sync"), [])

    def test_admin_group_small_alert_is_resolved_when_group_is_fine_again(self):
        self.fs.groups[ADMIN_GRP] = {"ou_a1"}
        self.run_job()
        q = "SELECT handled FROM alerts WHERE type='admin_group_small'"
        self.assertEqual(self.conn.execute(q).fetchall(), [(0,)])
        self.fs.groups[ADMIN_GRP] = {"ou_a1", "ou_a2"}
        self.run_job()
        self.assertEqual(self.conn.execute(q).fetchall(), [(1,)])

    def test_groups_not_configured_skips_roles(self):
        self.app.cfg.feishu_admin_group = ""
        self.fs.groups[ADMIN_GRP] = set()
        self.run_job()
        self.assertEqual(self.person("pa1")[1], "admin")

    def test_role_for_login(self):
        self.assertEqual(jobs_feishu_sync.role_for_login(self.fs, "ou_a1", self.cfg), "admin")
        self.assertEqual(jobs_feishu_sync.role_for_login(self.fs, "ou_v", self.cfg), "viewer")
        self.assertEqual(jobs_feishu_sync.role_for_login(self.fs, "ou_zzz", self.cfg), "user")
        self.fs.all_broken = True
        with self.assertRaises(FeishuError):
            jobs_feishu_sync.role_for_login(self.fs, "ou_a1", self.cfg)


class DiscoverTest(SyncCase):
    def test_job_registered_daily_and_autoloaded(self):
        r2 = jobs_runner.JobRunner(self.app)
        names = jobs_runner.discover(self.app, r2)
        self.assertIn("jobs_feishu_sync", names)
        self.assertEqual(r2.jobs["feishu_sync"].daily_at, "02:00")


if __name__ == "__main__":
    unittest.main()
