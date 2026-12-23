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
PowerShell that ships with Windows for process listing, toast notifications and
closing the browser window it opened.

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

These were not all measured on a real Windows install of Kiro Crew yet:

- On Windows, `kiro-cli` may locate its data through `SHGetKnownFolderPath`
  rather than the `LOCALAPPDATA` environment variable. Building the separate
  staging environment for "Log in a new account" changes `LOCALAPPDATA`, so it
  may not fully isolate that login on a real Windows `kiro-cli` (inference, not
  measured). Switching between accounts already saved as backups still writes
  the backup database back directly.
- The Kiro region picker (`backend/profile_picker.py`) uses a POSIX
  pseudo-terminal. On Windows, listing the account's Kiro regions or switching
  only the Kiro region is unavailable (not measured); switching between saved
  account backups still restores both the login and its saved Kiro region.
- If Chrome is already running, a new incognito window may be handed to the
  existing Chrome process, so the PID ShiftKey recorded may exit immediately
  and closing at the end of login may not close that window. Close it by hand
  if needed.
- The backup key file is protected with DPAPI for the current Windows user
  (`%USERPROFILE%\.shiftkey\backup-key.dpapi`). Another Windows user cannot
  decrypt those backups; use Export/Import to move accounts.
- `backend/cli.py watch` is Linux-only. On Windows use the in-app automatic
  switch instead.

## Install

```
kirocrew app install https://github.com/walterwang0x01/shiftkey.git --ref v1.10.1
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
kirocrew app install https://github.com/walterwang0x01/shiftkey.git --ref v1.10.1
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

- Backups live in `~/.shiftkey` on macOS/Linux and in `%USERPROFILE%\.shiftkey`
  on Windows (directory mode 700, files mode 600 on macOS/Linux). They contain
  login credentials. Treat them like a password. On Windows file permission
  bits are not used; the backup key file is protected with DPAPI for the
  current user.
- The login tokens in a backup are encrypted with a key that lives in the login
  keychain on macOS (`shiftkey-backup-key`), in the desktop keyring or a local
  key file on Linux, and in `%USERPROFILE%\.shiftkey\backup-key.dpapi`
  (encrypted with Windows DPAPI for the current user) on Windows. If that key
  is deleted, the backups cannot be decrypted and you have to log in again.
  Export files are encrypted separately with the password you set.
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
- ShiftKey reads and writes the local database of `kiro-cli`, using the
  system `sqlite3` command when available and Python's built-in `sqlite3`
  module otherwise. The location is
  `~/Library/Application Support/kiro-cli/data.sqlite3` on macOS,
  `$XDG_DATA_HOME/kiro-cli/data.sqlite3` or
  `~/.local/share/kiro-cli/data.sqlite3` on Linux, and
  `%LOCALAPPDATA%\kiro-cli\data.sqlite3` (or
  `%USERPROFILE%\AppData\Local\kiro-cli\data.sqlite3`) on Windows. Current
  `kiro-cli` versions keep the login there.
- It also reads and writes three keychain items on macOS: the two that older
  `kiro-cli` versions used (`kirocli:odic:token` and
  `kirocli:odic:device-registration`) and ShiftKey's own backup key
  `shiftkey-backup-key`. On Windows the older keychain items are not used and
  the backup key is the DPAPI-protected file above; on Linux it uses the
  desktop keyring or the optional local key file.
- It connects to `management.us-east-1.kiro.dev` and
  `management.eu-central-1.kiro.dev` to read the regions and credits of an
  account, and to `oidc.<region>.amazonaws.com` to refresh the login stored by
  `kiro-cli`. Requests identify the client as ShiftKey. It sends no model
  requests.
- "Log in a new account" and "Log in again" run `kiro-cli login`, which goes
  online by itself, and open the AWS sign-in page it gives in a Chrome incognito
  window (or Microsoft Edge InPrivate on Windows when Chrome is not found).
  Only `*.awsapps.com` and `device.sso.<region>.amazonaws.com` pages are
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
- It runs these local commands: `kiro-cli`, `sqlite3` (when present), and,
  depending on the system, `/usr/bin/security`, `/usr/bin/pgrep` (to see
  whether a kiro-cli chat is open in a terminal) and `osascript` on macOS;
  `notify-send` and the browser executable on Linux; and Windows PowerShell
  plus Chrome or Edge on Windows (process listing, system notifications and
  closing the browser window it opened).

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

## Account pool (optional)

ShiftKey can optionally borrow accounts from a shared account pool server. The feature is off by default. With it off, ShiftKey behaves as before: it does not contact any pool, does not write pool settings, and prints nothing extra. Most users never need it. The pool server code lives in `poolsvc/`, the client code in `backend/pool_*.py`, and the tests in `tests/test_pool_*.py` and `tests/test_poolsvc_*.py`. See the section on the pool admin page in the Chinese part below for the web page build and CI checks.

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
- Google Chrome（Windows 上找不到 Chrome 时会改用 Microsoft Edge）

Windows 上不需要管理员权限。后台用 Windows 自带的 PowerShell 列进程、弹系统通知、
关闭它自己打开的那个浏览器窗口。

「登录新账号」里有一个可不填的「公司登录链接」。公司分给你的号（IAM Identity
Center）要填，比如 `https://your-company.awsapps.com/start/`，再选它的区域。
ShiftKey 会在 macOS/Linux 上记在 `~/.shiftkey/login.json`，在 Windows 上记在
`%USERPROFILE%\.shiftkey\login.json`，在同一个框里可以清除。个人号（AWS Builder
ID）留空。

