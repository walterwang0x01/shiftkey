"""每天飞书同步（T10）：停用即吊销，按两个群的成员同步角色（v8 第 9.1 节）。

任务 feishu_sync 每天 UTC 02:00 跑一次。
- 停用：飞书明确说停用的人，吊销他全部设备、收回借出的号、这些号标「需重新登录」、写审计。
- 飞书出错（单人查询或群成员查询）：这一项什么都不改，写日志和一条告警记录，继续别的项。
  飞书出错绝不当成「停用」，也不当成「不在群里」。
- 恢复：本地已停用、飞书里已在职的人置回 active（写 role_sync 审计，设备要重新 join）。
- 角色：同步后管理员会少于 2 人时（routes_admin.ensure_min_admins 判断）不改任何角色，写告警记录。
飞书客户端取 app.services["feishu"]（测试放替身）；缺了按配置建 FeishuClient。
"""
from __future__ import annotations

import logging

from . import alerts, audit, db, roles, routes_admin, scheduler
from .auth import ApiError
from .feishu_client import FeishuClient, FeishuError

log = logging.getLogger("poolsvc")

ACTOR = "system:feishu_sync"
ALERT_FEISHU_FAILED = alerts.FEISHU_SYNC_FAILED     # 这两个类型在 T11 的告警表里有文字，由它发出
ALERT_ADMIN_GROUP_SMALL = alerts.ADMIN_GROUP_SMALL


def register(runner):
    runner.add("feishu_sync", sync_all, daily_at="02:00")


def _client(app):
    svc = app.services.get("feishu")
    if svc is not None:
        return svc
    cfg = app.cfg
    if not (cfg.feishu_app_id and cfg.feishu_app_secret):
        return None
    svc = FeishuClient(cfg.feishu_app_id, cfg.feishu_app_secret)
    app.services["feishu"] = svc
    return svc


def _alert(conn, type_, target, *, now):
    """同类型同对象还有没处理的就不重复写。"""
    if conn.execute("SELECT 1 FROM alerts WHERE type=? AND target=? AND handled=0",
                    (type_, target)).fetchone():
        return
    conn.execute("INSERT INTO alerts(type, target, created_at) VALUES (?,?,?)", (type_, target, now))


def _resolve(conn, type_):
    """这一类告警对应的问题这次没出现：把没处理的标成已处理（T11 不再发）。"""
    conn.execute("UPDATE alerts SET handled=1 WHERE type=? AND handled=0", (type_,))


def revoke_person(conn, person_id: str, *, now: float) -> dict:
    """吊销一个人：设备全部作废、有效租约收回、这些号标需重新登录、人标停用、写审计。"""
    with db.tx(conn):
        leases = conn.execute("SELECT id, account_id FROM leases WHERE person_id=? AND revoked_at IS NULL",
                              (person_id,)).fetchall()
        devices = conn.execute("UPDATE devices SET revoked=1 WHERE person_id=? AND revoked=0",
                               (person_id,)).rowcount
        scheduler.revoke_by_person(conn, person_id, now=now)
        marked = []
        for aid in sorted({a for _, a in leases}):
            if conn.execute("UPDATE accounts SET status='relogin', updated_at=? WHERE id=? AND status='available'",
                            (now, aid)).rowcount:
                marked.append(aid)
        conn.execute("UPDATE people SET status='disabled' WHERE id=?", (person_id,))
        for lid, aid in leases:
            audit.write(conn, ACTOR, "lease_revoke", str(lid), after={"account_id": aid, "person_id": person_id},
                        now=now)
        audit.write(conn, ACTOR, "person_disabled_revoke", person_id,
                    before={"status": "active"},
                    after={"status": "disabled", "devices_revoked": devices, "leases_revoked": len(leases),
                           "accounts_marked_relogin": marked}, now=now)
    return {"devices": devices, "leases": len(leases), "accounts": marked}


def _check_disabled(conn, client, now) -> tuple[list, int]:
    revoked, failed = [], 0
    rows = conn.execute("SELECT id, feishu_id FROM people WHERE status='active' AND feishu_id IS NOT NULL "
                        "ORDER BY id").fetchall()
    for pid, open_id in rows:
        try:
            disabled = client.get_user(open_id)["disabled"]
        except FeishuError as e:
            failed += 1
            log.warning("feishu_sync: user lookup failed type=%s person=%s", type(e).__name__, pid)
            continue
        if disabled:
            revoke_person(conn, pid, now=now)
            revoked.append(pid)
    return revoked, failed


