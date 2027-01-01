#!/bin/sh
# ShiftKey 号池客户端一键安装。两种用法：
#   个人电脑（Mac/Linux，页面「接入」页）：curl -fsSL <池地址>/install-client.sh | sh -s -- --url <池地址>
#     用飞书身份加入：终端打出飞书链接，点一次同意，不需要管理员批准。
#   服务器（页面「服务器」页生成的命令）：curl ... | SHIFTKEY_JOIN_CODE=<一次性码> sh -s -- --url <池地址> [--branch <分支>]
#     码走环境变量，不进进程参数（ps 看不到）；旧的 --code <码> 参数仍可用。
# 做的事：找 python3，缺 cryptography 就在 ~/.shiftkey-pool-venv 建 venv 装上 -> 检查 kiro-cli 并初始化它的库
#   -> git clone 客户端 -> file-key enable -> set pool-url -> set pool-sync on -> 加入 -> 装常驻服务 shiftkey-pool-watch 并开机自启。
# 重复运行安全：已加入就不再加入（带已用过的码重跑也一样，不会关掉 pool-sync），已装就更新并重启服务。
# 本机没有 ShiftKey、没有号的机器：照上面做，什么都不问。
# 本机已经装了 ShiftKey（有自己的号，或有旧的 shiftkey-watch 在跑）：不报错退出，改成原地升级这一份（从 shiftkey-watch 的
#   ExecStart、launchd plist 里找原来的程序目录；Kiro Crew 自带的 app 不替换；找不到就装到 ~/.shiftkey-pool-client）。
#   动手前从 /dev/tty 问一次，三选一：[1] 放进号池（推荐，直接回车就是它）：本机的号逐个放进号池，任何一个失败就停下，什么都不清；
#   [2] 只备份；[3] 取消（退出码 4，什么都不改）。选 1 或 2 都先备份 ~/.shiftkey 和 kiro-cli 登录到 ~/.shiftkey-backup-<时间>，
#   再停旧 shiftkey-watch 并取消自启、清本机的号、接入号池。无人值守：--accounts=pool|backup|cancel 加 --yes（--yes 不带 --accounts 按 pool）；
#   读不到终端又没给参数就按取消处理。
#   撤回：sh <程序目录>/poolsvc/install_client.sh --restore <备份目录>（放回备份，卸掉号池服务，旧服务开回来；放进号池的号不自动删）。
# 自动升级：装好后客户端自己（sk watch 每 30 分钟问一次号池）升级，不用重跑这条命令。只从号池地址下载（https），
#   核对 sha256 和包内容指纹，换文件前备份、换完自检，不过就换回；不碰 ~/.shiftkey 里的号和 kiro-cli 登录。
#   关掉：sk set pool-auto-upgrade off。升级换过文件的 git 程序目录会在 .git 里留记号，重跑本脚本时直接覆盖。
# 隔离目录（--home <目录>，测试用）：借来的号、kiro-cli 登录、客户端、常驻服务（名字带目录编号）都放在这个目录里，
#   不碰原有账号。卸载：sh <目录>/.shiftkey-pool-client/poolsvc/install_client.sh --home <目录> --uninstall
# 退出码：0 成功，1 失败，2 参数不对，3 旧 shiftkey-watch 在跑但脚本停不了它，4 本机已有 ShiftKey 而没有选择（取消）。
set -eu

DEFAULT_REPO="https://github.com/walterwang0x01/shiftkey.git"
DEFAULT_BRANCH="feat/pool-loop-probe"
CRYPTO_PIN="cryptography==48.0.1"   # 和 README 里导出脚本用的版本一致
SERVICE="shiftkey-pool-watch"
LABEL="com.shiftkey.pool-watch"

TMP_UNIT=""
ISO_HOME=""
UNINSTALL=0
JOINED=0
BEFORE=""
SYNC_ON=0
ASSUME_YES=0
ACCOUNTS=""
CHOICE=""
EXISTING=0
RESTORE_DIR=""
BK=""
CHANGED=0
PROG_DIR=""
APP_NOTE=""
PROG_NOTE=""
PROG_HEAD=""
PROG_BRANCH=""
OLD=""
NACC=0
ACC_NAMES=""

say() { printf '%s\n' "$*"; }

# 退出时清临时文件；已经加入成功（码已用掉）但后面失败，说清不用重新要码
finish() {
    rc=$?
    [ -z "$TMP_UNIT" ] || rm -f "$TMP_UNIT"
    if [ "$rc" != 0 ] && [ "$CHANGED" = 1 ]; then
        printf '%s\n' "中途失败了。你原来的号和 kiro-cli 登录都备份在 $BK 。放回原样：" \
            "  curl -fsSL $POOL_URL/install-client.sh | sh -s -- --restore $BK" >&2
        if [ -f "$DIR/poolsvc/install_client.sh" ]; then printf '%s\n' "  或：sh $DIR/poolsvc/install_client.sh --restore $BK" >&2; fi
    fi
    if [ "$rc" != 0 ] && [ "$JOINED" = 1 ]; then
        printf '%s\n' "已加入号池，但常驻服务没装上。不用重新加入，也不用重新要码：" \
            "先手动运行  ${ISO_HOME:+HOME=$ISO_HOME }$PY $DIR/backend/cli.py watch  （即 sk watch）让它在前台跑起来，再请管理员或自己处理服务安装。" >&2
    elif [ "$rc" != 0 ] && [ "$SYNC_ON" = 1 ]; then
        sk set pool-sync off >/dev/null 2>&1 || true   # 没加入成功，不留着开着的同步开关
    fi
}
trap finish EXIT
die() { code=$1; shift; printf '失败：%s\n' "$*" >&2; exit "$code"; }

valid() {   # valid <名字> <正则> <值>
    printf '%s' "$3" | grep -Eq "$2" || die 2 "$1 不合法"
}

