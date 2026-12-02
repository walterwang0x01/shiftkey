"""Backend copy · English. Keys match i18n_zh.ZH."""

EN = {
    # ---- settings validation ----
    "settings.threshold_range": "threshold must be an integer between 10 and 99",
    "settings.order_rule": ("order must be a list of \"email|arn:aws:...\" entries, at most 200 items, "
                            "each at most 300 characters"),
    "settings.skip_rule": ("skip must be a list of \"email|arn:aws:...\" entries, at most 200 items, "
                           "each at most 300 characters"),
    "settings.busy_override_rule": "busy_override must be true or false",
    "settings.update_check_rule": "update_check must be true or false",
    "settings.language_rule": "language must be auto, zh or en",
    "settings.ui_lang_rule": "ui_lang must be zh or en",
    # ---- server routes ----
    "route.no_such_login_flow": "No such login flow",
    "route.bad_account_name": ("Account names may only use letters, digits, dots, dashes and "
                               "underscores, up to 40 characters"),
    "route.account_name_invalid": "Invalid account name",
    "route.unknown_region": "Unknown region",
    "route.unknown_mode": "Unknown mode",
    "region.bad_shape": "That does not look like a region, e.g. us-east-1",
    "route.clear_failed": "Could not clear it",
    "route.no_login_link_yet": "No login link yet",
    "route.incognito_only_when_waiting": "Only a login that is waiting for confirmation can open in an incognito window",
    "route.slot_not_in_pool": "This slot is not in the account pool",
    "route.login_expired": "This login has expired, log in again first",
    "route.pool_refreshing": "Already refreshing, please wait",
    "route.pool_refresh_started": ("Refreshing the credits of every account and region, "
                                   "takes about ten seconds"),
    "route.enabled_not_bool": "enabled must be true or false",
    "route.auto_switch_on": "Automatic switching turned on",
    "route.auto_switch_off": "Automatic switching turned off",
    "route.check_started": "Starting a check, done in a few seconds",
    "route.settings_saved": "Saved",
    "route.feishu_saved": "Feishu webhook saved",
    "route.feishu_not_set": "No Feishu webhook yet",
    "route.feishu_test_sent": "Test message sent",
    "route.feishu_cleared": "Feishu webhook cleared",
    "route.password_required": "Enter a password first",
}
