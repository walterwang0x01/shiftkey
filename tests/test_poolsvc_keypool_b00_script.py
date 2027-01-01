"""scripts/keypool_b00.py 单元测试：用假 kiro-cli 验证自动测试解析与 Key 泄露兜底检测。"""
from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest

import _support  # noqa: F401  整进程防护
import urllib.error

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import keypool_b00 as b00

KEY = "ksk_UNITTESTFAKEKEY0001"
KEY2 = "ksk_UNITTESTFAKEKEY0002"

FAKE_KIRO = """#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
if args and args[0] == 'whoami':
    print('authenticated via API Key')
    sys.exit(0)
if args and args[0] == 'chat':
    if '--list-models' in args:
        print(json.dumps({"models": [{"model_id": "claude-haiku-5.5"}, {"model_id": "claude-sonnet-5.5"}]}))
        sys.exit(0)
    mode = os.environ.get('FAKE_MODE', 'ok')
    if mode == 'leak':
        home = os.environ.get('HOME', '.')
        with open(os.path.join(home, 'leaked.log'), 'w') as f:
            f.write(os.environ.get('KIRO_API_KEY', ''))
    sid = 'sess-fixed-1'
    if '--resume-id' in args:
        sid = args[args.index('--resume-id') + 1]
    print(json.dumps({"type": "sessionUpdate", "sessionId": sid, "usage": {"turn_credits": 0.5, "credits": 0.5}}))
    sys.exit(0)
sys.exit(1)
"""


def make_fake_kiro(d):
    p = os.path.join(d, "fake-kiro-cli")
    with open(p, "w") as f:
        f.write(FAKE_KIRO)
    os.chmod(p, 0o755)
    return p


class FakeResp:
    def __init__(self, obj):
        self._b = json.dumps(obj).encode()

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class B00ScriptTests(unittest.TestCase):
    def test_run_b00_happy_path_outputs_no_key_and_models(self):
        with tempfile.TemporaryDirectory() as d:
            kiro = make_fake_kiro(d)
            wdir = os.path.join(d, "work")
            fake_open = lambda req, timeout=15: FakeResp({"usageBreakdownList": [{"currentUsageWithPrecision": 12.5, "usageLimit": 1000}]})
            out = b00.run_b00(kiro, KEY, key2=KEY2, profile_arn="arn:aws:codewhisperer:us-east-1:1:profile/A",
                              region="us-east-1", work_dir=wdir, urlopen=fake_open)
            self.assertTrue(out["required_passed"], out)
            self.assertTrue(out["t5_quota_readable"])
            dumped = json.dumps(out)
            self.assertNotIn(KEY, dumped)
            self.assertNotIn(KEY2, dumped)
            self.assertIn("claude-haiku-5.5", out["models_available_sample"])

    def test_t9_detects_key_written_to_disk_and_fails_gate(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            kiro = make_fake_kiro(d)
            wdir = os.path.join(d, "work")

            def leak_runner(argv, **kw):
                env = dict(kw.get("env") or {}, FAKE_MODE="leak")
                return subprocess.run(argv, capture_output=True, text=True, timeout=kw.get("timeout", 180), env=env)

            out = b00.run_b00(kiro, KEY, work_dir=wdir, runner=leak_runner)
            self.assertFalse(out["required_passed"])
            t9 = next(t for t in out["tests"] if t["id"] == "T9")
            self.assertFalse(t9["ok"])
            self.assertGreater(t9["detail"]["count"], 0)
            self.assertNotIn(KEY, json.dumps(out))

    def test_t5_http_401_treated_as_unreadable_not_crash(self):
        def raise_401(req, timeout=15):
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", hdrs=None, fp=None)
        r = b00.get_usage_with_key(KEY, "arn:x", "us-east-1", urlopen=raise_401)
        self.assertFalse(r["readable"])
        self.assertEqual(r["status"], 401)

    def test_load_key_rejects_bad_and_main_writes_0600_json(self):
        with self.assertRaises(ValueError):
            b00.load_key_from(env={"KIRO_B00_KEY": "bad"})
        self.assertEqual(b00.load_key_from(env={"KIRO_B00_KEY": KEY}), KEY)
        with tempfile.TemporaryDirectory() as d:
            kf = os.path.join(d, "key.txt")
            with open(kf, "w") as f:
                f.write(KEY)
            kiro = make_fake_kiro(d)
            jout = os.path.join(d, "out.json")
            import contextlib, io
            with contextlib.redirect_stdout(io.StringIO()):
                rc = b00.main(["--key-file", kf, "--kiro-cli", kiro, "--json-out", jout])
            # main 内部新建临时目录且不指定 work_dir，真实子进程调用假 kiro
            self.assertEqual(rc, 0)
            self.assertEqual(stat.S_IMODE(os.stat(jout).st_mode), 0o600)
            self.assertNotIn(KEY, open(jout).read())


if __name__ == "__main__":
    unittest.main()
