"""Parallel, isolated per-module runner for the non-pool Windows test suite.

Each test module runs in its own Python process with its own temporary HOME so
modules cannot leak global state into each other. Uses ``os._exit`` after unittest
finishes so lingering test worker threads cannot hang interpreter shutdown, logs to
per-module files (no shared pipe draining), and applies a hard per-module timeout
with process-tree cleanup as a backstop.

Usage: python tests/run_windows_suite.py [--timeout SECONDS] [--workers N] [module ...]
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


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser()
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("modules", nargs="*")
    args = parser.parse_args()

    tests_dir = os.path.dirname(os.path.abspath(__file__))
    if args.modules:
        modules = sorted(m.replace(".py", "").split(".")[-1] for m in args.modules)
    else:
        # Windows-specific suites only: OS module unit tests plus the cross-module
        # Windows support and regression suites. Linux/macOS OS modules, POSIX 0600
        # pool server tests, and Linux bash install-script tests run on their own OS CI.
        modules = sorted(
            f[:-3] for f in os.listdir(tests_dir)
            if f.endswith(".py") and (f.startswith("test_os_windows") or f.startswith("test_windows_"))
        )

    def run_one(args_pair):
        mod, base_tmp = args_pair
        home = os.path.join(base_tmp, mod)
        for sub in ("", "Local", "Roaming"):
            os.makedirs(os.path.join(home, "AppData", sub), exist_ok=True)
        env = dict(os.environ)
        env["HOME"] = home
        env["USERPROFILE"] = home
        env["LOCALAPPDATA"] = os.path.join(home, "AppData", "Local")
        env["APPDATA"] = os.path.join(home, "AppData", "Roaming")
        env["PYTHONPATH"] = tests_dir + os.pathsep + env.get("PYTHONPATH", "")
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
                if os.name == "nt":
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                                   capture_output=True)
                else:
                    proc.kill()
                try:
                    proc.wait(timeout=5)
                except Exception:
                    pass
                rc = "TIMEOUT"
        text = open(log_path, encoding="utf-8", errors="replace").read()
        return mod, rc, round(time.time() - t0, 1), text

    results = []
    with tempfile.TemporaryDirectory(prefix="shiftkey-win-ci-", ignore_cleanup_errors=True) as base_tmp:
        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            futs = [pool.submit(run_one, (m, base_tmp)) for m in modules]
            for fut in as_completed(futs):
                mod, rc, dt, text = fut.result()
                if rc == 0:
                    tail = [l for l in text.splitlines() if l.startswith("Ran ")]
                    print(f"[PASS] {mod} ({dt:.1f}s) {tail[-1] if tail else ''}", flush=True)
                else:
                    failures_pre = (mod, rc, dt, text)
                    results.append(failures_pre)
                    print(f"[FAIL] {mod} rc={rc} ({dt:.1f}s)\n{text[-2000:]}", flush=True)

    failures = [m for m, _, _, _ in results]

    print(f"\nSummary: {len(modules) - len(failures)}/{len(modules)} modules passed.")
    if failures:
        print("Failed modules:", ", ".join(failures))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
