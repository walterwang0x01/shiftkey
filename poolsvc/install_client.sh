#!/bin/sh
# ShiftKey 号池客户端一键安装。两种用法：
#   个人电脑（Mac/Linux，页面「接入」页）：curl -fsSL <池地址>/install-client.sh | sh -s -- --url <池地址>
#     用飞书身份加入：终端打出飞书链接，点一次同意，不需要管理员批准。
#   服务器（页面「服务器」页生成的命令）：curl ... | SHIFTKEY_JOIN_CODE=<一次性码> sh -s -- --url <池地址> [--branch <分支>]
#     码走环境变量，不进进程参数（ps 看不到）；旧的 --code <码> 参数仍可用。
# 做的事：找 python3，缺 cryptography 就在 ~/.shiftkey-pool-venv 建 venv 装上 -> 检查 kiro-cli 并初始化它的库
#   -> git clone 客户端 -> file-key enable -> set pool-url -> set pool-sync on -> 加入 -> 装常驻服务 shiftkey-pool-watch 并开机自启。
# 重复运行安全：已加入就不再加入（带已用过的码重跑也一样，不会关掉 pool-sync），已装就更新并重启服务。
# 不碰已有的 shiftkey-watch 服务和 ~/.shiftkey 里原有账号；机器上已有 shiftkey-watch 在跑就停下提示，不自己关。
# 机器上已有账号（2 个以上）或已有 shiftkey-watch 在跑时：先检查，什么都不装不写就退出，并给出隔离目录的完整命令。
# 隔离目录（--home <目录>）：借来的号、kiro-cli 登录、客户端、常驻服务（名字带目录编号，和原有服务不冲突）都放在这个目录里，
#   不碰原有账号。卸载：sh <目录>/.shiftkey-pool-client/poolsvc/install_client.sh --home <目录> --uninstall
# --replace：本机只用号池。先检查，再列出要清掉的号和要停的旧服务，输入 yes 确认（--yes 跳过；读不到终端又没加 --yes 就退出，什么都不改），
#   然后备份 ~/.shiftkey 和 kiro-cli 登录到 ~/.shiftkey-backup-<时间>，停掉并取消自启旧的 shiftkey-watch，清掉自己的号，再照常接入。
#   撤回：sh <客户端目录>/poolsvc/install_client.sh --restore <备份目录>。--replace 不能和 --home 一起用。
# 退出码：0 成功，1 失败，2 参数不对，3 已有 shiftkey-watch 在跑，4 本机已有 2 个以上账号。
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
REPLACE=0
ASSUME_YES=0
RESTORE_DIR=""
BK=""
CHANGED=0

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
        [ "$1" != --replace ] || { REPLACE=1; shift; continue; }
        [ "$1" != --yes ] || { ASSUME_YES=1; shift; continue; }
        [ $# -ge 2 ] || die 2 "参数 $1 缺少值"
        case "$1" in
            --url) POOL_URL=$2 ;;
            --code) CODE=$2 ;;
            --branch) BRANCH=$2 ;;
            --home) ISO_HOME=${2%/} ;;
            --restore) RESTORE_DIR=${2%/} ;;
            *) die 2 "不认识的参数 $1" ;;
        esac
        shift 2
    done
    [ "$REPLACE" = 0 ] || [ -z "$ISO_HOME" ] || true || die 2 "--replace 和 --home 不能一起用（--replace 是清掉自己的号，--home 是不碰自己的号）"
    [ -z "$RESTORE_DIR" ] || { [ "$REPLACE" = 0 ] && [ -z "$ISO_HOME" ] && [ "$UNINSTALL" = 0 ]; } || die 2 "--restore 不能和 --replace、--home、--uninstall 一起用"
    [ "$ASSUME_YES" = 0 ] || [ "$REPLACE" = 1 ] || die 2 "--yes 只能和 --replace 一起用"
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
precheck() {
    [ -z "$ISO_HOME" ] || return 0   # 隔离目录里是空的，不看原有账号和旧服务
    check_old_watch
    n=$(find "$HOME/.shiftkey/accounts" -mindepth 1 -maxdepth 1 2>/dev/null | wc -l | tr -d ' ')
    [ "${n:-0}" -gt 1 ] || return 0
    say "这台机器不能直接接入号池：本机已有 $n 个自己的账号，号池模式只放借来的一个，会动到它们。"
    say "没有改动任何东西（没装依赖、没写设置、一次性码也没用掉）。两种办法："
    say "  1. 换一台没有自己账号的机器接入。"
    say "  2. 用隔离目录，借来的号放在单独目录里，不碰你的 $n 个账号。重新运行："
    say "     $(iso_cmd)"
    say "  3. 本机以后只用号池：你的 $n 个账号和 kiro-cli 登录先备份，再清掉，一条命令做完，也能一条命令放回。重新运行："
    say "     $(replace_cmd)"
    exit 4
}

