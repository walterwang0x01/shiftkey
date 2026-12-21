"""sk pool join --if-new：已有令牌就不再走飞书，没有就和 sk pool join 一样。安装脚本重跑时用。"""
import _support  # noqa: F401  整进程防护
import test_pool_cmd_join as tj
from test_pool_cmd_join import setUpModule, tearDownModule  # noqa: F401

import pool_client
import pool_cmd_join


class IfNewTests(tj.JoinCase):
    def run_if_new(self):
        return pool_cmd_join.run(["--if-new"], self.out)

    def test_existing_token_skips_the_feishu_flow(self):
        pool_client.save_token(tj.DEV_TOKEN)
        self.assertEqual(self.run_if_new(), 0)
        self.assertEqual(self.pool.requests, [])
        self.assertIn("已经加入过", self.text())

    def test_no_token_joins_like_plain_join(self):
        self.pool.responses[tj.START] = tj.START_OK
        self.pool.responses[tj.POLL] = tj.DONE
        self.assertEqual(self.run_if_new(), 0)
        self.assertTrue(pool_client.has_token())

    def test_if_new_with_other_arguments_is_a_usage_error(self):
        self.assertEqual(pool_cmd_join.run(["--if-new", "--code", "X"], self.out), 2)


if __name__ == "__main__":
    import unittest
    unittest.main()
