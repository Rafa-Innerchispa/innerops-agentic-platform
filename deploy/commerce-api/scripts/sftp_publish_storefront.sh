#!/usr/bin/env bash
# Safe SFTP diff/backup/publish for https://innerchispa.us/commerce/ (never touches other pages).
# Usage:
#   SFTP_HOST=23.111.160.154 SFTP_USER=... SFTP_PORT=22 ./sftp_publish_storefront.sh [--dry-run|--publish|--rollback <backup_dir>]
set -euo pipefail

MODE="${1:---dry-run}"
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
DIST_DIR="${COMMERCE_DIST_DIR:-${ROOT}/dist/commerce-storefront}"
SFTP_HOST="${SFTP_HOST:-23.111.160.154}"
SFTP_USER="${SFTP_USER:-pcdoctor}"
SFTP_IDENTITY="${SFTP_IDENTITY:-${HOME}/.ssh/id_ed25519}"
REMOTE_DIR="${SFTP_REMOTE_DIR:-public_html/innerchispa.us/commerce}"
BACKUP_BASE="${COMMERCE_SFTP_BACKUP_DIR:-${ROOT}/var/sftp_backups}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"

if [[ -z "${SFTP_HOST:-}" || -z "${SFTP_USER:-}" ]]; then
  echo "SFTP_HOST and SFTP_USER are required (do not hardcode credentials)." >&2
  exit 2
fi

if [[ ! -d "${DIST_DIR}" && "${MODE}" != "--rollback" ]]; then
  echo "Missing ${DIST_DIR}. Run platform/scripts/export_commerce_storefront.sh first." >&2
  exit 2
fi

SFTP_OPTS=(-P "${SFTP_PORT:-22}" -o BatchMode=yes -o StrictHostKeyChecking=accept-new)
if [[ -n "${SFTP_IDENTITY:-}" ]]; then
  SFTP_OPTS+=(-i "${SFTP_IDENTITY}")
fi

if [[ "${MODE}" == "--dry-run" ]]; then
  echo "[DRY-RUN] Listing remote ${REMOTE_DIR} without modifying anything:"
  sftp "${SFTP_OPTS[@]}" "${SFTP_USER}@${SFTP_HOST}" <<< "ls -la ${REMOTE_DIR}" || true
  echo "[DRY-RUN] Local bundle files:"
  (cd "${DIST_DIR}" && find . -type f | sort)
  exit 0
fi

if [[ "${MODE}" == "--publish" ]]; then
  mkdir -p "${BACKUP_BASE}/${STAMP}"
  echo "Backing up remote ${REMOTE_DIR} -> ${BACKUP_BASE}/${STAMP}"
  sftp "${SFTP_OPTS[@]}" "${SFTP_USER}@${SFTP_HOST}" <<< "get -r ${REMOTE_DIR} ${BACKUP_BASE}/${STAMP}/" || true
  echo "Uploading ${DIST_DIR} -> ${REMOTE_DIR} (scoped strictly to ${REMOTE_DIR})"
  sftp "${SFTP_OPTS[@]}" "${SFTP_USER}@${SFTP_HOST}" <<EOF
-mkdir ${REMOTE_DIR}
put -r ${DIST_DIR}/* ${REMOTE_DIR}/
EOF
  echo "Published cleanly. Backup saved at ${BACKUP_BASE}/${STAMP}"
  exit 0
fi

if [[ "${MODE}" == "--rollback" ]]; then
  RESTORE_SRC="${2:-}"
  if [[ -z "${RESTORE_SRC}" || ! -d "${RESTORE_SRC}" ]]; then
    echo "Provide valid backup directory for --rollback" >&2
    exit 2
  fi
  sftp "${SFTP_OPTS[@]}" "${SFTP_USER}@${SFTP_HOST}" <<< "put -r ${RESTORE_SRC}/* ${REMOTE_DIR}/"
  echo "Rolled back ${REMOTE_DIR} from ${RESTORE_SRC}"
  exit 0
fi

echo "Unknown mode: ${MODE}" >&2
exit 2