iso_cmd() {
    c="curl -fsSL $POOL_URL/install-client.sh | ${CODE:+SHIFTKEY_JOIN_CODE=<新的一次性码> }sh -s -- --url $POOL_URL --home $REAL_HOME/shiftkey-pool-iso"
    [ -z "$CODE" ] || c="$c    （服务器的一次性码要在页面重新生成）"
    printf '%s' "$c"
}

replace_cmd() {
    c="curl -fsSL $POOL_URL/install-client.sh | ${CODE:+SHIFTKEY_JOIN_CODE=<新的一次性码> }sh -s -- --url $POOL_URL --replace"
    [ -z "$CODE" ] || c="$c    （服务器的一次性码要在页面重新生成）"
    printf '%s' "$c"
}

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

# 已有 1.9.3 的 shiftkey-watch 在跑：提示后退出，不自己关
check_old_watch() {
    found=""
    case "$OS" in
        Linux)
            if command -v systemctl >/dev/null 2>&1; then
                systemctl is-active --quiet shiftkey-watch.service 2>/dev/null && found="系统服务 shiftkey-watch"
                systemctl --user is-active --quiet shiftkey-watch.service 2>/dev/null && found="用户服务 shiftkey-watch"
            fi ;;
        Darwin)
            launchctl list 2>/dev/null | grep -i 'shiftkey' | grep -i 'watch' | grep -qv "$LABEL" && found="launchd 里的 shiftkey watch" ;;
    esac
    if [ -z "$found" ] && command -v pgrep >/dev/null 2>&1; then
        pgrep -fl 'cli.py watch' 2>/dev/null | grep -v -F "$DIR/backend/cli.py" | grep -q . && found="正在运行的 cli.py watch 进程"
    fi
    if [ -n "$found" ]; then
        say "这台机器上已有不在号池模式的 shiftkey-watch 在运行（$found），为了不动你已有的账号，号池客户端不会自己关它。"
        say "没有改动任何东西。两种办法："
        say "  1. 先停掉它（systemctl stop shiftkey-watch；Mac 或手动启动的，用你启动它的方式停掉），再重新运行这条安装命令。"
        say "  2. 用隔离目录，不碰它和你的账号。重新运行："
        say "     $(iso_cmd)"
        say "  3. 本机以后只用号池：先备份你的账号和 kiro-cli 登录，再停掉旧的 shiftkey-watch 并取消开机自启、清掉自己的号，也能一条命令放回。重新运行："
        say "     $(replace_cmd)"
        exit 3
    fi
}

fetch_client() {
    if [ -d "$DIR/.git" ]; then
        git -C "$DIR" fetch --quiet --depth 1 origin "$BRANCH" || die 1 "更新客户端失败"
        git -C "$DIR" checkout --quiet -B "$BRANCH" FETCH_HEAD || die 1 "切换客户端分支失败"
    else
        mkdir -p "$(dirname "$DIR")"
        git clone --quiet --depth 1 --branch "$BRANCH" "$REPO" "$DIR" || die 1 "下载客户端失败"
    fi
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
    cat > "$1" <<EOF
[Unit]
Description=ShiftKey pool watch
After=network-online.target
Wants=network-online.target

[Service]
$2Environment=HOME=$HOME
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
uninstall_iso() {
    [ -f "$ISO_HOME/.shiftkey-pool-iso" ] || die 1 "$ISO_HOME 不是这个脚本建的隔离目录，什么都没删"
    remove_service
    rm -rf "$ISO_HOME"
    say "已卸载：服务 $SERVICE 和目录 $ISO_HOME 都已删除，你原有的账号没有动。页面「设备」里这台设备的记录要在页面上自己移除。"
}

# ---- --replace：本机只用号池 ----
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
        if pgrep -fl 'cli.py watch' 2>/dev/null | grep -v -F "$DIR/backend/cli.py" | grep -q .; then
            say "有手动启动的 cli.py watch 在运行，脚本不知道怎么停它。请先自己停掉，再重新运行。没有改动任何东西。"
            exit 3
        fi
    fi
}

