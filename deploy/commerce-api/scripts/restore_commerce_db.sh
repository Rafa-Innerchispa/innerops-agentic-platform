#!/usr/bin/env bash
# Verified restore of Commerce SQLite DB with pre-restore safety snapshot.
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 <backup_file.db> [target_db_path]" >&2
  exit 2
fi

BACKUP_FILE="$1"
TARGET_DB="${2:-${INNEROS_COMMERCE_DB_PATH:-/home/rlopez/data/commerce/var/commerce.db}}"

if [[ ! -f "${BACKUP_FILE}" ]]; then
  echo "Backup file missing: ${BACKUP_FILE}" >&2
  exit 1
fi
if [[ -f "${BACKUP_FILE}.sha256" ]]; then
  (cd "$(dirname "${BACKUP_FILE}")" && sha256sum -c "$(basename "${BACKUP_FILE}.sha256")")
fi

mkdir -p "$(dirname "${TARGET_DB}")"
if [[ -f "${TARGET_DB}" ]]; then
  cp -a "${TARGET_DB}" "${TARGET_DB}.pre_restore_$(date -u +%Y%m%dT%H%M%SZ)"
fi

python3 -c '
import sqlite3, sys
src = sqlite3.connect(sys.argv[1])
chk = src.execute("PRAGMA quick_check").fetchone()
if not chk or chk[0] != "ok":
    raise SystemExit(f"backup integrity failed: {chk}")
dst = sqlite3.connect(sys.argv[2], timeout=30)
with dst:
    src.backup(dst)
dst.close()
src.close()
' "${BACKUP_FILE}" "${TARGET_DB}"

echo "Restored ${BACKUP_FILE} -> ${TARGET_DB}"
