# ShiftKey

Unofficial. Not affiliated with or endorsed by Amazon, AWS or Kiro. Kiro is a
trademark of Amazon.com, Inc. or its affiliates.

ShiftKey is a Kiro Crew sidebar app that stores several `kiro-cli` logins,
switches between them by hand, and shows the credits left for each account and
each Kiro region.

## What it does

- Saves the `kiro-cli` login of every account you add.
- Switches the account and the Kiro region by hand, and checks the login right
  after a switch: when it did not take, the old login is put back exactly as it
  was and the sentence goes into "Recent". It can also switch automatically (off
  by default): when the current slot reaches the threshold
  (95% by default), it first waits for the kiro-cli chat in a terminal to close
  and for Kiro Crew tasks to finish, checking the credits once a minute, then
  moves to a slot that still has credits. In the auto-switch card you choose
  which slot to pick: list order (the default) or the slot with the most credits
  left. You can drag a row of that list to a new place, or use the up and down
  buttons. The list marks the slot in use as "Now" and the next one as "Next";
  with list order it starts from the row below "Now", goes down to the last row
  and wraps back to the first. Rows marked skipped, at the switch line, expired
  or without Kiro are not picked; if the "Now" row is skipped, it starts from the
  first row. If nothing goes idle by 98%, it stops waiting, switches anyway and
  tells you. When it switches without waiting, tasks Kiro Crew is running may
  fail or keep using the old account for a while, and a kiro-cli chat open in a
  terminal has to be closed and opened again. When an automatic switch does not
  take and the old login comes back, you also get a reminder, at most once a day
  per slot. Next to "skipped" in that order list you can also tick "Use to 100%":
  a ticked slot is switched away only at 100%, and its usage is read once a
  minute after it passes the switch line (the "nearly used up" reminders still
  come at the line). At the 100% moment the chat running then may be blocked
  once; if overage is on, usage beyond the limit costs extra. After an upgrade
  the limit grows, so the slot has room again. Unticked by default; unticked
  slots switch at the line, as before.
- Each saved account can carry a short note. Write it in the "···" menu of that
  row: at most 30 characters, kept on this computer only, included when you
  export, and ignored by older versions when they import it.
- Each account also has a usage chart: in the "···" menu of that row, "Usage
  chart" shows the last 7 or 30 days. It reads the same `daily.json` as the
  "Export usage" button under the account table. The numbers start on the day
  ShiftKey began keeping them; this is the reading ShiftKey saw, not a bill, and
  a day with no reading stays blank. Data from before 1.2.0 only goes back 8
  days (it was filled in from `history.json`).
- Shows the credits left and the overage estimate for each account and region,
  and forecasts when each slot will reach your switch line, estimated from the
  last 2 hours' pace.
- Sends a reminder when a slot reaches 95%, runs out, or starts overage. It also
  reminds you when a saved login expires, at most once a day per account; the
  text shows only the account name, never the email.
- A one-click self-check covers the kiro-cli command, the login, the Kiro
  region, the network, the Kiro Crew gateway, the Kiro Crew chats, the config
  directory permissions, expired backups, backup encryption, and the running
  processes.
- A second computer that only has `kiro-cli` can run a small standalone script to
  export its login as a ShiftKey export file, then you import it here with
  "Import" (macOS, Linux and Windows).

## Kiro Crew chats

From 1.2.2 ShiftKey asks Kiro Crew to show the chats you opened (`slots:user`):
the ones you started yourself, and the ones your agents start with
`session_create`. Chats opened by scheduled tasks and by other apps stay
invisible. It can read each chat's title and a short summary such as the last
message, but not the whole transcript. ShiftKey uses them only to tell whether
a chat is running, and keeps just the counts: a title is shown only in the
confirmation box for a manual switch, and is not stored, written to logs or
sent anywhere; Feishu and bell notifications never contain it.

A fresh install (uninstall, then install) is treated as approving this
permission. When you update in place from the app page, Kiro Crew holds the new
permission back until you click "Approve new permissions" on ShiftKey's app
details page. Until it is approved, automatic switching waits until 98% before
it switches, and every manual switch asks you first.

Switching by hand: when Kiro Crew has chats running, or the chats cannot be
seen, ShiftKey lists them first and asks whether to switch anyway.

## Kiro Crew 0.17+ account sync

