"""模型网关的 MCP 服务（stdio，P1 只读三件套）。

在 Kiro Crew（或任何 MCP 客户端）里把它注册成 MCP server：
    python backend/bridge_mcp.py
协议走 stdin/stdout 的 JSON-RPC 2.0（MCP 2024-11-05 规范的最小子集）：
initialize / ping / tools/list / tools/call，notifications 一律忽略。

工具（P1 只读，绝不返回凭据）：
  bridge_status        汇总：各厂商账号数、状态分布、最近事件
  bridge_list_accounts 账号表：厂商/标签/状态/额度读数/签到（无凭据）
  bridge_checkin       协助签到：dry_run=true 说明步骤；默认对指定账号跑一次

日志只进 stderr，stdout 只出协议帧；令牌和凭据永远不进任何一边。
"""
import json
import sys

import bridge_vendors
import i18n

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "shiftkey-bridge"
SERVER_VERSION = "1.11.3"


def _tool_status(_args, root=None):
    import bridge_accounts as store

    accounts = store.list_accounts(root=root)
    by_vendor = {}
    by_status = {}
    for a in accounts:
        by_vendor[a["vendor"]] = by_vendor.get(a["vendor"], 0) + 1
        by_status[a["status"]] = by_status.get(a["status"], 0) + 1
    events = store.recent_events(10, root=root)
    lines = [i18n.t("bridge.status_head",
                    total=len(accounts),
                    vendors=", ".join("%s×%d" % (v, n) for v, n in sorted(by_vendor.items())) or "-")]
    lines.append(i18n.t("bridge.status_states",
                        states=", ".join("%s=%d" % (s, n) for s, n in sorted(by_status.items())) or "-"))
    for e in events[:6]:
        mark = "ok" if e["ok"] else "fail"
        lines.append("- [%s] %s: %s" % (mark, e["kind"], e["detail"]))
    return {"ok": True, "text": "\n".join(lines)}


def _tool_list_accounts(_args, root=None):
    import bridge_accounts as store
    import bridge_vendors as vendors

    accounts = store.list_accounts(root=root)
    if not accounts:
        return {"ok": True, "text": bridge_vendors.why_text("list_empty")}
    lines = []
    for a in accounts:
        quota = a.get("quota") or {}
        credits = ""
        if quota:
            credits = " %s/%s" % (quota.get("used", "?"), quota.get("total", "?"))
            if a.get("quota_stale"):
                credits += " (stale)"
        checkin = (a.get("checkin") or {})
        day = checkin.get("date", "-")
        check = "checkin %s %s" % (day, "ok" if checkin.get("ok") else "todo")
        lines.append("- %s/%s [%s]%s | %s" % (
            a["vendor"], a["label"], a["status"], credits, check))
    return {"ok": True, "text": "\n".join(lines)}


def _tool_checkin(args, root=None):
    """协助签到：dry_run 或适配器未接入时给出人能照做的步骤，不瞎发请求。"""
    import bridge_accounts as store

    aid = str(args.get("id", ""))
    dry = bool(args.get("dry_run", False))
    accs = {a["id"]: a for a in store.list_accounts(root=root)}
    acc = accs.get(aid)
    if not acc:
        return {"ok": False, "text": bridge_vendors.why_text("no_account")}
    if dry:
        return {"ok": True, "text": i18n.t(
            "bridge.checkin_dry", vendor=acc["vendor"], label=acc["label"])}
    result = bridge_vendors.run_for_account(aid, "checkin", root=root)
    if result.get("why") in ("not_configured",):
        return {"ok": False, "text": i18n.t(
            "bridge.checkin_dry", vendor=acc["vendor"], label=acc["label"])}
    text = (bridge_vendors.why_text("checkin_done_ok") if result.get("ok")
            else bridge_vendors.why_text("checkin_done_fail").format(
                why=bridge_vendors.why_text(result.get("why", "broken"))))
    if result.get("already"):
        text = bridge_vendors.why_text("checkin_already")
    return {"ok": bool(result.get("ok")), "text": text}


TOOLS = [
    {
        "name": "bridge_status",
        "description": "ShiftKey model bridge summary: account counts by vendor and status, recent events.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "runner": _tool_status,
    },
    {
        "name": "bridge_list_accounts",
        "description": "List model-bridge accounts (vendor, label, status, quota readings, check-in state). Never returns credentials.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "runner": _tool_list_accounts,
    },
    {
        "name": "bridge_checkin",
        "description": "Run (or explain with dry_run=true) the daily check-in for one account by id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "account id from bridge_list_accounts"},
                "dry_run": {"type": "boolean", "description": "explain steps instead of running"},
            },
            "required": ["id"],
            "additionalProperties": False,
        },
        "runner": _tool_checkin,
    },
]

_TOOLS_BY_NAME = {t["name"]: t for t in TOOLS}


def _schema_tools():
    out = []
    for t in TOOLS:
        out.append({k: v for k, v in t.items() if k != "runner"})
    return out


def handle(req, root=None):
    """处理一帧 JSON-RPC 请求，返回响应 dict（notification 返回 None）。"""
    method = req.get("method", "")
    rid = req.get("id")
    if rid is None:              # notification：不回帧
        return None
    try:
        if method == "initialize":
            return {"jsonrpc": "2.0", "id": rid, "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            }}
        if method == "ping":
            return {"jsonrpc": "2.0", "id": rid, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": rid, "result": {"tools": _schema_tools()}}
        if method == "tools/call":
            params = req.get("params") or {}
            tool = _TOOLS_BY_NAME.get(params.get("name", ""))
            if not tool:
                return _rpc_error(rid, -32602, "unknown tool")
            try:
                result = tool["runner"](params.get("arguments") or {}, root=root)
            except Exception as exc:  # noqa: BLE001 工具内部错误 → 工具结果，不炸进程
                print("bridge_mcp tool error: %r" % (exc,), file=sys.stderr)
                result = {"ok": False, "text": "tool error"}
            return {"jsonrpc": "2.0", "id": rid, "result": {
                "content": [{"type": "text", "text": result.get("text", "")}],
                "isError": not result.get("ok", False),
            }}
        return _rpc_error(rid, -32601, "method not found: %s" % method)
    except Exception as exc:  # noqa: BLE001
        print("bridge_mcp handle error: %r" % (exc,), file=sys.stderr)
        return _rpc_error(rid if rid is not None else 0, -32603, "internal error")


def _rpc_error(rid, code, message):
    return {"jsonrpc": "2.0", "id": rid,
            "error": {"code": code, "message": message}}


def serve(stdin=None, stdout=None, root=None):
    """主循环：逐行读请求、逐帧写响应。EOF 或致命错误退出。"""
    fin = stdin or sys.stdin
    fout = stdout or sys.stdout
    for line in fin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            frame = _rpc_error(0, -32700, "parse error")
        else:
            frame = handle(req, root=root)
        if frame is None:
            continue
        fout.write(json.dumps(frame, ensure_ascii=False) + "\n")
        fout.flush()


if __name__ == "__main__":
    serve()
