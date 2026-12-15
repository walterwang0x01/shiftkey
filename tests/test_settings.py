"""~/.shiftkey/settings.json 的统一管理和 /api/settings。

文件不在、坏了、字段不对，都当默认值；POST 一次校验，任何一项不合格整份不保存。
"""
import json
import os
import tempfile
import unittest

import _support  # noqa: F401  把 backend 加进 sys.path

import settings

US_KEY = "a@example.com|arn:aws:codewhisperer:us-east-1:123456789012:profile/AAAA"
EU_KEY = "a@example.com|arn:aws:codewhisperer:eu-central-1:123456789012:profile/BBBB"


class DefaultsTests(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(settings.defaults(), {
            "auto_switch": False, "threshold": 95, "threshold_amount": None,
            "manual_switch_gate": False,
            "order": [], "skip": [], "hidden": [],
            "full_use": [], "pick": "order", "feishu": {}, "update_check": True,
            "language": "auto", "ui_lang": "zh",
            "pinned_tools": ["save", "import", "export"]})

    def test_missing_file(self):
        root = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(root, True))
        self.assertEqual(settings.load(root), settings.defaults())


class LoadValidationTests(unittest.TestCase):
    """load：哪一项不合格，那一项用默认值，别的照用。"""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.root, True)

    def write(self, data):
        with open(os.path.join(self.root, "settings.json"), "w", encoding="utf-8") as f:
            json.dump(data, f)

    def test_bad_threshold_falls_back_but_others_kept(self):
        self.write({"threshold": "90", "auto_switch": True, "order": [US_KEY]})
        self.assertEqual(settings.load(self.root),
                         {"auto_switch": True, "threshold": 95, "threshold_amount": None,
                          "manual_switch_gate": False, "order": [US_KEY],
                          "skip": [], "hidden": [], "full_use": [], "pick": "order", "feishu": {},
                          "update_check": True, "language": "auto", "ui_lang": "zh",
                          "pinned_tools": ["save", "import", "export"]})

    def test_pinned_tools(self):
        self.assertEqual(settings.load(self.root)["pinned_tools"], ["save", "import", "export"])
        self.write({"pinned_tools": ["diagnose", "save", "diagnose"]})
        self.assertEqual(settings.load(self.root)["pinned_tools"], ["diagnose", "save"])
        self.write({"pinned_tools": []})
        self.assertEqual(settings.load(self.root)["pinned_tools"], [])
        for bad in ("save", ["nope"], [1], None, {"save": 1}, ["save", None]):
            self.write({"pinned_tools": bad})
            self.assertEqual(settings.load(self.root)["pinned_tools"], ["save", "import", "export"], bad)

    def test_validate_pinned_tools(self):
        ok, err = settings.validate({"pinned_tools": ["alerts", "alerts", "save"]})
        self.assertEqual((ok, err), ({"pinned_tools": ["alerts", "save"]}, ""))
        self.assertEqual(settings.validate({"pinned_tools": []})[0], {"pinned_tools": []})
        for bad in ("save", ["x"], [3], None):
            ok, err = settings.validate({"pinned_tools": bad})
            self.assertEqual(ok, {})
            self.assertIn("pinned_tools", err)

    def test_threshold_bounds(self):
        for bad in (5, 100, 0, -1, 9, "95", 95.5, True, None, [95]):
            self.write({"threshold": bad})
            self.assertEqual(settings.load(self.root)["threshold"], 95, bad)
        for good in (10, 95, 99, 42):
            self.write({"threshold": good})
            self.assertEqual(settings.load(self.root)["threshold"], good, good)

    def test_bad_order_falls_back(self):
        for bad in ("x", 5, None, [1], [""], ["no-arn"], ["a|b"], ["a@example.com|arn:aws"],
                    [US_KEY, "bad"], ["x" * 301]):
            self.write({"order": bad})
            self.assertEqual(settings.load(self.root)["order"], [], bad)

    def test_bad_skip_falls_back(self):
        self.write({"skip": "yes"})
        self.assertEqual(settings.load(self.root)["skip"], [])

    def test_too_many_keys_fall_back(self):
        self.write({"order": [US_KEY] * 201})
        self.assertEqual(settings.load(self.root)["order"], [])
        self.write({"order": [US_KEY] * 200})
        self.assertEqual(len(settings.load(self.root)["order"]), 200)

    def test_key_length_limit(self):
        long_key = "a" * 250 + "@example.com|" + "arn:aws:codewhisperer:us-east-1:123456789012:profile/" + "A" * 60
        self.write({"skip": [long_key]})
        self.assertEqual(settings.load(self.root)["skip"], [])
        self.write({"skip": [US_KEY]})
        self.assertEqual(settings.load(self.root)["skip"], [US_KEY])

    def test_bad_bools_fall_back(self):
        self.write({"update_check": 1, "auto_switch": None})
        cfg = settings.load(self.root)
        self.assertTrue(cfg["update_check"])
        self.assertFalse(cfg["auto_switch"])

    def test_old_busy_override_setting_is_dropped_without_error(self):
        # 旧版本存下来的实验选项：读的时候不认，也不报错
        self.write({"auto_switch": True, "busy_override": True, "threshold": 90})
        cfg = settings.load(self.root)
        self.assertNotIn("busy_override", cfg)
        self.assertTrue(cfg["auto_switch"])
        self.assertEqual(cfg["threshold"], 90)
        # 以后保存别的设置时，它自然就没了
        settings.save({"threshold": 91}, self.root)
        with open(os.path.join(self.root, "settings.json"), encoding="utf-8") as f:
            self.assertNotIn("busy_override", json.load(f))

    def test_bad_feishu_falls_back(self):
        for bad in ("x", [1], {"webhook": 1, "secret": "s"},
                    {"webhook": "https://x", "extra": "y"}):
            self.write({"feishu": bad})
            self.assertEqual(settings.load(self.root)["feishu"], {}, bad)
        self.write({"feishu": {"webhook": "https://open.feishu.cn/open-apis/bot/v2/hook/abc12345",
                               "secret": "s3cret"}})
        self.assertEqual(settings.load(self.root)["feishu"]["secret"], "s3cret")