Newer Kiro Crew runs chats on its own engine and reads its own encrypted login
vault instead of `kiro-cli`'s database. From 1.11.1 ShiftKey declares a
`backend.hooks.on_startup` / `on_shutdown` hook that keeps the Crew login vault in
step with the active `kiro-cli` login on both macOS and Windows (refreshing the
access token before it expires and never copying refresh tokens into Crew, so
`kiro-cli` token rotation is not disturbed). On macOS the sync loop runs in the
gateway process (outside the app backend's sandbox); on Windows it uses a
cross-platform file lock (`msvcrt`) so only one sync loop runs per user. When
ShiftKey is disabled or uninstalled, or Kiro Crew exits, the hook stops its sync loop.

## Who it is for

Your own accounts, or accounts your organization gives you, for example one
personal account and one work account. Do not use it to get around credit
limits, and do not use other people's accounts. Check that your Kiro plan terms
allow this before you use it. Automatic switching only moves between accounts
you are allowed to use; check that your Kiro plan terms allow it first. You use
it at your own risk.

## Requirements

- macOS, or Windows 10/11
- Kiro Crew
- `kiro-cli`
- Google Chrome (on Windows, Microsoft Edge also works as a fallback)

On Windows, no administrator rights are needed. The backend uses the Windows
PowerShell that ships with Windows for process listing and toast notifications.
On Windows, switching accounts and switching Kiro regions both write the
`kiro-cli` database atomically (no POSIX pseudo-terminal needed).

"Log in a new account" has an optional company sign-in link. If your company
gave you the account (IAM Identity Center), fill in the link, for example
`https://your-company.awsapps.com/start/`, and its region. ShiftKey remembers
them in `~/.shiftkey/login.json` on macOS/Linux, or
`%USERPROFILE%\.shiftkey\login.json` on Windows. You can clear them in the
same box. For a personal account (AWS Builder ID), leave the link empty.

"Log in a new account" and "Log in again" open a private browser window: Chrome
incognito on macOS/Linux, and on Windows Chrome incognito first, falling back
to Microsoft Edge InPrivate when Chrome is not found. If neither browser is
found, ShiftKey says so and offers the copy-link hint. On macOS the first time,
macOS asks whether Kiro Crew may control Chrome; choose OK. On Windows there is
no Automation permission prompt; ShiftKey starts the browser with
`--incognito` or `--inprivate` and closes the process it started by PID when
the login ends. The interface comes in Chinese and English; by default it
follows the language of Kiro Crew. Kiro Crew runs the backend with its own
Python, which already includes the `cryptography` package. Nothing else needs
to be installed.

### Known limitations on Windows

- The backup key file is protected with DPAPI for the current Windows user
  (`%USERPROFILE%\.shiftkey\backup-key.dpapi`). Another Windows user cannot
  decrypt those backups; use Export/Import to move accounts.
- `backend/cli.py watch` is Linux-only. On Windows use the in-app automatic
  switch instead.
- Pool server (`poolsvc`) deployment targets Linux servers; pool Python tests
  require POSIX 0600 permission bits and run in the Ubuntu CI job.

## Install

```
kirocrew app install https://github.com/walterwang0x01/shiftkey.git --ref main
kirocrew app enable shiftkey
```

Enabling for the first time opens an authorization window. A third-party app
runs with the same permissions as Kiro Crew and has no sandbox. Install only
apps you trust.

## Update

When a new version is published, ShiftKey shows a line under the header with
the version. The commands it offers are:

```
kirocrew app disable shiftkey
kirocrew app uninstall shiftkey
kirocrew app install https://github.com/walterwang0x01/shiftkey.git --ref main
kirocrew app enable shiftkey
```

Uninstalling does not delete the backups in `~/.shiftkey`.

## Export a login on another Mac

When another Mac only has `kiro-cli` and not Kiro Crew or ShiftKey, you can
carry a login over with one small script instead of signing in again by hand.

1. Get the script on that Mac: copy `extras/shiftkey_export_login.py` from this
   repository (AirDrop, a USB stick, or download it from the v1.6.0 page on
   GitHub). First sign in with `kiro-cli` there, and pick a Kiro region with
   `kiro-cli profile`. This needs a `kiro-cli` version that keeps the login in
   its database; which version that started was not checked. Do not use
   `kiro-cli` while the script runs.
2. Run it in the folder that holds the script:

   ```
   /usr/bin/python3 -m venv ~/shiftkey-export-venv && ~/shiftkey-export-venv/bin/pip install --only-binary=:all: cryptography==48.0.1 && ~/shiftkey-export-venv/bin/python shiftkey_export_login.py
   ```

   If you have `uv` on that Mac, this also works:

   ```
   uv run --with cryptography==48.0.1 shiftkey_export_login.py
   ```

   If a window asks you to install the command line developer tools, install
   them and run the same command again. If `/usr/bin/python3` is older than
   3.9, install a newer Python first (python.org, or `brew install python`).
   `--only-binary=:all:` makes pip stop with an error instead of compiling
   when there is no ready wheel. The script asks for a password twice and then
   writes `shiftkey-<date>-<time>.skex` into Downloads. The script does not
   change `kiro-cli`'s data itself, but `kiro-cli whoami` may refresh the
   login. Kiro Crew's code says the `kiro-cli` database is in WAL mode (not
   measured here), so reading it with SQLite may leave `-wal` and `-shm` files
   next to it; the `kiro-cli` data itself is not changed. The account name is
   the part of the email before `@`; use `--name` to change it.
3. Copy the `.skex` file back to this Mac, click "Import" in ShiftKey, choose
   the file and enter the password. When it is done, delete the `.skex` file on
   both Macs, and delete that venv on the other one
   (`rm -rf ~/shiftkey-export-venv`).

### On Linux

The same three steps work; only the places and the command differ.

1. Get the script on that computer: copy `extras/shiftkey_export_login.py` from
   a version that supports Linux and Windows (v1.6.0 and older only know
   macOS). Sign in with `kiro-cli` there first, and pick a Kiro region with
   `kiro-cli profile`. Do not use `kiro-cli` while the script runs.
2. Run it in the folder that holds the script:

   ```
   python3 -m venv ~/shiftkey-export-venv && ~/shiftkey-export-venv/bin/pip install --only-binary=:all: cryptography==48.0.1 && ~/shiftkey-export-venv/bin/python shiftkey_export_login.py
   ```

   If you have `uv` on that computer, this also works:

   ```
   uv run --with cryptography==48.0.1 shiftkey_export_login.py
   ```

   This needs Python 3.9 or newer; check with `python3 --version` first (on 3.6
   the script stops at line 14 with a syntax error and never reaches the
   "Python too old" message). On Debian and Ubuntu install `python3-venv` first
   (`sudo apt install python3 python3-venv`). The script asks for a password
   twice and then writes `shiftkey-<date>-<time>.skex` into `~/Downloads` (into
   `~` when there is no Downloads folder).
3. Copy the `.skex` file back to the Mac that runs ShiftKey, click "Import",
   choose the file and enter the password. Then delete the `.skex` file on both
   computers, and delete that venv on the other one
   (`rm -rf ~/shiftkey-export-venv`).

On Linux the `kiro-cli` data directory is `$XDG_DATA_HOME/kiro-cli`, or
`~/.local/share/kiro-cli` when that variable is unset, empty, or not an absolute
path. This was not measured on a real Linux machine: the location comes from
Kiro Crew's code notes and the `kiro-cli` documentation.

### On Windows

The same three steps work; only the places and the command differ.

1. Get the script on that computer: copy `extras/shiftkey_export_login.py` from
   a version that supports Linux and Windows (v1.6.0 and older only know
   macOS). Sign in with `kiro-cli` there first, and pick a Kiro region with
   `kiro-cli profile`. Do not use `kiro-cli` while the script runs.
2. Run it in the folder that holds the script, in Command Prompt (`cmd`), not in
   PowerShell:

   ```
   python -m venv "%USERPROFILE%\shiftkey-export-venv" && "%USERPROFILE%\shiftkey-export-venv\Scripts\pip" install --only-binary=:all: cryptography==48.0.1 && "%USERPROFILE%\shiftkey-export-venv\Scripts\python" shiftkey_export_login.py
   ```

   If you have `uv` on that computer, this also works:

   ```
   uv run --with cryptography==48.0.1 shiftkey_export_login.py
   ```

   This needs Python 3.9 or newer; when you install it from python.org, tick
   "Add python.exe to PATH". If Command Prompt says it cannot find `python`,
   replace the first `python` in the command with `py -3`. cryptography 48.0.1
   has no ready wheel for Windows on ARM, so `--only-binary=:all:` stops with
   an error on such a computer (not tried). The script asks for a password twice
   and then writes
   `shiftkey-<date>-<time>.skex` into `%USERPROFILE%\Downloads`.
3. Copy the `.skex` file back to the Mac that runs ShiftKey, click "Import",
   choose the file and enter the password. Then delete the `.skex` file on both
   computers, and delete that venv on the other one
   (`rmdir /s /q "%USERPROFILE%\shiftkey-export-venv"`).

On Windows the `kiro-cli` data directory is `%LOCALAPPDATA%\kiro-cli`, or
`%USERPROFILE%\AppData\Local\kiro-cli` when that variable is unset or empty.
This was not measured on a real Windows machine either: the Windows build of
`kiro-cli` 3.10.2 has no `LOCALAPPDATA` string in it, but it does call
`SHGetKnownFolderPath`, so changing the environment variable may not move its
database (inference, not measured).

