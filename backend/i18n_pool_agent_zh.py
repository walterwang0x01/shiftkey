"""号池 agent 文案（中文）：归 T18，键都以 pool. 开头。"""
ZH = {
    "pool.agent_not_ready": "号池没设好：{why}",
    "pool.agent_guard": "[{time}] 号池暂不借号：{why}",
    "pool.agent_borrowed": "[{time}] 借到号 {alias}，已切换",
    "pool.agent_switched": "[{time}] 已换到号 {alias}",
    "pool.agent_keep": "[{time}] 续租成功，继续用 {alias}",
    "pool.agent_stale_over": "[{time}] 借到的号读数已到换号线，马上换号",
    "pool.agent_unreachable": "[{time}] 连不上号池，继续用当前号，下个周期再试",
    "pool.agent_not_yours": "[{time}] 号池说租约不是你的（{code}），已删本机借来的号，下个周期重新借",
    "pool.agent_no_account": "[{time}] 号池现在没有可借的号，下个周期再试",
    "pool.agent_rejected": "[{time}] 号池拒绝了请求（{code}），号没动",
    "pool.agent_report_dropped": "[{time}] 号池拒绝了用量包（{code}），已丢掉这个包，下个周期不带它重试",
    "pool.agent_install_failed": "[{time}] 导入或切换借来的号失败：{why}",
    "pool.agent_bad_grant": "号池返回的租约或令牌包格式不对",
    "pool.agent_no_region_profile": "借来的号在 {region} 区没有 Kiro 配置",
    "pool.agent_region_not_changed": "借来的号没能切到 {region} 区",
    "pool.agent_write_failed": "写不进本机账号备份",
}
