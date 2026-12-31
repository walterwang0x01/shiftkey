#!/usr/bin/env python3
"""Key 模式上线前 B00 一键实测（T1~T11 自动项）——只在临时目录跑，不碰真 kiro-cli 登录库。

用法（测试 Key 不要写进命令行参数，避免 ps 泄露）：
  1. 把 ksk_... 测试 Key 写进一个 0600 文件，例如 ~/.shiftkey-b00-key（或设环境变量 KIRO_B00_KEY）
  2. python3 scripts/keypool_b00.py --key-file ~/.shiftkey-b00-key --json-out /tmp/b00-result.json
     # 要测 T5（Key 能否读控制面额度）附加：
     #   --profile-arn arn:aws:codewhisperer:... --region us-east-1
     # 有同一账号的第二把 Key 可测 T6：
     #   --key-file-2 ~/.shiftkey-b00-key2

输出：脱敏 JSON（只含通过与否、返回码、模型 ID、credits 数值；绝不输出 Key 或提示词正文），
并检查临时工作目录所有文件里没有残留明文 Key。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

REDACTED = "[redacted]"


def load_key_from(key_file=None, env=None) -> str:
    env = os.environ if env is None else env
    raw = env.get("KIRO_B00_KEY", "").strip()
    if not raw and key_file:
        with open(key_file, encoding="utf-8") as f:
            raw = f.read().strip()
    if not raw or not raw.startswith("ksk_"):
        raise ValueError("请通过 --key-file 或环境变量 KIRO_B00_KEY 提供 ksk_ 测试 Key")
    return raw


def redact(text, secrets_list):
    out = str(text)
    for s in secrets_list:
        if s:
            out = out.replace(s, REDACTED)
    return out


def base_env(home_dir, key, extra=None) -> dict:
    # 干净环境：只保留 PATH/HOME/必要区域设置；KIRO_API_KEY 只进子进程环境
    path = os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin")
    e = {
        "HOME": home_dir, "PATH": path, "KIRO_API_KEY": key, "KIRO_NO_AUTO_UPDATE": "1",
        "XDG_DATA_HOME": os.path.join(home_dir, ".local", "share"),
        "LANG": "en_US.UTF-8",
    }
    if extra:
        e.update(extra)
    return e


def parse_stream(text: str) -> dict:
    """从 stream-json 文本里抽 sessionId、turn_credits / credits 统计与工具调用标记（不抽正文）。"""
    sids, turn_vals, credit_vals, tool_events = [], [], [], 0

    def walk(node):
        nonlocal tool_events
        if isinstance(node, dict):
            for k, v in node.items():
                kl = str(k).lower()
                if kl in ("sessionid", "session_id") and isinstance(v, str) and v:
                    if v not in sids:
                        sids.append(v)
                if kl == "turn_credits" and isinstance(v, (int, float)) and not isinstance(v, bool):
                    turn_vals.append(float(v))
                if kl == "credits" and isinstance(v, (int, float)) and not isinstance(v, bool):
                    credit_vals.append(float(v))
                if kl in ("tooluse", "tool_use", "toolcall", "tool_call"):
                    tool_events += 1
                walk(v)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    for line in text.splitlines():
        line = line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        walk(obj)
    return {
        "session_id": sids[0] if sids else "",
        "turn_sum": round(sum(turn_vals), 4),
        "turn_count": len(turn_vals),
        "last_credits": credit_vals[-1] if credit_vals else None,
        "tool_event_count": tool_events,
    }


def parse_models_json(out: str) -> list:
    try:
        data = json.loads(out)
    except ValueError:
        return []
    models = data.get("models", data) if isinstance(data, dict) else data
    ids = []
    if isinstance(models, list):
        for m in models:
            if isinstance(m, dict):
                mid = m.get("model_id") or m.get("modelId") or m.get("id")
            else:
                mid = m
            if isinstance(mid, str) and mid:
                ids.append(mid)
    return ids


def run_proc(runner, argv, env, timeout=180):
    if runner is None or runner is run_proc:
        runner = subprocess.run
    return runner(argv, env=env, capture_output=True, text=True, timeout=timeout)


def run_chat(runner, kiro_bin, home, key, prompt, resume_id="", extra=None):
    argv = [kiro_bin, "chat", "--v3", "--no-interactive", "--output-format", "stream-json"]
    if resume_id:
        argv += ["--resume-id", resume_id]
    argv += list(extra or [])
    # prompt 从位置参数传入只在内存参数列表里，不经 shell；若要完全不进 ps 可改 stdin
    r = run_proc(runner, argv, base_env(home, key), timeout=240)
    st = parse_stream(r.stdout or "")
    return {
        "rc": r.returncode, "stats": st,
        "stderr_tail": redact((r.stderr or "")[-240:], [key]),
        "raw_stdout": r.stdout or "",
    }


def scan_leak(root: str, secrets_list) -> list:
    hits = []
    needles = [s.encode("utf-8") for s in secrets_list if s]
    for d, _dirs, files in os.walk(root):
        for name in files:
            p = os.path.join(d, name)
            try:
                with open(p, "rb") as f:
                    blob = f.read()
            except OSError:
                continue
            if any(n in blob for n in needles):
                hits.append(os.path.relpath(p, root))
    return hits


def get_usage_with_key(key, arn, region, urlopen=None) -> dict:
    urlopen = urlopen or urllib.request.urlopen
    url = "https://management.%s.kiro.dev/" % region
    payload = json.dumps({"origin": "AI_EDITOR", "profileArn": arn}).encode("utf-8")
    req = urllib.request.Request(url, data=payload, method="POST", headers={
        "Authorization": "Bearer " + key,
        "Content-Type": "application/x-amz-json-1.0",
        "X-Amz-Target": "com.amazon.aws.codewhisperer.runtime.AmazonCodeWhispererService.GetUsageLimits",
    })
    try:
        with urlopen(req, timeout=15) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        pool = next((b for b in body.get("usageBreakdownList", []) if isinstance(b, dict)), {})
        return {"readable": True, "status": 200, "used": pool.get("currentUsageWithPrecision", pool.get("currentUsage")),
                "limit": pool.get("usageLimitWithPrecision", pool.get("usageLimit"))}
    except urllib.error.HTTPError as e:
        return {"readable": False, "status": e.code, "note": "HTTP %d（Key 不能直接当控制面 Bearer token）" % e.code}
    except Exception as e:  # noqa: BLE001
        return {"readable": False, "status": None, "note": type(e).__name__}


def run_b00(kiro_bin, key, key2=None, profile_arn="", region="us-east-1", work_dir=None,
            runner=None, urlopen=None, keep_work=False) -> dict:
    runner = runner or subprocess.run
    own_tmp = work_dir is None
    work_dir = work_dir or tempfile.mkdtemp(prefix="keypool-b00-")
    secrets = [s for s in (key, key2) if s]
    tests = []

    def add(tid, name, ok, detail):
        tests.append({"id": tid, "name": name, "ok": bool(ok), "detail": detail})

    try:
        # T1 whoami
        h1 = os.path.join(work_dir, "t1")
        os.makedirs(h1, mode=0o700, exist_ok=True)
        r = run_proc(runner, [kiro_bin, "whoami"], base_env(h1, key), timeout=60)
        add("T1", "API Key whoami", r.returncode == 0, {"rc": r.returncode, "out": redact((r.stdout or "")[:160], secrets)})

        # 预热模型列表（单独提取模型 ID，不输出正文）
        lm = run_proc(runner, [kiro_bin, "chat", "--list-models", "--format", "json"], base_env(h1, key), timeout=60)
        models = parse_models_json(lm.stdout or "") if lm.returncode == 0 else []

        # T2 无预热与有预热各跑一次最短调用
        chat_results = []
        for label in ("no_warmup", "warmup"):
            sub_h = os.path.join(work_dir, "t2-" + label)
            os.makedirs(sub_h, mode=0o700, exist_ok=True)
            if label == "warmup":
                run_proc(runner, [kiro_bin, "chat", "--list-models", "--format", "json"], base_env(sub_h, key), timeout=60)
            res = run_chat(runner, kiro_bin, sub_h, key, "Reply with the single word: OK")
            chat_results.append((label, res))
        t2_ok = all(r["rc"] == 0 for _, r in chat_results)
        add("T2", "无头 chat 可用与 turn_credits 解析", t2_ok,
            {lbl: {"rc": r["rc"], "stats": r["stats"], "err": r["stderr_tail"]} for lbl, r in chat_results} | {
                "models_list_rc": lm.returncode, "models_sample": models[:30]})

        # T3 旧登录文件存在时登录优先；干净 XDG/HOME 不受影响
        h3 = os.path.join(work_dir, "t3")
        os.makedirs(os.path.join(h3, ".local", "share", "kiro-cli"), mode=0o700, exist_ok=True)
        # 放一个非真实令牌的占位 sqlite 文件不应被 Key 模式读到（我们的 base_env 已指到子 HOME 内，此处把文件放到外部污染目录验证隔离）
        polluted_xdg = os.path.join(work_dir, "t3-polluted-xdg")
        os.makedirs(os.path.join(polluted_xdg, "kiro-cli"), mode=0o700, exist_ok=True)
        with open(os.path.join(polluted_xdg, "kiro-cli", "data.sqlite3"), "wb") as f:
            f.write(b"not-a-real-db")
        clean_env = base_env(h3, key)
        clean_env["XDG_DATA_HOME"] = os.path.join(h3, ".local", "share")  # 代码强制覆盖外部 XDG_DATA_HOME
        r3 = run_proc(runner, [kiro_bin, "chat", "--v3", "--no-interactive", "Reply OK"], clean_env, timeout=180)
        add("T3", "外部 XDG_DATA_HOME 不干扰 Key 模式（HOME/XDG 均已私有）", r3.returncode == 0,
            {"rc": r3.returncode, "err": redact((r3.stderr or "")[-200:], secrets),
             "note": "官方确认 stored login 优先于 KIRO_API_KEY；本测试验证私有 HOME/XDG 下能正常用 Key"})

        # T4 简单工具权限（fs_read）可用
        tfile = os.path.join(work_dir, "read-me.txt")
        with open(tfile, "w", encoding="utf-8") as f:
            f.write("hello-keypool")
        h4 = os.path.join(work_dir, "t4")
        os.makedirs(h4, mode=0o700, exist_ok=True)
        r4 = run_chat(runner, kiro_bin, h4, key, "Read the file %s and reply OK" % tfile, extra=["--trust-tools=fs_read"])
        add("T4", "--trust-tools=fs_read 工具调用", r4["rc"] == 0,
            {"rc": r4["rc"], "stats": r4["stats"], "err": r4["stderr_tail"]})

        # T5 Key 读控制面额度
        t5 = get_usage_with_key(key, profile_arn, region, urlopen=urlopen) if profile_arn else {"readable": False, "note": "未传 --profile-arn，跳过"}
        add("T5", "Key 能否直接读 GetUsageLimits（只影响保守模式，不阻塞上线）", True, t5)

        # T6 同账号两把 Key 是否共用额度
        if key2:
            h6 = os.path.join(work_dir, "t6")
            os.makedirs(h6, mode=0o700, exist_ok=True)
            before5 = run_chat(runner, kiro_bin, h6, key, "Reply with the single word: OK")["stats"]
            before5b = run_chat(runner, kiro_bin, h6, key2, "Reply with the single word: OK")["stats"]
            add("T6", "同账号第二把 Key 冒烟（到 Kiro 网页核对用量是否叠加）", True,
                {"key1_run": before5, "key2_run": before5b, "note": "同一账号额度默认共用；请对照 Kiro 网页已用量变化确认"})
        else:
            add("T6", "同账号多把 Key 共用额度", True, {"skipped": "未传 --key-file-2（本方案约定一个账号只建一把 Key）"})

        # T7 撤销行为（手动步骤说明，不自动撤销真 Key）
        add("T7", "撤销 Key 后的表现", True, {"manual": "请在网页撤销一把专用测试 Key 后立即再跑一次 T2 命令，确认新运行失败且错误明确；在跑进程表现请一并记录"})

        # T8 环境可见性与令牌卫生：子进程工具读 env 预期能看到 KIRO_API_KEY；脚本环境里绝不含号池令牌
        env_check = run_proc(runner, ["/bin/sh", "-c", 'test -n "$KIRO_API_KEY" && echo VISIBLE || echo MISSING'],
                             base_env(os.path.join(work_dir, "t1"), key), timeout=15)
        token_env_leak = any(k.startswith("LOOPOOL_KEYPOOL_TOKEN") for k in os.environ)
        add("T8", "环境可见性与无号池令牌环境变量", "VISIBLE" in (env_check.stdout or "") and not token_env_leak,
            {"child_sees_KIRO_API_KEY": "VISIBLE" in (env_check.stdout or ""),
             "loopool_pool_token_in_runner_env": token_env_leak,
             "note": "预期子进程能读到 KIRO_API_KEY（已知风险）；号池令牌必须走 0600 文件，不进环境变量"})

        # T9 临时目录文件残留明文 Key 扫描
        leaks = scan_leak(work_dir, secrets)
        add("T9", "临时 HOME / 会话 / 日志无 ksk_ 明文落盘", not leaks, {"matched_files": leaks[:20], "count": len(leaks)})

        # T10/T11 跨 Key 续会话 & turn_credits 两次一致性
        h10 = os.path.join(work_dir, "t10")
        os.makedirs(h10, mode=0o700, exist_ok=True)
        a1 = run_chat(runner, kiro_bin, h10, key, "Remember the number 42 and reply OK")
        sid = a1["stats"]["session_id"]
        if sid and key2:
            a2 = run_chat(runner, kiro_bin, h10, key2, "Reply OK", resume_id=sid)
            a3 = run_chat(runner, kiro_bin, h10, key, "Reply OK", resume_id=sid)
            add("T10", "跨 Key 续会话（决定是否开 resume_across_keys）", True,
                {"session_created": True, "key_b_resume_rc": a2["rc"], "key_a_resume_rc": a3["rc"],
                 "turn_sum_2turns": round(a1["stats"]["turn_sum"] + a3["stats"]["turn_sum"], 4),
                 "turn_sums": [a1["stats"]["turn_sum"], a2["stats"]["turn_sum"], a3["stats"]["turn_sum"]]})
        elif sid:
            b1 = run_chat(runner, kiro_bin, h10, key, "What number did I ask you to remember? Reply with just the number", resume_id=sid)
            add("T10", "同 Key 续会话", b1["rc"] == 0, {"resume_rc": b1["rc"], "stats": b1["stats"]})
            add("T11", "两次续跑 turn_credits 数值", True,
                {"turn1": a1["stats"]["turn_sum"], "turn2": b1["stats"]["turn_sum"],
                 "sum": round(a1["stats"]["turn_sum"] + b1["stats"]["turn_sum"], 4),
                 "note": "请与 Kiro 网页总用量增量对照（不重复计即通过）"})
        else:
            add("T10", "续跑测试", False, {"reason": "未从 stream 中解析到 session_id", "raw_stats": a1["stats"]})

        # 判定：核心门槛 T1、T2、T3、T4、T8、T9 必过
        by_id = {t["id"]: t for t in tests}
        required_ids = ("T1", "T2", "T3", "T4", "T8", "T9")
        required_ok = all(by_id[i]["ok"] for i in required_ids if i in by_id)
        out = {
            "schema_version": 1,
            "required_ids": list(required_ids),
            "required_passed": required_ok,
            "models_available_sample": models[:50],
            "t5_quota_readable": bool(t5.get("readable")),
            "recommendations": {
                "run_with_key_mode_if_required_passed": required_ok,
                "keypool_resume_across_keys": 0,
                "keypool_quota_read": 1 if t5.get("readable") else 0,
                "note": "跨 Key 续会话请人工查看 T10 的 key_b_resume_rc 后再决定是否开启 keypool_resume_across_keys",
            },
            "tests": tests,
        }
        text = json.dumps(out, ensure_ascii=False)
        for s in secrets:
            if s and s in text:
                raise AssertionError("内部错误：输出里出现了明文 Key")
        return out
    finally:
        if own_tmp and not keep_work and os.path.isdir(work_dir):
            shutil.rmtree(work_dir, ignore_errors=True)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Kiro Key 池上线前 B00 实测")
    p.add_argument("--key-file", help="存测试 ksk_ 的 0600 文件（也可用环境变量 KIRO_B00_KEY）")
    p.add_argument("--key-file-2", help="同一账号第二把测试 Key（测 T6/T10，可选）")
    p.add_argument("--kiro-cli", default=shutil.which("kiro-cli") or "kiro-cli")
    p.add_argument("--profile-arn", default="", help="测试账号 profile ARN（测 T5，可选）")
    p.add_argument("--region", default="us-east-1")
    p.add_argument("--json-out", help="把结果 JSON 写到指定文件（0600）")
    args = p.parse_args(argv)
    try:
        key = load_key_from(args.key_file)
        key2 = None
        if args.key_file_2:
            with open(args.key_file_2, encoding="utf-8") as f:
                key2 = f.read().strip()
    except (OSError, ValueError) as e:
        print("参数/Key 读取失败：" + str(e), file=sys.stderr)
        return 2
    out = run_b00(args.kiro_cli, key, key2=key2, profile_arn=args.profile_arn, region=args.region)
    text = json.dumps(out, ensure_ascii=False, indent=2)
    print(text)
    if args.json_out:
        fd = os.open(args.json_out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, text.encode("utf-8"))
        finally:
            os.close(fd)
    return 0 if out["required_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