class ValidateTests(unittest.TestCase):
    """POST /api/settings 的输入校验：写清是哪一项，全部合法才返回字段。"""

    def test_accepts_the_four_fields(self):
        got, bad = settings.validate({"threshold": 90, "order": [US_KEY],
                                      "skip": [EU_KEY], "update_check": False})
        self.assertEqual(bad, "")
        self.assertEqual(got, {"threshold": 90, "order": [US_KEY],
                               "skip": [EU_KEY], "update_check": False})

    def test_old_busy_override_field_is_ignored(self):
        # 旧页面还会发 busy_override：不认、不报错，别的字段照收
        got, bad = settings.validate({"threshold": 90, "busy_override": True})
        self.assertEqual(bad, "")
        self.assertEqual(got, {"threshold": 90})

    def test_ignores_other_fields(self):
        got, bad = settings.validate({"threshold": 90, "feishu": {"webhook": "x"},
                                      "auto_switch": True})
        self.assertEqual(bad, "")
        self.assertEqual(got, {"threshold": 90})

    def test_names_the_offending_field(self):
        for patch, word in (
                ({"threshold": "90"}, "threshold"),
                ({"order": [1]}, "order"),
                ({"skip": "nope"}, "skip"),
        ):
            got, bad = settings.validate(patch)
            self.assertEqual(got, {}, patch)
            self.assertIn(word, bad)

    def test_one_bad_field_blocks_the_whole_save(self):
        got, bad = settings.validate({"threshold": 90, "order": ["bad"]})
        self.assertEqual(got, {})
        self.assertIn("order", bad)


