"""页面引导：每个人关掉后记在库里；只存一个布尔值；只收网页会话（带 CSRF）。"""
import http.client
import json
import threading

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from poolsvc import auth, config, db, http_app, routes_tour


class TourTest(S.PoolCase):
    def setUp(self):
        super().setUp()
        self.cfg = config.load(overrides={"data_dir": self.tmp})
        self.app = http_app.App(self.cfg, self.key, clock=self.clock.now)
        routes_tour.register(self.app)
        now = self.clock.now()
        self.web = {}
        for pid, role in (("pa", "admin"), ("pb", "viewer")):
            db.add_person(self.conn, pid, "n" + pid, now=now, role=role)
            self.web[pid] = auth.create_web_session(self.conn, pid, now=now, ttl=86400)
        self.srv = http_app.make_server(self.app, "127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def call(self, method, body=None, who="pa", csrf=True):
        h = {}
        if who:
            h["Cookie"] = "pool_session=" + self.web[who]
            if csrf:
                h["X-CSRF-Token"] = auth.csrf_for(self.web[who])
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, "/api/v1/web/tour", body=None if body is None else json.dumps(body).encode(), headers=h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r.status, (json.loads(raw) if raw else None)

    def test_remembered_per_person(self):
        self.assertEqual(self.call("GET"), (200, {"done": False}))
        self.assertEqual(self.call("PUT", {"done": True}), (200, {"done": True}))
        self.assertEqual(self.call("GET"), (200, {"done": True}))
        self.assertEqual(self.call("GET", who="pb"), (200, {"done": False}))      # 别人不受影响
        self.assertEqual(self.call("PUT", {"done": True}), (200, {"done": True}))   # 重复关掉不报错
        self.assertEqual(self.call("PUT", {"done": False}), (200, {"done": False}))
        self.assertEqual(self.call("GET"), (200, {"done": False}))

    def test_bad_input_and_auth(self):
        self.assertEqual(self.call("PUT", {"done": "yes"})[0], 400)
        self.assertEqual(self.call("PUT", {})[0], 400)
        self.assertEqual(self.call("GET", who=None)[0], 401)
        self.assertEqual(self.call("PUT", {"done": True}, csrf=False)[0], 403)
