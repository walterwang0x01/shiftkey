"""池服务入口。

    python3 -m poolsvc.main init  [--config 文件] [--data-dir 目录]
    python3 -m poolsvc.main serve [--config 文件] [--data-dir 目录]

init：建数据目录（0700）、建库、生成密钥文件（已存在就不动，绝不覆盖）。
serve：只开 HTTPS（cert_file、key_file 必配）；密钥文件不是 0600 或库不存在就拒绝启动。
"""
from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import threading

from . import config, crypto, db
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
    finally:
        conn.close()
    os.chmod(cfg.db_path, 0o600)        # 不靠 umask：库里有加密令牌和人员信息
    print("数据库已就绪：%s" % cfg.db_path)
    return 0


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
    srv = make_server(app, ssl_context=ctx)
    runner.start()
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


def run(argv=None) -> int:
    p = argparse.ArgumentParser(prog="poolsvc")
    p.add_argument("command", choices=("init", "serve"))
    p.add_argument("--config")
    p.add_argument("--data-dir")
    args = p.parse_args(argv)
    try:
        cfg = config.load(args.config, overrides={"data_dir": args.data_dir} if args.data_dir else None)
    except (OSError, ValueError) as e:
        print("配置有误：%s" % e, file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    return cmd_init(cfg) if args.command == "init" else cmd_serve(cfg)


if __name__ == "__main__":
    sys.exit(run())
