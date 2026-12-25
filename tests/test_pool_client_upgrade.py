"""号池客户端自动升级：真起池服务（E2ECase），客户端程序放在临时目录里换，不碰仓库里的文件。

「旧程序」= 仓库程序包加一行注释；「号池要求的新版本」= 仓库程序包的 app.json 改了版本号。
每条「不能」都有对应用例：http 地址被拒、服务端给的路径不是程序包路径就不下、sha256 不对不装、
包内容和宣称的指纹不符不装、自检失败换回旧程序、开关关掉不升级、升级不碰账号和登录。
"""
from __future__ import annotations

import contextlib
import hashlib
import http.client
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import types
import unittest
from unittest import mock

import _support  # noqa: F401  整进程防护
import test_pool_e2e_harness as H
from test_pool_e2e_harness import E2ECase

import cli
import pool_build
import pool_client
import pool_upgrade
import settings
from poolsvc import alerts, client_package

REPO = _support.ROOT
OLD_BUILD = "1.0.0+aaaaaaaaaaaa"


def write_files(base, files):
    for rel, content in files.items():
        path = os.path.join(base, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(content)


def read(path, mode="r"):
    with open(path, mode, **({} if "b" in mode else {"encoding": "utf-8"})) as fh:
        return fh.read()


def snapshot(*paths):
    """目录（或文件）下每个文件的 sha256，用来证明没被动过。"""
    out = {}
    for top in paths:
        files = [top] if os.path.isfile(top) else [os.path.join(f, n) for f, _d, ns in os.walk(top) for n in ns]
        for p in files:
            with open(p, "rb") as fh:
                out[p] = hashlib.sha256(fh.read()).hexdigest()
    return out


class Upgrade(E2ECase):
    def setUp(self):
        super().setUp()
        base = pool_build.collect(REPO)
        self.assertIn("backend/cli.py", base)
        new = dict(base)
        cur_ver = json.loads(base["app.json"].decode("utf-8"))["version"].encode()
        new["app.json"] = base["app.json"].replace(b'"version": "' + cur_ver + b'"', b'"version": "9.9.9"')
        self.assertNotEqual(new["app.json"], base["app.json"])
        old = dict(base)
        old["backend/notes.py"] = base["backend/notes.py"] + b"\n# old copy\n"
        self.new_files, self.old_files = new, old
        self.srv_dir = os.path.join(self.tmp, "srv-code")
        self.prog = os.path.join(self.tmp, "prog")
        write_files(self.srv_dir, new)
        write_files(self.prog, old)
        self.server.app.services["client_package_dir"] = self.srv_dir
        client_package._cache.clear()
        self.addCleanup(client_package._cache.clear)
        pool_upgrade._FLAGS.update(restart=False, notice=False)
        self.addCleanup(pool_upgrade._FLAGS.update, restart=False, notice=False)
        pool_build.set_pending("")
        self.addCleanup(pool_build.set_pending, "")
        self.dev = self.new_device("mac-old", "carl", own_account=False)
        self.lines = []

    # —— 小工具 ——
    def go(self, dev=None, selfcheck=lambda base: (True, ""), program=None, running=OLD_BUILD):
        """running：这个 watch 进程启动时的版本（pool_build.local_build 的缓存值）。"""
        dev = dev or self.dev
        with dev.active(), mock.patch.object(pool_build, "local_build", return_value=running):
            pool_upgrade.run(self.lines.append, root=dev.root, context=self.ctx, clock=self.clock.now,
                             program=program or self.prog, selfcheck=selfcheck)

    def prog_fp(self):
        return pool_build.fingerprint(pool_build.collect(self.prog))

    def new_fp(self):
        return pool_build.fingerprint(self.new_files)

    def audits(self, action):
        return self.server.sql("SELECT target, after FROM audit WHERE action=?", (action,))

    def offer(self):
        res = self.dev.call(pool_client.client_latest)
        self.assertTrue(res.ok, res)
        return res.data

    # —— 服务端给的升级信息 ——
    def test_latest_gives_version_path_and_sha256_of_the_pool_own_code(self):
        data = self.offer()
        self.assertEqual(data["fp"], self.new_fp())
        self.assertEqual(data["build"], "9.9.9+" + self.new_fp()[:12])
        self.assertEqual(data["path"], "/api/v1/client/package/" + self.new_fp())
        res = pool_client.download(data["path"], root=self.dev.root, context=self.ctx)
        self.assertTrue(res.ok)
        self.assertEqual(hashlib.sha256(res.data).hexdigest(), data["sha256"])
        self.assertEqual(data["size"], len(res.data))
        self.assertEqual(pool_build.unpack(res.data), self.new_files)

    def test_package_bytes_are_stable_and_other_fp_is_404(self):
        self.assertEqual(pool_build.pack(self.new_files), pool_build.pack(dict(reversed(list(self.new_files.items())))))
        res = pool_client.download("/api/v1/client/package/" + "0" * 64, root=self.dev.root, context=self.ctx)
        self.assertEqual((res.kind, res.status), (pool_client.REJECTED, 404))

    def test_latest_and_package_need_a_device_token(self):
        for path in ("/api/v1/client/latest", "/api/v1/client/package/" + self.new_fp()):
            self.assertEqual(self.http("GET", path)[0], 401)
        self.assertEqual(self.http("POST", "/api/v1/client/upgrade-report", body={"result": "ok"})[0], 401)

    def test_no_package_when_pool_has_no_code(self):
        self.server.app.services["client_package_dir"] = os.path.join(self.tmp, "nothing")
        client_package._cache.clear()
        self.assertEqual(self.offer(), {"available": False})
        self.go()
        self.assertEqual(self.prog_fp(), pool_build.fingerprint(self.old_files))

    # —— 升级成功 ——
    def test_happy_path_replaces_files_backs_up_reports_and_asks_for_restart(self):
        self.go()
        self.assertEqual(pool_build.collect(self.prog), self.new_files)
        self.assertTrue(pool_upgrade.restart_pending())
        backup = os.path.join(self.dev.root, pool_upgrade.BACKUP_DIR)
        self.assertEqual(read(os.path.join(backup, "backend", "notes.py"), "rb"), self.old_files["backend/notes.py"])
        rows = self.audits("client_upgrade")
        self.assertEqual(len(rows), 1)
        self.assertEqual(json.loads(rows[0][1])["build"], "9.9.9+" + self.new_fp()[:12])
        self.assertTrue(any("9.9.9" in line for line in self.lines))
        self.assertIsNone(pool_upgrade.load_state(self.dev.root).get("pending_report"))

    def test_same_version_does_nothing(self):
        write_files(self.prog, self.new_files)
        self.go(running=pool_build.build_id(self.new_files))       # 磁盘和进程都已是号池的版本
        self.assertFalse(pool_upgrade.restart_pending())
        self.assertEqual(self.audits("client_upgrade"), [])
        self.assertEqual(self.lines, [])

    def test_stale_process_with_new_program_on_disk_asks_for_restart(self):
        """磁盘上已是号池的版本（升级成功过或有人直接更新了目录），进程还是旧的：不下载，直接走重启。"""
        write_files(self.prog, self.new_files)
        with mock.patch.object(pool_client, "download", side_effect=AssertionError("不该下载")):
            self.go()
        self.assertTrue(pool_upgrade.restart_pending())
        self.assertEqual(pool_build.pending_build(), pool_build.build_id(self.new_files))
        self.assertEqual(self.audits("client_upgrade"), [])
        self.assertEqual(len(self.lines), 1)
        self.assertIn(pool_build.build_id(self.new_files), self.lines[0])

    def test_after_upgrade_requests_carry_the_pending_build_until_restart(self):
        self.pool_account("a", used=100)
        self.go()
        self.assertEqual(pool_build.pending_build(), "9.9.9+" + self.new_fp()[:12])
        self.tick_as(self.dev, OLD_BUILD)
        d = self.people_devices()["mac-old"]
        self.assertEqual((d["client_outdated"], d["client_pending_build"], d["client_restart_pending"]),
                         (True, "9.9.9+" + self.new_fp()[:12], True))

    def test_watch_says_why_the_upgrade_check_crashed(self):
        out = []
        with mock.patch.object(pool_upgrade, "run", side_effect=RuntimeError("boom")):
            cli._pool_upgrade(out.append)
        self.assertEqual(len(out), 1)
        self.assertIn("RuntimeError", out[0])

    def test_files_not_in_new_package_are_removed_so_fingerprints_match(self):
        write_files(self.prog, {"backend/leftover_module.py": b"x = 1\n"})
        self.go()
        self.assertFalse(os.path.exists(os.path.join(self.prog, "backend", "leftover_module.py")))
        self.assertEqual(self.prog_fp(), self.new_fp())

    def test_real_selfcheck_passes_on_a_good_package(self):
        self.go(selfcheck=pool_upgrade.default_selfcheck)
        self.assertEqual(self.prog_fp(), self.new_fp())

    def test_git_marker_is_left_only_in_git_program_dirs(self):
        os.makedirs(os.path.join(self.prog, ".git"))
        self.go()
        self.assertEqual(read(os.path.join(self.prog, ".git", "shiftkey-pool-upgraded")).strip(), self.new_fp())

    # —— 限制：http 和地址 ——
    def test_http_pool_address_is_refused_and_nothing_is_fetched(self):
        # settings 自己也不收 http 地址，所以这里直接换掉读设置的函数，专门测 pool_client 那一道
        http_cfg = {"pool_url": "http://127.0.0.1:%d" % self.server.port, "pool_sync": True}
        seen = []
        with mock.patch.object(settings, "pool_load", return_value=http_cfg), \
                mock.patch("http.client.HTTPSConnection", side_effect=lambda *a, **k: seen.append(a) or 1 / 0), \
                mock.patch("http.client.HTTPConnection", side_effect=lambda *a, **k: seen.append(a) or 1 / 0):
            self.go()
            for call in (lambda: pool_client.download("/api/v1/client/package/" + self.new_fp(), root=self.dev.root, context=self.ctx),
                         lambda: pool_client.client_latest(root=self.dev.root, context=self.ctx)):
                with self.assertRaises(pool_client.PoolClientError):
                    call()
        self.assertEqual(seen, [])
        self.assertEqual(self.prog_fp(), pool_build.fingerprint(self.old_files))

    def test_only_the_configured_pool_host_is_contacted_and_only_package_paths(self):
        calls = []
        orig = http.client.HTTPConnection.request

        def spy(conn, method, url, *args, **kw):
            calls.append((conn.host, conn.port, url))
            return orig(conn, method, url, *args, **kw)

        with mock.patch.object(http.client.HTTPConnection, "request", spy):
            self.go()
        self.assertTrue(calls)
        self.assertEqual({(h, p) for h, p, _ in calls}, {("127.0.0.1", self.server.port)})
        self.assertTrue(all(t.startswith("/api/v1/client/") for _h, _p, t in calls), calls)

    def test_offer_pointing_elsewhere_is_ignored(self):
        good = self.offer()
        for bad in ("https://evil.example.test/pkg", "/api/v1/admin/config", "//evil.example.test/x",
                    "/api/v1/client/package/../../admin/config", "/api/v1/client/package/zz"):
            offer = dict(good, path=bad)
            calls = []
            with mock.patch.object(pool_client, "client_latest", return_value=pool_client.Result(pool_client.OK, 200, None, offer)), \
                    mock.patch.object(pool_client, "download", side_effect=lambda *a, **k: calls.append(a) or pool_client.Result(pool_client.UNREACHABLE)):
                pool_upgrade.save_state({}, self.dev.root)
                self.go()
            self.assertEqual(calls, [], bad)
            self.assertEqual(self.prog_fp(), pool_build.fingerprint(self.old_files), bad)

    def test_download_refuses_odd_paths_before_any_request(self):
        for bad in ("https://evil.example.test/x", "api/v1/x", "/a//b", "/a/../b"):
            with self.assertRaises(pool_client.PoolClientError):
                with self.dev.active():
                    pool_client.download(bad, root=self.dev.root, context=self.ctx)

    # —— 限制：指纹 ——
    def serve(self, data, **offer_changes):
        """让号池「说」要装 offer，但下载拿到 data。返回 download 被调用的次数记录。"""
        good = self.offer()
        offer = dict(good, **offer_changes)
        return (mock.patch.object(pool_client, "client_latest", return_value=pool_client.Result(pool_client.OK, 200, None, offer)),
                mock.patch.object(pool_client, "download", return_value=pool_client.Result(pool_client.OK, 200, None, data)))

    def test_wrong_sha256_is_not_installed(self):
        # 同样的文件、另一种打包方式：内容指纹对得上，只有压缩包的 sha256 不一样，只有 sha256 这一道能拦住
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode="w", format=tarfile.USTAR_FORMAT) as tar:
            for rel in sorted(self.new_files):
                info = tarfile.TarInfo(rel)
                info.size, info.mtime = len(self.new_files[rel]), 12345
                tar.addfile(info, io.BytesIO(self.new_files[rel]))
        import gzip
        other = gzip.compress(raw.getvalue(), mtime=0)
        self.assertEqual(pool_build.fingerprint(pool_build.unpack(other)), self.new_fp())
        self.assertNotEqual(hashlib.sha256(other).hexdigest(), self.offer()["sha256"])
        a, b = self.serve(other, size=len(other))
        with a, b:
            self.go()
        self.assertEqual(self.prog_fp(), pool_build.fingerprint(self.old_files))
        self.assertEqual(len(self.audits("client_upgrade_failed")), 1)
        self.assertIn("sha256_mismatch", self.audits("client_upgrade_failed")[0][1])

    def test_package_content_not_matching_offered_fingerprint_is_not_installed(self):
        other_files = dict(self.new_files, **{"backend/notes.py": b"# tampered\n"})
        data = pool_build.pack(other_files)
        a, b = self.serve(data, sha256=hashlib.sha256(data).hexdigest(), size=len(data))   # sha256 对得上，指纹对不上
        with a, b:
            self.go()
        self.assertEqual(self.prog_fp(), pool_build.fingerprint(self.old_files))
        self.assertIn("fingerprint_mismatch", self.audits("client_upgrade_failed")[0][1])

    def test_unpack_rejects_bad_members(self):
        def tar_of(members):
            raw = io.BytesIO()
            with tarfile.open(fileobj=raw, mode="w") as tar:
                for info, body in members:
                    tar.addfile(info, io.BytesIO(body) if body is not None else None)
            import gzip
            return gzip.compress(raw.getvalue())

        def reg(name, body=b"x"):
            i = tarfile.TarInfo(name)
            i.size = len(body)
            return i, body

        link = tarfile.TarInfo("backend/cli.py")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        for name in ("../backend/evil.py", "/etc/passwd", "backend/sub/dir.py", "backend/x.txt", "other/file.py"):
            with self.assertRaises(ValueError, msg=name):
                pool_build.unpack(tar_of([reg("backend/cli.py"), reg(name)]))
        with self.assertRaises(ValueError):
            pool_build.unpack(tar_of([(link, None)]))
        with self.assertRaises(ValueError):          # 没有 cli.py
            pool_build.unpack(tar_of([reg("backend/other.py")]))
        with self.assertRaises(ValueError):
            pool_build.unpack(b"not a gzip")

    # —— 限制：自检失败换回旧程序 ——
    def test_failed_selfcheck_restores_the_old_program_and_reports_failure(self):
        before = snapshot(self.prog)
        self.go(selfcheck=lambda base: (False, "boom"))
        self.assertEqual(snapshot(self.prog), before)
        self.assertFalse(pool_upgrade.restart_pending())
        rows = self.audits("client_upgrade_failed")
        self.assertEqual(len(rows), 1)
        self.assertIn("boom", rows[0][1])
        self.assertEqual(self.audits("client_upgrade"), [])
        self.assertTrue(os.path.isdir(os.path.join(self.dev.root, pool_upgrade.BACKUP_DIR)))

    def test_real_selfcheck_catches_a_package_that_cannot_import(self):
        broken = dict(self.new_files, **{"backend/pool_agent.py": b"def (:\n"})
        write_files(self.srv_dir, broken)
        client_package._cache.clear()
        before = snapshot(self.prog)
        self.go(selfcheck=pool_upgrade.default_selfcheck)
        self.assertEqual(snapshot(self.prog), before)
        self.assertIn("selfcheck_import", self.audits("client_upgrade_failed")[0][1])

    def test_written_files_that_do_not_match_fingerprint_are_rolled_back(self):
        real = pool_upgrade._write_all
        calls = []

        def bad_write(base, new, old):
            calls.append(1)
            real(base, new, old)
            if len(calls) == 1:                 # 第一次（换新）写完后偷偷改一个文件
                with open(os.path.join(base, "backend", "notes.py"), "ab") as f:
                    f.write(b"# drift\n")

        with mock.patch.object(pool_upgrade, "_write_all", side_effect=bad_write):
            self.go()
        self.assertEqual(self.prog_fp(), pool_build.fingerprint(self.old_files))
        self.assertIn("written_mismatch", self.audits("client_upgrade_failed")[0][1])

    def test_if_backup_cannot_be_written_nothing_is_replaced(self):
        before = snapshot(self.prog)
        with mock.patch.object(pool_upgrade, "_save_backup", side_effect=OSError("disk full")):
            self.go()
        self.assertEqual(snapshot(self.prog), before)
        self.assertIn("backup_failed", self.audits("client_upgrade_failed")[0][1])

    # —— 开关、限频、重试 ——
    def test_switch_off_means_no_request_and_no_change(self):
        with open(settings._path(self.dev.root), encoding="utf-8") as f:
            cfg = json.load(f)
        cfg["pool_auto_upgrade"] = False
        with open(settings._path(self.dev.root), "w", encoding="utf-8") as f:
            json.dump(cfg, f)
        with mock.patch.object(pool_client, "client_latest", side_effect=AssertionError("不该问号池")):
            self.go()
        self.assertEqual(self.prog_fp(), pool_build.fingerprint(self.old_files))
        self.assertFalse(pool_upgrade.restart_pending())

    def test_switch_defaults_on_and_set_command_round_trips(self):
        self.assertTrue(settings.pool_auto_upgrade(self.dev.root))
        state = types.SimpleNamespace(root=self.dev.root)
        with self.dev.active(), mock.patch.object(cli, "pool_state_instance", return_value=state):
            for value, want in (("off", False), ("on", True)):
                self.assertEqual(cli.cmd_set("pool-auto-upgrade", value)[0], True)
                self.assertEqual(settings.pool_auto_upgrade(self.dev.root), want)
            ok, msg = cli.cmd_set("pool-auto-upgrade", "maybe")
            self.assertFalse(ok)
            self.assertIn("on 或 off", msg)
            self.assertEqual(settings.pool_load(self.dev.root)["pool_url"], self.server.url)    # 别的号池设置没丢
            cli.cmd_set("pool-auto-upgrade", "off")
            settings.save({"threshold": 90}, self.dev.root)                                       # 别处写设置也不会丢这一项
            self.assertFalse(settings.pool_auto_upgrade(self.dev.root))
            self.assertEqual(sorted(settings.pool_load(self.dev.root)), ["pool_sync", "pool_url"])
            lines = []
            cli.cmd_settings(lines.append)
            self.assertFalse(any("客户端自动升级" in x for x in lines))    # 号池同步没开：一行都不多打

    def test_check_is_limited_to_once_per_interval(self):
        calls = []
        real = pool_client.client_latest
        with mock.patch.object(pool_client, "client_latest", side_effect=lambda **k: calls.append(1) or real(**k)):
            write_files(self.prog, self.new_files)
            now = pool_build.build_id(self.new_files)
            self.go(running=now)
            self.go(running=now)
            self.assertEqual(len(calls), 1)
            self.clock.advance(pool_upgrade.CHECK_SECS + 1)
            self.go(running=now)
            self.assertEqual(len(calls), 2)

    def test_failed_target_is_retried_only_after_the_retry_window(self):
        downloads = []
        real = pool_client.download
        with mock.patch.object(pool_client, "download", side_effect=lambda *a, **k: downloads.append(1) or real(*a, **k)):
            self.go(selfcheck=lambda b: (False, "x"))
            self.clock.advance(pool_upgrade.CHECK_SECS + 1)
            self.go(selfcheck=lambda b: (False, "x"))
            self.assertEqual(len(downloads), 1)
            self.clock.advance(pool_upgrade.RETRY_FAILED_SECS)
            self.go()
            self.assertEqual(len(downloads), 2)
        self.assertEqual(self.prog_fp(), self.new_fp())

    def test_unreachable_pool_is_not_a_failure(self):
        with mock.patch.object(pool_client, "client_latest", return_value=pool_client.Result(pool_client.UNREACHABLE, code="network_error")):
            self.go()
        self.assertEqual(self.audits("client_upgrade_failed"), [])
        self.assertEqual(self.lines, [])
        good = self.offer()
        with mock.patch.object(pool_client, "client_latest", return_value=pool_client.Result(pool_client.OK, 200, None, good)), \
                mock.patch.object(pool_client, "download", return_value=pool_client.Result(pool_client.UNREACHABLE, code="network_error")):
            self.clock.advance(pool_upgrade.CHECK_SECS + 1)
            self.go()
        self.assertEqual(self.audits("client_upgrade_failed"), [])
        self.assertEqual(self.prog_fp(), pool_build.fingerprint(self.old_files))

    def test_old_pool_without_the_endpoint_is_silent(self):
        with mock.patch.object(pool_client, "client_latest", return_value=pool_client.Result(pool_client.REJECTED, 404, "not_found")):
            self.go()
        self.assertEqual(self.lines, [])
        self.assertEqual(self.prog_fp(), pool_build.fingerprint(self.old_files))

    def test_report_that_could_not_be_sent_is_sent_later(self):
        with mock.patch.object(pool_client, "client_upgrade_report", return_value=pool_client.Result(pool_client.UNREACHABLE, code="network_error")):
            self.go()
        self.assertEqual(self.audits("client_upgrade"), [])
        self.assertIsNotNone(pool_upgrade.load_state(self.dev.root).get("pending_report"))
        pool_upgrade._FLAGS["restart"] = False        # 新进程起来后第一轮
        self.go()
        self.assertEqual(len(self.audits("client_upgrade")), 1)
        self.assertIsNone(pool_upgrade.load_state(self.dev.root).get("pending_report"))

    # —— 不碰账号和登录 ——
    def test_upgrade_does_not_touch_accounts_login_token_or_borrowed_lease(self):
        self.pool_account("a", used=100)
        dev = self.new_device("mac-borrower", "dan")
        dev.tick()
        self.assertTrue(dev.borrowed())
        lease_before, email_before, names_before = dev.lease_id(), dev.current_email(), dev.names()
        watched = [dev.accounts_root, dev.db, os.path.join(dev.root, "pool-device-token"),
                   os.path.join(dev.root, "pool-agent.json")]
        before = snapshot(*watched)
        keychain_before = dict(dev.kc.items)
        self.go(dev=dev)
        self.assertTrue(pool_upgrade.restart_pending())
        self.assertEqual(snapshot(*watched), before)
        self.assertEqual((dev.lease_id(), dev.current_email(), dev.names()), (lease_before, email_before, names_before))
        self.assertEqual(dict(dev.kc.items), keychain_before)
        pool_upgrade._FLAGS["restart"] = False
        dev.tick()                                  # 升级后续借照常
        self.assertEqual((dev.lease_id(), dev.current_email()), (lease_before, email_before))

    def test_busy_agent_skips_the_check(self):
        import pool_agent
        state = pool_agent.load_state(self.dev.root)
        state["install_failed"] = True
        pool_agent.save_state(state, self.dev.root)
        with mock.patch.object(pool_client, "client_latest", side_effect=AssertionError("装号没做完不该升级")):
            self.go()
        self.assertEqual(self.prog_fp(), pool_build.fingerprint(self.old_files))

    # —— 重启 ——
    def test_managed_watch_exits_with_75_and_manual_watch_only_reminds_once(self):
        out = []
        pool_upgrade._FLAGS["restart"] = True
        with mock.patch.dict(os.environ, {"INVOCATION_ID": "abc"}):
            with self.assertRaises(SystemExit) as cm:
                cli._upgrade_restart(out.append)
        self.assertEqual(cm.exception.code, 75)
        out.clear()
        env = {k: v for k, v in os.environ.items() if k not in ("INVOCATION_ID", "XPC_SERVICE_NAME")}
        with mock.patch.dict(os.environ, env, clear=True):
            cli._upgrade_restart(out.append)
            cli._upgrade_restart(out.append)
        self.assertEqual(len(out), 1)
        with mock.patch.dict(os.environ, {"XPC_SERVICE_NAME": "com.shiftkey.pool-watch"}):
            self.assertTrue(pool_upgrade.managed_by_service())
        with mock.patch.dict(os.environ, {"XPC_SERVICE_NAME": "0"}, clear=True):
            self.assertFalse(pool_upgrade.managed_by_service())

    def test_nothing_happens_when_no_upgrade_is_pending(self):
        out = []
        cli._upgrade_restart(out.append)
        self.assertEqual(out, [])

    # —— 版本显示和告警 ——
    def tick_as(self, dev, build):
        with mock.patch.object(pool_build, "local_build", return_value=build):
            dev.tick()

    def people_devices(self):
        st, js = self.web_login("alice").get("/api/v1/web/people")
        self.assertEqual(st, 200, js)
        return {d["name"]: d for p in js["items"] for d in p["devices"]}

    def test_page_shows_client_version_and_flags_old_ones(self):
        self.pool_account("a", used=100)
        new_dev = self.new_device("mac-new", "dan", own_account=False)
        self.tick_as(self.dev, OLD_BUILD)
        self.tick_as(new_dev, "9.9.9+" + self.new_fp()[:12])
        devs = self.people_devices()
        self.assertEqual((devs["mac-old"]["client_build"], devs["mac-old"]["client_outdated"]), (OLD_BUILD, True))
        self.assertEqual((devs["mac-new"]["client_build"], devs["mac-new"]["client_outdated"]), ("9.9.9+" + self.new_fp()[:12], False))
        self.assertEqual(devs["mac-new"]["client_latest_build"], "9.9.9+" + self.new_fp()[:12])     # 页面悬停提示里和设备版本比

    def test_client_that_never_reports_a_version_counts_as_old(self):
        devs = self.people_devices()
        self.assertEqual((devs["mac-old"]["client_build"], devs["mac-old"]["client_outdated"]), ("", True))

    def test_no_flag_when_pool_has_no_package(self):
        self.server.app.services["client_package_dir"] = os.path.join(self.tmp, "nothing")
        client_package._cache.clear()
        self.assertFalse(self.people_devices()["mac-old"]["client_outdated"])

    def test_bad_build_header_is_ignored(self):
        self.pool_account("a", used=100)
        self.tick_as(self.dev, "1.0.0+aaaaaaaaaaaa")
        for bad in ("<script>", "1.0+zz", "x" * 80):
            self.tick_as(self.dev, bad)
        self.assertEqual(self.people_devices()["mac-old"]["client_build"], "1.0.0+aaaaaaaaaaaa")

    def sent_cards(self):
        n = len(self.server.sent)
        conn = self.server.conn()
        try:
            alerts.check_alerts(conn, self.server.app, self.clock.now())
        finally:
            conn.close()
        return self.server.sent[n:]

    def test_failed_upgrade_raises_one_merged_alert_and_success_clears_it(self):
        other = self.new_device("mac-other", "dan", own_account=False)
        self.go(selfcheck=lambda b: (False, "boom one"))
        prog2 = os.path.join(self.tmp, "prog2")
        write_files(prog2, self.old_files)
        self.go(dev=other, selfcheck=lambda b: (False, "boom two"), program=prog2)
        cards = self.sent_cards()
        self.assertEqual(len(cards), 1, cards)             # 两台设备失败，合成一张卡（复用现有合并逻辑）
        self.assertIn("boom one", json.dumps(cards[0], ensure_ascii=False))
        self.assertIn("boom two", json.dumps(cards[0], ensure_ascii=False))
        self.assertEqual(len(self.server.sql("SELECT 1 FROM alerts WHERE type='client_upgrade_failed' AND handled=0")), 2)
        self.assertEqual(self.sent_cards(), [])            # 没处理前不重复发
        self.clock.advance(pool_upgrade.CHECK_SECS + pool_upgrade.RETRY_FAILED_SECS)
        self.go()                                          # 第一台这次成功
        recovered = self.sent_cards()
        self.assertEqual(len(recovered), 1)
        self.assertEqual(len(self.server.sql("SELECT 1 FROM alerts WHERE type='client_upgrade_failed' AND handled=0")), 1)

    def test_revoked_device_alert_is_closed_quietly(self):
        self.go(selfcheck=lambda b: (False, "boom"))
        self.assertEqual(len(self.sent_cards()), 1)
        conn = self.server.conn()
        try:
            conn.execute("UPDATE devices SET revoked=1 WHERE id=?", (self.dev.device_id,))
        finally:
            conn.close()
        self.assertEqual(self.sent_cards(), [])
        self.assertEqual(self.server.sql("SELECT 1 FROM alerts WHERE type='client_upgrade_failed' AND handled=0"), [])

    def test_report_endpoint_validates_input(self):
        tok = pool_client.load_token(self.dev.root)
        for body in ({"result": "maybe"}, {}, {"result": 5}):
            st, js, _h, _ = self.http("POST", "/api/v1/client/upgrade-report", body=body, token=tok)
            self.assertEqual(st, 400, body)
        st, _js, _h, _ = self.http("POST", "/api/v1/client/upgrade-report", token=tok,
                                   body={"result": "failed", "from": "<x>", "to": "y" * 99, "why": "a\x00b" * 60 + "z" * 100})
        self.assertEqual(st, 200)
        after = json.loads(self.audits("client_upgrade_failed")[0][1])
        self.assertEqual(after["build"], "")
        self.assertLessEqual(len(after["why"]), 200)
        self.assertNotIn("\x00", after["why"])