parse_args() {
    POOL_URL=""; CODE=${SHIFTKEY_JOIN_CODE:-}; BRANCH="$DEFAULT_BRANCH"
    while [ $# -gt 0 ]; do
        [ "$1" != --uninstall ] || { UNINSTALL=1; shift; continue; }
        [ "$1" != --yes ] || { ASSUME_YES=1; shift; continue; }
        case "$1" in --accounts=*) ACCOUNTS=${1#--accounts=}; shift; continue ;; esac
        [ $# -ge 2 ] || die 2 "参数 $1 缺少值"
        case "$1" in
            --url) POOL_URL=$2 ;;
            --code) CODE=$2 ;;
            --branch) BRANCH=$2 ;;
            --home) ISO_HOME=${2%/} ;;
            --restore) RESTORE_DIR=${2%/} ;;
            --accounts) ACCOUNTS=$2 ;;
            *) die 2 "不认识的参数 $1" ;;
        esac
        shift 2
    done
    [ "$ASSUME_YES" = 0 ] || [ -n "$ACCOUNTS" ] || ACCOUNTS=pool   # --yes 不带 --accounts：按 pool 处理
    [ -z "$RESTORE_DIR" ] || { [ -z "$ACCOUNTS" ] && [ -z "$ISO_HOME" ] && [ "$UNINSTALL" = 0 ]; } || die 2 "--restore 不能和 --accounts、--home、--uninstall 一起用"
    [ -z "$ACCOUNTS" ] || [ -z "$ISO_HOME" ] || die 2 "--accounts 不能和 --home 一起用（--home 是测试用，不碰自己的号）"
    [ -z "$ACCOUNTS" ] || [ "$UNINSTALL" = 0 ] || die 2 "--accounts 不能和 --uninstall 一起用"
    case "$ACCOUNTS" in ""|pool|backup|cancel) ;; *) die 2 "--accounts 只能是 pool、backup 或 cancel" ;; esac
    [ "$UNINSTALL" = 1 ] || [ -n "$RESTORE_DIR" ] || [ -n "$POOL_URL" ] || die 2 "要带 --url"
    [ -z "$RESTORE_DIR" ] || valid "--restore" '^/[A-Za-z0-9._/-]{2,200}$' "$RESTORE_DIR"
    [ "$UNINSTALL" = 0 ] || [ -n "$ISO_HOME" ] || die 2 "--uninstall 要和 --home <目录> 一起用"
    [ -z "$ISO_HOME" ] || valid "--home" '^/[A-Za-z0-9._/-]{2,200}$' "$ISO_HOME"
    POOL_URL=${POOL_URL%/}
    REPO=${SHIFTKEY_REPO:-$DEFAULT_REPO}
    [ -z "$POOL_URL" ] || valid "--url" '^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/[A-Za-z0-9._~/-]*)?$' "$POOL_URL"
    [ -z "$CODE" ] || valid "--code" '^[A-Za-z0-9-]{8,64}$' "$CODE"
    valid "--branch" '^[A-Za-z0-9._/-]{1,100}$' "$BRANCH"
    valid "SHIFTKEY_REPO" '^https://[A-Za-z0-9.-]+/[A-Za-z0-9._/-]+$' "$REPO"
}

setup_paths() {
    PY=${SHIFTKEY_PYTHON:-$(command -v python3 || true)}
    OS=$(uname -s)
    REAL_HOME=$HOME
    SERVICE=shiftkey-pool-watch
    if [ -n "$ISO_HOME" ]; then   # 隔离目录：HOME 指过去，账号、kiro-cli 登录、客户端、venv 全落在里面；服务名带目录编号
        [ "$ISO_HOME" != "$REAL_HOME" ] || die 2 "--home 不能是你自己的主目录"
        TAG=$(printf '%s' "$ISO_HOME" | cksum | cut -d' ' -f1)
        SERVICE="shiftkey-pool-watch-iso-$TAG"; LABEL="com.shiftkey.pool-watch.iso.$TAG"
        HOME=$ISO_HOME; export HOME
    fi
    DIR=${SHIFTKEY_DIR:-$HOME/.shiftkey-pool-client}
    VENV=${SHIFTKEY_VENV:-$HOME/.shiftkey-pool-venv}
}

# 先检查再动手：不满足就什么都不装、不写，直接退出
# 找 python3；缺 cryptography 就在自己的目录建 venv 装上（已建好就直接用）
check_tools() {
    [ -n "$PY" ] || die 1 "没有 python3。Mac 运行 xcode-select --install，Debian/Ubuntu 运行 sudo apt install python3 python3-venv，装好后重新运行这条命令"
    command -v git >/dev/null 2>&1 || die 1 "没有 git，请先安装"
    "$PY" -c 'import cryptography' >/dev/null 2>&1 && return 0
    if [ ! -x "$VENV/bin/python" ] || ! "$VENV/bin/python" -c 'import cryptography' >/dev/null 2>&1; then
        say "正在 $VENV 装 $CRYPTO_PIN ……"
        "$PY" -m venv "$VENV" >/dev/null 2>&1 || die 1 "建 venv 失败，没法装 cryptography（Debian/Ubuntu 先运行 sudo apt install python3-venv）"
        "$VENV/bin/python" -m pip install --quiet --disable-pip-version-check "$CRYPTO_PIN" || die 1 "装 $CRYPTO_PIN 失败，请检查网络"
    fi
    PY="$VENV/bin/python"
}

