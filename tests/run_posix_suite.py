"""并行的 POSIX（macOS / Linux）测试套件：默认跑全部非 Windows 用例。

与 run_windows_suite.py 同一套隔离策略：每个测试模块独立进程、独立临时 HOME，
互不串全局状态；超时整树杀掉作兜底。Windows 专属模块（test_os_windows*、
test_windows_*）由 windows-test workflow 负责，这里不跑。

Usage: python tests/run_posix_suite.py [--timeout SECONDS] [--workers N] [module ...]
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
import subprocess
import sys
import tempfile
import time

CHILD_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_run_one_module.py")


def default_modules(tests_dir):
    out = []
    for f in sorted(os.listdir(tests_dir)):
        if not f.endswith(".py") or not f.startswith("test_"):
            continue
        if f.startswith("test_os_windows") or f.startswith("test_windows_"):
            continue
        out.append(f[:-3])
    return out


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser()
    parser.add_argument("--timeout", type=int, default=240)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--log-dir", default=None,
                        help="把每个模块的完整日志拷到这里（CI 上传 artifact 用）")
    parser.add_argument("modules", nargs="*")
    args = parser.parse_args()

    tests_dir = os.path.dirname(os.path.abspath(__file__))
    if args.modules:
        modules = sorted(m.replace(".py", "").split(".")[-1] for m in args.modules)
    else:
        modules = default_modules(tests_dir)

    log_dir = None
    if args.log_dir:
        log_dir = os.path.abspath(args.log_dir)
        os.makedirs(log_dir, exist_ok=True)

    def run_one(pair):
        mod, base_tmp = pair
        home = os.path.join(base_tmp, mod)
        os.makedirs(home, exist_ok=True)
        repo_root = os.path.dirname(tests_dir)          # poolsvc / loopprobe 在仓库根
        env = dict(os.environ)
        env["HOME"] = home
        env["PYTHONPATH"] = os.pathsep.join(
            [tests_dir, repo_root] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
        env["PYTHONDONTWRITEBYTECODE"] = "1"

        log_path = os.path.join(base_tmp, mod + ".log")
        t0 = time.time()
        with open(log_path, "w", encoding="utf-8") as lf:
            proc = subprocess.Popen(
                [sys.executable, "-s", "-B", "-u", CHILD_SCRIPT, mod],
                cwd=tests_dir, env=env, stdout=lf, stderr=subprocess.STDOUT,
            )
            try:
                rc = proc.wait(timeout=args.timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=5)
                except Exception:
                    pass
                rc = "TIMEOUT"
        text = open(log_path, encoding="utf-8", errors="replace").read()
        if log_dir is not None:
            try:
                import shutil as _sh
                _sh.copyfile(log_path, os.path.join(log_dir, mod + ".log"))
            except OSError:
                pass
        return mod, rc, round(time.time() - t0, 1), text

    def brief(text):
        """从模块日志里抠出 FAIL/ERROR 和断言信息，塞进 GitHub 注解。"""
        picks = []
        for line in text.splitlines():
            s = line.strip()
            if not s:
                continue
            if s.startswith(("FAIL:", "ERROR:")) or "AssertionError" in s \
                    or s.startswith("Traceback") or s.startswith("subprocess."):
                picks.append(s[:200])
            if len(picks) >= 8:
                break
        return " | ".join(picks) or text[-300:]

    results = []
    with tempfile.TemporaryDirectory(prefix="shiftkey-posix-ci-") as base_tmp:
        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            futs = [pool.submit(run_one, (m, base_tmp)) for m in modules]
            for fut in as_completed(futs):
                mod, rc, dt, text = fut.result()
                if rc == 0:
                    tail = [l for l in text.splitlines() if l.startswith("Ran ")]
                    print(f"[PASS] {mod} ({dt:.1f}s) {tail[-1] if tail else ''}", flush=True)
                else:
                    results.append((mod, rc, dt, text))
                    print(f"[FAIL] {mod} rc={rc} ({dt:.1f}s)\n{text[-2000:]}", flush=True)
                    # GitHub 注解：不拉日志也能从 check-run API 看到哪个模块、挂在哪
                    print(f"::error title=posix-test:{mod}::exit={rc} {brief(text)[:600]}",
                          flush=True)

    failures = [m for m, _, _, _ in results]

    print(f"\nSummary: {len(modules) - len(failures)}/{len(modules)} modules passed.")
    if failures:
        print("Failed modules:", ", ".join(failures))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