class BuildAndScript(unittest.TestCase):
    def test_pool_build_pack_unpack_round_trip_and_local_build_shape(self):
        files = pool_build.collect(REPO)
        self.assertEqual(pool_build.unpack(pool_build.pack(files)), files)
        self.assertRegex(pool_build.build_id(files), r"^[0-9A-Za-z.-]+\+[0-9a-f]{12}$")

    def test_server_and_client_compute_the_same_fingerprint(self):
        app = mock.Mock(services={"client_package_dir": REPO})
        client_package._cache.clear()
        self.addCleanup(client_package._cache.clear)
        pkg = client_package.latest(app)
        self.assertEqual(pkg["fp"], pool_build.fingerprint(pool_build.collect(REPO)))

    def test_client_outdated_rules(self):
        pkg = {"fp": "ab" * 32}
        self.assertTrue(client_package.client_outdated(pkg, "", False))
        self.assertTrue(client_package.client_outdated(pkg, "1.0+cccccccccccc", False))
        self.assertFalse(client_package.client_outdated(pkg, "1.0+" + "ab" * 6, False))
        self.assertFalse(client_package.client_outdated(pkg, "", True))
        self.assertFalse(client_package.client_outdated(None, "", False))

    def test_dockerfile_ships_the_client_code_the_pool_packs(self):
        text = read(os.path.join(REPO, "Dockerfile"))
        self.assertIn("COPY backend /app/backend", text)
        self.assertIn("COPY app.json /app/app.json", text)


