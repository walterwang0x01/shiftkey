"""号池客户端自动升级：sk watch 每轮在号池同步开着时调一次 run(out)。

流程：问号池「现在要哪个版本」-> 版本不同就从同一个号池地址下载程序包 -> 核对 sha256 和包内容指纹 ->
备份旧程序 -> 换文件 -> 自检 -> 报给号池 -> 让服务重启。任何一步不对就丢掉新包、换回旧程序。

三条安全限制：
  1. 只从已设好的号池地址下载，必须 https（pool_client.base_url 拒绝 http；服务端给的只是路径，格式见 PATH_RE）
  2. 下载后先核对 sha256，再拆包核对内容指纹，对不上就丢掉不装
  3. 换完先自检（能 import、shell 脚本语法对、指纹对），不过就换回备份
只换程序文件（backend/*.py、poolsvc/install_client.sh、app.json）；~/.shiftkey 里的号、设备令牌、kiro-cli 登录一个字节都不碰。
旧程序备份放在 ~/.shiftkey/pool-upgrade-backup/，只留最近一份。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

import i18n
import pool_build
import pool_client
import pool_state
import settings

STATE_FILE = "pool-upgrade.json"
BACKUP_DIR = "pool-upgrade-backup"
CHECK_SECS = 1800               # 两次问号池的间隔
RETRY_FAILED_SECS = 6 * 3600    # 同一个目标版本失败后，隔多久再试
RESTART_CODE = 75               # 升级后让服务管理器重启用的退出码（EX_TEMPFAIL；systemd 的 Restart=on-failure 和 launchd 的 KeepAlive 都会拉起）
PATH_RE = re.compile(r"^/api/v1/client/package/[0-9a-f]{12,64}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")

_FLAGS = {"restart": False, "notice": False}


# —— 状态 ——

def _root(root):
    return root or pool_state.ROOT


def load_state(root=None):
    try:
        with open(os.path.join(_root(root), STATE_FILE), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    return data if isinstance(data, dict) else {}


def save_state(state, root=None):
    base = _root(root)
    os.makedirs(base, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=base, prefix=".pool-upgrade-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
        os.chmod(tmp, 0o600)
        os.replace(tmp, os.path.join(base, STATE_FILE))
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


# —— 重启 ——

def restart_pending():
    """程序文件已经换成新的、但这个进程还是旧代码在跑。"""
    return _FLAGS["restart"]


def managed_by_service():
    """是不是被 systemd（有 INVOCATION_ID）或 launchd（XPC_SERVICE_NAME 是 pool-watch 的标签）管着：是就退出让它重启。"""
    if os.environ.get("INVOCATION_ID"):
        return True
    return "pool-watch" in os.environ.get("XPC_SERVICE_NAME", "")


def take_manual_notice():
    """手动前台跑的 watch 只提醒一次。"""
    if _FLAGS["notice"]:
        return False
    _FLAGS["notice"] = True
    return True


# —— 换文件 ——

def _put(base, rel, content, mode):
    path = os.path.join(base, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".upgrade-tmp"
    with open(tmp, "wb") as f:
        f.write(content)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def _mode(base, rel):
    try:
        return os.stat(os.path.join(base, *rel.split("/"))).st_mode & 0o777
    except OSError:
        return 0o755 if rel.endswith(".sh") else 0o644


def _write_all(base, new, old):
    """把程序包写进 base：逐个文件换名；旧程序里有、新包里没有的 backend/*.py 删掉（指纹要和服务端一致）。"""
    for rel, content in new.items():
        _put(base, rel, content, _mode(base, rel))
    for rel in old:
        if rel not in new:
            try:
                os.remove(os.path.join(base, *rel.split("/")))
            except OSError:
                pass


def _save_backup(root, old, build):
    folder = os.path.join(_root(root), BACKUP_DIR)
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder, mode=0o700)
    for rel, content in old.items():
        _put(folder, rel, content, 0o600)
    with open(os.path.join(folder, "build.txt"), "w", encoding="utf-8") as f:
        f.write(build + "\n")


def _mark_git(base, fp):
    """程序目录是 git 目录时，在 .git 里留一个记号：安装脚本据此知道「改动是自动升级换的」，重装时可以放心覆盖。"""
    git = os.path.join(base, ".git")
    if os.path.isdir(git):
        try:
            with open(os.path.join(git, "shiftkey-pool-upgraded"), "w", encoding="utf-8") as f:
                f.write(fp + "\n")
        except OSError:
            pass


def default_selfcheck(base):
    """换完文件后的自检：新程序在另一个进程里能 import 主要模块，安装脚本语法对。返回 (ok, 原因)。"""
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import cli, pool_agent, pool_client, pool_upgrade, pool_build;"
            " print(pool_build.local_build())")
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    try:
        res = subprocess.run([sys.executable, "-c", code, os.path.join(base, "backend")], cwd=base, env=env,
                             capture_output=True, text=True, timeout=90)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, "selfcheck_run:" + type(exc).__name__
    if res.returncode != 0 or not res.stdout.strip():
        return False, "selfcheck_import:" + (res.stderr.strip().splitlines() or ["?"])[-1][:120]
    script = os.path.join(base, "poolsvc", "install_client.sh")
    if os.path.isfile(script):
        try:
            sh = subprocess.run(["sh", "-n", script], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError) as exc:
            return False, "selfcheck_sh:" + type(exc).__name__
        if sh.returncode != 0:
            return False, "selfcheck_sh_syntax"
    return True, ""


def apply_package(offer, data, base, root, selfcheck=None):
    """核对并换上程序包。返回 (ok, 原因)。失败时 base 里的程序保证已换回原样。"""
    if hashlib.sha256(data).hexdigest() != offer["sha256"]:         # 限制 2：下载内容的指纹不对，丢掉
        return False, "sha256_mismatch"
    try:
        new = pool_build.unpack(data)
    except ValueError as exc:
        return False, "bad_package:%s" % exc
    if pool_build.fingerprint(new) != offer["fp"]:                   # 限制 2：包里的文件和宣称的版本对不上
        return False, "fingerprint_mismatch"
    old = pool_build.collect(base)
    try:
        _save_backup(root, old, pool_build.build_id(old))
    except OSError as exc:
        return False, "backup_failed:%s" % type(exc).__name__       # 备份不了就不换
    why = ""
    try:
        _write_all(base, new, old)
        ok, why = (selfcheck or default_selfcheck)(base)             # 限制 3：自检
        if ok and pool_build.fingerprint(pool_build.collect(base)) != offer["fp"]:
            ok, why = False, "written_mismatch"
    except OSError as exc:
        ok, why = False, "write_failed:%s" % type(exc).__name__
    except Exception as exc:                                         # 自检本身出意外也当没过
        ok, why = False, "selfcheck_error:%s" % type(exc).__name__
    if ok:
        _mark_git(base, offer["fp"])
        return True, ""
    try:
        _write_all(base, old, new)                                   # 换回旧程序
    except OSError:
        return False, why + ";rollback_failed"
    if pool_build.fingerprint(pool_build.collect(base)) != pool_build.fingerprint(old):
        return False, why + ";rollback_mismatch"
    return False, why


# —— 主流程 ——

def _offer(data):
    """号池给的升级信息 -> 合格的 dict；格式不对返回 None。"""
    if not isinstance(data, dict):
        return None
    fp, sha, path, size, build = (data.get("fp"), data.get("sha256"), data.get("path"), data.get("size"),
                                  data.get("build"))
    if not (isinstance(fp, str) and HEX64.match(fp) and isinstance(sha, str) and HEX64.match(sha)
            and isinstance(path, str) and PATH_RE.match(path) and isinstance(build, str) and len(build) <= 40
            and isinstance(size, int) and 0 < size <= pool_build.MAX_PACKAGE):
        return None
    return {"fp": fp, "sha256": sha, "path": path, "size": size, "build": build}


def _agent_busy(root):
    """小代理正在装号、或号刚装失败时先不升级，等这一轮过去。"""
    try:
        import pool_agent
        st = pool_agent.load_state(root)
    except Exception:
        return False
    lease = st.get("lease")
    return bool(st.get("install_failed") or st.get("login_failed") or (lease and not lease.get("local_name")))


def _flush_report(state, root, context):
    """补发还没送达的升级结果。"""
    rep = state.get("pending_report")
    if not isinstance(rep, dict):
        return
    res = pool_client.client_upgrade_report(rep["result"], rep["from"], rep["to"], rep.get("why", ""),
                                            root=root, context=context)
    if res.kind in (pool_client.OK, pool_client.REJECTED, pool_client.NOT_YOURS):   # 被明确拒绝也不再重发
        state.pop("pending_report", None)
        save_state(state, root)


def run(out, root=None, context=None, clock=time.time, program=None, selfcheck=None):
    """每轮调一次。返回 None；出错只写一行或静默，绝不抛到 watch 外面。"""
    if _FLAGS["restart"]:
        return
    root = _root(root)
    state = load_state(root)
    try:
        _flush_report(state, root, context)
        if not settings.pool_auto_upgrade(root):
            return
        now = clock()
        if now - float(state.get("last_check") or 0) < CHECK_SECS or _agent_busy(root):
            return
        state["last_check"] = now
        save_state(state, root)
        res = pool_client.client_latest(root=root, context=context)
        offer = _offer(res.data) if res.kind == pool_client.OK else None
        base = program or pool_build.program_dir()
        mine = pool_build.collect(base)
        if offer is None:
            return
        if offer["fp"] == pool_build.fingerprint(mine):
            # 磁盘上已是号池的版本，但这个进程启动时是旧的（升级成功后没重启，或有人直接更新了目录）：
            # 不用再下载，直接走重启（服务管理器拉起；手动跑的提醒一次），请求头带上待重启的版本
            running, disk = pool_build.local_build(), pool_build.build_id(mine)
            if running and running != disk:
                _FLAGS["restart"] = True
                pool_build.set_pending(disk)
                out(i18n.t("pool.upgrade_stale_process", running=running, disk=disk))
            return
        failed = (state.get("failed") or {}).get(offer["fp"])
        if isinstance(failed, (int, float)) and now - failed < RETRY_FAILED_SECS:
            return
        frm = pool_build.build_id(mine)
        stamp = time.strftime("%H:%M:%S", time.localtime(now))
        out(i18n.t("pool.upgrade_start", time=stamp, frm=frm, to=offer["build"]))
        ok, why = _download_and_apply(offer, base, root, context, selfcheck)
        if why == "unreachable":        # 连不上不算升级失败：不记、不报，下个周期再问
            return
        if ok:
            _FLAGS["restart"] = True
            pool_build.set_pending(offer["build"])
            state["failed"] = {}
            out(i18n.t("pool.upgrade_done", time=stamp, to=offer["build"]))
        else:
            state.setdefault("failed", {})[offer["fp"]] = now
            out(i18n.t("pool.upgrade_failed", time=stamp, why=why))
        state["pending_report"] = {"result": "ok" if ok else "failed", "from": frm, "to": offer["build"], "why": why}
        save_state(state, root)
        _flush_report(state, root, context)
    except pool_client.PoolClientError:
        return


def _download_and_apply(offer, base, root, context, selfcheck):
    res = pool_client.download(offer["path"], max_bytes=offer["size"], root=root, context=context)
    if res.kind == pool_client.UNREACHABLE:
        return False, "unreachable"
    if res.kind != pool_client.OK:
        return False, "download_failed:%s" % (res.code or res.kind)
    if len(res.data) != offer["size"]:
        return False, "size_mismatch"
    return apply_package(offer, res.data, base, root, selfcheck)
