"""F：sk pool join --code（服务器用一次性码加入）。老的飞书链接加确认码流程不变（见 test_pool_cmd_join）。"""
import json
import os
import unittest

import _support  # noqa: F401
import test_pool_cmd_join as tj
from test_pool_cmd_join import setUpModule, tearDownModule  # noqa: F401

import pool_client
import pool_cmd_join
import settings

REG = ("POST", "/auth/server/register")
POLL = ("POST", "/auth/server/poll")
REG_OK = (200, {"poll_code": "pc_srv", "expires_in": 3600, "interval": 5}, {})


class JoinCodeTests(tj.JoinCase):
    def run_args(self, *args):
        return pool_cmd_join.run(list(args), self.out)

    def test_code_flow_waits_for_approval_then_saves_token(self):
        self.pool.responses[REG] = REG_OK
        outer = self.pool
        answers = [tj.PENDING, tj.PENDING, tj.DONE]
        outer.responses = tj._Seq(outer.responses, POLL, lambda: answers.pop(0) if len(answers) > 1 else answers[0])
        self.assertEqual(self.run_args("--code", "ABCD-EFGH-JKLM-NPQR"), 0)
        self.assertEqual(pool_client.load_token(), tj.DEV_TOKEN)
        sent = json.loads(self.pool.requests[0]["body"])
        self.assertEqual(sent["code"], "ABCD-EFGH-JKLM-NPQR")
        self.assertNotIn("Authorization", self.pool.requests[0]["headers"])
        self.assertNotIn(tj.DEV_TOKEN, self.text())
        self.assertEqual(self.pool.requests[1]["path"], "/auth/server/poll")

    def test_bad_code_says_so_and_saves_nothing(self):
        self.pool.responses[REG] = tj.err(400, "invalid_code")
        self.assertEqual(self.run_args("--code", "NOPE"), 1)
        self.assertFalse(os.path.exists(pool_client.token_path()))
        self.assertEqual(len(self.pool.requests), 1)

    def test_denied_by_admin(self):
        self.pool.responses[REG] = REG_OK
        self.pool.responses[POLL] = tj.err(403, "access_denied")
        self.assertEqual(self.run_args("--code", "X"), 1)
        self.assertFalse(os.path.exists(pool_client.token_path()))

    def test_url_option_saves_pool_url(self):
        with open(settings._path(), "w", encoding="utf-8") as f:
            json.dump({}, f)
        self.pool.responses[REG] = tj.err(400, "invalid_code")
        self.run_args("--url", self.pool.url, "--code", "X")
        self.assertEqual(settings.pool_load()["pool_url"], self.pool.url)

    def test_already_joined_device_with_a_used_code_returns_0_and_does_not_register(self):
        pool_client.save_token(tj.DEV_TOKEN)
        self.pool.responses[REG] = tj.err(400, "invalid_code")
        self.assertEqual(self.run_args("--code", "USED-CODE-1234"), 0)
        self.assertEqual(self.pool.requests, [])
        self.assertEqual(pool_client.load_token(), tj.DEV_TOKEN)
        self.assertIn("已经加入过", self.text())

    def test_code_from_environment_is_used_like_the_argument(self):
        self.pool.responses[REG] = REG_OK
        self.pool.responses[POLL] = tj.DONE
        os.environ["SHIFTKEY_JOIN_CODE"] = "ENVC-ODE1-2345"
        self.addCleanup(os.environ.pop, "SHIFTKEY_JOIN_CODE", None)
        self.assertEqual(self.run_args(), 0)
        self.assertEqual(json.loads(self.pool.requests[0]["body"])["code"], "ENVC-ODE1-2345")
        self.assertEqual(self.pool.requests[0]["path"], "/auth/server/register")

    def test_argument_wins_over_environment(self):
        self.pool.responses[REG] = tj.err(400, "invalid_code")
        os.environ["SHIFTKEY_JOIN_CODE"] = "FROM-ENV-0000"
        self.addCleanup(os.environ.pop, "SHIFTKEY_JOIN_CODE", None)
        self.run_args("--code", "FROM-ARG-1111")
        self.assertEqual(json.loads(self.pool.requests[0]["body"])["code"], "FROM-ARG-1111")

    def test_bad_usage(self):
        for args in (["--code"], ["--url", "https://x.example"], ["--code", "A", "--code", "B"], ["x"], ["--oops", "1"]):
            self.assertEqual(self.run_args(*args), 2, args)
        self.assertEqual(self.pool.requests, [])


if __name__ == "__main__":
    unittest.main()
