"""Pool seam texts (English): owned by T01, every key starts with pool."""
EN = {
    "pool.usage": "pool: python3 cli.py pool join | push | import | list | devices | log | revoke | contribute; settings: set pool-sync on|off, set pool-url <https address>",
    "pool.cmd_usage": "usage: python3 cli.py pool join | push | import | list | devices | log | revoke | contribute | leave",
    "pool.not_implemented": "this pool command is not implemented yet",
    "pool.set_sync": "pool sync: {v}",
    "pool.set_url": "pool address: {v}",
    "pool.sync_rule": "the value of pool-sync must be on or off",
    "pool.url_rule": "the pool address must start with https, contain no spaces, be at most 300 characters, or be empty",
    "pool.sync_refused": "cannot turn pool sync on: {why}",
}