def _reactivate(conn, client, now) -> tuple[list, int]:
    """本地停用的人，飞书里已经是在职：置回 active、写审计。设备不恢复，要重新 sk pool join。
    本地只有这个同步任务会把人置成 disabled，所以「飞书在职」就是恢复的充分条件。"""
    back, failed = [], 0
    rows = conn.execute("SELECT id, feishu_id FROM people WHERE status='disabled' AND feishu_id IS NOT NULL "
                        "ORDER BY id").fetchall()
    for pid, open_id in rows:
        try:
            disabled = client.get_user(open_id)["disabled"]
        except FeishuError as e:
            failed += 1
            log.warning("feishu_sync: user lookup failed type=%s person=%s", type(e).__name__, pid)
            continue
        if not disabled:
            with db.tx(conn):
                conn.execute("UPDATE people SET status='active' WHERE id=?", (pid,))
                audit.write(conn, ACTOR, "role_sync", pid, before={"status": "disabled"},
                            after={"status": "active"}, now=now)
            back.append(pid)
    return back, failed


def _sync_roles(conn, client, cfg, now) -> tuple[list, bool]:
    """返回 (改了角色的人, 是否失败/跳过)。"""
    if not (cfg.feishu_admin_group and cfg.feishu_viewer_group):
        return [], False
    try:
        mapping = roles.all_roles(client, cfg.feishu_admin_group, cfg.feishu_viewer_group)
    except FeishuError as e:
        log.warning("feishu_sync: group lookup failed type=%s", type(e).__name__)
        return [], True
    changed = []
    plan = []     # (人员号, 旧角色, 新角色)
    for pid, open_id, old in conn.execute("SELECT id, feishu_id, role FROM people "
                                          "WHERE status='active' AND feishu_id IS NOT NULL "
                                          "ORDER BY id").fetchall():
        r = mapping.get(open_id, roles.NORMAL)
        new = "user" if r == roles.NORMAL else r
        if new != old:
            plan.append((pid, old, new))
    try:
        with db.tx(conn):
            # 先改成管理员、再移出管理员；移出前问一次最少管理员数，不够就整批回滚
            for pid, old, new in sorted(plan, key=lambda x: x[1] == "admin"):
                if old == "admin":
                    routes_admin.ensure_min_admins(conn, [p for p, o, _ in plan if o == "admin"])
                conn.execute("UPDATE people SET role=? WHERE id=?", (new, pid))
                audit.write(conn, ACTOR, "role_sync", pid, before={"role": old}, after={"role": new}, now=now)
                changed.append(pid)
    except ApiError:
        log.warning("feishu_sync: would leave fewer than %d admins, roles kept", routes_admin.MIN_ADMINS)
        _alert(conn, ALERT_ADMIN_GROUP_SMALL, cfg.feishu_admin_group, now=now)
        return [], False
    _resolve(conn, ALERT_ADMIN_GROUP_SMALL)
    return changed, False


def role_for_login(client, open_id, cfg):
    """登录时现查一次群，返回库里的角色值（admin、viewer、user）；两个群没配置返回 None。
    飞书出错抛 FeishuError。给 T05 之外的调用方用。"""
    if not (cfg.feishu_admin_group and cfg.feishu_viewer_group):
        return None
    r = roles.get_role(client, open_id, cfg.feishu_admin_group, cfg.feishu_viewer_group)
    return "user" if r == roles.NORMAL else r


def sync_all(ctx) -> dict:
    client = _client(ctx.app)
    if client is None:
        log.warning("feishu_sync: feishu not configured, skipped")
        return {"skipped": True}
    reactivated, re_failed = _reactivate(ctx.conn, client, ctx.now)
    revoked, failed = _check_disabled(ctx.conn, client, ctx.now)
    failed += re_failed
    changed, group_failed = _sync_roles(ctx.conn, client, ctx.app.cfg, ctx.now)
    if failed or group_failed:
        _alert(ctx.conn, ALERT_FEISHU_FAILED, "", now=ctx.now)
    else:
        _resolve(ctx.conn, ALERT_FEISHU_FAILED)
    return {"revoked": revoked, "reactivated": reactivated, "role_changed": changed, "lookup_failed": failed, "group_failed": group_failed}