「登录新账号」和「重新登录」会打开浏览器的无痕窗口：macOS/Linux 用 Chrome 无痕，
Windows 先用 Chrome 无痕，找不到 Chrome 就用 Microsoft Edge 的 InPrivate；两个都
没有时会说清楚，并给出复制链接的提示。macOS 上第一次会问要不要让 Kiro Crew 控制
Chrome，要点「好」。Windows 上没有自动化授权弹窗：ShiftKey 用 `--incognito` 或
`--inprivate` 启动浏览器，登录结束时按记下的进程号关掉它启动的那个进程。界面有
中文和英文，默认跟随 Kiro Crew 的语言。后台由 Kiro Crew 用它自带的 Python 运行，
里面已经有 `cryptography` 包，不用另外安装。

### Windows 上的已知限制

下面这些还没有在真的 Windows 版 Kiro Crew 里逐项实测：

- Windows 版 `kiro-cli` 可能通过 `SHGetKnownFolderPath` 而不是 `LOCALAPPDATA`
  环境变量找数据目录。「登录新账号」的单独环境改的是 `LOCALAPPDATA`，所以在真的
  Windows `kiro-cli` 上未必能完全隔离这次登录（推断，没有实测）。在已保存的备份
  之间切换仍然直接把备份的数据库写回去。
- 选 Kiro 区域的 `backend/profile_picker.py` 用的是 POSIX 伪终端。Windows 上暂时
  不能列出账号可用的 Kiro 区域，也不能只切区域（没有实测）；在已保存的账号备份
  之间切换仍会连同备份里存的 Kiro 区域一起恢复。
- 如果 Chrome 本来就在运行，新开的无痕窗口可能被交给已有的 Chrome 进程，ShiftKey
  记下的那个进程号可能马上就退出了，登录结束时按进程号关闭可能关不掉那个窗口；
  需要的话请手动关掉。
- 备份钥匙文件用 DPAPI 绑定当前 Windows 用户，存在
  `%USERPROFILE%\.shiftkey\backup-key.dpapi`。别的 Windows 用户解不开这些备份；
  换用户或换电脑请用导出/导入。
- `backend/cli.py watch` 只在 Linux 上用；Windows 上请用 App 里的自动切换。

## 安装

```
kirocrew app install https://github.com/walterwang0x01/shiftkey.git --ref v1.10.1
kirocrew app enable shiftkey
```

第一次启用会弹出授权窗口。第三方 App 和 Kiro Crew 用同样的权限运行，没有沙箱。
只装你信任的 App。

## 更新

有新版本时，ShiftKey 会在页头下面显示一行版本提示。它给出的更新命令是：

