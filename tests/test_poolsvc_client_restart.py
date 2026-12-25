"""客户端「已换好新程序、但 watch 进程还没重启」：设备请求头 X-Client-Pending-Build 报磁盘上的新版本，
号池记下来；人员页数据带 client_pending_build、client_restart_pending（磁盘已是号池的版本、进程还是旧的），
以及上次自动升级失败的原因和时间。页面标「已更新，待重启」。"""
import unittest
from types import SimpleNamespace

import _support  # noqa: F401  整进程防护
import _poolsvc_web_src as W
import test_poolsvc_web_people as TP
from poolsvc import client_package, routes_device_self

OLD = "1.9.3+aaaaaaaaaaaa"


class FakeReq:
    def __init__(self, conn, headers, device_id="dev-pa"):
        self.conn, self._h = conn, headers
        self.identity = SimpleNamespace(device_id=device_id, person_id="pa")

    def header(self, name):
        return self._h.get(name)


class PendingBuildTest(TP.WebCase):
    def setUp(self):
        super().setUp()
        self.pkg = client_package.latest(self.app)
        self.assertIsNotNone(self.pkg)
        self.new = self.pkg["build"]

    def sync(self, **headers):
        routes_device_self.sync_build(FakeReq(self.conn, {k.replace("_", "-"): v for k, v in headers.items()}))

    def col(self):
        return self.conn.execute("SELECT client_build, client_pending_build FROM devices WHERE id='dev-pa'").fetchone()

    def device(self):
        st, js, _ = self.get("/api/v1/web/people")
        self.assertEqual(st, 200, js)
        return {d["device_id"]: d for p in js["items"] for d in p["devices"]}["dev-pa"]

    def test_pending_header_is_stored_and_cleared(self):
        self.sync(**{"X-Client-Build": OLD, "X-Client-Pending-Build": self.new})
        self.assertEqual(tuple(self.col()), (OLD, self.new))
        self.sync(**{"X-Client-Build": self.new})                  # 重启后不再带：清掉
        self.assertEqual(tuple(self.col()), (self.new, ""))

    def test_bad_pending_header_is_ignored_and_old_clients_change_nothing(self):
        self.sync(**{"X-Client-Build": OLD, "X-Client-Pending-Build": "<script>"})
        self.assertEqual(tuple(self.col()), (OLD, ""))
        self.conn.execute("UPDATE devices SET client_pending_build=? WHERE id='dev-pa'", (self.new,))
        self.sync()                                                 # 老客户端什么头都不带
        self.assertEqual(tuple(self.col()), (OLD, self.new))

    def test_people_data_says_restart_pending(self):
        self.sync(**{"X-Client-Build": OLD, "X-Client-Pending-Build": self.new})
        d = self.device()
        self.assertEqual((d["client_outdated"], d["client_pending_build"], d["client_restart_pending"]), (True, self.new, True))
        self.sync(**{"X-Client-Build": OLD, "X-Client-Pending-Build": "1.9.3+bbbbbbbbbbbb"})     # 磁盘上不是号池的版本
        self.assertFalse(self.device()["client_restart_pending"])
        self.sync(**{"X-Client-Build": self.new})
        d = self.device()
        self.assertEqual((d["client_outdated"], d["client_restart_pending"]), (False, False))

    def test_people_data_carries_last_upgrade_failure(self):
        self.conn.execute("UPDATE devices SET upgrade_fail_at=?, upgrade_fail_reason='selfcheck: boom' WHERE id='dev-pa'",
                          (self.clock.now() - 60,))
        d = self.device()
        self.assertEqual(d["upgrade_fail_reason"], "selfcheck: boom")
        self.assertIsNotNone(d["upgrade_fail_at"])
        self.conn.execute("UPDATE devices SET upgrade_fail_at=NULL, upgrade_fail_reason='' WHERE id='dev-pa'")
        d = self.device()
        self.assertEqual((d["upgrade_fail_reason"], d["upgrade_fail_at"]), ("", None))


class RestartPendingPageTest(unittest.TestCase):
    def test_people_page_has_the_restart_tag(self):
        src = W.page("People")
        self.assertIn("c.tag === 'restart' ? t('已更新，待重启', 'Updated, restart pending')", src)


if __name__ == "__main__":
    unittest.main()