@unittest.skipUnless(shutil.which("git"), "需要 git")
class InstallScriptAfterAutoUpgrade(unittest.TestCase):
    """自动升级换过文件的 git 程序目录：重跑安装脚本能放心覆盖，没有记号时仍然不动有改动的目录。"""

    SCRIPT = os.path.join(REPO, "poolsvc", "install_client.sh")

    def setUp(self):
        self.tmp = H.S.make_tmp_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.up = os.path.join(self.tmp, "up")
        self.dir = os.path.join(self.tmp, "dir")
        self.git(self.tmp, "init", "-q", "-b", "br", self.up)
        os.makedirs(os.path.join(self.up, "backend"))
        with open(os.path.join(self.up, "backend", "cli.py"), "w") as f:
            f.write("v1\n")
        self.git(self.up, "add", "-A")
        self.git(self.up, "commit", "-q", "-m", "one")
        self.git(self.tmp, "clone", "-q", "--branch", "br", self.up, self.dir)
        with open(os.path.join(self.up, "backend", "cli.py"), "w") as f:
            f.write("v2\n")
        self.git(self.up, "commit", "-q", "-am", "two")
        with open(os.path.join(self.dir, "backend", "cli.py"), "w") as f:      # 自动升级换过的文件
            f.write("upgraded\n")

    def git(self, cwd, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=cwd, check=True,
                       capture_output=True)

    def sh(self, body):
        script = '. "%s"\nDIR="%s"; REPO="%s"; BRANCH=br\n%s\n' % (self.SCRIPT, self.dir, self.up, body)
        return subprocess.run(["sh", "-c", script], env=dict(os.environ, SHIFTKEY_INSTALL_NO_MAIN="1"),
                              capture_output=True, text=True, timeout=60)

    def test_marked_dir_is_overwritten_and_marker_removed(self):
        with open(os.path.join(self.dir, ".git", "shiftkey-pool-upgraded"), "w") as f:
            f.write("x\n")
        res = self.sh("fetch_inplace")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(read(os.path.join(self.dir, "backend", "cli.py")), "v2\n")
        self.assertFalse(os.path.exists(os.path.join(self.dir, ".git", "shiftkey-pool-upgraded")))

    def test_unmarked_dirty_dir_is_left_alone(self):
        res = self.sh("fetch_inplace")
        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(read(os.path.join(self.dir, "backend", "cli.py")), "upgraded\n")

    def test_find_program_accepts_marked_dirty_dir_only(self):
        body = 'OS=Linux; REAL_HOME=%s; OLD=""; cand="%s"\nSHIFTKEY_UNIT_DIR=%s\nfind_program\nprintf "%%s" "$PROG_DIR"' % (
            self.tmp, self.dir, self.tmp)
        # find_program 从服务文件和进程里找目录：这里造一个 shiftkey-watch.service 指向它
        with open(os.path.join(self.tmp, "shiftkey-watch.service"), "w") as f:
            f.write("[Service]\nExecStart=/usr/bin/python3 %s/backend/cli.py watch\n" % self.dir)
        res = self.sh(body)
        self.assertEqual(res.stdout.strip(), "")
        with open(os.path.join(self.dir, ".git", "shiftkey-pool-upgraded"), "w") as f:
            f.write("x\n")
        res = self.sh(body)
        self.assertEqual(res.stdout.strip(), self.dir)


