"""每天飞书同步（T10）：停用即吊销，按两个群的成员同步角色（v8 第 9.1 节）。

任务 feishu_sync 每天 UTC 02:00 跑一次。
- 停用：飞书明确说停用的人，吊销他全部设备、收回借出的号、这些号标「需重新登录」、写审计。
- 飞书出错（单人查询或群成员查询）：这一项什么都不改，写日志和一条告警记录，继续别的项。
  飞书出错绝不当成「停用」，也不当成「不在群里」。
- 角色：管理员群少于 2 人时不同步任何角色（保留原角色），写告警记录。
飞书客户端取 app.services["feishu"]（测试放替身）；缺了按配置建 FeishuClient。
"""
from __future__ import annotations

import logging

from . import audit, db, roles, scheduler
from .feishu_client import FeishuClient, FeishuError

log = logging.getLogger("poolsvc")

ACTOR = "system:feishu_sync"
MIN_ADMINS = 2
ALERT_FEISHU_FAILED = "feishu_sync_failed"     # 约定表之外的两个告警类型，T11 按需展示
ALERT_ADMIN_GROUP_SMALL = "admin_group_small"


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


def _sync_roles(conn, client, cfg, now) -> tuple[list, bool]:
    """返回 (改了角色的人, 是否失败/跳过)。"""
    if not (cfg.feishu_admin_group and cfg.feishu_viewer_group):
        return [], False
    try:
        mapping = roles.all_roles(client, cfg.feishu_admin_group, cfg.feishu_viewer_group)
        admin_count = sum(1 for r in mapping.values() if r == roles.ADMIN)
    except FeishuError as e:
        log.warning("feishu_sync: group lookup failed type=%s", type(e).__name__)
        return [], True
    if admin_count < MIN_ADMINS:
        log.warning("feishu_sync: admin group has %d members, roles kept", admin_count)
        _alert(conn, ALERT_ADMIN_GROUP_SMALL, cfg.feishu_admin_group, now=now)
        return [], False
    changed = []
    with db.tx(conn):
        for pid, open_id, old in conn.execute("SELECT id, feishu_id, role FROM people "
                                              "WHERE status='active' AND feishu_id IS NOT NULL "
                                              "ORDER BY id").fetchall():
            r = mapping.get(open_id, roles.NORMAL)
            new = "user" if r == roles.NORMAL else r
            if new != old:
                conn.execute("UPDATE people SET role=? WHERE id=?", (new, pid))
                audit.write(conn, ACTOR, "role_sync", pid, before={"role": old}, after={"role": new}, now=now)
                changed.append(pid)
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
    revoked, failed = _check_disabled(ctx.conn, client, ctx.now)
    changed, group_failed = _sync_roles(ctx.conn, client, ctx.app.cfg, ctx.now)
    if failed or group_failed:
        _alert(ctx.conn, ALERT_FEISHU_FAILED, "", now=ctx.now)
    return {"revoked": revoked, "role_changed": changed, "lookup_failed": failed, "group_failed": group_failed}
