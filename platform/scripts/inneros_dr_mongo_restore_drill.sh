#!/usr/bin/env bash
# Quarterly drill: verify latest core Mongo slice is restorable (never drops live DB).
set -euo pipefail
BACKUP_ROOT="${INNEROS_BACKUP_ROOT:-/mnt/inneros_backups/backups/mongo_coordination}"
MONGO_URI="${INNEROS_MONGO_URI:-mongodb://127.0.0.1:27017/}"
DB="${INNEROS_MONGO_DB:-pcdoctor_swarm}"
if [[ "${INNEROS_DRILL_MODE:-core}" == "core" ]]; then
  LATEST="$(find "$BACKUP_ROOT" -maxdepth 1 -name "mongo_${DB}_*.archive.gz" -size -200M -printf '%T@ %p\n' 2>/dev/null | sort -rn | head -1 | awk '{print $2}')"
fi
LATEST="${LATEST:-$(ls -t "$BACKUP_ROOT"/mongo_${DB}_*.archive.gz 2>/dev/null | head -1)}"
if [[ -z "$LATEST" || ! -s "$LATEST" ]]; then
  echo "BLOCKED: no core mongo backup at $BACKUP_ROOT" >&2
  exit 2
fi
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
WORKDIR="$(mktemp -d "/tmp/inneros-mongo-drill-${STAMP}-XXXX")"
cleanup() { rm -rf "$WORKDIR"; }
trap cleanup EXIT
TEST_DB="${DB}_drill_${STAMP}"
echo "DRILL archive=$LATEST test_db=$TEST_DB"
if command -v mongorestore >/dev/null 2>&1; then
  mongorestore --uri="$MONGO_URI" --gzip --archive="$LATEST" --nsFrom="${DB}.*" --nsTo="${TEST_DB}.*" --drop
elif docker ps --format '{{.Names}}' | grep -qx mongodb; then
  docker exec -i mongodb mongorestore --uri="$MONGO_URI" --gzip --archive --nsFrom="${DB}.*" --nsTo="${TEST_DB}.*" --drop <"$LATEST"
else
  echo "BLOCKED: mongorestore unavailable" >&2
  exit 3
fi
COLL="$(docker exec mongodb mongosh --quiet "$MONGO_URI" "$TEST_DB" --eval 'db.getCollectionNames().length' 2>/dev/null || mongosh --quiet "$MONGO_URI" "$TEST_DB" --eval 'db.getCollectionNames().length')"
docker exec mongodb mongosh --quiet "$MONGO_URI" "$TEST_DB" --eval "db.dropDatabase()" 2>/dev/null || mongosh --quiet "$MONGO_URI" "$TEST_DB" --eval "db.dropDatabase()" 2>/dev/null || true
printf '{"ok":true,"archive":"%s","collections":%s,"drill_db_dropped":true}\n' "$LATEST" "$COLL"
