"""B 收尾：存了 ui_lang=en 时，回包、提醒和自检结果都不该再有汉字和中文标点。"""
from __future__ import annotations

import json
import re
import unittest
from unittest import mock

import _support  # noqa: F401
from _support import ServerCase

import diagnose
import i18n
import server

CJK = re.compile(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]")


def no_cjk(obj, path="root"):
    """找出 dict/list 里所有带汉字或中文标点的字符串位置。"""
    if isinstance(obj, str):
        hit = CJK.search(obj)
        return [] if not hit else [f"{path}: {obj!r}"]
    if isinstance(obj, dict):
        out = []
        for key, value in obj.items():
            out += no_cjk(key, f"{path}.{key}")
            out += no_cjk(value, f"{path}.{key}")
        return out
    if isinstance(obj, list):
        out = []
        for index, value in enumerate(obj):
            out += no_cjk(value, f"{path}[{index}]")
        return out
    return []


class EnglishReplyTests(ServerCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(i18n.set_ui_lang, "zh")   # 别把语言带给别的测试

    def set_en(self):
        status, body = self.post("/api/settings", {"ui_lang": "en"})
        self.assertEqual(status, 200, body)
        self.assertEqual(i18n.get_ui_lang(), "en")

    def get(self, path):
        status, raw = self.request("GET", path, headers=self.signed("GET", path))
        return status, json.loads(raw)

    def patch_running(self, value):
        patcher = mock.patch.object(server, "RUNNING_CHECK", return_value=value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_failed_login_reply_is_english(self):
        self.set_en()
        status, body = self.post("/api/login/start", {"mode": "no-such-mode"})
        self.assertEqual(status, 400)
        self.assertEqual(body["msg"], i18n.t("route.unknown_mode"))
        self.assertEqual(no_cjk(body), [], "失败登录的回包里有中文")

    def test_denied_switch_reply_is_english(self):
        self.set_en()
        # 运行检查说忙（reason 留空，由后台补默认文案）：切换被拒
        self.patch_running({"busy": True, "reason": "", "sessions": []})
        status, body = self.post("/api/use", {"name": "nope"})
        self.assertEqual(status, 409)
        self.assertTrue(body["busy"])
        self.assertEqual(body["reason"], i18n.t("server.tasks_running"))
        self.assertEqual(no_cjk(body), [], "被拒切换的回包里有中文")

    def test_diagnose_reply_is_english(self):
        self.set_en()
        # 假连接器：不连真的 AWS；假网关环境里没有网关地址，走「没有网关地址」那项；
        # 假的 pgrep：不真去看进程
        for target, name, value in (
                (diagnose, "socket_connect", mock.Mock(return_value=(True, 0.01))),
                (diagnose.process_check, "scan",
                 mock.Mock(return_value=diagnose.process_check.Scan("ok")))):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        status, body = self.get("/api/diagnose")
        self.assertEqual(status, 200)
        self.assertEqual(no_cjk(body), [], "自检回包里有中文")
        labels = {item["label"] for item in body["items"]}
        self.assertIn(i18n.t("dg.cli_label"), labels)
        self.assertIn(i18n.t("dg.crew_label"), labels)

    def test_switching_back_to_zh_restores_chinese(self):
        # 边界：en 存好后再 POST 回 zh，回包的 msg 跟着变回中文
        self.set_en()
        status, body = self.post("/api/settings", {"ui_lang": "zh"})
        self.assertEqual(status, 200)
        self.assertEqual(i18n.get_ui_lang(), "zh")
        status, body = self.post("/api/login/start", {"mode": "no-such-mode"})
        self.assertEqual(status, 400)
        self.assertEqual(body["msg"], "不认识的模式")


if __name__ == "__main__":
    unittest.main()
