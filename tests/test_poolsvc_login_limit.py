"""账号密码登录限频（T66）：用户名连输 5 次锁、IP 20 次锁、429 不泄露用户名、审计和告警各一条。时间用假时钟。"""
import json
import urllib.parse

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S  # noqa: F401
from test_poolsvc_local_login import LoginCase

from poolsvc import auth, login_limit


class LimitCase(LoginCase):
    def setUp(self):
        super().setUp()
        self.sent = []
        self.app.services["alert_sender"] = self.sent.append

    def go(self, username="admin", password="wrong-password", ip=None):
        token = self.form_token()
        body = urllib.parse.urlencode({"username": username, "password": password, "form_token": token}).encode()
        headers = {"Content-Type": "application/x-www-form-urlencoded", "Cookie": "pool_login_form=" + token}
        if ip:
            headers["X-Forwarded-For"] = ip
        return self.req("POST", "/login", body, headers)

    def alerts(self):
        return self.conn.execute("SELECT target, sent FROM alerts WHERE type='login_locked'").fetchall()


class UserLockTest(LimitCase):
    def test_fifth_failure_locks_and_right_password_is_refused_until_timeout(self):
        for _ in range(4):
            self.assertEqual(self.go().status, 401)
        r = self.go()
        self.assertEqual(r.status, 429)
        self.assertIn("尝试太多，15 分钟后再试", r.body.decode())
        self.assertEqual(self.go(password=self.password).status, 429)       # 锁着时密码对也拒绝
        self.clock.advance(login_limit.LOCK_SECS - 5)
        self.assertEqual(self.go(password=self.password).status, 429)
        self.clock.advance(10)
        self.session_of(self.go(password=self.password))                    # 15 分钟后解锁

    def test_success_resets_the_count(self):
        for _ in range(4):
            self.go()
        self.session_of(self.go(password=self.password))
        for _ in range(4):
            self.assertEqual(self.go().status, 401)                         # 又从 0 开始数
        self.assertEqual(self.go().status, 429)

    def test_unknown_user_locks_too_and_message_is_the_same(self):
        known = [self.go() for _ in range(5)][-1]
        ghost = [self.go(username="ghost") for _ in range(5)][-1]
        self.assertEqual((known.status, ghost.status), (429, 429))
        for r in (known, ghost):
            text = r.body.decode()
            self.assertIn("尝试太多，15 分钟后再试", text)
            self.assertNotIn("不存在", text)
            self.assertNotIn("已锁定", text)
        self.assertEqual(self.go(username="ghost", password="x" * 12).status, 429)

    def test_audit_and_alert_once_per_hour(self):
        for _ in range(5):
            self.go()
        self.assertEqual(len(self.audits("login_locked")), 1)
        self.assertEqual(self.alerts(), [("user:admin", 1)])
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0].card["header"]["template"], "red")
        self.assertNotIn(self.password, json.dumps(self.sent[0].card))
        self.clock.advance(login_limit.LOCK_SECS + 1)                       # 解锁后再被锁：审计再记，一小时内告警不重发
        for _ in range(5):
            self.go()
        self.assertEqual(len(self.audits("login_locked")), 2)
        self.assertEqual(len(self.alerts()), 1)
        self.clock.advance(3600)
        for _ in range(5):
            self.go()
        self.assertEqual(len(self.alerts()), 2)
        self.assertEqual(len(self.sent), 2)


class IpLockTest(LimitCase):
    def test_twenty_failures_from_one_ip_lock_that_ip_only(self):
        for i in range(19):
            self.assertEqual(self.go(username="u%d" % i, ip="1.2.3.4").status, 401)
        self.assertEqual(self.go(username="u99", ip="1.2.3.4").status, 429)
        self.assertEqual(self.go(password=self.password, ip="1.2.3.4").status, 429)   # 这个 IP 被锁，正确密码也拒
        self.session_of(self.go(password=self.password, ip="5.6.7.8"))                # 别的 IP 不受影响
        self.assertEqual(self.alerts(), [("ip:1.2.3.4", 1)])
        self.clock.advance(login_limit.LOCK_SECS + 1)
        self.session_of(self.go(password=self.password, ip="1.2.3.4"))

    def test_failures_outside_the_ten_minute_window_do_not_count(self):
        for i in range(19):
            self.go(username="u%d" % i, ip="1.2.3.4")
        self.clock.advance(11 * 60)
        self.assertEqual(self.go(username="late", ip="1.2.3.4").status, 401)

    def test_only_last_forwarded_hop_is_used(self):
        for i in range(20):
            self.go(username="u%d" % i, ip="9.9.9.%d, 1.2.3.4" % i)         # 前面的项是客户端随便写的
        self.assertEqual(self.go(password=self.password, ip="7.7.7.7, 1.2.3.4").status, 429)


class ChangePasswordTest(LimitCase):
    def test_wrong_current_password_counts_and_locks_with_429(self):
        token = self.session_of(self.go(password=self.password))
        codes = []
        for _ in range(5):
            st, js = self.web("PUT", "/api/v1/web/password", token,
                              {"current_password": "x" * 12, "new_password": "y" * 12 + "Z9"})
            codes.append(st)
        self.assertEqual(codes, [403, 403, 403, 403, 429])
        st, js = self.web("PUT", "/api/v1/web/password", token,
                          {"current_password": self.password, "new_password": "y" * 12 + "Z9"})
        self.assertEqual((st, js["message"]), (429, "尝试太多，15 分钟后再试"))
        self.assertEqual(len(self.audits("login_locked")), 1)