# kiro-cli：没有就给官方安装命令；有就先让它自己建本地库（不用用户先跑 whoami）
check_kiro() {
    [ -x "$REAL_HOME/.local/bin/kiro-cli" ] && PATH="$REAL_HOME/.local/bin:$PATH"
    if ! command -v kiro-cli >/dev/null 2>&1; then
        say "这台机器还没有 kiro-cli。先运行官方安装命令，装好后重新运行这条命令："
        say "  curl -fsSL https://cli.kiro.dev/install | bash"
        exit 1
    fi
    kiro-cli whoami >/dev/null 2>&1 || true   # 没登录时它返回非 0，但库已经建好
}

# 客户端自己升级过（pool_upgrade.py 换了程序文件，并在 .git 里留了记号）：git 里看到的改动是它换的，重装时放心覆盖
upgraded_mark() { [ -f "$1/.git/shiftkey-pool-upgraded" ]; }

# 已有 1.9.3 的 shiftkey-watch 在跑：提示后退出，不自己关
fetch_client() {
    if [ -d "$DIR/.git" ]; then
        force=""; ! upgraded_mark "$DIR" || force="-f"
        git -C "$DIR" fetch --quiet --depth 1 origin "$BRANCH" || die 1 "更新客户端失败"
        git -C "$DIR" checkout --quiet $force -B "$BRANCH" FETCH_HEAD || die 1 "切换客户端分支失败"
        rm -f "$DIR/.git/shiftkey-pool-upgraded"
    else
        mkdir -p "$(dirname "$DIR")"
        git clone --quiet --depth 1 --branch "$BRANCH" "$REPO" "$DIR" || die 1 "下载客户端失败"
    fi
}

# 原地升级：从号池客户端仓库拉分支，换掉原来那份程序（不另装一份）
fetch_inplace() {
    force=""; ! upgraded_mark "$DIR" || force="-f"
    git -C "$DIR" fetch --quiet "$REPO" "$BRANCH" || die 1 "更新原来的程序失败，没有动它"
    git -C "$DIR" checkout --quiet $force -B "$BRANCH" FETCH_HEAD || die 1 "切换原来的程序到号池版失败"
    rm -f "$DIR/.git/shiftkey-pool-upgraded"
}

sk() { "$PY" "$DIR/backend/cli.py" "$@"; }

# 本机密钥文件只有「Linux、没有钥匙环、还没有密钥文件」时才需要，其余情况 sk 会返回失败（macOS、重跑、有钥匙环）：
# 这一步不算安装失败，不能让脚本退出，否则重跑和 macOS 都装不上。
enable_file_key() {
    [ "${OS:-$(uname -s)}" = Linux ] || return 0   # macOS 用钥匙串，不需要密钥文件
    out=$(sk file-key enable 2>&1) && say "$out"   # 已有钥匙环或密钥文件已存在时会失败，这是正常的，不打字
    return 0
}

# C：机器上已有不在号池模式、存了多个账号的 ShiftKey：先于加入检查（打开同步会被拒），码不会白用掉
join_pool() {
    enable_file_key
    sk set pool-url "$POOL_URL" || die 1 "设置池地址失败"
    was_on=0
    sk settings 2>/dev/null | grep -Eq '^(号池同步|pool sync)' && was_on=1   # 只在开着时才会有这一行
    sk set pool-sync on || die 1 "没有改动这台机器上已有的账号。按上面这句处理好后，重新运行同一条安装命令"
    [ "$was_on" = 1 ] || SYNC_ON=1      # 本来就开着的开关，失败时不能替它关掉
    if [ -n "$CODE" ]; then
        say "正在加入号池……"
        ( SHIFTKEY_JOIN_CODE=$CODE; export SHIFTKEY_JOIN_CODE; sk pool join ) || die 1 "加入号池失败（码可能已过期或已用过，请让管理员重新生成）"
    else
        sk pool join --if-new || die 1 "加入号池失败，请重新运行同一条安装命令"
    fi
    JOINED=1
}

write_unit() {   # write_unit <路径> <用户行> <WantedBy>
    # 服务拿到的 PATH 要和脚本找到 kiro-cli 时的一样，不然服务里找不到 kiro-cli，借号后读不到登录
    unit_path=$(printf '%s' "$PATH" | sed 's/%/%%/g; s/"/\\"/g')
    cat > "$1" <<EOF
[Unit]
Description=ShiftKey pool watch
After=network-online.target
Wants=network-online.target

[Service]
$2Environment=HOME=$HOME
Environment="PATH=$unit_path"
Environment=PYTHONUNBUFFERED=1
ExecStart=$PY $DIR/backend/cli.py watch
Restart=on-failure
RestartSec=30

[Install]
WantedBy=$3
EOF
}

get_priv() {
    priv=""
    if [ "$(id -u)" != 0 ]; then
        if command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then priv="sudo -n"; else priv="none"; fi
    fi
}

install_linux() {
    command -v systemctl >/dev/null 2>&1 || die 1 "没有 systemd，请手动运行：$PY $DIR/backend/cli.py watch"
    unit_dir=${SHIFTKEY_UNIT_DIR:-/etc/systemd/system}
    get_priv
    if [ "$priv" != none ]; then
        # 真机 /etc/systemd/system 恒存在，但测试/容器里可能是自定义目录，先建好
        $priv mkdir -p "$unit_dir"
        TMP_UNIT=$(mktemp)
        write_unit "$TMP_UNIT" "User=$(id -un)
" multi-user.target
        $priv install -m 644 "$TMP_UNIT" "$unit_dir/$SERVICE.service"
        rm -f "$TMP_UNIT"
        $priv systemctl daemon-reload
        $priv systemctl enable --now "$SERVICE.service"
        $priv systemctl restart "$SERVICE.service"
    else   # 没有 root 也没有免密 sudo：退到用户服务，开机自启要用户自己开 linger
        udir=${SHIFTKEY_USER_UNIT_DIR:-$REAL_HOME/.config/systemd/user}
        mkdir -p "$udir"
        write_unit "$udir/$SERVICE.service" "" default.target
        systemctl --user daemon-reload
        systemctl --user enable --now "$SERVICE.service"
        systemctl --user restart "$SERVICE.service"
        say "提示：没有 root 权限，装成了用户服务。要开机自启，请让管理员运行：loginctl enable-linger $(id -un)"
    fi
}