class EndpointTests(_support.ServerCase):
    """/api/settings：读、写、校验、签名。"""

    def get(self, path):
        import json
        status, raw = self.request("GET", path, headers=self.signed("GET", path))
        return status, json.loads(raw)

    def test_defaults_roundtrip(self):
        status, body = self.get("/api/settings")
        self.assertEqual(status, 200)
        self.assertFalse(body["auto_switch"])
        self.assertEqual(body["threshold"], 95)
        self.assertFalse(body["manual_switch_gate"])
        self.assertEqual(body["order"], [])
        self.assertEqual(body["skip"], [])
        self.assertNotIn("busy_override", body)
        self.assertTrue(body["update_check"])
        self.assertEqual(body["feishu"], {"set": False, "tail": "", "signed": False})

    def test_post_saves_and_returns_settings(self):
        status, body = self.post("/api/settings",
                                 {"threshold": 90, "order": [US_KEY],
                                  "skip": [EU_KEY], "update_check": False})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["settings"]["threshold"], 90)
        self.assertEqual(body["settings"]["order"], [US_KEY])
        self.assertEqual(body["settings"]["skip"], [EU_KEY])
        self.assertFalse(body["settings"]["update_check"])
        status, body = self.get("/api/settings")
        self.assertEqual(body["threshold"], 90)

    def test_bad_threshold_is_400_and_nothing_saved(self):
        status, body = self.post("/api/settings", {"threshold": 5})
        self.assertEqual(status, 400)
        self.assertIn("threshold", body["msg"])
        _, body = self.get("/api/settings")
        self.assertEqual(body["threshold"], 95)

    def test_bad_order_is_400_and_names_it(self):
        status, body = self.post("/api/settings", {"order": ["not-a-key"]})
        self.assertEqual(status, 400)
        self.assertIn("order", body["msg"])
        _, body = self.get("/api/settings")
        self.assertEqual(body["order"], [])

    def test_one_bad_field_blocks_the_rest(self):
        status, _ = self.post("/api/settings", {"threshold": 90, "skip": [1, 2]})
        self.assertEqual(status, 400)
        _, body = self.get("/api/settings")
        self.assertEqual(body["threshold"], 95)

    def test_untouched_fields_stay(self):
        self.post("/api/settings", {"threshold": 90})
        self.post("/api/settings", {"update_check": False})
        _, body = self.get("/api/settings")
        self.assertEqual(body["threshold"], 90)
        self.assertFalse(body["update_check"])

    def test_old_page_sending_busy_override_gets_200(self):
        # 旧页面还会发这个字段：不认，也不报错，别的设置照存
        status, body = self.post("/api/settings",
                                 {"busy_override": True, "threshold": 90})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertNotIn("busy_override", body["settings"])
        self.assertEqual(body["settings"]["threshold"], 90)
        _, body = self.get("/api/settings")
        self.assertNotIn("busy_override", body)
        self.assertEqual(body["threshold"], 90)

    def test_empty_post_keeps_everything(self):
        status, body = self.post("/api/settings", {})
        self.assertEqual(status, 200)
        self.assertEqual(body["settings"]["threshold"], 95)

    def test_unsigned_request_is_refused(self):
        status, _ = self.request("GET", "/api/settings")
        self.assertEqual(status, 401)
        status, _ = self.request("POST", "/api/settings", b'{"threshold": 90}')
        self.assertEqual(status, 401)
        _, body = self.get("/api/settings")
        self.assertEqual(body["threshold"], 95)


