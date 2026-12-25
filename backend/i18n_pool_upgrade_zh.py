"""号池客户端自动升级文案（中文）：键都以 pool. 开头。"""
ZH = {
    "pool.upgrade_rule": "pool-auto-upgrade 的值只能是 on 或 off",
    "pool.set_auto_upgrade": "客户端自动升级：{v}",
    "pool.upgrade_start": "[{time}] 号池客户端有新版本，开始升级：{frm} -> {to}",
    "pool.upgrade_done": "[{time}] 客户端程序已换成 {to}，自检通过；账号和登录没有动",
    "pool.upgrade_failed": "[{time}] 客户端升级没成功，仍用原来的程序：{why}",
    "pool.upgrade_restarting": "客户端已升级，退出让服务管理器用新程序重启",
    "pool.upgrade_stale_process": "程序文件已是号池的版本 {disk}，但这个 watch 还在跑启动时的 {running}，要重启才生效",
    "pool.upgrade_error": "客户端升级检查出错（{kind}），下个周期再试",
    "pool.upgrade_manual_restart": "客户端程序已升级到新版本，但这个 watch 是手动启动的，不会自己重启。请你自己停掉并重新运行 watch",
}
