"""Pool client auto-upgrade messages (English): every key starts with pool."""
EN = {
    "pool.upgrade_rule": "The value of pool-auto-upgrade must be on or off",
    "pool.set_auto_upgrade": "client auto-upgrade: {v}",
    "pool.upgrade_start": "[{time}] A new pool client version is available, upgrading: {frm} -> {to}",
    "pool.upgrade_done": "[{time}] Client program replaced with {to}, self-check passed; accounts and logins untouched",
    "pool.upgrade_failed": "[{time}] Client upgrade did not succeed, still on the old program: {why}",
    "pool.upgrade_restarting": "Client upgraded; exiting so the service manager restarts it on the new program",
    "pool.upgrade_stale_process": "The program files already match the pool ({disk}), but this watch still runs {running} from when it started; it needs a restart",
    "pool.upgrade_error": "The client upgrade check failed ({kind}); it will try again next round",
    "pool.upgrade_manual_restart": "The client program was upgraded, but this watch was started by hand and will not restart itself. Stop it and run watch again",
}
