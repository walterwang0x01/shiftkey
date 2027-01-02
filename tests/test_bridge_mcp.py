"""bridge_mcp 协议测试：initialize / tools/list / tools/call / 错误码 / 帧循环。"""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from unittest import mock

import _support  # noqa: F401  整进程防护
import bridge_accounts
import bridge_mcp


def frame(**kw):
    return json.dumps(kw, ensure_ascii=False)


class McpProtocolTests(unittest.TestCase):
    def test_initialize_and_ping(self):
        resp = bridge_mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(resp["result"]["protocolVersion"], "2024-11-05")
        self.assertEqual(resp["result"]["serverInfo"]["name"], "shiftkey-bridge")
        resp = bridge_mcp.handle({"jsonrpc": "2.0", "id": 2, "method": "ping"})
        self.assertEqual(resp["result"], {})

    def test_notifications_return_none(self):
        self.assertIsNone(bridge_mcp.handle(
            {"jsonrpc": "2.0", "method": "notifications/initialized"}))

    def test_unknown_method_is_32601(self):
        resp = bridge_mcp.handle({"jsonrpc": "2.0", "id": 3, "method": "nope"})
        self.assertEqual(resp["error"]["code"], -32601)

    def test_tools_list_has_three_readonly_tools(self):
        resp = bridge_mcp.handle({"jsonrpc": "2.0", "id": 4, "method": "tools/list"})
        names = [t["name"] for t in resp["result"]["tools"]]
        self.assertEqual(names, ["bridge_status", "bridge_list_accounts", "bridge_checkin"])
        for t in resp["result"]["tools"]:
            self.assertIn("inputSchema", t)
            self.assertNotIn("runner", t)

    def test_unknown_tool_is_32602(self):
        resp = bridge_mcp.handle({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                                  "params": {"name": "nope", "arguments": {}}})
        self.assertEqual(resp["error"]["code"], -32602)

    def test_tool_error_inside_does_not_crash(self):
        def boom(_args, root=None):
            raise RuntimeError("x")
        with mock.patch.dict(bridge_mcp._TOOLS_BY_NAME,
                             {"bridge_status": dict(bridge_mcp._TOOLS_BY_NAME["bridge_status"],
                                                    runner=boom)}):
            resp = bridge_mcp.handle({"jsonrpc": "2.0", "id": 6, "method": "tools/call",
                                      "params": {"name": "bridge_status", "arguments": {}}})
        self.assertTrue(resp["result"]["isError"])
        self.assertEqual(resp["result"]["content"][0]["type"], "text")


class McpToolContentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="bridge-mcp-test-")
        self.root = os.path.join(self.tmp, "bridge")
        bridge_accounts.reset_cache()
        self.addCleanup(bridge_accounts.reset_cache)
        bridge_accounts.add_account("workbuddy", "wb", identity="u1",
                                    credential={"accessToken": "AT"}, root=self.root)
        bridge_accounts.set_status(
            [a["id"] for a in bridge_accounts.list_accounts(root=self.root)][0],
            "ready", root=self.root)

    def _call(self, name, args):
        return bridge_mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                  "params": {"name": name, "arguments": args}},
                                 root=self.root)

    def test_status_counts_and_never_leaks_credentials(self):
        resp = self._call("bridge_status", {})
        text = resp["result"]["content"][0]["text"]
        self.assertFalse(resp["result"]["isError"])
        self.assertIn("workbuddy", text)
        self.assertNotIn("AT", text)

    def test_list_accounts_shows_row_without_token(self):
        resp = self._call("bridge_list_accounts", {})
        text = resp["result"]["content"][0]["text"]
        self.assertIn("wb", text)
        self.assertIn("ready", text)
        self.assertNotIn("AT", text)

    def test_checkin_dry_run_explains_steps(self):
        aid = bridge_accounts.list_accounts(root=self.root)[0]["id"]
        resp = self._call("bridge_checkin", {"id": aid, "dry_run": True})
        self.assertFalse(resp["result"]["isError"])
        self.assertIn("wb", resp["result"]["content"][0]["text"])

    def test_checkin_real_call_returns_vendor_text_when_not_configured(self):
        aid = bridge_accounts.list_accounts(root=self.root)[0]["id"]
        resp = self._call("bridge_checkin", {"id": aid})
        self.assertTrue(resp["result"]["isError"])   # 未接入端点 → 提示步骤而不是假装成功
        self.assertIn("wb", resp["result"]["content"][0]["text"])

    def test_checkin_unknown_id_is_error(self):
        resp = self._call("bridge_checkin", {"id": "ghost", "dry_run": True})
        self.assertTrue(resp["result"]["isError"])


class McpServeLoopTests(unittest.TestCase):
    def test_serve_reads_frames_and_writes_responses(self):
        inp = io.StringIO("\n".join([
            frame(jsonrpc="2.0", id=1, method="initialize"),
            frame(jsonrpc="2.0", method="notifications/initialized"),
            "not json",
            frame(jsonrpc="2.0", id=2, method="tools/list"),
        ]) + "\n")
        out = io.StringIO()
        bridge_mcp.serve(stdin=inp, stdout=out)
        lines = [json.loads(l) for l in out.getvalue().splitlines()]
        self.assertEqual(len(lines), 3)            # notification 和坏帧都不回帧…
        self.assertEqual(lines[0]["result"]["serverInfo"]["name"], "shiftkey-bridge")
        self.assertEqual(lines[1]["error"]["code"], -32700)   # 坏帧回 parse error
        self.assertEqual(len(lines[2]["result"]["tools"]), 3)


if __name__ == "__main__":
    unittest.main()
