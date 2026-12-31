"""池服务入口。

    python3 -m poolsvc.main init  [--config 文件] [--data-dir 目录]
    python3 -m poolsvc.main serve [--config 文件] [--data-dir 目录]
    python3 -m poolsvc.main clear-sensitive [--name 项名] [--config 文件] [--data-dir 目录]
    python3 -m poolsvc.main reset-admin-password [--config 文件] [--data-dir 目录]
    python3 -m poolsvc.main backup [--data-dir 目录] [--backup-dir 备份目录]

backup：立刻写一份数据库在线备份（0600，只含库不含密钥），用于手动备份和恢复演练。
serve 后台任务：环境变量 POOL_JOBS=off（或 0/false/no）时本实例不启动定时任务（备用实例或演练用）。

init：建数据目录（0700）、建库、生成密钥文件（已存在就不动，绝不覆盖）。
    第一次还会建本地管理员账号 admin，随机生成密码，打印一次并写进 <data_dir>/admin-initial-password（0600）。
serve：只开 HTTPS（cert_file、key_file 必配）；密钥文件不是 0600 或库不存在就拒绝启动。
    启动时读入管理网页里设过的敏感参数（见 sensitive.py），它们优先于启动配置。
clear-sensitive：清掉管理网页里设的敏感参数（不给 --name 就全清），回到启动配置。
    网页登录被错误的飞书参数挡住时用；清完重启服务才生效。
reset-admin-password：忘了 admin 密码时用。重新随机生成、解锁、踢掉 admin 的网页会话，马上生效，不用重启。
"""
from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import threading
import time

from . import config, crypto, db, local_login, sensitive, servers_db
from .http_app import App, make_server, tls_context
from .jobs_runner import JobRunner, discover


def cmd_init(cfg: config.Config) -> int:
    os.makedirs(cfg.data_dir, mode=0o700, exist_ok=True)
    if os.path.exists(cfg.key_path):
        print("密钥文件已存在，保持不动：%s" % cfg.key_path)
    else:
        os.makedirs(os.path.dirname(cfg.key_path) or ".", mode=0o700, exist_ok=True)
        crypto.generate_key_file(cfg.key_path)
        print("已生成密钥文件（0600）：%s。请另存两处离线保管，备份不要带它。" % cfg.key_path)
    conn = db.connect(cfg.db_path)
    try:
        db.init_db(conn)
        servers_db.init(conn)
    finally:
        conn.close()
    os.chmod(cfg.db_path, 0o600)        # 不靠 umask：库里有加密令牌和人员信息
    print("数据库已就绪：%s" % cfg.db_path)
    conn = db.connect(cfg.db_path)
    try:
        created = local_login.ensure_admin(conn, cfg.data_dir, now=time.time())
    finally:
        conn.close()
    if created:
        _print_admin_password(*created, first=True)
    return 0


def _print_admin_password(password: str, path: str, *, first: bool) -> None:
    print("%s本地管理员账号：用户名 %s，密码 %s" % ("已建" if first else "已重置", local_login.ADMIN_USERNAME, password))
    print("密码同时写在 %s（0600），登录改密码后这个文件自动删除。只显示这一次，请马上登录修改。" % path)


def build(cfg: config.Config, key: bytes, extra_dirs=(), clock=None):
    """装配 App 和 JobRunner 并自动加载路由、任务。"""
    app = App(cfg, key, **({"clock": clock} if clock else {}))
    runner = JobRunner(app)
    discover(app, runner, extra_dirs)
    return app, runner