confirm_replace() {
    say "即将把这台机器改成只用号池。会做这些事："
    say "  要清掉的账号（${NACC} 个）：${ACC_NAMES:-无}"
    if [ -n "$OLD" ]; then
        say "  要停掉并取消开机自启的旧服务："
        printf '%s\n' "$OLD" | while read -r kind name; do say "    $kind $name"; done
    else
        say "  没有要停的旧服务。"
    fi
    say "  先备份到 $BK （~/.shiftkey 整个目录和 kiro-cli 当前登录），之后可以用 --restore 放回。"
    [ "$ASSUME_YES" = 0 ] || return 0
    tty=${SHIFTKEY_TTY:-/dev/tty}
    if ! ( : < "$tty" ) 2>/dev/null; then
        say "读不到终端，没法让你确认，也没有加 --yes。没有改动任何东西。"
        exit 1
    fi
    printf '确认请输入 yes 再回车：'
    ans=""
    read -r ans < "$tty" || ans=""
    [ "$ans" = yes ] || { say "没有输入 yes，已取消。没有改动任何东西。"; exit 1; }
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

replace_prepare() {
    find_old_services
    NACC=$(find "$HOME/.shiftkey/accounts" -mindepth 1 -maxdepth 1 2>/dev/null | wc -l | tr -d ' ')
    ACC_NAMES=$(find "$HOME/.shiftkey/accounts" -mindepth 1 -maxdepth 1 -exec basename {} \; 2>/dev/null | tr '\n' ' ' || true)
    BK="$HOME/.shiftkey-backup-$(date +%Y%m%d-%H%M%S)"
    valid "备份目录" '^/[A-Za-z0-9._/-]{2,200}$' "$BK"
    check_tools
    check_kiro
    git ls-remote --exit-code "$REPO" "$BRANCH" >/dev/null 2>&1 || die 1 "连不上客户端仓库或没有分支 $BRANCH，没有改动任何东西"
    confirm_replace
    backup_all
    [ -z "$OLD" ] || get_priv
    stop_old_services
    find "$HOME/.shiftkey/accounts" -mindepth 1 -maxdepth 1 -exec rm -rf {} + 2>/dev/null || true
    say "已备份到 $BK ，旧服务已停，自己的 $NACC 个账号已清掉。接着接入号池……"
}

# ---- --restore：放回 --replace 之前的样子 ----
restore_backup() {
    BK=$RESTORE_DIR
    [ -f "$BK/.shiftkey-replace-backup" ] || die 1 "$BK 不是 --replace 建的备份目录，什么都没改"
    stamp=$(date +%Y%m%d-%H%M%S)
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
    bad=0
    if [ -s "$BK/services" ]; then
        uid=$(id -u)
        get_priv
        while read -r kind name; do
            case "$kind" in
                system) if [ "${priv:-none}" = none ]; then bad=1; say "没有权限开回系统服务 $name，请用有权限的账号运行：systemctl enable --now $name"; else $priv systemctl enable --now "$name" || bad=1; fi ;;
                user) systemctl --user enable --now "$name" || bad=1 ;;
                launchd)
                    launchctl enable "gui/$uid/$name" || bad=1
                    plist="${SHIFTKEY_LAUNCH_DIR:-$REAL_HOME/Library/LaunchAgents}/$name.plist"
                    launchctl bootstrap "gui/$uid" "$plist" || launchctl load -w "$plist" || bad=1 ;;
            esac
        done < "$BK/services"
    fi
    say "已放回：~/.shiftkey 和 kiro-cli 登录回到备份时的样子，号池服务已卸掉。"
    say "号池期间的 ~/.shiftkey 挪到了 $aside （里面有这台设备的号池凭证；确认不用了可以自己删）。页面「设备」里这台设备的记录要在页面上自己移除。"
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
    if [ "$REPLACE" = 1 ]; then replace_prepare; else precheck; fi
    prepare_iso
    check_tools
    check_kiro
    fetch_client
    BEFORE=$(ls -1 "$HOME/.shiftkey/accounts" 2>/dev/null || true)   # 安装前已有的账号，结尾只报新增的
    join_pool
    case "$OS" in
        Linux) install_linux ;;
        Darwin) install_mac ;;
        *) die 1 "不支持的系统 $OS" ;;
    esac
    report_borrowed
    iso_tail
    replace_tail
}

# 服务一启动就会借号；最多等 $SHIFTKEY_WAIT 秒（默认 60）看借到了哪个号
report_borrowed() {
    n=0; got=""
    while :; do
        got=""
        for f in "$HOME"/.shiftkey/accounts/*; do
            [ -e "$f" ] || continue
            printf '%s\n' "$BEFORE" | grep -Fxq -- "${f##*/}" || { got=${f##*/}; break; }
        done
        [ -n "$got" ] || [ "$n" -ge "${SHIFTKEY_WAIT:-60}" ] && break
        sleep 3; n=$((n + 3))
    done
    if [ -n "$got" ]; then
        say "已加入并在后台运行，借到了号 $got。管理页：$POOL_URL/#/people"
    else
        say "已加入并在后台运行，暂时还没借到号（池里可能没有空号，服务会继续试）。管理页：$POOL_URL/#/people"
    fi
}

iso_tail() {
    [ -z "$ISO_HOME" ] || say "这是隔离目录安装，号和登录都在 $ISO_HOME。看状态：HOME=$ISO_HOME $PY $DIR/backend/cli.py settings    卸载：sh $DIR/poolsvc/install_client.sh --home $ISO_HOME --uninstall"
}

replace_tail() {
    [ "$REPLACE" = 1 ] || return 0
    say "你原来的号、~/.shiftkey 和 kiro-cli 登录备份在 $BK 。想放回原样（卸掉号池服务，旧服务开回来）："
    say "  sh $DIR/poolsvc/install_client.sh --restore $BK"
}

if [ -z "${SHIFTKEY_INSTALL_NO_MAIN:-}" ]; then
    main "$@"
fi