The `.skex` file holds credentials that can sign in directly. Keep it like a
password and do not send it in a chat or by email; use a new password that you
only use here.

Using the same account on two Macs may sign the other one out and ask you to
sign in again (not measured). Import goes by which account a backup is, not
just by its name: an account that is already here (same email and same company
sign-in link) is not imported again. One with the same name but a different
login is imported under a new name (`name-2`, `name-3`, and so on). When
Import cannot tell which account a backup is (no email in it), it goes by name
and skips a name that is already here. Names that are not allowed, and
accounts that could not be written, are listed in the result.

## Data and security

- Backups live in `~/.shiftkey` (directory mode 700, files mode 600). They
  contain login credentials. Treat them like a password.
- The login tokens in a backup are encrypted with a key that lives in the login
  keychain (entry `shiftkey-backup-key`). If that entry is deleted, the backups
  cannot be decrypted and you have to log in again. Export files are encrypted
  separately with the password you set.
- 1.2.0 encrypts the backups the first time it starts, and 1.1.0 cannot read
  encrypted backups. To go back to 1.1.0, export your accounts in 1.2.0 first.
  After you install 1.1.0, delete those backups on the page, then import the
  export file. 1.1.0 skips backups whose names already exist.
- `~/.shiftkey/login.json` holds the company sign-in link and region you
  entered. It is not a password.
- `~/.shiftkey/settings.json` holds your preferences. If you set a Feishu
  webhook, the webhook URL is stored there — anyone who gets it can post to
  your group. Treat it like a password.
- The script `extras/shiftkey_export_login.py` is a standalone file: ShiftKey
  never runs it, you only run it by hand on the other computer.
- Export files are encrypted with the password you set. Do not send them to
  anyone, and do not commit them to git.
- ShiftKey reads and writes the local database of `kiro-cli`,
  `~/Library/Application Support/kiro-cli/data.sqlite3` (the login tokens and the
  selected Kiro region), with the system `sqlite3` command. Current `kiro-cli`
  versions keep the login there.
- It also reads and writes three keychain items: the two that older `kiro-cli`
  versions used (`kirocli:odic:token` and `kirocli:odic:device-registration`)
  and ShiftKey's own backup key `shiftkey-backup-key`.
- It connects to `management.us-east-1.kiro.dev` and
  `management.eu-central-1.kiro.dev` to read the regions and credits of an
  account, and to `oidc.<region>.amazonaws.com` to refresh the login stored by
  `kiro-cli`. Requests identify the client as ShiftKey. It sends no model
  requests.
- "Log in a new account" and "Log in again" run `kiro-cli login`, which goes
  online by itself, and open the AWS sign-in page it gives in a Chrome incognito
  window. Only `*.awsapps.com` and `device.sso.<region>.amazonaws.com` pages are
  opened.
- The self-check does a TLS handshake to port 443 of the `management` and
  `oidc` hosts above and times it. It sends no data.
- It calls the local Kiro Crew gateway: `/api/apps/shiftkey/token`,
  `/api/chat/slots`, `/api/status`, `/api/sessions/usage` and
  `/api/notifications/push`.
- If you set a Feishu webhook, it also connects to `open.feishu.cn` or
  `open.larksuite.com` to send the same reminders to your Feishu group.
- Once a day it connects to `api.github.com` to check whether a new version
  was published. You can turn this off in the reminders panel.
- It runs these local commands: `kiro-cli`, `/usr/bin/security`,
  `/usr/bin/pgrep` (to see whether a kiro-cli chat is open in a terminal),
  `sqlite3` and `osascript` (to open and close the Chrome window and to show
  system notifications).

## Show credits in the menu bar (optional)

ShiftKey writes `~/.shiftkey/state.json` (mode 600; it holds no token, no email
and no ARN): which slot is in use, how much each slot has used and which one is
next. To see the credits in the menu bar at the top of the screen, install
SwiftBar (`brew install swiftbar`, free), pick a plugin folder in its settings,
and put `extras/swiftbar/shiftkey.1m.sh` from this repository into it with the
execute bit set (`chmod +x`). The `1m` in the name means it refreshes once a
minute; ShiftKey updates the credits about every 10 minutes.

## One switching tool per machine

Use only one account switching tool on a machine at a time. They all switch the
same `kiro-cli` login.

## Auto switch on a server without Kiro Crew

`python3 backend/cli.py watch` runs the auto switch in the foreground, with no web page and no Kiro Crew. It only switches when auto switch is turned on in the settings; otherwise it just prints a line and keeps watching. Ctrl+C or SIGTERM stops it. Do not run it together with the auto switch in the web page. Turn on only one of them. As a service, copy `deploy/shiftkey-watch.service` to `~/.config/systemd/user/`, fix the path in `ExecStart`, then run `systemctl --user daemon-reload && systemctl --user enable --now shiftkey-watch`. Read the log with `journalctl --user -u shiftkey-watch -f`.

Settings from the command line: `python3 backend/cli.py settings` prints the auto switch, threshold, manual switch gate and hidden accounts. `set auto-switch on|off`, `set threshold <10-99>` and `set manual-gate on|off` change them. A bad value exits with 1, wrong usage with 2.

## Pool: device token mode

By default (`central`) the pool keeps each account's long-lived refresh token, refreshes it every 5 minutes
from the pool server and hands devices only a short-lived access token. In **device token mode** (`device`)
the account signs in and refreshes on the target machines instead; the pool only stores, lends and manages it.

- **Switch**: global default `token_mode` (`central` or `device`) via `PUT /api/v1/admin/config` or
  "Token mode settings" on the Accounts page; per-account override in the account's "Token mode…" menu
  (follow global / central / device). `device_fail_devices` (N, default 2) and `device_fail_window_secs`
  (W, default 3600) control when an account is marked "needs re-login".
- **Sign in on a machine**: on People & devices or Servers, pick an online machine, choose "Sign in on this
  machine" and an account (or "new account"). The machine runs a Kiro device-code sign-in locally and the
  page shows the link, the code (only to the browser session that started it), the time left and the status;
  it can be cancelled. On success the full token bundle is uploaded once, stored encrypted with `pool.key`,
  and other machines that borrow the account get the bundle directly without signing in again.
- **Where refresh happens**: the pool never refreshes or uses the token of a device-mode account. On the
  target machine kiro-cli refreshes it when used; the ShiftKey client also refreshes it once with the local
  long-lived token and the local OIDC registration when the access token is expired while reading quota
  before a renewal (same as for your own accounts). Both happen on the target machine, and the newer bundle
  is pushed back to the pool in the same cycle; the pool keeps it only if its access token expires later.
- **Failures**: the pool cannot check a device-mode account itself. It is marked "needs re-login" only when
  N different machines report a failed sign-in within W seconds; a single failing machine is only paused.
  Recover it with "Sign in on a machine" from the Accounts page.
- **Risk**: the full long-lived token lands on every machine that ever used the account. A compromised
  machine leaks the account, and switching back to `central` cannot take back tokens already on machines.
  The Accounts page lists the machines that received the full bundle.
