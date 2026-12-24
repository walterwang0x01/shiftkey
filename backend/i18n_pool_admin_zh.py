"""号池 admin 文案（中文）：归 T20，键都以 pool. 开头。"""
ZH = {
    "pool.admin_usage": (
        "用法：\n"
        "  pool push [--alias 别名] [--label 标签]...   把本机当前登录入池\n"
        "  pool import <文件.skex>                      把 .skex 里的账号入池\n"
        "  pool list [--limit N]                        看池里的账号\n"
        "  pool devices [--person 人员号] [--all]       看设备\n"
        "  pool log [--actor 人员号] [--action 动作] [--target 对象] [--from 时间] [--to 时间] [--limit N]\n"
        "  pool revoke <设备号>                         吊销设备\n"
        "  pool contribute                              把本机的号放进号池（只新建，设备令牌就行）\n"
        "  pool leave                                   告诉号池这台设备要卸载了（号池吊销它并收回租约）"),
    "pool.admin_bad_alias": "别名不合格：不超过 64 个字符，不能是邮箱",
    "pool.admin_bad_label": "标签不合格：最多 20 个，每个不超过 32 个字符，只能是字母、数字、下划线、连字符",
    "pool.admin_bad_limit": "--limit 要是 1 到 500 的整数",
    "pool.admin_login_unreadable": "读不到本机当前登录的令牌，先用 kiro-cli 登录",
    "pool.admin_push_done": "已入池：{alias}（{result}，状态 {status}）",
    "pool.admin_result_created": "新建",
    "pool.admin_result_updated": "更新",
    "pool.admin_import_unreadable": "读不了这个文件",
    "pool.admin_import_empty": "文件里没有能入池的账号",
    "pool.admin_import_done": "入池完成：新建 {created} 个，更新 {updated} 个，失败 {failed} 个",
    "pool.admin_import_failed_item": "  失败：{name}",
    "pool.admin_import_skipped": "跳过 {count} 个认不出身份的账号",
    "pool.admin_list_header": "池里共 {count} 个账号",
    "pool.admin_list_row": "{alias}  {status}  已用 {used}/{limit}  超额 {overage}  在用 {users} 人  标签 {labels}{stale}{lend}  {account_id}",
    "pool.admin_stale": "  读数过期",
    "pool.admin_not_lent": "  不借：{why}",
    "pool.admin_why_needs_relogin": "需要重新登录",
    "pool.admin_why_disabled": "已停用",
    "pool.admin_why_stop_line": "已用到停借线",
    "pool.admin_why_no_region": "这个号在设备所在区域没有 Kiro 配置",
    "pool.admin_why_devices_full": "这个号已有 {max} 台设备在用",
    "pool.admin_no_labels": "-",
    "pool.admin_devices_header": "共 {count} 台设备",
    "pool.admin_device_row": "{name}  {os}  {person}  {revoked}最近续租 {renew}  在用 {account}  {device_id}",
    "pool.admin_revoked_tag": "已吊销  ",
    "pool.admin_log_header": "共 {count} 条记录",
    "pool.admin_log_row": "{ts}  {actor}  {action}  {target}",
    "pool.admin_revoke_done": "已吊销设备 {device_id}：收回 {leases} 个租约。在线设备 1 分钟内收回；关机的设备最晚 1 小时。号不用重新登录",
    "pool.admin_forbidden": "无权限：这个命令只有管理员能用",
    "pool.admin_token_rejected": "号池不认这台设备的令牌，先重新运行 pool join",
    "pool.admin_not_found": "号池里没有这一项",
    "pool.admin_invalid": "号池认为请求内容不对（{code}）",
    "pool.admin_too_large": "一次发的内容太大",
    "pool.contribute_done": "放进号池：本机共 {total} 个号，新放入 {created} 个，号池里已有 {exists} 个，失败 {failed} 个",
    "pool.contribute_failed_item": "  失败：{name}（{code}）{why}",
    "pool.contribute_why_removed_in_pool": "：这个号已在号池里被移出，不会再放回去。",
    "pool.contribute_why_no_refresh_token": "：这个号没有长期令牌，号池没法刷新它。",
    "pool.contribute_why_contribute_limit": "：这台设备放进号池的号已经够多了。",
    "pool.contribute_why_invalid_request": "：号池说请求不合法。",
    "pool.contribute_stale": "池里这个号已失效，请在页面重新登录。本机的号没有动。",
    "pool.contribute_unknown": "有 {count} 个号认不出身份，没法放进号池",
    "pool.leave_not_joined": "这台机器没有加入号池，不用告诉号池",
    "pool.leave_done": "号池已收到：这台设备已吊销，租约已收回",
    "pool.contribute_mismatch": "号池的回复和发出的号数对不上",
}