def cmd_serve(cfg: config.Config) -> int:
    if not (cfg.cert_file and cfg.key_file):
        print("拒绝启动：必须配置 cert_file 和 key_file，池服务只开 HTTPS。", file=sys.stderr)
        return 2
    if not os.path.exists(cfg.db_path):
        print("拒绝启动：库不存在，请先运行 init。", file=sys.stderr)
        return 2
    try:
        key = crypto.load_key(cfg.key_path)
        ctx = tls_context(cfg.cert_file, cfg.key_file)
    except (crypto.KeyFileError, OSError) as e:
        print("拒绝启动：%s" % e, file=sys.stderr)
        return 2
    app, runner = build(cfg, key)
    try:
        sensitive.apply(app)
    except crypto.DecryptError:
        print("拒绝启动：敏感参数解不开（密钥文件不对？）。可运行 clear-sensitive 清掉后再启动。", file=sys.stderr)
        return 2
    srv = make_server(app, ssl_context=ctx)
    start_jobs_if_enabled(runner)
    stopper = threading.Thread(target=srv.shutdown, daemon=True)
    signal.signal(signal.SIGTERM, lambda *_: stopper.start())
    logging.getLogger("poolsvc").info("serve %s:%d", cfg.host, cfg.port)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        runner.stop()
        srv.server_close()
    return 0


def cmd_clear_sensitive(cfg: config.Config, name: str | None) -> int:
    if name is not None and name not in sensitive.KEYS:
        print("没有这个敏感参数：%s。可选：%s" % (name, "、".join(sensitive.KEYS)), file=sys.stderr)
        return 2
    if not os.path.exists(cfg.db_path):
        print("库不存在：%s" % cfg.db_path, file=sys.stderr)
        return 2
    conn = db.connect(cfg.db_path)
    try:
        n = sensitive.clear(conn, name)
    finally:
        conn.close()
    print("已清除 %d 项网页里设的敏感参数。重启服务后回到启动配置。" % n)
    return 0


def cmd_reset_admin_password(cfg: config.Config) -> int:
    if not os.path.exists(cfg.db_path):
        print("库不存在：%s，请先运行 init。" % cfg.db_path, file=sys.stderr)
        return 2
    conn = db.connect(cfg.db_path)
    try:
        password, path = local_login.reset_admin(conn, cfg.data_dir, now=time.time())
    finally:
        conn.close()
    _print_admin_password(password, path, first=False)
    return 0


def start_jobs_if_enabled(runner, env=None) -> bool:
    """POOL_JOBS=off / 0 / false / no 时不启动定时任务线程。默认启动（行为不变）。"""
    env = os.environ if env is None else env
    val = str(env.get("POOL_JOBS", "on")).strip().lower()
    if val in ("off", "0", "false", "no"):
        logging.getLogger("poolsvc").info("POOL_JOBS=%s：本实例不启动定时任务", val)
        return False
    runner.start()
    return True


def cmd_backup(cfg, override_dir=None) -> int:
    import time
    from . import jobs_backup
    if not os.path.exists(cfg.db_path):
        print("库不存在，请先运行 init：" + cfg.db_path, file=sys.stderr)
        return 2
    bdir = jobs_backup.backup_dir(cfg, override_dir)
    try:
        final = jobs_backup.run_backup_now(cfg.db_path, bdir, time.time())
    except Exception as e:  # noqa: BLE001
        print("备份失败：%s" % type(e).__name__, file=sys.stderr)
        return 1
    print("已备份：%s" % final)
    print("提醒：此备份不含加密密钥 pool.key，恢复时必须另配原密钥文件。")
    return 0


def run(argv=None) -> int:
    p = argparse.ArgumentParser(prog="poolsvc")
    p.add_argument("command", choices=("init", "serve", "clear-sensitive", "reset-admin-password", "backup"))
    p.add_argument("--config")
    p.add_argument("--data-dir")
    p.add_argument("--name", help="clear-sensitive 只清这一项")
    p.add_argument("--backup-dir", help="backup 指定备份输出目录")
    args = p.parse_args(argv)
    try:
        cfg = config.load(args.config, overrides={"data_dir": args.data_dir} if args.data_dir else None)
    except (OSError, ValueError) as e:
        print("配置有误：%s" % e, file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.command == "clear-sensitive":
        return cmd_clear_sensitive(cfg, args.name)
    if args.command == "reset-admin-password":
        return cmd_reset_admin_password(cfg)
    if args.command == "backup":
        return cmd_backup(cfg, args.backup_dir)
    return cmd_init(cfg) if args.command == "init" else cmd_serve(cfg)


if __name__ == "__main__":
    sys.exit(run())