class ManualGateSettingTests(unittest.TestCase):
    """manual_switch_gate：布尔、默认关；读的时候坏值回落，POST 时坏值整份不存。"""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.root, True)

    def write(self, data):
        with open(os.path.join(self.root, "settings.json"), "w", encoding="utf-8") as f:
            json.dump(data, f)

    def test_default_is_off(self):
        self.assertFalse(settings.defaults()["manual_switch_gate"])
        self.assertFalse(settings.load(self.root)["manual_switch_gate"])

    def test_true_is_kept_and_bad_values_fall_back(self):
        self.write({"manual_switch_gate": True})
        self.assertTrue(settings.load(self.root)["manual_switch_gate"])
        for bad in (1, 0, "true", "yes", None, [], {}):
            self.write({"manual_switch_gate": bad, "threshold": 90})
            cfg = settings.load(self.root)
            self.assertFalse(cfg["manual_switch_gate"], bad)
            self.assertEqual(cfg["threshold"], 90)      # 别的项不受影响

    def test_validate_accepts_bools_and_names_the_field(self):
        self.assertEqual(settings.validate({"manual_switch_gate": True}),
                         ({"manual_switch_gate": True}, ""))
        self.assertEqual(settings.validate({"manual_switch_gate": False}),
                         ({"manual_switch_gate": False}, ""))
        for bad in (1, 0, "true", None, []):
            got, err = settings.validate({"manual_switch_gate": bad})
            self.assertEqual(got, {}, bad)
            self.assertIn("manual_switch_gate", err)


class ManualGateEndpointTests(_support.ServerCase):
    """GET/POST /api/settings 带着 manual_switch_gate 走。"""

    def get(self, path):
        import json
        status, raw = self.request("GET", path, headers=self.signed("GET", path))
        return status, json.loads(raw)

    def test_default_off_saved_on_and_bad_value_rejected(self):
        _, body = self.get("/api/settings")
        self.assertFalse(body["manual_switch_gate"])
        status, body = self.post("/api/settings", {"manual_switch_gate": True})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertTrue(body["settings"]["manual_switch_gate"])
        _, body = self.get("/api/settings")
        self.assertTrue(body["manual_switch_gate"])
        status, body = self.post("/api/settings", {"manual_switch_gate": "yes"})
        self.assertEqual(status, 400)
        self.assertIn("manual_switch_gate", body["msg"])
        _, body = self.get("/api/settings")
        self.assertTrue(body["manual_switch_gate"])     # 坏值没把它改掉


class HiddenSettingTests(unittest.TestCase):
    """hidden：账号名列表（和备份目录同名），默认空；读的时候坏值回落，POST 时坏值整份不存。"""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.root, True)

    def write(self, data):
        with open(os.path.join(self.root, "settings.json"), "w", encoding="utf-8") as f:
            json.dump(data, f)

    def test_default_is_empty(self):
        self.assertEqual(settings.defaults()["hidden"], [])
        self.assertEqual(settings.load(self.root)["hidden"], [])

    def test_names_are_kept_and_bad_values_fall_back(self):
        self.write({"hidden": ["alice", "bob-2", "a.b_c"]})
        self.assertEqual(settings.load(self.root)["hidden"], ["alice", "bob-2", "a.b_c"])
        for bad in ("alice", 5, None, [1], [""], [".hidden"], ["a b"], ["a" * 41],
                    ["alice", None], {"alice": 1}):
            self.write({"hidden": bad, "threshold": 90})
            cfg = settings.load(self.root)
            self.assertEqual(cfg["hidden"], [], bad)
            self.assertEqual(cfg["threshold"], 90)      # 别的项不受影响

    def test_too_many_names_fall_back(self):
        self.write({"hidden": ["alice"] * 201})
        self.assertEqual(settings.load(self.root)["hidden"], [])
        self.write({"hidden": ["alice"] * 200})
        self.assertEqual(len(settings.load(self.root)["hidden"]), 200)

    def test_validate_accepts_names_and_names_the_field(self):
        self.assertEqual(settings.validate({"hidden": ["alice", "alice-2"]}),
                         ({"hidden": ["alice", "alice-2"]}, ""))
        self.assertEqual(settings.validate({"hidden": []}), ({"hidden": []}, ""))
        for bad in ("alice", 5, None, [1], [""], [".hidden"], ["a b"], ["a" * 41]):
            got, err = settings.validate({"hidden": bad})
            self.assertEqual(got, {}, bad)
            self.assertIn("hidden", err)

    def test_skip_and_hidden_are_separate(self):
        # 两个字段各管各的：改一个不动另一个
        self.write({"skip": [US_KEY], "hidden": ["alice"]})
        cfg = settings.load(self.root)
        self.assertEqual(cfg["skip"], [US_KEY])
        self.assertEqual(cfg["hidden"], ["alice"])
        got, err = settings.validate({"hidden": ["bob"]})
        self.assertEqual((got, err), ({"hidden": ["bob"]}, ""))
        self.assertEqual(settings.load(self.root)["skip"], [US_KEY])


