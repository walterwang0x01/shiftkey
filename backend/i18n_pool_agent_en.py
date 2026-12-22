"""号池 agent 文案（英文）：归 T18，键都以 pool. 开头。"""
EN = {
    "pool.agent_not_ready": "Pool is not set up: {why}",
    "pool.agent_guard": "[{time}] Pool will not borrow yet: {why}",
    "pool.agent_borrowed": "[{time}] Borrowed account {alias} and switched to it",
    "pool.agent_switched": "[{time}] Switched to account {alias}",
    "pool.agent_keep": "[{time}] Lease renewed, keep using {alias}",
    "pool.agent_stale_over": "[{time}] Borrowed account is already at the switch line, switching now",
    "pool.agent_unreachable": "[{time}] Cannot reach the pool, keep using the current account, retry next cycle",
    "pool.agent_not_yours": "[{time}] Pool says the lease is not yours ({code}); deleted the borrowed account, will borrow again next cycle",
    "pool.agent_no_account": "[{time}] No account to borrow right now, retry next cycle",
    "pool.agent_rejected": "[{time}] Pool rejected the request ({code}); accounts untouched",
    "pool.agent_report_dropped": "[{time}] Pool rejected the usage report ({code}); dropped it, next cycle retries without it",
    "pool.agent_install_failed": "[{time}] Could not import or switch to the borrowed account: {why}",
    "pool.agent_bad_grant": "The lease or credential from the pool is malformed",
    "pool.agent_no_region_profile": "The borrowed account has no Kiro profile in {region}",
    "pool.agent_region_not_changed": "Could not switch the borrowed account to {region}",
    "pool.agent_write_failed": "Cannot write the local account backup",
}
