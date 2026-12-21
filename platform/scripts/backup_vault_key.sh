#!/usr/bin/env bash
# Respaldar la clave maestra del vault y verificar que sigue descifrando.
# Sin esta clave, los secretos cifrados son irrecuperables.
set -euo pipefail

KEY="${HOME}/.config/ralfia/vault.key"
DEST="${HOME}/inneros/inneros_core/var/vault-key-backups"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
PY="${HOME}/inneros/inneros_core/platform/venv/bin/python3"

if [[ ! -f "$KEY" ]]; then
  echo "VAULT_KEY_BACKUP_FAIL reason=key_missing path=$KEY"
  exit 1
fi

mkdir -p "$DEST"
TARGET="$DEST/vault.key.$STAMP"
install -m 600 "$KEY" "$TARGET"

# Comprobar que el respaldo realmente descifra el vault, no solo que se copió.
VERIFY="$("$PY" - "$TARGET" <<'PYEOF'
import os, sys
backup = sys.argv[1]
os.environ["OWNER_VAULT_KEY_FILE"] = backup
sys.path.insert(0, os.path.expanduser("~/inneros/inneros_core/platform"))
from inneros_core_runtime import mongo_store, owner_vault as ov
db = mongo_store.get_db()
rows = list(db["ralfia_owner_vault"].find({}, {"_id": 0, "encrypted_secret": 1}))
ok = bad = 0
for r in rows:
    blob = str(r.get("encrypted_secret") or "")
    if not blob:
        continue
    if ov._decrypt(blob):
        ok += 1
    else:
        bad += 1
print(f"ok={ok} bad={bad}")
sys.exit(0 if bad == 0 and ok > 0 else 2)
PYEOF
)"

echo "VAULT_KEY_BACKUP_OK target=$TARGET verify=$VERIFY"

# Conservar solo los últimos 14 respaldos.
ls -1t "$DEST"/vault.key.* 2>/dev/null | tail -n +15 | xargs -r rm -f
