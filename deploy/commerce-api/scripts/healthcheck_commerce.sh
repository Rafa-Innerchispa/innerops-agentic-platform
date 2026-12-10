#!/usr/bin/env bash
# Availability + readiness check for standalone Commerce API.
set -euo pipefail

URL="${INNEROS_COMMERCE_HEALTH_URL:-http://127.0.0.1:8168/api/commerce/readyz}"
RESP="$(curl -fsS --max-time 5 "${URL}")"
python3 -c '
import json, sys
data = json.loads(sys.argv[1])
if not data.get("ok"):
    raise SystemExit(f"unhealthy: {data}")
print(json.dumps(data))
' "${RESP}"
