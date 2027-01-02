"""池模式关着时，命令输出和 1.9.3（5f15470）完全一样。

黄金文件 tests/fixtures/pool_off_golden.json 是在 5f15470 上用 _pool_off_probe.py 生成的：
固定的假账号、假额度，每个命令一份输出。这里在单独的进程里重跑同一套探针，逐项比对。
例外一：cli.usage 的用法文字可以多出一行（或一段）写 pool 的说明（T01 的决定）。
例外二（kiro-cli 3.14 兼容修复）：Mac 读登录令牌改为库 auth_kv 优先（钥匙串只是旧副本），
保存/导出时 token.hex、devreg.hex 与库 auth_kv 一致，不再是钥匙串里的旧值；黄金文件中
export_import 的这两项已相应更新，并加了 token.hex 与 auth_kv 一致的校验，其余输出仍逐项相同。
另有一条：探针整个跑完，没有导入池模块，也没有发出网络请求。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest

import _support  # noqa: F401  守门：HOME 指向临时目录，钥匙串不碰真的

HERE = os.path.dirname(os.path.abspath(__file__))
PROBE = os.path.join(HERE, "_pool_off_probe.py")
GOLDEN_PATH = os.path.join(HERE, "fixtures", "pool_off_golden.json")


def _usage_matches(actual, golden):
    """用法文字：和黄金一样，或者只多了一行写 pool 的说明（或在原来那行末尾接了一段 pool 的说明），
    别的一个字不许变。"""
    if actual["code"] != golden["code"]:
        return False
    got, want = actual["lines"], golden["lines"]
    if got == want:
        return True
    if len(got) == len(want) + 1:           # 多出一整行：必须写着 pool，去掉它剩下的和黄金一样
        for i, line in enumerate(got):
            if "pool" in line.lower() and got[:i] + got[i + 1:] == want:
                return True
        return False
    if len(got) == len(want):               # 同一行末尾接了一段：原来那行必须原样在前面
        diff = [(g, w) for g, w in zip(got, want) if g != w]
        return (len(diff) == 1 and diff[0][0].startswith(diff[0][1])
                and "pool" in diff[0][0][len(diff[0][1]):].lower())
    return False


class PoolOffSameAs193(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(GOLDEN_PATH, encoding="utf-8") as f:
            cls.golden = json.load(f)
        args = [sys.executable] + (["-s"] if sys.flags.no_user_site else []) + [PROBE]
        # stdin 钉成 DEVNULL：确认提示只在 tty 下打印，别让本机 tty 污染 stdout 的 JSON
        proc = subprocess.run(args, capture_output=True, text=True, timeout=300, cwd=HERE,
                              stdin=subprocess.DEVNULL)
        if proc.returncode != 0:
            raise AssertionError("探针没跑成功：" + proc.stderr[-800:])
        cls.report = json.loads(proc.stdout)
        cls.actual = cls.report["results"]

    def test_golden_covers_every_command(self):
        """黄金文件里该有的步骤都在，且没有哪一步在 5f15470 上就出错。"""
        for name in ("list", "status", "refresh", "settings", "set", "use", "use_slot",
                     "use_gate", "rename", "forget", "save", "export_import", "watch_off",
                     "watch_on_over_line", "watch_on_below_line", "watch_amount_line",
                     "usage", "defaults"):
            self.assertIn(name, self.golden)
        for name, value in self.golden.items():
            self.assertNotIn("error", value if isinstance(value, dict) else {},
                             name + " 在黄金文件里是个错误")

    def test_golden_has_no_real_secrets_or_local_paths(self):
        text = json.dumps(self.golden, ensure_ascii=False)
        for bad in ("/Users/", "/home/", "administrator", "cardinfolink", "@gmail.com"):
            self.assertNotIn(bad, text)

    def test_defaults_keep_the_original_values(self):
        """settings.defaults() 里原有键的值不变；多出来的只能是 pool 开头的键，且池同步是关的。"""
        golden, actual = self.golden["defaults"], self.actual["defaults"]
        for key, value in golden.items():
            self.assertEqual(actual.get(key), value, "defaults 里 " + key + " 变了")
        for key in set(actual) - set(golden):
            self.assertTrue(key.startswith("pool"), "defaults 多了不相干的键：" + key)
        self.assertFalse(actual.get("pool_sync", False))

    def test_export_token_hex_matches_auth_kv(self):
        """导出包内 token.hex / devreg.hex 与同一包 auth_kv.tsv 里的令牌一致（不取钥匙串旧副本）。"""
        import base64
        files = self.actual["export_import"]["shape"]["payload"]["accounts"]["acct"]
        kv = dict(line.split("\t") for line in
                  base64.b64decode(files["auth_kv.tsv"]).decode().splitlines() if line)
        self.assertEqual(base64.b64decode(files["token.hex"]).decode(),
                         bytes.fromhex(kv["kirocli:odic:token"]).hex())
        self.assertEqual(base64.b64decode(files["devreg.hex"]).decode(),
                         bytes.fromhex(kv["kirocli:odic:device-registration"]).hex())

    def test_no_pool_module_imported_and_no_network(self):
        self.assertEqual(self.report["pool_modules"], [])
        self.assertEqual(self.report["network_calls"], 0)

    def test_usage_text_only_allows_one_extra_pool_line(self):
        for key, golden in self.golden["usage"].items():
            self.assertTrue(_usage_matches(self.actual["usage"][key], golden),
                            key + "：用法文字除了多一行 pool 说明，别的不许变")

    def test_usage_check_itself_is_strict(self):
        """自检：多一行 pool 放行；多一行别的、改一个字、多两行 pool 都不放行。"""
        base = {"code": 2, "lines": ["用法：a | b"]}
        self.assertTrue(_usage_matches(base, base))
        self.assertTrue(_usage_matches({"code": 2, "lines": ["用法：a | b", "pool x"]}, base))
        self.assertTrue(_usage_matches({"code": 2, "lines": ["用法：a | b | pool join"]}, base))
        self.assertFalse(_usage_matches({"code": 2, "lines": ["用法：a | b | other"]}, base))
        self.assertFalse(_usage_matches({"code": 2, "lines": ["用法：a | b", "extra"]}, base))
        self.assertFalse(_usage_matches({"code": 2, "lines": ["用法：a | c"]}, base))
        self.assertFalse(_usage_matches({"code": 2, "lines": ["用法：a | b", "pool x", "pool y"]},
                                        base))
        self.assertFalse(_usage_matches({"code": 1, "lines": ["用法：a | b"]}, base))


def _add_step_test(name):
    def check(self):
        self.assertIn(name, self.actual)
        self.assertEqual(self.actual[name], self.golden[name],
                         name + "：池模式关着时输出和 1.9.3 不一样")
    check.__name__ = "test_same_as_193_" + name
    check.__doc__ = "步骤 " + name + " 的所有输出和黄金文件逐项相同"
    setattr(PoolOffSameAs193, check.__name__, check)


with open(GOLDEN_PATH, encoding="utf-8") as _f:
    for _name in json.load(_f):
        if _name not in ("usage", "defaults"):      # 这两步有各自的例外规则，见上面
            _add_step_test(_name)


if __name__ == "__main__":
    unittest.main()
