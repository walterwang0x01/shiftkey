#!/bin/sh
# ShiftKey 号池客户端一键安装（服务器用）。由号池页面「添加服务器」生成的命令调用：
#   curl -fsSL <池地址>/install-client.sh | sh -s -- --url <池地址> --code <一次性码> [--branch <分支>]
# 做的事：检查 python3 和 cryptography -> git clone 客户端 -> file-key enable -> set pool-url
#   -> 用一次性码加入（等管理员在页面批准）-> set pool-sync on -> 装常驻服务 shiftkey-pool-watch 并开机自启。
# 不碰已有的 shiftkey-watch 服务和 ~/.shiftkey 里原有账号；机器上已有 shiftkey-watch 在跑就停下提示，不自己关。
# 退出码：0 成功，1 失败，2 参数不对，3 已有 shiftkey-watch 在跑。
set -eu

DEFAULT_REPO="https://github.com/walterwang0x01/shiftkey.git"
DEFAULT_BRANCH="feat/pool-loop-probe"
SERVICE="shiftkey-pool-watch"
LABEL="com.shiftkey.pool-watch"

TMP_UNIT=""
JOINED=0

say() { printf '%s\n' "$*"; }

# 退出时清临时文件；已经加入成功（码已用掉）但后面失败，说清不用重新要码
finish() {
    rc=$?
    [ -z "$TMP_UNIT" ] || rm -f "$TMP_UNIT"
    if [ "$rc" != 0 ] && [ "$JOINED" = 1 ]; then
        printf '%s\n' "已加入号池，但常驻服务没装上。一次性码已用掉，不用重新要码：" \
            "先手动运行  $PY $DIR/backend/cli.py watch  （即 sk watch）让它在前台跑起来，再请管理员或自己处理服务安装。" >&2
    fi
}
trap finish EXIT
die() { code=$1; shift; printf '失败：%s\n' "$*" >&2; exit "$code"; }

valid() {   # valid <名字> <正则> <值>
    printf '%s' "$3" | grep -Eq "$2" || die 2 "$1 不合法"
}

parse_args() {
    POOL_URL=""; CODE=""; BRANCH="$DEFAULT_BRANCH"
    while [ $# -gt 0 ]; do
        [ $# -ge 2 ] || die 2 "参数 $1 缺少值"
        case "$1" in
            --url) POOL_URL=$2 ;;
            --code) CODE=$2 ;;
            --branch) BRANCH=$2 ;;
            *) die 2 "不认识的参数 $1" ;;
        esac
        shift 2
    done
    [ -n "$POOL_URL" ] && [ -n "$CODE" ] || die 2 "要带 --url 和 --code"
    POOL_URL=${POOL_URL%/}
    REPO=${SHIFTKEY_REPO:-$DEFAULT_REPO}
    valid "--url" '^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/[A-Za-z0-9._~/-]*)?$' "$POOL_URL"
    valid "--code" '^[A-Za-z0-9-]{8,64}$' "$CODE"
    valid "--branch" '^[A-Za-z0-9._/-]{1,100}$' "$BRANCH"
    valid "SHIFTKEY_REPO" '^https://[A-Za-z0-9.-]+/[A-Za-z0-9._/-]+$' "$REPO"
}

setup_paths() {
    PY=${SHIFTKEY_PYTHON:-$(command -v python3 || true)}
    DIR=${SHIFTKEY_DIR:-$HOME/.shiftkey-pool-client}
    OS=$(uname -s)
}

check_tools() {
    [ -n "$PY" ] || die 1 "没有 python3，请先安装"
    command -v git >/dev/null 2>&1 || die 1 "没有 git，请先安装"
    "$PY" -c 'import cryptography' >/dev/null 2>&1 || die 1 "python3 缺少 cryptography，请先运行：$PY -m pip install cryptography"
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
        say "这台机器上已有 shiftkey-watch 在运行（$found）。"
        say "号池客户端不会自己关它。请先手动停掉它（例如 systemctl stop shiftkey-watch），再重新运行这条命令。"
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
    sk file-key enable || say "提示：本机密钥文件这一步没有执行（macOS、已有钥匙环、或之前已建好时是正常的），继续。"
    return 0
}

join_pool() {
    enable_file_key
    sk set pool-url "$POOL_URL" || die 1 "设置池地址失败"
    say "正在加入号池，等管理员在页面批准……"
    sk pool join --code "$CODE" || die 1 "加入号池失败（码可能已过期或已用过，请让管理员重新生成）"
    JOINED=1
    sk set pool-sync on || die 1 "打开 pool-sync 失败"
}

write_unit() {   # write_unit <路径> <用户行> <WantedBy>
    cat > "$1" <<EOF
[Unit]
Description=ShiftKey pool watch
After=network-online.target
Wants=network-online.target

[Service]
$2Environment=HOME=$HOME
ExecStart=$PY $DIR/backend/cli.py watch
Restart=on-failure
RestartSec=30

[Install]
WantedBy=$3
EOF
}

install_linux() {
    command -v systemctl >/dev/null 2>&1 || die 1 "没有 systemd，请手动运行：$PY $DIR/backend/cli.py watch"
    unit_dir=${SHIFTKEY_UNIT_DIR:-/etc/systemd/system}
    priv=""
    if [ "$(id -u)" != 0 ]; then
        if command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then priv="sudo -n"; else priv="none"; fi
    fi
    if [ "$priv" != none ]; then
        TMP_UNIT=$(mktemp)
        write_unit "$TMP_UNIT" "User=$(id -un)
" multi-user.target
        $priv install -m 644 "$TMP_UNIT" "$unit_dir/$SERVICE.service"
        rm -f "$TMP_UNIT"
        $priv systemctl daemon-reload
        $priv systemctl enable --now "$SERVICE.service"
    else   # 没有 root 也没有免密 sudo：退到用户服务，开机自启要用户自己开 linger
        udir=${SHIFTKEY_USER_UNIT_DIR:-$HOME/.config/systemd/user}
        mkdir -p "$udir"
        write_unit "$udir/$SERVICE.service" "" default.target
        systemctl --user daemon-reload
        systemctl --user enable --now "$SERVICE.service"
        say "提示：没有 root 权限，装成了用户服务。要开机自启，请让管理员运行：loginctl enable-linger $(id -un)"
    fi
}

install_mac() {
    dir=${SHIFTKEY_LAUNCH_DIR:-$HOME/Library/LaunchAgents}
    mkdir -p "$dir"
    plist="$dir/$LABEL.plist"
    cat > "$plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>$LABEL</string>
<key>ProgramArguments</key><array><string>$PY</string><string>$DIR/backend/cli.py</string><string>watch</string></array>
<key>RunAtLoad</key><true/>
<key>KeepAlive</key><true/>
</dict></plist>
EOF
    uid=$(id -u)
    launchctl bootout "gui/$uid/$LABEL" >/dev/null 2>&1 || true
    launchctl bootstrap "gui/$uid" "$plist" || launchctl load -w "$plist" || die 1 "启动 launchd 服务失败"
}

main() {
    parse_args "$@"
    setup_paths
    check_tools
    check_old_watch
    fetch_client
    join_pool
    case "$OS" in
        Linux) install_linux ;;
        Darwin) install_mac ;;
        *) die 1 "不支持的系统 $OS" ;;
    esac
    say "已加入并在后台运行"
}

if [ -z "${SHIFTKEY_INSTALL_NO_MAIN:-}" ]; then
    main "$@"
fi
