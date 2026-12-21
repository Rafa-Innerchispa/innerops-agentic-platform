#!/usr/bin/env python3
"""Print Vultr 2 vCPU plans near 8GB RAM (for +~5 USD upgrade decision)."""
from __future__ import annotations

import json

from inneros_core_runtime import vultr_cloud_provider as v


def main() -> None:
    out = v.list_plans()
    if not out.get("ok"):
        print(json.dumps(out, indent=2))
        raise SystemExit(1)
    plans = out.get("plans") or []
    candidates = []
    for pl in plans:
        if not isinstance(pl, dict):
            continue
        vcpu = int(pl.get("vcpu_count") or pl.get("vcpu") or 0)
        ram_mb = int(pl.get("ram_mb") or pl.get("ram") or 0)
        if vcpu == 2 and 7500 <= ram_mb <= 9000:
            candidates.append(
                {
                    "id": pl.get("id"),
                    "vcpu": vcpu,
                    "ram_mb": ram_mb,
                    "disk_gb": pl.get("disk"),
                    "monthly_cost": pl.get("monthly_cost"),
                }
            )
    candidates.sort(key=lambda x: float(x.get("monthly_cost") or 0))
    print(json.dumps({"current_hint": "4GB ~$18/mo inneros-cloud-core", "upgrade_8gb": candidates[:6]}, indent=2))


if __name__ == "__main__":
    main()