class HiddenEndpointTests(_support.ServerCase):
    """GET/POST /api/settings 带着 hidden 走。"""

    def get(self, path):
        import json
        status, raw = self.request("GET", path, headers=self.signed("GET", path))
        return status, json.loads(raw)

    def test_default_saved_and_bad_value_rejected(self):
        _, body = self.get("/api/settings")
        self.assertEqual(body["hidden"], [])
        status, body = self.post("/api/settings", {"hidden": ["alice", "bob-2"]})
        self.assertEqual(status, 200)
        self.assertEqual(body["settings"]["hidden"], ["alice", "bob-2"])
        _, body = self.get("/api/settings")
        self.assertEqual(body["hidden"], ["alice", "bob-2"])
        status, body = self.post("/api/settings", {"hidden": ["alice", "bad name!"]})
        self.assertEqual(status, 400)
        self.assertIn("hidden", body["msg"])
        _, body = self.get("/api/settings")
        self.assertEqual(body["hidden"], ["alice", "bob-2"])     # 坏值没把它改掉


class LanguageTests(_support.ServerCase):
    """language / ui_lang：页面语言选择、后台回复语言。"""

    def get(self, path):
        import json
        status, raw = self.request("GET", path, headers=self.signed("GET", path))
        return status, json.loads(raw)

    def test_defaults_and_bad_values(self):
        status, body = self.get("/api/settings")
        self.assertEqual(status, 200)
        self.assertEqual(body["language"], "auto")
        self.assertEqual(body["ui_lang"], "zh")
        status, body = self.post("/api/settings", {"language": "fr"})
        self.assertEqual(status, 400)
        self.assertIn("language", body["msg"])
        status, body = self.post("/api/settings", {"ui_lang": "fr"})
        self.assertEqual(status, 400)
        self.assertIn("ui_lang", body["msg"])
        status, body = self.post("/api/settings", {"language": "en"})
        self.assertEqual(status, 200)
        self.assertEqual(body["settings"]["language"], "en")
        self.assertEqual(body["settings"]["ui_lang"], "zh")     # 别的字段不受影响

    def test_ui_lang_switches_backend_replies_to_english(self):
        status, body = self.post("/api/settings", {"ui_lang": "en"})
        self.assertEqual(status, 200)
        status, body = self.post("/api/settings", {"threshold": 5})
        self.assertEqual(status, 400)
        self.assertEqual(body["msg"], "threshold must be an integer between 10 and 99")
        status, body = self.post("/api/auto-switch", {"enabled": "yes"})
        self.assertEqual(status, 400)
        self.assertEqual(body["msg"], "enabled must be true or false")
        status, body = self.post("/api/use-slot", {"name": "bad name!", "arn": "bad"})
        self.assertEqual(status, 400)
        self.assertEqual(body["msg"], "Invalid account name")

    def test_default_replies_stay_chinese(self):
        status, body = self.post("/api/settings", {"threshold": 5})
        self.assertEqual(status, 400)
        self.assertEqual(body["msg"], "threshold 要是 10 到 99 的整数")
        status, body = self.post("/api/use-slot", {"name": "bad name!", "arn": "bad"})
        self.assertEqual(status, 400)
        self.assertEqual(body["msg"], "账号名不合法")


if __name__ == "__main__":
    unittest.main()