class ReportBorrowedOnRerun(unittest.TestCase):
    """重跑接入命令时本机已经借着号：结尾要报「借到了号」，不能报「没借到」。"""

    SCRIPT = os.path.join(REPO, "poolsvc", "install_client.sh")

    def setUp(self):
        self.home = H.S.make_tmp_dir()
        self.addCleanup(shutil.rmtree, self.home, True)
        os.makedirs(os.path.join(self.home, ".shiftkey", "accounts"))

    def account(self, name):
        os.makedirs(os.path.join(self.home, ".shiftkey", "accounts", name))

    def state(self, lease, borrowed):
        with open(os.path.join(self.home, ".shiftkey", "pool-agent.json"), "w", encoding="utf-8") as f:
            json.dump({"lease": lease, "borrowed": borrowed}, f)

    def report(self, before=""):
        script = '. "%s"\nPY="%s"; POOL_URL=https://pool.example.test; BEFORE="%s"\nreport_borrowed\n' % (
            self.SCRIPT, sys.executable, before)
        res = subprocess.run(["sh", "-c", script], capture_output=True, text=True, encoding="utf-8", errors="replace",
                             timeout=60, env=dict(os.environ, HOME=self.home, SHIFTKEY_INSTALL_NO_MAIN="1", SHIFTKEY_WAIT="0"))
        self.assertEqual(res.returncode, 0, res.stderr)
        return res.stdout

    def test_already_borrowed_before_the_rerun_is_reported(self):
        self.account("pool-loopool-02-abc123")
        self.state({"lease_id": "7", "local_name": "pool-loopool-02-abc123"}, ["pool-loopool-02-abc123"])
        out = self.report(before="pool-loopool-02-abc123")
        self.assertIn("借到了号 pool-loopool-02-abc123", out)
        self.assertNotIn("还没借到号", out)

    def test_really_no_lease_still_says_not_borrowed(self):
        self.account("mine")
        self.assertIn("还没借到号", self.report(before="mine"))
        self.state(None, [])
        self.assertIn("还没借到号", self.report(before="mine"))

    def test_lease_that_never_installed_or_missing_account_is_not_borrowed(self):
        self.account("mine")
        self.state({"lease_id": "7", "local_name": ""}, [])
        self.assertIn("还没借到号", self.report(before="mine"))
        self.state({"lease_id": "7", "local_name": "pool-gone"}, ["pool-gone"])      # 记录里有、号文件不在
        self.assertIn("还没借到号", self.report(before="mine"))

    def test_broken_state_file_is_ignored_and_new_account_still_wins(self):
        self.account("mine")
        with open(os.path.join(self.home, ".shiftkey", "pool-agent.json"), "w") as f:
            f.write("{not json")
        self.assertIn("还没借到号", self.report(before="mine"))
        self.account("pool-new-1")
        self.assertIn("借到了号 pool-new-1", self.report(before="mine"))


if __name__ == "__main__":
    unittest.main()