install_mac() {
    dir=${SHIFTKEY_LAUNCH_DIR:-$REAL_HOME/Library/LaunchAgents}
    mkdir -p "$dir"
    plist="$dir/$LABEL.plist"
    cat > "$plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>$LABEL</string>
<key>ProgramArguments</key><array><string>$PY</string><string>$DIR/backend/cli.py</string><string>watch</string></array>
<key>EnvironmentVariables</key><dict><key>HOME</key><string>$HOME</string><key>PYTHONUNBUFFERED</key><string>1</string></dict>
<key>RunAtLoad</key><true/>
<key>KeepAlive</key><true/>
</dict></plist>
EOF
    uid=$(id -u)
    launchctl bootout "gui/$uid/$LABEL" >/dev/null 2>&1 || true
    launchctl bootstrap "gui/$uid" "$plist" || launchctl load -w "$plist" || die 1 "启动 launchd 服务失败"
}

# 停掉并删掉当前 SERVICE（号池常驻服务）：隔离目录卸载和 --restore 共用
remove_service() {
    case "$OS" in
        Linux)
            command -v systemctl >/dev/null 2>&1 || true
            get_priv
            unit_dir=${SHIFTKEY_UNIT_DIR:-/etc/systemd/system}
            udir=${SHIFTKEY_USER_UNIT_DIR:-$REAL_HOME/.config/systemd/user}
            if [ -f "$unit_dir/$SERVICE.service" ] && [ "$priv" != none ]; then
                $priv systemctl disable --now "$SERVICE.service" || true
                $priv rm -f "$unit_dir/$SERVICE.service"
                $priv systemctl daemon-reload || true
            fi
            if [ -f "$udir/$SERVICE.service" ]; then
                systemctl --user disable --now "$SERVICE.service" || true
                rm -f "$udir/$SERVICE.service"
                systemctl --user daemon-reload || true
            fi ;;
        Darwin)
            launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
            rm -f "${SHIFTKEY_LAUNCH_DIR:-$REAL_HOME/Library/LaunchAgents}/$LABEL.plist" ;;
    esac
}

# 卸载隔离目录：停掉并删掉它的常驻服务，再删目录。只删带标记文件的目录（标记是安装时建的）
# 卸载前用这台设备自己的凭据告诉号池「我走了」：号池吊销设备、收回租约。连不上也照常卸载，只提示手动吊销，不影响退出码
tell_pool_leave() {
    lpy=$PY
    [ -z "$lpy" ] || "$lpy" -c 'import cryptography' >/dev/null 2>&1 || lpy="$VENV/bin/python"
    if [ -n "$lpy" ] && [ -f "$DIR/backend/cli.py" ] && "$lpy" "$DIR/backend/cli.py" pool leave; then
        return 0
    fi
    say "号池没收到，请到人员和设备页手动吊销这台设备。"
}

uninstall_iso() {
    [ -f "$ISO_HOME/.shiftkey-pool-iso" ] || die 1 "$ISO_HOME 不是这个脚本建的隔离目录，什么都没删"
    tell_pool_leave
    remove_service
    rm -rf "$ISO_HOME"
    say "已卸载：服务 $SERVICE 和目录 $ISO_HOME 都已删除，你原有的账号没有动。页面「设备」里这台设备的记录要在页面上自己移除。"
}

# ---- 本机已经装了 ShiftKey：原地升级 ----
# 号池自己的系统服务（SERVICE）正在跑的进程不算「手动启动的 watch」：按 systemd 记的主进程号剔掉
drop_own_pids() {
    own=""
    if [ "$OS" = Linux ] && command -v systemctl >/dev/null 2>&1; then
        own=$( { systemctl show -p MainPID --value "$SERVICE.service" 2>/dev/null
                 systemctl --user show -p MainPID --value "$SERVICE.service" 2>/dev/null; } | grep -E '^[1-9][0-9]*$' | tr '\n' ' ' || true)
    fi
    awk -v own="$own" 'BEGIN { n = split(own, a, " "); for (i = 1; i <= n; i++) skip[a[i]] = 1 } !($1 in skip)'
}

cli_dir_from() {   # 从一段文字（ExecStart 行、plist、进程命令行）里取出 .../backend/cli.py 所在的程序目录
    awk '{ n = split($0, a, /[ \t<>"]+/); for (i = 1; i <= n; i++) print a[i] }' | grep '/backend/cli\.py$' | head -n 1 | sed 's,/backend/cli\.py$,,'
}

# 本机有没有 ShiftKey：有自己的号，或有旧 shiftkey-watch 在跑。已经加入号池的机器（有设备令牌）不算：它里面的号是借来的
detect_existing() {
    EXISTING=0
    find_old_services
    NACC=$(find "$HOME/.shiftkey/accounts" -mindepth 1 -maxdepth 1 2>/dev/null | wc -l | tr -d ' ')
    ACC_NAMES=$(find "$HOME/.shiftkey/accounts" -mindepth 1 -maxdepth 1 -exec basename {} \; 2>/dev/null | sort | tr '\n' ' ' || true)
    if [ -f "$HOME/.shiftkey/pool-device-token" ] && [ ! -f "$HOME/.shiftkey/pool-upgrade-pending" ] && [ -z "$OLD" ]; then
        EXISTING=0      # 已经加入、没有升级到一半：号都是借来的
        return 0
    fi
    if [ "${NACC:-0}" -gt 0 ] || [ -n "$OLD" ]; then EXISTING=1; fi
}