```
kirocrew app disable shiftkey
kirocrew app uninstall shiftkey
kirocrew app install https://github.com/walterwang0x01/shiftkey.git --ref v1.10.1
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

- 备份在 macOS/Linux 上是 `~/.shiftkey`，在 Windows 上是
  `%USERPROFILE%\.shiftkey`（macOS/Linux 目录权限 700、文件权限 600）。里面有
  登录凭证，要和密码一样保管。Windows 上不用文件权限位，备份钥匙文件用当前
  Windows 用户的 DPAPI 保护。备份里的登录令牌，用一把钥匙加密：macOS 存在登录
  钥匙串（条目名 `shiftkey-backup-key`），Linux 存在桌面钥匙环或本机密钥文件，
  Windows 存在 `%USERPROFILE%\.shiftkey\backup-key.dpapi`。把钥匙删了，备份就
  解不开，要重新登录。导出文件另用你设的密码加密。
- 1.2.0 第一次启动时会把备份加密，1.1.0 读不了加密的备份。要退回 1.1.0，先在
  1.2.0 里「导出」。装回 1.1.0 以后，在页面上删掉这几份备份，再「导入」导出的
  文件。1.1.0 遇到同名的备份会跳过。
- `~/.shiftkey/login.json` 存的是你填的公司登录链接和区域，不是密码。
- `~/.shiftkey/settings.json` 存的是你的偏好设置。填了飞书机器人地址时，地址就存
  在这里——谁拿到它都能往你的群里发消息，要和密码一样保管。
- `extras/shiftkey_export_login.py` 是单独的文件，不会被 ShiftKey 运行，只在另一台
  电脑上手动运行。
- 导出文件用你设的密码加密。不要发给别人，也不要提交到 git。
- ShiftKey 会读写 `kiro-cli` 的本地数据库（登录令牌和所选的 Kiro 区域），有系统
  `sqlite3` 命令就用它，没有就用 Python 自带的 `sqlite3` 模块。位置：macOS 是
  `~/Library/Application Support/kiro-cli/data.sqlite3`；Linux 是
  `$XDG_DATA_HOME/kiro-cli/data.sqlite3` 或
  `~/.local/share/kiro-cli/data.sqlite3`；Windows 是
  `%LOCALAPPDATA%\kiro-cli\data.sqlite3`（或
  `%USERPROFILE%\AppData\Local\kiro-cli\data.sqlite3`）。现在的 `kiro-cli` 把
  登录存在这里。
- macOS 上它也会读写钥匙串里三条记录：旧版 `kiro-cli` 用过的
  `kirocli:odic:token` 和 `kirocli:odic:device-registration`，以及 ShiftKey
  自己的备份钥匙 `shiftkey-backup-key`。Windows 上不用旧版那两条记录，备份钥匙
  是上面那个 DPAPI 文件；Linux 上用桌面钥匙环或可选的本机密钥文件。
- 它会联网访问 `management.us-east-1.kiro.dev` 和
  `management.eu-central-1.kiro.dev`（读账号能用的区域和额度），以及
  `oidc.<区域>.amazonaws.com`（用 `kiro-cli` 存的登录续期）。请求里的客户端标识
  写的是 ShiftKey。它不发任何模型请求。
- 「登录新账号」和「重新登录」会运行 `kiro-cli login`（它自己也会联网），并在
  Chrome 无痕窗口里打开它给出的 AWS 登录页（Windows 上找不到 Chrome 时改用
  Microsoft Edge 的 InPrivate 窗口）。只打开 `*.awsapps.com` 和
  `device.sso.<区域>.amazonaws.com` 的页面。
- 自检会对上面 `management` 和 `oidc` 这几个主机的 443 端口做 TLS 握手，并量这次
  握手的时间，不发送任何数据。
- 它会访问本机的 Kiro Crew 网关：`/api/apps/shiftkey/token`、`/api/chat/slots`、
  `/api/status`、`/api/sessions/usage` 和 `/api/notifications/push`。
- 填了飞书机器人地址时，它会连 `open.feishu.cn` 或 `open.larksuite.com`，把同样的
  提醒发到你的飞书群。
- 它每天连一次 `api.github.com`，查有没有新版本。可以在「提醒」面板里关掉。
- 它会运行这些本机命令：`kiro-cli`、`sqlite3`（有时），以及按系统不同：
  macOS 上的 `/usr/bin/security`、`/usr/bin/pgrep`（看终端里有没有开着 kiro-cli
  聊天）和 `osascript`；Linux 上的 `notify-send` 和浏览器；Windows 上的 Windows
  PowerShell 加 Chrome 或 Edge（列进程、弹系统通知、关闭它自己打开的那个浏览器
  窗口）。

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

## 号池（可选）

ShiftKey 可以从共享的号池服务器借账号。这个功能默认关闭，关闭时 ShiftKey 和以前一样：不连任何号池，不写号池设置，也不多打印任何内容。多数用户用不到。号池服务端代码在 `poolsvc/`，客户端代码在 `backend/pool_*.py`，测试在 `tests/test_pool_*.py` 和 `tests/test_poolsvc_*.py`。

## 开发

测试要用到 `cryptography` 包（导出文件用它加密）。Kiro Crew 自带的 Python 里有
它。Apple 芯片的 Mac 上：

```
/Applications/KiroCrew.app/Contents/Resources/backend-dist/kirocrew-backend-arm64/bin/python3 -s -m unittest discover -s tests
```

Linux 上用只装了 `cryptography` 的 venv，同一条命令跑测试，不需要 Kiro Crew（测试里有它请求校验的替身）。先装 `sqlite3`（`apt install sqlite3`）：测试辅助代码会调用 `sqlite3` 命令。`ui-tests` 和 `node --check` 要 node 22 或更新。只在 Mac 上有意义的路径断言，在 Linux 上自动跳过；两条「文件读不了」的测试用 root 跑时也跳过。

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