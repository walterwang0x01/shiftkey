"""角色判断：按两个飞书群的成员决定管理员、查看者、普通（v8 第 9.1、9.2 节）。

规则：同在两个群取管理员；两个群都没有是普通；群成员每次现查，群变了角色随之变。
飞书出错时 FeishuError 原样抛出，不降级成「普通」，也不升级成别的角色。
"""
from __future__ import annotations

ADMIN = "admin"
VIEWER = "viewer"
NORMAL = "normal"


def role_of(open_id, admin_members, viewer_members):
    """由两个群的成员集合判断一个人的角色。"""
    if open_id in admin_members:
        return ADMIN
    if open_id in viewer_members:
        return VIEWER
    return NORMAL


def get_role(client, open_id, admin_chat_id, viewer_chat_id):
    """现查两个群，返回这个人的角色。任一群查询失败就抛 FeishuError。"""
    admins = client.list_chat_members(admin_chat_id)
    viewers = client.list_chat_members(viewer_chat_id)
    return role_of(open_id, admins, viewers)


def all_roles(client, admin_chat_id, viewer_chat_id):
    """每日同步用：一次查两个群，返回 {open_id: 角色}，只含管理员和查看者；其余人是普通。"""
    admins = client.list_chat_members(admin_chat_id)
    viewers = client.list_chat_members(viewer_chat_id)
    result = {oid: VIEWER for oid in viewers}
    result.update({oid: ADMIN for oid in admins})
    return result