# 原来的程序装在哪：shiftkey-watch 的 ExecStart、launchd plist、正在跑的进程。Kiro Crew 自带的 app 不碰，只记一句
find_program() {
    PROG_DIR=""; cand=""
    case "$OS" in
        Linux)
            for f in "${SHIFTKEY_UNIT_DIR:-/etc/systemd/system}/shiftkey-watch.service" \
                     "${SHIFTKEY_USER_UNIT_DIR:-$REAL_HOME/.config/systemd/user}/shiftkey-watch.service"; do
                [ -f "$f" ] || continue
                c=$(grep -m1 '^ExecStart=' "$f" | cli_dir_from || true)
                [ -z "$c" ] || { cand=$c; break; }
            done ;;
        Darwin)
            for l in $(printf '%s\n' "$OLD" | awk '$1 == "launchd" {print $2}'); do
                c=$(cli_dir_from < "${SHIFTKEY_LAUNCH_DIR:-$REAL_HOME/Library/LaunchAgents}/$l.plist" || true)
                [ -z "$c" ] || { cand=$c; break; }
            done ;;
    esac
    if [ -z "$cand" ] && command -v pgrep >/dev/null 2>&1; then
        cand=$(pgrep -fl 'cli.py watch' 2>/dev/null | grep -v -F "$DIR/backend/cli.py" | drop_own_pids | cli_dir_from || true)
    fi
    case "$cand" in
        "$REAL_HOME"/.kiro/crew/apps/*)
            APP_NOTE="Kiro Crew 自带的 ShiftKey（$cand）没有替换，它还是原来的版本。"; cand="" ;;
    esac
    if [ -z "$cand" ] && [ -f "$REAL_HOME/.kiro/crew/apps/shiftkey/backend/cli.py" ]; then
        APP_NOTE="Kiro Crew 自带的 ShiftKey（$REAL_HOME/.kiro/crew/apps/shiftkey）没有替换，它还是原来的版本。"
    fi
    [ -n "$cand" ] || return 0
    printf '%s' "$cand" | grep -Eq '^/[A-Za-z0-9._/-]{2,200}$' || return 0
    if [ ! -f "$cand/backend/cli.py" ] || [ ! -d "$cand/.git" ]; then
        PROG_NOTE="原来的程序在 $cand ，但它不是 git 目录，没有动它。"; return 0
    fi
    if [ -n "$(git -C "$cand" status --porcelain 2>/dev/null)" ] && ! upgraded_mark "$cand"; then
        PROG_NOTE="原来的程序在 $cand ，但里面有没提交的改动，没有动它。"; return 0
    fi
    PROG_DIR=$cand
}

rerun_cmd() {   # rerun_cmd <参数>
    printf '%s' "curl -fsSL $POOL_URL/install-client.sh | ${CODE:+SHIFTKEY_JOIN_CODE=<新的一次性码> }sh -s -- --url $POOL_URL $1"
}

cancel_exit() {   # cancel_exit <原因>
    say "$1没有改动任何东西。无人值守时重新运行并带上选择："
    say "  号放进号池（推荐）：$(rerun_cmd '--accounts=pool --yes')"
    say "  只备份，本机以后只用号池：$(rerun_cmd '--accounts=backup --yes')"
    say "  --home <目录> 是测试用：借来的号放在单独目录，不碰你的号。"
    [ -z "$CODE" ] || say "  （服务器的一次性码要在页面重新生成）"
    exit 4
}

show_existing() {
    say "这台机器上已经装了 ShiftKey："
    say "  自己的号（${NACC} 个）：${ACC_NAMES:-无}"
    if [ -n "$OLD" ]; then
        say "  旧服务（会停掉并取消开机自启）："
        printf '%s\n' "$OLD" | while read -r kind name; do say "    $kind $name"; done
    else
        say "  没有旧服务在跑。"
    fi
    if [ -n "$PROG_DIR" ]; then
        say "  原来的程序在 $PROG_DIR ，会原地换成号池版，不另外装一份。"
    else
        say "  ${PROG_NOTE:-没找到原来的程序，}号池版会装到 $DIR 。"
    fi
    [ -z "$APP_NOTE" ] || say "  $APP_NOTE"
    say "  动手前先备份 ~/.shiftkey 和 kiro-cli 当前登录。"
}

# 选择：--accounts 给了就用它；没给就问。读不到终端又没给参数，按取消处理
choose_accounts() {
    tty=${SHIFTKEY_TTY:-/dev/tty}
    CHOICE=$ACCOUNTS
    if [ -z "$CHOICE" ]; then
        ( : < "$tty" ) 2>/dev/null || cancel_exit "读不到终端，也没有 --accounts 参数，按取消处理。"
        say ""
        say "本机这 ${NACC} 个号怎么处理？"
        say "  [1] 放进号池（推荐，直接回车就是它）：把号逐个放进号池，号池自己刷新令牌；任何一个失败就停下，什么都不清。"
        say "  [2] 只备份：备份后清掉本机的号，本机以后只用号池里借的号。"
        say "  [3] 取消：什么都不改。"
        printf '输入 1、2 或 3 再回车（直接回车是 1）：'
        ans="3"
        read -r ans < "$tty" || ans="3"   # 读到文件尾（终端被关）按取消，不当成直接回车
        case "$ans" in ""|1) CHOICE=pool ;; 2) CHOICE=backup ;; *) CHOICE=cancel ;; esac
    elif [ "$ASSUME_YES" = 0 ] && [ "$CHOICE" != cancel ]; then
        ( : < "$tty" ) 2>/dev/null || cancel_exit "读不到终端没法让你确认，也没有加 --yes，按取消处理。"
        printf '选择是「%s」，确认请输入 yes 再回车：' "$CHOICE"
        ans=""
        read -r ans < "$tty" || ans=""
        [ "$ans" = yes ] || CHOICE=cancel
    fi
    if [ "$CHOICE" = cancel ]; then say "已取消。没有改动任何东西。"; exit 4; fi
}

install_service() {
    case "$OS" in
        Linux) install_linux ;;
        Darwin) install_mac ;;
        *) die 1 "不支持的系统 $OS" ;;
    esac
}

upgrade_install() {
    command -v git >/dev/null 2>&1 || die 1 "没有 git，请先安装"
    find_program
    show_existing
    choose_accounts
    check_tools
    check_kiro
    git ls-remote --exit-code "$REPO" "$BRANCH" >/dev/null 2>&1 || die 1 "连不上客户端仓库或没有分支 $BRANCH，没有改动任何东西"
    BK="$HOME/.shiftkey-backup-$(date +%Y%m%d-%H%M%S)"
    valid "备份目录" '^/[A-Za-z0-9._/-]{2,200}$' "$BK"
    backup_all
    say "已备份到 $BK 。"
    if [ -n "$PROG_DIR" ]; then DIR=$PROG_DIR; fetch_inplace; else fetch_client; fi
    enable_file_key
    sk set pool-url "$POOL_URL" || die 1 "设置池地址失败"
    if [ -f "$HOME/.shiftkey/pool-device-token" ]; then
        say "这台机器上次已经加入过号池，不再重新加入，直接继续。"
    elif [ -n "$CODE" ]; then
        say "正在加入号池……"
        ( SHIFTKEY_JOIN_CODE=$CODE; export SHIFTKEY_JOIN_CODE; sk pool join ) || die 1 "加入号池失败（码可能已过期或已用过，请让管理员重新生成）。本机的号一个都没清、旧服务没停"
    else
        sk pool join --if-new || die 1 "加入号池失败，本机的号一个都没清、旧服务没停"
    fi
    # 升级做到一半的记号：重跑同一条命令时仍走升级流程（设备令牌已经有了）
    [ ! -f "$HOME/.shiftkey/pool-device-token" ] || : > "$HOME/.shiftkey/pool-upgrade-pending"
    if [ "$CHOICE" = pool ]; then
        say "正在把本机的号放进号池……"
        CONTRIB_RC=0
        CONTRIB_OUT=$(sk pool contribute 2>&1) || CONTRIB_RC=$?
        printf '%s\n' "$CONTRIB_OUT"
        if [ "$CONTRIB_RC" != 0 ]; then
            if printf '%s' "$CONTRIB_OUT" | grep -q removed_in_pool; then
                say "有号已在号池里被移出，不会再放回去，所以重新运行同一条命令还是会失败。两条路："
                say "  1. 不要这个号了：重新运行并选「只备份」，号留在备份里，本机以后只用号池的号："
                say "     $(rerun_cmd '--accounts=backup --yes')"
                say "  2. 还要这个号：先在号池网页「账号」页把它重新加回来，再重新运行同一条命令。"
                die 1 "放进号池没有全部成功。本机的号一个都没清、旧服务没停；已放进去的号还在号池里"
            fi
            die 1 "放进号池没有全部成功。本机的号一个都没清、旧服务没停；已放进去的号还在号池里。可以重新运行同一条命令"
        fi
        : > "$BK/contributed"
    fi
    JOINED=1
    stop_old_services
    find "$HOME/.shiftkey/accounts" -mindepth 1 -maxdepth 1 -exec rm -rf {} + 2>/dev/null || true
    rm -f "$HOME/.shiftkey/pool-upgrade-pending"
    sk set pool-sync on || die 1 "打开号池同步失败"
    say "旧服务已停，本机自己的 $NACC 个号已清掉。接着装号池服务……"
    install_service
    report_borrowed
    upgrade_tail
}

upgrade_tail() {
    say "你原来的号、~/.shiftkey 和 kiro-cli 登录备份在 $BK 。想放回原样（卸掉号池服务，旧服务开回来）："
    say "  sh $DIR/poolsvc/install_client.sh --restore $BK"
    [ "$CHOICE" != pool ] || say "放进号池的号撤回时不会自动删，要删请在页面「号」页自己移除。"
    [ -z "$APP_NOTE" ] || say "$APP_NOTE"
}

# ---- 备份、停旧服务、放回 ----
kiro_db() {   # kiro-cli 当前登录用的库文件
    if [ "$OS" = Darwin ]; then
        printf '%s' "$HOME/Library/Application Support/kiro-cli/data.sqlite3"
    else
        case "${XDG_DATA_HOME:-}" in
            /*) printf '%s' "$XDG_DATA_HOME/kiro-cli/data.sqlite3" ;;
            *) printf '%s' "$HOME/.local/share/kiro-cli/data.sqlite3" ;;
        esac
    fi
}

# 找出要停的旧 shiftkey-watch，一行一个："system|user <服务名>" 或 "launchd <标签>"；停不了的直接退出 3，什么都没改
find_old_services() {
    OLD=""
    case "$OS" in
        Linux)
            if command -v systemctl >/dev/null 2>&1; then
                if systemctl is-active --quiet shiftkey-watch.service 2>/dev/null; then
                    get_priv
                    [ "$priv" != none ] || { say "旧的系统服务 shiftkey-watch 在运行，但你不是 root，也没有免密 sudo，停不了它。没有改动任何东西。请用有权限的账号运行。"; exit 3; }
                    OLD="system shiftkey-watch.service"
                fi
                if systemctl --user is-active --quiet shiftkey-watch.service 2>/dev/null; then
                    OLD="${OLD:+$OLD
}user shiftkey-watch.service"
                fi
            fi ;;
        Darwin)
            labels=$(launchctl list 2>/dev/null | grep -i 'shiftkey' | grep -i 'watch' | grep -v "$LABEL" | awk '{print $NF}' || true)
            for l in $labels; do
                [ -f "${SHIFTKEY_LAUNCH_DIR:-$REAL_HOME/Library/LaunchAgents}/$l.plist" ] || { say "launchd 里的 $l 找不到启动文件，停掉后没法保证能放回。没有改动任何东西。"; exit 3; }
                OLD="${OLD:+$OLD
}launchd $l"
            done ;;
    esac
    if [ -z "$OLD" ] && command -v pgrep >/dev/null 2>&1; then
        if pgrep -fl 'cli.py watch' 2>/dev/null | grep -v -F "$DIR/backend/cli.py" | drop_own_pids | grep -q .; then
            say "有手动启动的 cli.py watch 在运行，脚本不知道怎么停它。请先自己停掉，再重新运行。没有改动任何东西。"
            exit 3
        fi
    fi
}

copy_db_files() {   # copy_db_files <来源库路径> <目标目录> ：库文件和它的 -wal -shm
    for suf in "" -wal -shm; do
        [ ! -f "$1$suf" ] || cp -p "$1$suf" "$2/$(basename "$1")$suf" || return 1
    done
}

backup_all() {
    umask 077
    [ ! -e "$BK" ] || die 1 "$BK 已经存在，请过一秒再运行"
    mkdir "$BK" || die 1 "建不了备份目录 $BK ，没有改动任何东西"
    chmod 700 "$BK"
    CHANGED=1
    : > "$BK/.shiftkey-replace-backup"
    if [ -d "$HOME/.shiftkey" ]; then
        cp -Rp "$HOME/.shiftkey" "$BK/shiftkey" || { rm -rf "$BK"; CHANGED=0; die 1 "备份 ~/.shiftkey 失败，没有改动任何东西"; }
        nb=$(find "$BK/shiftkey/accounts" -mindepth 1 -maxdepth 1 2>/dev/null | wc -l | tr -d ' ')
        [ "$nb" = "$NACC" ] || { rm -rf "$BK"; CHANGED=0; die 1 "备份里的账号数（$nb）和本机（$NACC）对不上，没有改动任何东西"; }
    fi
    db=$(kiro_db)
    printf '%s\n' "$db" > "$BK/kiro-db-path"
    mkdir "$BK/kiro-cli"
    copy_db_files "$db" "$BK/kiro-cli" || { rm -rf "$BK"; CHANGED=0; die 1 "备份 kiro-cli 登录失败，没有改动任何东西"; }
    printf '%s\n' "$OLD" > "$BK/services"
    printf '%s\n' "$CHOICE" > "$BK/choice"
    if [ -n "$PROG_DIR" ]; then
        PROG_HEAD=$(git -C "$PROG_DIR" rev-parse HEAD) || { rm -rf "$BK"; CHANGED=0; die 1 "读不到原来程序的版本，没有改动任何东西"; }
        PROG_BRANCH=$(git -C "$PROG_DIR" symbolic-ref -q --short HEAD || true)
        printf 'dir=%s\nhead=%s\nbranch=%s\n' "$PROG_DIR" "$PROG_HEAD" "$PROG_BRANCH" > "$BK/program"
    fi
}

stop_old_services() {
    [ -n "$OLD" ] || return 0
    uid=$(id -u)
    while read -r kind name; do
        case "$kind" in
            system) $priv systemctl disable --now "$name" || die 1 "停不掉 $name" ;;
            user) systemctl --user disable --now "$name" || die 1 "停不掉用户服务 $name" ;;
            launchd)
                launchctl bootout "gui/$uid/$name" >/dev/null 2>&1 || true
                launchctl disable "gui/$uid/$name" || die 1 "取消 $name 的自启失败" ;;
        esac
    done < "$BK/services"
}

# ---- --restore：放回 --replace 之前的样子 ----
restore_backup() {
    BK=$RESTORE_DIR
    [ -f "$BK/.shiftkey-replace-backup" ] || die 1 "$BK 不是 --replace 建的备份目录，什么都没改"
    stamp=$(date +%Y%m%d-%H%M%S)
    # 号池期间装的程序可能在原来的程序目录里；先用这台设备的凭据告诉号池「我走了」（连不上也照常恢复），再卸服务、放回原样
    pd=$(sed -n 's/^dir=//p' "$BK/program" 2>/dev/null || true)
    if [ -n "$pd" ] && [ -f "$pd/backend/cli.py" ]; then DIR=$pd; fi
    tell_pool_leave
    remove_service
    aside="$HOME/.shiftkey-pool-after-$stamp"
    [ ! -e "$aside" ] || die 1 "$aside 已存在，请过一秒再运行"
    if [ -e "$HOME/.shiftkey" ]; then mv "$HOME/.shiftkey" "$aside" || die 1 "挪不开现在的 ~/.shiftkey"; fi
    if [ -d "$BK/shiftkey" ]; then cp -Rp "$BK/shiftkey" "$HOME/.shiftkey" || die 1 "放回 ~/.shiftkey 失败，备份还在 $BK"; fi
    db=$(cat "$BK/kiro-db-path" 2>/dev/null || true)
    if [ -n "$db" ]; then
        mkdir -p "$(dirname "$db")"
        for suf in "" -wal -shm; do
            [ ! -e "$db$suf" ] || mv "$db$suf" "$db$suf.pool-after-$stamp" || die 1 "挪不开现在的 kiro-cli 登录文件"
            [ ! -f "$BK/kiro-cli/$(basename "$db")$suf" ] || cp -p "$BK/kiro-cli/$(basename "$db")$suf" "$db$suf" || die 1 "放回 kiro-cli 登录失败，备份还在 $BK"
        done
    fi
    if [ -f "$BK/program" ]; then
        pd=$(sed -n 's/^dir=//p' "$BK/program"); ph=$(sed -n 's/^head=//p' "$BK/program"); pb=$(sed -n 's/^branch=//p' "$BK/program")
        if [ -d "$pd/.git" ] && [ -n "$ph" ]; then
            if [ -n "$pb" ]; then git -C "$pd" checkout --quiet -f -B "$pb" "$ph" || die 1 "把原来的程序放回 $ph 失败，备份还在 $BK"
            else git -C "$pd" checkout --quiet -f --detach "$ph" || die 1 "把原来的程序放回 $ph 失败，备份还在 $BK"
            fi
        fi
    fi
    bad=0
    if [ -s "$BK/services" ]; then
        uid=$(id -u)
        get_priv
        while read -r kind name; do
            case "$kind" in
                system) if [ "$priv" = none ]; then bad=1; say "没有权限开回系统服务 $name，请用有权限的账号运行：systemctl enable --now $name"; else $priv systemctl enable --now "$name" || bad=1; fi ;;
                user) systemctl --user enable --now "$name" || bad=1 ;;
                launchd)
                    launchctl enable "gui/$uid/$name" || bad=1
                    plist="${SHIFTKEY_LAUNCH_DIR:-$REAL_HOME/Library/LaunchAgents}/$name.plist"
                    launchctl bootstrap "gui/$uid" "$plist" || launchctl load -w "$plist" || bad=1 ;;
            esac
        done < "$BK/services"
    fi
    say "已放回：~/.shiftkey、kiro-cli 登录和原来的程序回到备份时的样子，号池服务已卸掉。"
    if [ -f "$BK/contributed" ]; then say "备份前已经放进号池的号还在号池里，没有删。要删请在页面「号」页自己移除。"; fi
    say "号池期间的 ~/.shiftkey 挪到了 $aside （里面有这台设备的号池凭证；确认不用了可以自己删）。页面「设备」里这台设备的记录要在页面上自己移除。"
    say "号池开了设备令牌模式时，$aside 和 kiro-cli 登录文件旁的 *.pool-after-$stamp 里可能还有借来的号的 Kiro 长期令牌（离线卸载、清理没成功时），请确认后删除。"
    [ "$bad" = 0 ] || die 1 "旧服务没有全部开回来，请按上面的提示处理"
}

prepare_iso() {   # 隔离目录：新建（权限 700）并放标记；已存在但不是我们建的非空目录不用
    [ -z "$ISO_HOME" ] || [ -f "$ISO_HOME/.shiftkey-pool-iso" ] && return 0
    [ -z "$(ls -A "$ISO_HOME" 2>/dev/null)" ] || die 1 "$ISO_HOME 已存在且里面有东西，换一个新目录"
    mkdir -p "$ISO_HOME" && chmod 700 "$ISO_HOME" && : > "$ISO_HOME/.shiftkey-pool-iso"
}

main() {
    parse_args "$@"
    setup_paths
    if [ "$UNINSTALL" = 1 ]; then uninstall_iso; exit 0; fi
    if [ -n "$RESTORE_DIR" ]; then restore_backup; exit 0; fi
    EXISTING=0
    [ -n "$ISO_HOME" ] || detect_existing
    if [ "$EXISTING" = 1 ]; then upgrade_install; exit 0; fi
    prepare_iso
    check_tools
    check_kiro
    fetch_client
    BEFORE=$(ls -1 "$HOME/.shiftkey/accounts" 2>/dev/null || true)   # 安装前已有的账号，结尾只报新增的
    join_pool
    install_service
    report_borrowed
    iso_tail
}

# 小代理记在 pool-agent.json 里、本机现在借着的号（名字）；没借着、记录读不出、号文件不在都返回空
borrowed_now() {
    st="$HOME/.shiftkey/pool-agent.json"
    [ -f "$st" ] || return 0
    name=$("$PY" -c 'import json, sys
d = json.load(open(sys.argv[1]))
n = (d.get("lease") or {}).get("local_name") or ""
print(n if n in (d.get("borrowed") or []) else "")' "$st" 2>/dev/null || true)
    printf '%s' "$name" | grep -Eq '^[A-Za-z0-9._-]{1,80}$' || return 0
    [ -e "$HOME/.shiftkey/accounts/$name" ] && printf '%s' "$name"
    return 0
}

# 服务一启动就会借号；最多等 $SHIFTKEY_WAIT 秒（默认 60）看借到了哪个号
# 重跑接入命令时，号在安装前就借着了（不是新出现的账号文件）：认小代理记下的借着的号，不用等
report_borrowed() {
    n=0; got=""
    while :; do
        got=""
        for f in "$HOME"/.shiftkey/accounts/*; do
            [ -e "$f" ] || continue
            printf '%s\n' "$BEFORE" | grep -Fxq -- "${f##*/}" || { got=${f##*/}; break; }
        done
        [ -n "$got" ] || got=$(borrowed_now)
        [ -n "$got" ] || [ "$n" -ge "${SHIFTKEY_WAIT:-60}" ] && break
        sleep 3; n=$((n + 3))
    done
    if [ -n "$got" ]; then
        say "已加入并在后台运行，借到了号 ${got}。管理页：$POOL_URL/#/people"
    else
        say "已加入并在后台运行，暂时还没借到号（池里可能没有空号，服务会继续试）。管理页：$POOL_URL/#/people"
    fi
}

iso_tail() {
    [ -z "$ISO_HOME" ] || say "这是隔离目录安装，号和登录都在 $ISO_HOME。看状态：HOME=$ISO_HOME $PY $DIR/backend/cli.py settings    卸载：sh $DIR/poolsvc/install_client.sh --home $ISO_HOME --uninstall"
}

if [ -z "${SHIFTKEY_INSTALL_NO_MAIN:-}" ]; then
    main "$@"
fi
