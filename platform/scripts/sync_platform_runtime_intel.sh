#!/usr/bin/env bash
# Rsync platform tree to Intel runtime (no git on node). Run from repo root on Windows/WSL or Intel worktree.
set -euo pipefail
HOST="${INNEROS_INTEL_SSH:-inneros-4}"
DEST="${INNEROS_INTEL_PLATFORM:-/home/rlopez/inneros/inneros_core/platform}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
RSYNC_OPTS=(-az --delete-excluded --exclude '.env' --exclude 'venv/' --exclude '__pycache__/' --exclude '*.pyc')
rsync "${RSYNC_OPTS[@]}" "${ROOT}/platform/" "${HOST}:${DEST}/"
echo "Synced platform → ${HOST}:${DEST} ($(git -C "${ROOT}" rev-parse --short HEAD 2>/dev/null || echo no-git))"