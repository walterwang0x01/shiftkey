"""真 sh 跑 install_client.sh，加真的 backend/cli.py 客户端，同一个临时 HOME 连跑两遍。
号池服务端是本机 HTTPS 替身（自签证书经 SSL_CERT_FILE 信任）。git、kiro-cli、systemctl、launchctl、
security、osascript 都是只记日志的替身；服务只写临时目录，不真装。"""
import http.server
import json
import os
import ssl
import stat
import subprocess
import sys
import threading
import unittest

import _support  # noqa: F401  整进程防护
import _poolsvc_support as S
from test_pool_e2e_harness import cert_paths

SCRIPT = os.path.join(S.ROOT, "poolsvc", "install_client.sh")
TOKEN = "t" * 40


class FakePool(http.server.BaseHTTPRequestHandler):
    hits = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        FakePool.hits.append(self.path)
        body = {"/auth/device/start": {"auth_url": "https://feishu.example.test/x", "poll_code": "p1",
                                       "confirm_code": "123456", "interval": 1, "expires_in": 600},
                "/auth/device/poll": {"status": "done", "device_token": TOKEN, "person": {"name": "tester"}},
                "/auth/server/register": {"poll_code": "p2", "interval": 1, "expires_in": 600},
                "/auth/server/poll": {"status": "done", "device_token": TOKEN, "person": {"name": "server-pool"}},
                }.get(self.path)
        raw = json.dumps(body or {}).encode()
        self.send_response(200 if body else 404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class E2ETests(unittest.TestCase):
    def setUp(self):
        FakePool.hits = []
        crt, key = cert_paths()
        self.crt = crt
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(crt, key)
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakePool)
        self.srv.socket = ctx.wrap_socket(self.srv.socket, server_side=True)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = "https://127.0.0.1:%d" % self.srv.server_address[1]
        self.tmp = S.make_tmp_dir()
        self.bin, self.home = os.path.join(self.tmp, "bin"), os.path.join(self.tmp, "home")
        os.makedirs(self.bin)
        os.makedirs(self.home)
        self.log = os.path.join(self.tmp, "calls.log")
        open(self.log, "w").close()
        self.dir = os.path.join(self.tmp, "client")
        for name, body in (
                ("git", 'echo "git $*" >> "$LOG"\nif [ "$1" = clone ]; then for a; do d=$a; done; '
                        'mkdir -p "$d/.git"; cp -R "%s/backend" "$d/backend"; fi\n' % S.ROOT),
                ("kiro-cli", 'echo "kiro-cli $*" >> "$LOG"\n'),
                ("systemctl", 'echo "systemctl $*" >> "$LOG"\ncase "$*" in *is-active*) exit 1;; esac\n'),
                ("launchctl", 'echo "launchctl $*" >> "$LOG"\n'),
                ("sudo", 'echo "sudo $*" >> "$LOG"\nif [ "$1" = -n ]; then shift; fi\nexec "$@"\n'),
                ("security", 'echo "SECURITY $*" >> "$LOG"\nexit 44\n'),      # 钥匙串不该被碰
                ("osascript", 'echo "OSASCRIPT $*" >> "$LOG"\nexit 1\n'),
                ("pgrep", "exit 1\n")):
            path = os.path.join(self.bin, name)
            with open(path, "w") as f:
                f.write("#!/bin/sh\n" + body)
            os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def run_script(self, *args, **env):
        e = {"PATH": self.bin + ":/usr/bin:/bin", "HOME": self.home, "LOG": self.log, "SHIFTKEY_DIR": self.dir,
             "SHIFTKEY_PYTHON": sys.executable, "SHIFTKEY_WAIT": "0", "SSL_CERT_FILE": self.crt,
             "SHIFTKEY_UNIT_DIR": os.path.join(self.tmp, "units"),
             "SHIFTKEY_USER_UNIT_DIR": os.path.join(self.tmp, "uunits"),
             "SHIFTKEY_LAUNCH_DIR": os.path.join(self.tmp, "agents"),
             "PYTHONUTF8": "1"}
        e.update(env)
        return subprocess.run(["sh", SCRIPT, "--url", self.url, *args], capture_output=True, text=True, env=e,
                              timeout=120)

    def calls(self):
        with open(self.log) as f:
            return f.read().splitlines()

    def check_twice(self, join_path, *args):
        for i in range(2):
            r = self.run_script(*args)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("已加入并在后台运行", r.stdout)
        self.assertEqual(FakePool.hits.count(join_path), 1)                 # 第二遍已经加入，不再走加入
        with open(os.path.join(self.home, ".shiftkey", "pool-device-token")) as f:
            self.assertEqual(f.read().strip(), TOKEN)
        self.assertEqual([c for c in self.calls() if c.startswith(("SECURITY", "OSASCRIPT"))], [])
        self.assertEqual(self.calls().count("kiro-cli whoami"), 2)

    def service_files(self):
        out = []
        for d in ("units", "uunits", "agents"):
            p = os.path.join(self.tmp, d)
            out += os.listdir(p) if os.path.isdir(p) else []
        return out

    def test_personal_twice(self):
        self.check_twice("/auth/device/start")
        self.assertEqual(len(self.service_files()), 1)

    def test_server_rerun_with_the_used_code_keeps_sync_on_and_does_not_register_again(self):
        code = "ABCDE-FGHJK-LMNPQ-RSTUV-W2345-6"
        for i in range(2):
            r = self.run_script("--code", code)       # 第二遍码已经用过：已加入的机器不能再走注册
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(FakePool.hits.count("/auth/server/register"), 1)
        with open(os.path.join(self.home, ".shiftkey", "settings.json")) as f:
            self.assertTrue(json.load(f)["pool_sync"])                       # pool-sync 没被关
        self.assertEqual(len(self.service_files()), 1)                       # 服务文件覆盖，不重复

    def test_code_from_environment_variable_joins(self):
        r = self.run_script(SHIFTKEY_JOIN_CODE="ABCDE-FGHJK-LMNPQ-RSTUV-W2345-6")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(FakePool.hits.count("/auth/server/register"), 1)


if __name__ == "__main__":
    unittest.main()
