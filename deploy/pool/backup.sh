#!/usr/bin/env bash
# 池服务数据库备份。只备份数据库，绝不拷密钥文件。
#
# 环境变量（都有默认值）：
#   POOL_DATA_DIR     数据目录，默认 /var/lib/shiftkey-pool
#   POOL_DB_PATH      数据库文件，默认 ${POOL_DATA_DIR}/pool.db
#   BACKUP_DIR        本机备份目录，默认 /var/backups/shiftkey-pool
#   BACKUP_REMOTE     另一台机器，形如 backup@备份机:/srv/shiftkey-pool-backup，不设就只留本机
#   BACKUP_KEEP       保留份数，默认 30
#   BACKUP_STAMP      备份名里的时间戳，默认当前 UTC 时间（测试用）
set -euo pipefail

POOL_DATA_DIR="${POOL_DATA_DIR:-/var/lib/shiftkey-pool}"
POOL_DB_PATH="${POOL_DB_PATH:-${POOL_DATA_DIR}/pool.db}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/shiftkey-pool}"
BACKUP_KEEP="${BACKUP_KEEP:-30}"
BACKUP_STAMP="${BACKUP_STAMP:-$(date -u +%Y%m%dT%H%M%SZ)}"

if [ ! -f "${POOL_DB_PATH}" ]; then
  echo "备份失败：找不到数据库 ${POOL_DB_PATH}" >&2
  exit 2
fi

mkdir -p "${BACKUP_DIR}"
chmod 700 "${BACKUP_DIR}"

name="pool-${BACKUP_STAMP}.db"
tmp="${BACKUP_DIR}/.${name}.tmp"
rm -f "${tmp}"

sqlite3 "${POOL_DB_PATH}" ".backup '${tmp}'"
sqlite3 "${tmp}" 'PRAGMA journal_mode=DELETE;' >/dev/null
rm -f "${tmp}-wal" "${tmp}-shm"
check="$(sqlite3 "${tmp}" 'PRAGMA integrity_check;')"
if [ "${check}" != "ok" ]; then
  rm -f "${tmp}" "${tmp}-wal" "${tmp}-shm"
  echo "备份失败：备份文件检查不通过：${check}" >&2
  exit 3
fi
chmod 600 "${tmp}"
mv "${tmp}" "${BACKUP_DIR}/${name}"
echo "已备份：${BACKUP_DIR}/${name}"

# 只留最新 BACKUP_KEEP 份（按文件名里的时间排序）
ls -1 "${BACKUP_DIR}" | grep -E '^pool-.*\.db$' | sort \
  | awk -v keep="${BACKUP_KEEP}" '{a[NR]=$0} END{for(i=1;i<=NR-keep;i++)print a[i]}' \
  | while read -r old; do
      rm -f -- "${BACKUP_DIR}/${old}"
      echo "已清掉旧备份：${old}"
    done

if [ -n "${BACKUP_REMOTE:-}" ]; then
  remote_host="${BACKUP_REMOTE%%:*}"
  remote_dir="${BACKUP_REMOTE#*:}"
  scp -q -o BatchMode=yes "${BACKUP_DIR}/${name}" "${BACKUP_REMOTE}/"
  ssh -o BatchMode=yes "${remote_host}" "cd '${remote_dir}' && ls -1 | grep -E '^pool-.*\.db\$' | sort | awk -v keep=${BACKUP_KEEP} '{a[NR]=\$0} END{for(i=1;i<=NR-keep;i++)print a[i]}' | while read -r old; do rm -f -- \"\$old\"; done"
  echo "已拷到另一台机器：${BACKUP_REMOTE}"
fi