- **Clean-up on the machine**: when a full-bundle lease is taken back (lease revoked or mismatched, person
  or machine revoked) or the account is removed from the pool, the client deletes the borrowed backup and, if
  kiro-cli is signed in to that account, switches kiro-cli back to the machine's own account (when it has
  exactly one) or signs it out, so the long-lived token no longer stays in the local kiro-cli login. Limits:
  a machine that is offline, or never runs `sk watch` again, never hears about it and keeps the token; on
  macOS an older copy in the system keychain is not removed.
  `sk pool leave` (run by the install script's uninstall and `--restore`) does the same clean-up before it
  tells the pool, whether or not the pool is reachable. If that clean-up could not run (machine was offline
  and then uninstalled by hand, state lost), the `~/.shiftkey-pool-after-*` folder and the
  `*.pool-after-*` kiro-cli files left by `--restore` may still hold a borrowed long-lived token; delete them.
  If the account was signed in again elsewhere with a new OIDC registration, the client installs the new
  bundle into kiro-cli at its next renewal, and the pool rejects pushes made with the old registration.
- **Revoking**: when a revoked machine (or any machine of a revoked person) ever received a full bundle, the
  revoke reply lists those accounts (`full_token_accounts`) and its notice says their long-lived tokens are
  already on that machine; sign those accounts in again on another machine. Otherwise the reply is unchanged.
- **Mode switch confirmation**: the client reports in each renewal which bundle kiro-cli actually holds
  (`credential_kind`). The pool keeps resending the bundle for the new mode until the report matches, so a lost
  reply or a failed install does not leave a full bundle behind or a short one on a device-mode account.
  After switching an account to `device`, every machine currently holding it gets the full bundle within about
  one renewal period.
- **If refresh does invalidate the old long-lived token** (the assumption this mode relies on fails):
  a machine whose kiro-cli is rejected first installs the newer bundle it already holds as a backup and reads
  again; it only reports a failure when that bundle is rejected too. Machines that have nothing newer report
  failures, and once N of them do, the account is marked "needs
  re-login". As soon as a machine with the newer bundle pushes it back, the pool restores the account to
  available (audited as `account_recovered`, version only). Automatic recovery happens at most once per
  cooldown: if N machines report failures again within 24 hours of a recovery (and never sooner than
  `device_fail_window_secs`), the account is still marked "needs re-login" and the `token_invalid` alert is
  still raised, but it is no longer restored automatically, and the pool logs a warning that the assumption may
  not hold. An admin clears it by signing the account in again (on a machine from the web UI, through the
  pool's own login, or by re-importing it); that also ends the cooldown. Two machines sharing the account may also keep
  handing it back and forth, each losing it for up to one renewal period (about 10 minutes).
- **Target machine clocks must be accurate.** Bundle versions are the access-token expiry written by the
  target machine's own clock. The pool rejects a pushed bundle or a local sign-in result whose expiry is more
  than 2 hours ahead of the pool's clock (`bad_expiry`; the sign-in shows "the target machine's clock may be
  wrong"), so a machine whose clock is off by more than about 1 hour cannot push back or sign in. A machine
  whose clock runs fast by less than that can hold the stored version for at most about 1 hour.
- Re-signing in an account that followed the global default pins it to `device`.
- A local sign-in runs inside the `sk watch` cycle and can block it for up to 15 minutes (the code's
  lifetime); lease revocations and upgrade checks are handled after it ends.
- **New accounts need the global default set to `device`**, which also turns every account that follows the
  global default into device mode. To limit that, first set the accounts that must stay central to `central`
  on the Accounts page, then change the global default; after signing in the new account you can set the
  global default back to `central` (the new account keeps its own `device` setting).
- Switching an account back to `central` restores central refresh, and machines holding the full bundle
  get a short-lived bundle at their next renewal.
- Only a new client running `sk watch` on Linux can sign in locally. Only requests carrying the
  `X-Client-Caps: device-login` header (new `sk watch`) are lent device-mode accounts or get full bundles;
  older clients, which cannot clean up a full bundle, are lent only `central` accounts (if a device-mode account
  is all that is left they get "client too old, please upgrade"), and one already holding an account that is
  switched to `device` is told to switch at its next renewal. A machine without a lease checks for sign-in tasks
  every minute only after the pool has device mode turned on somewhere.
- Not to be confused with the "pool device token" (the token a device uses to call the pool API).

## Development

The tests need the `cryptography` package, which encrypts export files. The
Python that ships with Kiro Crew includes it. On a Mac with Apple silicon:

```
/Applications/KiroCrew.app/Contents/Resources/backend-dist/kirocrew-backend-arm64/bin/python3 -s -m unittest discover -s tests
```

On Linux, run the tests with the same command in a venv that has only `cryptography`. Kiro Crew is not needed (the tests use a stand-in for its request check). Install `sqlite3` first (`apt install sqlite3`): the test helpers call the `sqlite3` command. The `ui-tests` and the `node --check` loop need `node` 22 or newer. Tests that check Mac-only paths are skipped on Linux, and two tests about unreadable files are skipped when run as root.

Check the page sources:

```
for f in ui/dist/*.mjs; do node --check "$f"; done
```

---

# ShiftKey（简体中文）

非官方项目。与 Amazon、AWS、Kiro 无关，也未获其认可。Kiro 是
Amazon.com, Inc. 或其关联公司的商标。

ShiftKey 是 Kiro Crew 的侧边栏应用：保存多个 `kiro-cli` 的登录，手动切换账号和
Kiro 区域，显示每个账号每个区域还剩多少额度。

## 它做什么

- 保存你添加的每个账号的 `kiro-cli` 登录。
- 手动切换账号和 Kiro 区域，切完马上核对：没生效就把切之前的登录原样写回去，记进
  「最近记录」。也可以打开自动切换（默认关）：当前这一格用到切换线
  （默认 95%）时，先等终端里的 kiro-cli 聊天关掉、Kiro Crew 的任务跑完，等的时候
  每分钟查一次额度；空下来就换到还有额度的一格。在自动切换卡片里可以选切到哪一格：
  按列表顺序（默认），或者剩余额度最多的那一格先。那个顺序列表可以按住一行拖到别的
  位置，也可以点 ↑ ↓；列表里标着「现在」和「下一个」两格。按列表顺序挑时，从「现在」
  下面那一行往下找，到最后一行再回到第一行；勾了跳过、已经用到切换线、登录过期或没
  开通 Kiro 的行不选，「现在」那一行勾了跳过时从第一行找起。到 98% 还没空下来就不等
  了，直接切，再提醒你。不等就切时，Kiro Crew 正在跑的任务可能出错，或者还会用旧号
  一会儿；终端里开着的 kiro-cli 聊天要关掉再重新打开。自动切换没生效、换回原来的账号
  时也会推一条提醒，同一格一天最多一次。列表里每一行「跳过」旁边还能勾「用到 100%」：
  勾了的格，自动切换等它用到 100% 才切走，过了切换线以后每分钟读一次额度，「快满了」
  的提醒还是按切换线发。到 100% 那一下，正在跑的对话可能被挡一次；超额开着的话，超出
  的部分要多收一点钱。升档以后额度变大，这格自然又能用。默认不勾，不勾就和以前一样按
  切换线切。
- 每个账号可以写一句备注：在那一行的「···」里写，最多 30 个字，只存在这台电脑上，导出
  时会带上，旧版导入时会忽略它。
- 每个账号还能看额度曲线：在那一行的「···」里点「额度曲线」，可以看最近 7 天或 30 天。
  它和账号表下面那排按钮里的「导出用量」用的是同一份 `daily.json`。从 ShiftKey 开始
  记录那天起才有数；这是 ShiftKey 看到的读数，不是账单，空着的日子是那天没读到。
  1.2.0 以前的数据只有最近 8 天（是用 `history.json` 补的）。
- 显示每个账号、每个区域还能用多少额度，以及超额估算；还会预计每一格大约什么时候
  用到你的切换线，按最近 2 小时的速度估。
- 某一格到 95%、用完或开始超额时提醒你。账号登录过期时也会提醒，同一个账号一天最
  多一次；提醒文字里只有账号名，不出现邮箱。
- 一键自检：kiro-cli 命令、登录、Kiro 区域、网络、Kiro Crew 网关、Kiro Crew 对话、
  配置目录权限、过期备份、备份加密，以及正在跑的程序。
- 另一台只装了 `kiro-cli` 的电脑，可以用一个单独的小脚本把它的登录导出成导出文件，
  再在这台的「导入」里导入（macOS、Linux、Windows 都能用）。

## Kiro Crew 对话

1.2.2 起，ShiftKey 申请看你在 Kiro Crew 里开的对话（`slots:user`）：你自己开的，
还有你的 agent 用 `session_create` 开的。定时任务的标签页、别的 App 开的对话看不到。
它能读到每个对话的标题和最后一句话这类摘要，读不到整段聊天记录。ShiftKey 只拿它
判断有没有对话在跑，只存个数；标题只在手动切换的确认框里给你看，不存、不写日志、
不发出去，飞书和铃铛提醒里也没有。

批准：全新安装（先 uninstall 再 install）时，Kiro Crew 就当你同意了这个权限。在应用页
原地更新时，Crew 会先扣下这个权限，要你在 ShiftKey 的应用详情页点「批准新权限」。
没批准时，自动切换会等到 98% 再切，手动切换每次都会先问你。

手动切换时，Crew 要是有对话在跑，或者看不到对话，会先列出来，问你「仍要切换」。

## 给谁用

你自己的账号，或者你的组织分给你的账号，比如一个个人号、一个公司号。不要用它
绕开额度限制，也不要用别人的账号。使用前自己确认你的 Kiro 方案条款允许，风险
自负。自动切换只在你有权使用的账号之间切换；打开之前先确认你的 Kiro 方案条款
允许。

## 需要

- macOS，或 Windows 10/11
- Kiro Crew
- `kiro-cli`
- Google Chrome（Windows 上找不到 Chrome 时自动改用 Microsoft Edge）

Windows 上不需要管理员权限。后台使用 Windows 自带的 PowerShell 查进程和弹系统通知。
在 Windows 上切换账号、切换 Kiro 区域都是直接原子写 `kiro-cli` 数据库（不依赖 POSIX 伪终端）。
切换前会先用备份里的刷新令牌续期访问令牌并写回备份；号池下发的短期令牌没有刷新令牌，过期后需要重新登录或在号池续租。

「登录新账号」里有一个可不填的「公司登录链接」。公司分给你的号（IAM Identity
Center）要填，比如 `https://your-company.awsapps.com/start/`，再选它的区域。
ShiftKey 在 macOS/Linux 存 `~/.shiftkey/login.json`、在 Windows 存
`%USERPROFILE%\.shiftkey\login.json`，在同一个框里可以清除。
个人号（AWS Builder ID）留空。

「登录新账号」和「重新登录」会打开无痕窗口（Mac/Linux 用 Chrome 无痕；Windows 优先 Chrome
无痕，找不到 Chrome 用 Edge InPrivate），登录结束时按记录的进程号关闭该窗口。第一次 macOS
会问要不要让 Kiro Crew 控制 Chrome，要点「好」。界面有中文和英文，默认跟随 Kiro Crew 的语言。
后台由 Kiro Crew 用它自带的 Python 运行，里面已经有 `cryptography` 包，不用另外安装。
Windows 上备份钥匙用当前 Windows 用户的 DPAPI 加密（`%USERPROFILE%\.shiftkey\backup-key.dpapi`），
号池设备令牌在 Windows 上也用当前用户的 DPAPI 加密；换 Windows 账户或换机器时请用「导出 / 导入」搬账号。

## 安装

```
kirocrew app install https://github.com/walterwang0x01/shiftkey.git --ref main
kirocrew app enable shiftkey
```

第一次启用会弹出授权窗口。第三方 App 和 Kiro Crew 用同样的权限运行，没有沙箱。
只装你信任的 App。

## 更新

有新版本时，ShiftKey 会在页头下面显示一行版本提示。它给出的更新命令是：

```
kirocrew app disable shiftkey
kirocrew app uninstall shiftkey
kirocrew app install https://github.com/walterwang0x01/shiftkey.git --ref main
kirocrew app enable shiftkey
```

卸载不会删 `~/.shiftkey` 里的备份。

## 在另一台 Mac 上导出登录

另一台 Mac 只装了 `kiro-cli`、没有 Kiro Crew 和 ShiftKey 时，可以用一个小脚本把登录
带过来，不用手动再登录一次。

1. 在那台 Mac 上拿到脚本：把仓库里的 `extras/shiftkey_export_login.py` 拷过去
   （AirDrop、U 盘，或者从 GitHub 的 v1.6.0 页面下载）。先在那台用 `kiro-cli`
   登录好，再用 `kiro-cli profile` 选好 Kiro 区域。需要 `kiro-cli` 把登录存在数据库
   里的版本（没有核实从哪个版本起）。运行脚本时不要同时用 `kiro-cli`。
2. 在脚本所在的文件夹里运行：

   ```
   /usr/bin/python3 -m venv ~/shiftkey-export-venv && ~/shiftkey-export-venv/bin/pip install --only-binary=:all: cryptography==48.0.1 && ~/shiftkey-export-venv/bin/python shiftkey_export_login.py
   ```

   那台有 `uv` 的话，也可以：

   ```
   uv run --with cryptography==48.0.1 shiftkey_export_login.py
   ```

   如果弹出安装命令行开发工具的窗口，先装好，再运行同一条命令。如果
   `/usr/bin/python3` 低于 3.9，先装 3.9 以上的 Python（python.org，或者
   `brew install python`）。`--only-binary=:all:` 的作用是找不到现成的轮子就直接
   报错，不会退回去编译。脚本会问两次导出密码，然后在「下载」文件夹里生成
   `shiftkey-日期-时间.skex`。脚本自己不改 `kiro-cli` 的数据，但 `kiro-cli whoami`
   可能刷新登录；Kiro Crew 的代码说 `kiro-cli` 的库是 WAL 模式（没有实测），SQLite
   读的时候可能在它旁边留下 `-wal`、`-shm` 两个辅助文件，`kiro-cli` 的数据本身
   不改。账号名默认取邮箱 `@` 前面那段，可以用 `--name` 改。
3. 把 `.skex` 文件拷回这台 Mac，在 ShiftKey 里点「导入」，选文件，输入密码。导完
   以后，两台都删掉 `.skex` 文件；另一台再删掉那个 venv
   （`rm -rf ~/shiftkey-export-venv`）。

### 在 Linux 上

还是那三步，只是位置和命令不一样。

1. 在那台电脑上拿到脚本：从带 Linux 和 Windows 支持的版本里拷
   `extras/shiftkey_export_login.py`（v1.6.0 和更早的版本只认 macOS）。先在
   那台用 `kiro-cli` 登录好，再用 `kiro-cli profile` 选好 Kiro 区域。运行脚本
   时不要同时用 `kiro-cli`。
2. 在脚本所在的文件夹里运行：

   ```
   python3 -m venv ~/shiftkey-export-venv && ~/shiftkey-export-venv/bin/pip install --only-binary=:all: cryptography==48.0.1 && ~/shiftkey-export-venv/bin/python shiftkey_export_login.py
   ```

   那台有 `uv` 的话，也可以：

   ```
   uv run --with cryptography==48.0.1 shiftkey_export_login.py
   ```

   要 3.9 以上的 Python，先用 `python3 --version` 看一下（3.6 上脚本第 14 行
   就报语法错，到不了「Python 太旧」那一句）。Debian 和 Ubuntu 要先装
   `python3-venv`（`sudo apt install python3 python3-venv`）。脚本会问两次导出
   密码，然后在 `~/Downloads` 里生成 `shiftkey-日期-时间.skex`（没有这个文件夹
   就放 `~`）。
3. 把 `.skex` 文件拷回装着 ShiftKey 的那台 Mac，点「导入」，选文件，输入密码。
   导完以后，两台都删掉 `.skex` 文件；那一台再删掉那个 venv
   （`rm -rf ~/shiftkey-export-venv`）。

Linux 上 `kiro-cli` 的数据目录是 `$XDG_DATA_HOME/kiro-cli`；这个变量没设、是
空串、或者不是绝对路径时，是 `~/.local/share/kiro-cli`。这一条没在真的 Linux
上核实：位置来自 Kiro Crew 的代码说明和 `kiro-cli` 的文档。

### 在 Windows 上

还是那三步，只是位置和命令不一样。

1. 在那台电脑上拿到脚本：从带 Linux 和 Windows 支持的版本里拷
   `extras/shiftkey_export_login.py`（v1.6.0 和更早的版本只认 macOS）。先在
   那台用 `kiro-cli` 登录好，再用 `kiro-cli profile` 选好 Kiro 区域。运行脚本
   时不要同时用 `kiro-cli`。
2. 在脚本所在的文件夹里，用命令提示符（cmd）运行，不要用 PowerShell：

   ```
   python -m venv "%USERPROFILE%\shiftkey-export-venv" && "%USERPROFILE%\shiftkey-export-venv\Scripts\pip" install --only-binary=:all: cryptography==48.0.1 && "%USERPROFILE%\shiftkey-export-venv\Scripts\python" shiftkey_export_login.py
   ```

   那台有 `uv` 的话，也可以：

   ```
   uv run --with cryptography==48.0.1 shiftkey_export_login.py
   ```

   要 3.9 以上的 Python，从 python.org 装的时候勾上 Add python.exe to PATH。
   提示找不到 python 时，把命令开头的 python 换成 py -3。cryptography 48.0.1
   没有 Windows ARM 的现成轮子，那样的电脑上
   `--only-binary=:all:` 会直接报错停下（没试过）。脚本会问两次导出密码，然后
   在 `%USERPROFILE%\Downloads` 里生成 `shiftkey-日期-时间.skex`。
3. 把 `.skex` 文件拷回装着 ShiftKey 的那台 Mac，点「导入」，选文件，输入密码。
   导完以后，两台都删掉 `.skex` 文件；那一台再删掉那个 venv
   （`rmdir /s /q "%USERPROFILE%\shiftkey-export-venv"`）。

Windows 上 `kiro-cli` 的数据目录是 `%LOCALAPPDATA%\kiro-cli`；这个变量没设或者
是空串时，是 `%USERPROFILE%\AppData\Local\kiro-cli`。这一条也没在真的 Windows
上核实：Windows 版 `kiro-cli` 3.10.2 的程序里没有 `LOCALAPPDATA` 字样，却有
`SHGetKnownFolderPath`，所以改环境变量未必能让它换库（推断，没实测）。

`.skex` 文件里是能直接登录的凭证，要像密码一样保管，不要发到聊天或邮件里；密码要用
一个只用在这里的新密码。

两台电脑同时用同一个账号，可能把对方挤掉、需要重新登录（没有实测）。导入时看的是
「是不是同一个号」，不只是名字：这台已经有的号（同一个邮箱加同一个公司登录地址）
不会再导入；同名但不是同一个号的，改个名字导入（原名-2、原名-3……）；认不出是哪
个号的（没有邮箱），仍按名字，同名跳过；名字不合规或写不进去的，会在结果里说明。

## 数据和安全

- 备份在 `~/.shiftkey`（目录权限 700，文件权限 600）。里面有登录凭证，要和密码
  一样保管。备份里的登录令牌，用一把存在登录钥匙串里的钥匙加密（条目名
  `shiftkey-backup-key`）；把这一条删了，备份就解不开，要重新登录。导出文件另
  用你设的密码加密。
- 1.2.0 第一次启动时会把备份加密，1.1.0 读不了加密的备份。要退回 1.1.0，先在
  1.2.0 里「导出」。装回 1.1.0 以后，在页面上删掉这几份备份，再「导入」导出的
  文件。1.1.0 遇到同名的备份会跳过。
- `~/.shiftkey/login.json` 存的是你填的公司登录链接和区域，不是密码。
- `~/.shiftkey/settings.json` 存的是你的偏好设置。填了飞书机器人地址时，地址就存
  在这里——谁拿到它都能往你的群里发消息，要和密码一样保管。
- `extras/shiftkey_export_login.py` 是单独的文件，不会被 ShiftKey 运行，只在另一台
  电脑上手动运行。
- 导出文件用你设的密码加密。不要发给别人，也不要提交到 git。
- ShiftKey 会用系统自带的 `sqlite3` 命令读写 `kiro-cli` 的本地数据库
  `~/Library/Application Support/kiro-cli/data.sqlite3`（登录令牌和所选的 Kiro
  区域）。现在的 `kiro-cli` 把登录存在这里。
- 它也会读写钥匙串里三条记录：旧版 `kiro-cli` 用过的 `kirocli:odic:token` 和
  `kirocli:odic:device-registration`，以及 ShiftKey 自己的备份钥匙
  `shiftkey-backup-key`。
- 它会联网访问 `management.us-east-1.kiro.dev` 和
  `management.eu-central-1.kiro.dev`（读账号能用的区域和额度），以及
  `oidc.<区域>.amazonaws.com`（用 `kiro-cli` 存的登录续期）。请求里的客户端标识
  写的是 ShiftKey。它不发任何模型请求。
- 「登录新账号」和「重新登录」会运行 `kiro-cli login`（它自己也会联网），并在
  Chrome 无痕窗口里打开它给出的 AWS 登录页。只打开 `*.awsapps.com` 和
  `device.sso.<区域>.amazonaws.com` 的页面。
- 自检会对上面 `management` 和 `oidc` 这几个主机的 443 端口做 TLS 握手，并量这次
  握手的时间，不发送任何数据。
- 它会访问本机的 Kiro Crew 网关：`/api/apps/shiftkey/token`、`/api/chat/slots`、
  `/api/status`、`/api/sessions/usage` 和 `/api/notifications/push`。
- 填了飞书机器人地址时，它会连 `open.feishu.cn` 或 `open.larksuite.com`，把同样的
  提醒发到你的飞书群。
- 它每天连一次 `api.github.com`，查有没有新版本。可以在「提醒」面板里关掉。
- 它会运行这些本机命令：`kiro-cli`、`/usr/bin/security`、`/usr/bin/pgrep`
  （看终端里有没有开着 kiro-cli 聊天）、`sqlite3` 和 `osascript`（开关 Chrome
  窗口、弹系统通知）。

## 菜单栏显示额度（可选）

ShiftKey 会写 `~/.shiftkey/state.json`（权限 600，里面没有令牌、邮箱和 ARN）：现在用
哪一格、每格用到多少、下一个是谁。想在屏幕顶上的菜单栏看额度：装 SwiftBar
（`brew install swiftbar`，免费），在它的设置里选一个插件文件夹，把这个仓库里的
`extras/swiftbar/shiftkey.1m.sh` 放进去并加上执行权限（`chmod +x`）。文件名里的 1m 是
每分钟刷新一次；ShiftKey 大约每 10 分钟更新一次额度。

## 一台电脑只用一个切换工具

一台电脑上同时只用一个账号切换工具，它们切的是同一个 `kiro-cli` 登录。

## 没有 Kiro Crew 的服务器上自动切换

`python3 backend/cli.py watch` 在前台跑自动切换，不要网页，也不要 Kiro Crew。只有设置里打开了自动切换才会切，没打开就打印一行提示，继续看着。Ctrl+C 或 SIGTERM 退出。不要和网页后台同时开自动切换，只开一个。想当服务跑：把 `deploy/shiftkey-watch.service` 复制到 `~/.config/systemd/user/`，改好 `ExecStart` 里的路径，再运行 `systemctl --user daemon-reload && systemctl --user enable --now shiftkey-watch`。看日志：`journalctl --user -u shiftkey-watch -f`。

命令行改设置：`python3 backend/cli.py settings` 打印自动切换、阈值、手动切换门禁和隐藏的账号。`set auto-switch on|off`、`set threshold <10-99>`、`set manual-gate on|off` 修改它们。值不对退出码 1，用法不对退出码 2。

## 号池：设备令牌模式

默认（`central`）号池保存每个号的长期令牌、每 5 分钟在号池服务器上集中刷新，设备只拿短期访问令牌。
**设备令牌模式**（`device`）下，号的登录和刷新都在目标机器上，号池只做分配、保存和统一管理。

- **开关**：全局默认 `token_mode`（`central` / `device`），经 `PUT /api/v1/admin/config` 或账号页「令牌模式设置」改；
  按号覆盖在账号页行菜单「令牌模式…」（跟随全局 / 集中刷新 / 设备令牌）。`device_fail_devices`（N，默认 2）和
  `device_fail_window_secs`（W，默认 3600 秒）决定什么时候标「需重新登录」。
- **在机器上登录**：在「人员和设备」或「服务器」页选一台在线机器，点「在这台机器上登录」并选号（或「新号」）。
  机器在本机走一次 Kiro 设备码登录，页面显示登录网址、码（只有发起的那个网页会话看得到）、剩余时间和状态，可以取消。
  成功后完整令牌包上报一次、用 `pool.key` 加密入库，之后别的机器借到这个号直接拿到令牌包，不再登录。
- **刷新发生在哪里**：号池不刷新、不使用设备令牌模式的号的令牌。目标机器上由 kiro-cli 在使用时刷新；
  ShiftKey 客户端续租前读额度时，如果本机访问令牌已过期，也会用本机登录里的长期令牌和本机那份 OIDC 注册刷新一次
  并写回本机 kiro-cli 登录库（和用户自己的号一样）。两者都从目标机器发出，刷新结果在同一周期回传号池，
  号池只在新包的访问令牌过期时刻更晚时才覆盖。
- **失效**：号池不能自己验证设备令牌模式的号。同一个号在 W 秒内有 N 台不同机器都报登录失效，才标「需重新登录」并告警；
  单台机器反复失败只暂停这台机器借号。在账号页对它点「在一台机器上登录」即可恢复。
- **风险**：完整长期令牌会落到每台用过这个号的机器上。机器被攻破即泄露该号；切回 `central` 后，已经落到机器上的
  旧长期令牌号池无法收回。账号页「持有完整令牌的设备」列出拿到过完整包的机器。
- **机器上的清理**：完整包租约被收回（租约收回或对不上、人员或设备被吊销）或号被移出号池时，客户端删掉借来的备份；
  如果本机 kiro-cli 当前登着的就是这个号，就切回本机自己的号（本机只有一个自己的号时），否则退回未登录，
  本机 kiro-cli 登录里不再留着这个号的长期令牌。边界：机器离线、或之后再也不运行 `sk watch`，就收不到通知，
  令牌会一直留在本机；macOS 系统钥匙串里的旧副本不删。
  `sk pool leave`（安装脚本卸载和 `--restore` 会调用它）在通知号池之前做同样的清理，号池连不上也清。
  清理没能执行时（机器离线后被手工卸载、状态文件丢了），`--restore` 挪开的 `~/.shiftkey-pool-after-*`
  和 kiro-cli 登录文件旁的 `*.pool-after-*` 里可能还有借来的长期令牌，请删除。
  号在别处重新登录换了 OIDC 注册时，客户端下一次续租会把新包装进本机 kiro-cli，号池拒收旧注册的回传。
- **吊销**：被吊销的设备（吊销人时是他的所有设备）拿到过完整包时，吊销接口的响应里列出这些号（`full_token_accounts`），
  提示说明这些号的长期令牌已在那台机器上，建议在别的机器上对它们重新登录；没拿过时响应和以前一样。
- **模式切换的确认**：客户端每次续租报本机 kiro-cli 实际装着的包（`credential_kind`），号池在设备报的和号的模式一致前
  每次续租都重发，响应丢失或装号失败都不会把完整包留在本机、也不会让 device 号的机器停在短期包上。
  号切到 `device` 后，当前所有持有它的机器在约一个续租周期内都会拿到完整包。
- **如果刷新确实会作废旧长期令牌**（本模式依赖的前提不成立）：本机 kiro-cli 被拒的机器先把备份里号池后来发的新包装上再读一次，
  新包也被拒才报失效；没有更新的包可装的机器会报失效，凑够 N 台时号被标「需重新登录」；
  一旦有拿着新包的机器回传，号池就把号恢复成可借（审计 `account_recovered`，只记版本）。自动恢复在冷却期内只有一次：
  恢复后 24 小时内（且不短于 `device_fail_window_secs`）又凑满 N 台报失效时，号照样标「需重新登录」、照样发 `token_invalid` 告警，
  但不再自动恢复，号池日志里会警告前提可能不成立；管理员重新登录这个号（网页上在一台机器上登录、号池自己登录或重新入池）后解除，
  冷却期也随之作废。两台机器共用一个号时
  还可能来回互相顶掉，每次最多掉一个续租周期（约 10 分钟）。
- **目标机器的时钟要准**：令牌包的版本是目标机器按本机时钟写的访问令牌过期时刻。回传的包或本机登录结果的过期时刻
  比号池时钟超前 2 小时以上时号池拒收（`bad_expiry`；本机登录显示「目标机器的时钟可能不准」），所以时钟偏差超过约 1 小时的
  机器回传和本机登录都会被拒；偏快不到这个量的机器最多把库里的版本钉住约 1 小时。
- 对跟随全局的号发起重新登录后，它会被单独标成 `device`。
- 本机登录在 `sk watch` 的周期里同步进行，最长会占用 15 分钟（登录码的有效期）；这期间的收回租约、升级检查等到登录结束后才处理。
- **登新号只能先把全局默认改成 `device`**：这会让所有跟随全局的号一起变成设备令牌模式，风险从一个号扩大到全池。
  规避办法：先在账号页把要保持集中模式的号逐个设为 `central`，再改全局；登完新号后可以把全局改回 `central`
  （新号入池时已单独标为 `device`，不受影响）。
- 把号切回 `central`：号池恢复集中刷新，持有完整包的机器在下一次续租时换成短期令牌包。
- 只有在 Linux 上运行 `sk watch` 的新版客户端能在本机登录。只有带 `X-Client-Caps: device-login` 头的请求（新版 `sk watch`）
  才借得到设备令牌模式的号、拿得到完整包；老客户端收回时清不掉完整包，号池只借给它 `central` 号（只剩 device 号时提示
  「客户端版本太旧，请升级」），它借着的号被切成 `device` 时下一次续租叫它换号。
  没有租约的机器只在号池开了设备令牌模式后才每分钟查一次登录待办。
- 「设备令牌模式」和「号池设备令牌」（设备调号池接口用的认证令牌）是两回事。

## 模型网关（P1，测试版）

页面「更多 → 模型网关」可以保存 WorkBuddy、WorkBuddy AI、Loomy 等厂商的账号
（凭据用 DPAPI/Keychain 密封存在本机 `~/.shiftkey/bridge/bridge.db`），统一看状态、
协助签到。P1 只做账号库、额度巡检和签到协助；把 Kiro Crew 的模型调用接到这些账号上
（OpenAI 兼容端点）在 P2，账号用完自动切下一个在 P3。

Kiro Crew 里可以把它注册成 MCP server（只读三件套）：

```
python <app目录>/backend/bridge_mcp.py
```

提供 `bridge_status`（账号/状态汇总）、`bridge_list_accounts`（账号表，不含凭据）、
`bridge_checkin`（协助签到；`dry_run=true` 给出步骤）。厂商接口端点验证接入前，
巡检和签到返回说明性提示，不会向猜测的地址发请求。

## 开发

测试要用到 `cryptography` 包（导出文件用它加密）。Kiro Crew 自带的 Python 里有
它。Apple 芯片的 Mac 上：

```
/Applications/KiroCrew.app/Contents/Resources/backend-dist/kirocrew-backend-arm64/bin/python3 -s -m unittest discover -s tests
```

Linux 上用只装了 `cryptography` 的 venv，同一条命令跑测试，不需要 Kiro Crew（测试里有它请求校验的替身）。先装 `sqlite3`（`apt install sqlite3`）：测试辅助代码会调用 `sqlite3` 命令。`ui-tests` 和 `node --check` 要 node 22 或更新。只在 Mac 上有意义的路径断言，在 Linux 上自动跳过；两条「文件读不了」的测试用 root 跑时也跳过。Windows 上跑非号池的隔离测试套件用 `python tests/run_windows_suite.py`（号池 `test_poolsvc_*` 依赖 POSIX 0600 权限位，由 Ubuntu CI 执行）。

检查页面源码：

```
for f in ui/dist/*.mjs; do node --check "$f"; done
```

### 号池管理页（`poolsvc/web`）

管理页是 React + Ant Design 5 + Vite。源码在 `poolsvc/web/src/`，打包产物在 `poolsvc/web/dist/`，**dist 要提交**：部署用 `git archive`，服务器上没有 node。依赖版本固定，锁文件 `package-lock.json` 也提交。

```
cd poolsvc/web
npm ci --ignore-scripts
npm test           # 纯函数的单元测试（node 自带的测试器，不加依赖）
npm run build      # 改了源码后重新打包，把 dist 一起提交
```

**dist 是本机打的就行**：同一份源码在不同系统上（甚至两次打包）压缩后的变量名和文件名哈希可能不同，功能一样，所以 CI 不逐字节比 dist。`npm run build` 会把源码哈希写进 `dist/source-hash.txt`，CI 的 `npm run check-dist` 重新算源码哈希对比，改了源码没重新打包就失败。

CI（`.github/workflows/pool-tests.yml`）在 ubuntu 上跑 `tests/test_poolsvc_*.py`，也会检查提交的 dist 是用现在的源码打的，并确认能打包。号池的 Python 测试在 Windows 上跑不了（文件没有 0600 权限位），以 CI 为准。

页面的安全约定：脚本里不用 `innerHTML`、`eval`，不写 `localStorage`、`document.cookie`；`index.html` 由服务端每次请求换一个 nonce，写进 CSP 的 `style-src 'self' 'nonce-…'`（不放 `unsafe-inline`），Ant Design 用同一个 nonce 插样式。后端还没有接口的功能（每日曲线、强制收回单台设备、导出 CSV、批量操作、告警忽略）在页面里是灰色按钮并标「待后端」。