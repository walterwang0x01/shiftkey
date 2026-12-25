"""管理员手动解除「装号失败暂停借号」：清零失败计数、关掉这台设备的装号失败告警、写审计；
只给管理员；没暂停的设备不写审计；解除后再连续失败照样会再暂停。"""
import unittest

import _support  # noqa: F401  整进程防护
import test_poolsvc_admin as TA
from poolsvc import alerts, relogin_guard

PATH = "/api/v1/admin/devices/%s/unpause"


class UnpauseTest(TA.AdminCase):
    def pause(self, dev="u1-d1"):
        now = self.clock.now()
        for _ in range(relogin_guard.MAX_FAILS):
            relogin_guard.record_device_failure(self.conn, dev, "u1", "acc1", now, "装不上")
        alerts.open_alert(self.conn, alerts.DEVICE_INSTALL_FAILED, dev, now, dedup="open")
        self.assertTrue(relogin_guard.blocked(self.conn, dev, now))

    def fails(self, dev="u1-d1"):
        return self.conn.execute("SELECT install_fail_count, install_fail_reason FROM devices WHERE id=?", (dev,)).fetchone()

    def open_alerts(self, dev="u1-d1"):
        return self.conn.execute("SELECT COUNT(*) FROM alerts WHERE handled=0 AND type=? AND target=?",
                                 (alerts.DEVICE_INSTALL_FAILED, dev)).fetchone()[0]

    def test_admin_unpause_clears_count_closes_alert_and_audits(self):
        self.pause()
        st, js, _ = self.call("adm1-d1", "POST", PATH % "u1-d1", {})
        self.assertEqual((st, js), (200, {"device_id": "u1-d1", "was_paused": True}))
        self.assertEqual(tuple(self.fails()), (0, ""))
        self.assertFalse(relogin_guard.blocked(self.conn, "u1-d1", self.clock.now()))
        self.assertEqual(self.open_alerts(), 0)
        rows = self.audits("device_unpause")
        self.assertEqual([(r[0], r[2]) for r in rows], [("adm1", "u1-d1")])
        self.borrow("u1-d1")                                   # 马上能借号

    def test_not_paused_device_is_ok_and_writes_no_audit(self):
        st, js, _ = self.call("adm1-d1", "POST", PATH % "u1-d1", {})
        self.assertEqual((st, js), (200, {"device_id": "u1-d1", "was_paused": False}))
        self.assertEqual(self.audits("device_unpause"), [])

    def test_unknown_device_is_404(self):
        st, js, _ = self.call("adm1-d1", "POST", PATH % "nope", {})
        self.assertEqual((st, js["code"]), (404, "not_found"))

    def test_viewer_and_member_are_refused(self):
        self.pause()
        for dev in ("view1-d1", "u1-d2"):
            st, js, _ = self.call(dev, "POST", PATH % "u1-d1", {})
            self.assertEqual((st, js["code"]), (403, "forbidden"), dev)
        self.assertEqual(self.fails()[0], relogin_guard.MAX_FAILS)

    def test_pauses_again_after_new_failures(self):
        self.pause()
        self.call("adm1-d1", "POST", PATH % "u1-d1", {})
        self.pause()
        self.assertTrue(relogin_guard.blocked(self.conn, "u1-d1", self.clock.now()))


class UnpausePageTest(unittest.TestCase):
    """人员页：只有暂停中的设备、只有管理员的菜单里有「解除暂停借号」，点了确认后调上面的接口。"""

    def setUp(self):
        import _poolsvc_web_src as W
        self.src = W.page("People")

    def test_menu_item_only_for_paused_devices(self):
        self.assertIn("d.install_paused && { key: 'unpause'", self.src)
        self.assertIn("if (key === 'unpause') setUnpauseDev(d);", self.src)

    def test_confirm_calls_unpause_route_and_is_bilingual(self):
        self.assertIn("revoke('/api/v1/admin/devices/' + encodeURIComponent(unpauseDev.device_id) + '/unpause'", self.src)
        self.assertIn("t('解除暂停借号', 'Resume borrowing')", self.src)
        self.assertIn("'people-unpause-confirm'", self.src)


if __name__ == "__main__":
    unittest.main()
