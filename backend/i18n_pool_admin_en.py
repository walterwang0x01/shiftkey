"""号池 admin 文案（英文）：归 T20，键都以 pool. 开头。"""
EN = {
    "pool.admin_usage": (
        "Usage:\n"
        "  pool push [--alias NAME] [--label LABEL]...  add the current local login to the pool\n"
        "  pool import <file.skex>                      add the accounts in a .skex file\n"
        "  pool list [--limit N]                        show pool accounts\n"
        "  pool devices [--person ID] [--all]           show devices\n"
        "  pool log [--actor ID] [--action NAME] [--target ID] [--from TIME] [--to TIME] [--limit N]\n"
        "  pool revoke <device id>                      revoke a device\n"
        "  pool contribute                              put the local accounts into the pool (create only; a device token is enough)\n"
        "  pool leave                                   tell the pool this device is being uninstalled (it revokes the device and ends its leases)"),
    "pool.admin_bad_alias": "Bad alias: at most 64 characters, and not an email address",
    "pool.admin_bad_label": "Bad label: at most 20 labels, each up to 32 characters of letters, digits, _ or -",
    "pool.admin_bad_limit": "--limit must be an integer from 1 to 500",
    "pool.admin_login_unreadable": "Cannot read the current local login token; log in with kiro-cli first",
    "pool.admin_push_done": "Added to the pool: {alias} ({result}, status {status})",
    "pool.admin_result_created": "created",
    "pool.admin_result_updated": "updated",
    "pool.admin_import_unreadable": "Cannot read this file",
    "pool.admin_import_empty": "No account in the file can be added to the pool",
    "pool.admin_import_done": "Import done: {created} created, {updated} updated, {failed} failed",
    "pool.admin_import_failed_item": "  failed: {name}",
    "pool.admin_import_skipped": "Skipped {count} account(s) with no identity",
    "pool.admin_list_header": "{count} account(s) in the pool",
    "pool.admin_list_row": "{alias}  {status}  used {used}/{limit}  over {overage}  {users} user(s)  labels {labels}{stale}{lend}  {account_id}",
    "pool.admin_stale": "  reading stale",
    "pool.admin_not_lent": "  not lent: {why}",
    "pool.admin_why_needs_relogin": "needs re-login",
    "pool.admin_why_disabled": "disabled",
    "pool.admin_why_stop_line": "reached the stop line",
    "pool.admin_why_no_region": "this account has no Kiro configuration in the device region",
    "pool.admin_why_devices_full": "this account already has {max} devices in use",
    "pool.admin_no_labels": "-",
    "pool.admin_devices_header": "{count} device(s)",
    "pool.admin_device_row": "{name}  {os}  {person}  {revoked}last renew {renew}  using {account}  {device_id}",
    "pool.admin_revoked_tag": "revoked  ",
    "pool.admin_log_header": "{count} record(s)",
    "pool.admin_log_row": "{ts}  {actor}  {action}  {target}",
    "pool.admin_revoke_done": "Revoked device {device_id}: {leases} lease(s) taken back. Online devices drop it within 1 minute; powered-off devices within 1 hour. No account re-login needed",
    "pool.admin_forbidden": "No permission: only admins can run this command",
    "pool.admin_token_rejected": "The pool does not accept this device's token; run pool join again",
    "pool.admin_not_found": "The pool has no such item",
    "pool.admin_invalid": "The pool says the request is invalid ({code})",
    "pool.admin_too_large": "The request is too large",
    "pool.contribute_done": "Put into the pool: {total} local accounts, {created} added, {exists} already in the pool, {failed} failed",
    "pool.contribute_failed_item": "  failed: {name} ({code}){why}",
    "pool.contribute_why_removed_in_pool": ": this account was removed in the pool and will not be put back.",
    "pool.contribute_why_no_refresh_token": ": this account has no long-lived token, so the pool cannot refresh it.",
    "pool.contribute_why_contribute_limit": ": this device has already put enough accounts into the pool.",
    "pool.contribute_why_invalid_request": ": the pool says the request is invalid.",
    "pool.contribute_stale": "This account in the pool is no longer valid. Log in again on the page. Your local account was not touched.",
    "pool.contribute_unknown": "{count} accounts have no readable identity and cannot be put into the pool",
    "pool.leave_not_joined": "This machine has not joined the pool, nothing to tell it",
    "pool.leave_done": "The pool got it: this device is revoked and its leases are ended",
    "pool.contribute_mismatch": "the pool reply does not match the number of accounts sent",
}
