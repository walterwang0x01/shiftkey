"""定时任务入口 + 路由/任务文件自动加载。

== 任务文件 poolsvc/jobs_*.py ==
定义 register(runner)，启动时自动调用一次：

    def register(runner):
        runner.add("feishu_sync", sync_all, daily_at="02:00")      # 每天 UTC 02:00
        runner.add("reports", monthly_report, monthly=(1, "01:00"))  # 每月 1 日 UTC 01:00（日取 1 到 28）
        runner.add("alerts", check_alerts, every_secs=300)           # 每 300 秒

    def sync_all(ctx):
        ctx.conn   # 本次运行专用的 sqlite 连接（运行完自动关）
        ctx.app    # App：cfg、key、services、now()
        ctx.now    # 本次运行时刻（epoch 秒）

add 的三种时间三选一。时间一律 UTC。进程启动时不立即跑，等第一个到点。
任务抛异常只记日志（任务名和异常类名），不影响别的任务，下次到点照常再跑。
同一个任务不会并发（单线程顺序跑）。测试里用 runner.run_due() 手动推进，不起线程。

== 自动加载 discover() ==
扫 poolsvc 包目录下的 routes_*.py 和 jobs_*.py，按文件名排序，各调用 register。
extra_dirs 给测试用：放假的 routes_x.py 进临时目录也能加载。模块缺 register 或导入失败，
启动直接报错（不吞）。
"""
from __future__ import annotations

import glob
import importlib
import importlib.util
import logging
import os
import re
import threading
from datetime import datetime, timedelta, timezone

log = logging.getLogger("poolsvc")
_HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


class JobContext:
    def __init__(self, app, conn, now: float):
        self.app, self.conn, self.now = app, conn, now


def _next_daily(now: float, hhmm: str) -> float:
    h, m = (int(x) for x in hhmm.split(":"))
    cur = datetime.fromtimestamp(now, timezone.utc)
    cand = cur.replace(hour=h, minute=m, second=0, microsecond=0)
    if cand.timestamp() <= now:
        cand += timedelta(days=1)
    return cand.timestamp()


def _next_monthly(now: float, day: int, hhmm: str) -> float:
    h, m = (int(x) for x in hhmm.split(":"))
    cur = datetime.fromtimestamp(now, timezone.utc)
    cand = cur.replace(day=day, hour=h, minute=m, second=0, microsecond=0)
    if cand.timestamp() <= now:
        year, month = (cur.year + 1, 1) if cur.month == 12 else (cur.year, cur.month + 1)
        cand = cand.replace(year=year, month=month)
    return cand.timestamp()


class _Job:
    def __init__(self, name, fn, every_secs, daily_at, monthly):
        self.name, self.fn = name, fn
        self.every_secs, self.daily_at, self.monthly = every_secs, daily_at, monthly
        self.next_at = 0.0
        self.last_error: str | None = None

    def schedule_after(self, now: float) -> None:
        if self.every_secs is not None:
            self.next_at = now + self.every_secs
        elif self.daily_at is not None:
            self.next_at = _next_daily(now, self.daily_at)
        else:
            self.next_at = _next_monthly(now, self.monthly[0], self.monthly[1])


class JobRunner:
    def __init__(self, app):
        self.app = app
        self.jobs: dict[str, _Job] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def add(self, name: str, fn, *, every_secs: float | None = None, daily_at: str | None = None,
            monthly: tuple | None = None) -> None:
        if sum(x is not None for x in (every_secs, daily_at, monthly)) != 1:
            raise ValueError("every_secs、daily_at、monthly 三选一")
        if name in self.jobs:
            raise ValueError("任务重名: %s" % name)
        if every_secs is not None and every_secs <= 0:
            raise ValueError("every_secs 要大于 0")
        if daily_at is not None and not _HHMM.match(daily_at):
            raise ValueError("daily_at 要写 HH:MM")
        if monthly is not None and not (1 <= monthly[0] <= 28 and _HHMM.match(monthly[1])):
            raise ValueError("monthly 要写 (1 到 28, 'HH:MM')")
        job = _Job(name, fn, every_secs, daily_at, monthly)
        job.schedule_after(self.app.now())
        self.jobs[name] = job

    def _run(self, job: _Job, now: float) -> None:
        conn = None
        try:
            conn = self.app.open_conn()
            job.fn(JobContext(self.app, conn, now))
            job.last_error = None
        except Exception as e:
            job.last_error = type(e).__name__
            log.error("job %s failed type=%s", job.name, type(e).__name__)
        finally:
            if conn is not None:
                conn.close()

    def run_due(self) -> list[str]:
        """跑所有到点的任务，返回跑过的任务名。"""
        now = self.app.now()
        ran = []
        for job in list(self.jobs.values()):
            if job.next_at <= now:
                job.schedule_after(now)
                self._run(job, now)
                ran.append(job.name)
        return ran

    def run_now(self, name: str) -> None:
        self._run(self.jobs[name], self.app.now())

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="pool-jobs", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.wait(1.0):
            self.run_due()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None


def _load_extra(path: str):
    name = "poolsvc_ext." + os.path.splitext(os.path.basename(path))[0]
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def discover(app, runner: JobRunner, extra_dirs=()) -> list[str]:
    """加载所有 routes_*.py（register(app)）和 jobs_*.py（register(runner)）。返回加载的模块名。"""
    pkg_dir = os.path.dirname(os.path.abspath(__file__))
    found = []
    for directory, is_pkg in [(pkg_dir, True)] + [(d, False) for d in extra_dirs]:
        for path in sorted(glob.glob(os.path.join(directory, "routes_*.py")) +
                           glob.glob(os.path.join(directory, "jobs_*.py"))):
            base = os.path.splitext(os.path.basename(path))[0]
            if is_pkg and base == "jobs_runner":      # 本文件名也匹配 jobs_*，不是任务文件
                continue
            mod = importlib.import_module("poolsvc." + base) if is_pkg else _load_extra(path)
            register = getattr(mod, "register", None)
            if not callable(register):
                raise RuntimeError("%s 缺少 register()" % path)
            register(app if base.startswith("routes_") else runner)
            found.append(base)
    return found
