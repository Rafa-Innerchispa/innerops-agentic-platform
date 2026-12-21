#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="${ROOT}/dist/commerce-storefront"
rm -rf "$OUT"
mkdir -p "$OUT"
cp -a "${ROOT}/deploy/commerce-storefront/." "$OUT/"
if [[ ! -f "${OUT}/config.local.js" ]]; then
  cp "${OUT}/config.local.js.example" "${OUT}/config.local.js"
fi
echo "Exported to ${OUT}"
ls -la "$OUT"