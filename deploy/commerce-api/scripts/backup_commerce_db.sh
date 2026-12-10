#!/usr/bin/env bash
# Online SQLite backup with SHA-256 manifest and retention pruning.
set -euo pipefail

DB_PATH="${INNEROS_COMMERCE_DB_PATH:-/home/rlopez/data/commerce/var/commerce.db}"
BACKUP_DIR="${INNEROS_COMMERCE_BACKUP_DIR:-/home/rlopez/data/commerce/backups}"
KEEP_COUNT="${INNEROS_COMMERCE_BACKUP_KEEP:-30}"

mkdir -p "${BACKUP_DIR}"
if [[ ! -f "${DB_PATH}" ]]; then
  echo "DB not found at ${DB_PATH}; skipping backup" >&2
  exit 1
fi

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT_FILE="${BACKUP_DIR}/commerce_${STAMP}.db"

python3 -c '
import sqlite3, sys
src = sqlite3.connect(sys.argv[1], timeout=30)
dst = sqlite3.connect(sys.argv[2])
with dst:
    src.backup(dst)
chk = dst.execute("PRAGMA quick_check").fetchone()
dst.close()
src.close()
if not chk or chk[0] != "ok":
    raise SystemExit(f"integrity check failed: {chk}")
' "${DB_PATH}" "${OUT_FILE}"

sha256sum "${OUT_FILE}" > "${OUT_FILE}.sha256"
echo "Backup verified: ${OUT_FILE}"

# Prune old backups beyond KEEP_COUNT
ls -1t "${BACKUP_DIR}"/commerce_*.db 2>/dev/null | tail -n +"$((KEEP_COUNT + 1))" | while read -r old; do
  rm -f "${old}" "${old}.sha256"
done
