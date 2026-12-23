#!/usr/bin/env bash
# 池服务恢复：装好服务，放回密钥文件，放回最近一份数据库，启动。
#
# 用法：restore.sh <密钥文件的离线副本> [备份文件]
#   不给备份文件就用 BACKUP_DIR 里最新的一份。
#
# 环境变量（都有默认值）：
#   POOL_DATA_DIR     数据目录，默认 /var/lib/shiftkey-pool
#   POOL_DB_PATH      数据库文件，默认 ${POOL_DATA_DIR}/pool.db
#   POOL_KEY_PATH     密钥文件，默认 ${POOL_DATA_DIR}/pool.key
#   BACKUP_DIR        备份目录，默认 /var/backups/shiftkey-pool
#   UNIT_DIR          systemd 单元目录，默认 /etc/systemd/system
#   SKIP_SYSTEMCTL    设为 1 就不调用 systemctl（测试用）
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
POOL_DATA_DIR="${POOL_DATA_DIR:-/var/lib/shiftkey-pool}"
POOL_DB_PATH="${POOL_DB_PATH:-${POOL_DATA_DIR}/pool.db}"
POOL_KEY_PATH="${POOL_KEY_PATH:-${POOL_DATA_DIR}/pool.key}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/shiftkey-pool}"
UNIT_DIR="${UNIT_DIR:-/etc/systemd/system}"
SKIP_SYSTEMCTL="${SKIP_SYSTEMCTL:-0}"

key_src="${1:-}"
backup="${2:-}"
if [ -z "${key_src}" ] || [ ! -f "${key_src}" ]; then
  echo "用法：restore.sh <密钥文件的离线副本> [备份文件]" >&2
  exit 2
fi
if [ -z "${backup}" ]; then
  newest="$(ls -1 "${BACKUP_DIR}" 2>/dev/null | grep -E '^pool-.*\.db$' | sort | tail -n 1 || true)"
  if [ -z "${newest}" ]; then
    echo "恢复失败：${BACKUP_DIR} 里没有备份" >&2
    exit 2
  fi
  backup="${BACKUP_DIR}/${newest}"
fi
if [ ! -f "${backup}" ]; then
  echo "恢复失败：找不到备份文件 ${backup}" >&2
  exit 2
fi
check="$(sqlite3 "${backup}" 'PRAGMA integrity_check;')"
if [ "${check}" != "ok" ]; then
  echo "恢复失败：备份文件检查不通过：${check}" >&2
  exit 3
fi

if [ "${SKIP_SYSTEMCTL}" != "1" ]; then
  systemctl stop shiftkey-pool 2>/dev/null || true
fi

mkdir -p "${POOL_DATA_DIR}"
chmod 700 "${POOL_DATA_DIR}"

if [ -f "${POOL_KEY_PATH}" ] && ! cmp -s "${key_src}" "${POOL_KEY_PATH}"; then
  echo "恢复失败：${POOL_KEY_PATH} 已存在且和你给的密钥文件不同，不覆盖。" >&2
  exit 4
fi
if [ ! -f "${POOL_KEY_PATH}" ]; then
  cp "${key_src}" "${POOL_KEY_PATH}"
fi
chmod 600 "${POOL_KEY_PATH}"
if [ "$(id -u)" = "0" ] && id shiftkey-pool >/dev/null 2>&1; then
  chown shiftkey-pool:shiftkey-pool "${POOL_KEY_PATH}"      # 密钥不在数据目录时，服务用户也要读得到
fi

rm -f "${POOL_DB_PATH}-wal" "${POOL_DB_PATH}-shm"
cp "${backup}" "${POOL_DB_PATH}.restoring"
chmod 600 "${POOL_DB_PATH}.restoring"
mv "${POOL_DB_PATH}.restoring" "${POOL_DB_PATH}"

mkdir -p "${UNIT_DIR}"
cp "${HERE}/shiftkey-pool.service" "${UNIT_DIR}/shiftkey-pool.service"

if [ "$(id -u)" = "0" ] && id shiftkey-pool >/dev/null 2>&1; then
  chown -R shiftkey-pool:shiftkey-pool "${POOL_DATA_DIR}"
fi

if [ "${SKIP_SYSTEMCTL}" != "1" ]; then
  systemctl daemon-reload
  systemctl enable shiftkey-pool
  systemctl start shiftkey-pool
fi
echo "已恢复：${POOL_DB_PATH}（来自 ${backup}）"
