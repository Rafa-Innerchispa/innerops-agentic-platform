#!/usr/bin/env python3
"""Safe Google Drive Disaster Recovery retention planner (dry-run by default, trash-only).

Implements 3 daily + 1 distinct weekly + 1 distinct monthly retention over standalone
`disaster_recovery_YYYYMMDD_HHMMSS.tar.gz` archives. Never touches other files and
never performs permanent deletion (Google Drive trash only when explicitly confirmed).
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from typing import Any

ARCHIVE_RE = re.compile(r"^disaster_recovery_(\d{8})_(\d{6})\.tar\.gz$")


def parse_archive_date(name: str, mod_time: str = "") -> datetime | None:
    m = ARCHIVE_RE.match(name.strip())
    if m:
        try:
            return datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    raw = (mod_time or "").strip()
    if raw:
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def plan_retention(
    entries: list[dict[str, Any]],
    *,
    keep_daily: int = 3,
    keep_weekly: int = 1,
    keep_monthly: int = 1,
) -> dict[str, Any]:
    """Select standalone DR archives to keep vs trash candidates without mutating anything."""
    candidates: list[tuple[datetime, dict[str, Any]]] = []
    ignored: list[str] = []
    for row in entries:
        name = str(row.get("Name") or "")
        if not ARCHIVE_RE.match(name):
            ignored.append(name)
            continue
        dt = parse_archive_date(name, str(row.get("ModTime") or ""))
        if dt is None:
            ignored.append(name)
            continue
        candidates.append((dt, row))

    # Newest first
    candidates.sort(key=lambda pair: pair[0], reverse=True)

    kept_daily: list[dict[str, Any]] = []
    kept_weekly: list[dict[str, Any]] = []
    kept_monthly: list[dict[str, Any]] = []
    kept_names: set[str] = set()
    seen_days: set[str] = set()
    seen_weeks: set[str] = set()
    seen_months: set[str] = set()

    # 1) Keep newest N distinct days
    for dt, row in candidates:
        day_key = dt.strftime("%Y-%m-%d")
        if day_key not in seen_days and len(kept_daily) < keep_daily:
            seen_days.add(day_key)
            seen_weeks.add(dt.strftime("%G-W%V"))
            seen_months.add(dt.strftime("%Y-%m"))
            kept_daily.append(row)
            kept_names.add(row["Name"])

    # 2) Keep N distinct older weeks not already covered
    for dt, row in candidates:
        if row["Name"] in kept_names:
            continue
        wk_key = dt.strftime("%G-W%V")
        if wk_key not in seen_weeks and len(kept_weekly) < keep_weekly:
            seen_weeks.add(wk_key)
            seen_months.add(dt.strftime("%Y-%m"))
            kept_weekly.append(row)
            kept_names.add(row["Name"])

    # 3) Keep N distinct older months not already covered
    for dt, row in candidates:
        if row["Name"] in kept_names:
            continue
        mo_key = dt.strftime("%Y-%m")
        if mo_key not in seen_months and len(kept_monthly) < keep_monthly:
            seen_months.add(mo_key)
            kept_monthly.append(row)
            kept_names.add(row["Name"])

    prune = [row for _dt, row in candidates if row["Name"] not in kept_names]
    total_bytes = sum(int(row.get("Size") or 0) for _dt, row in candidates)
    reclaim_bytes = sum(int(row.get("Size") or 0) for row in prune)
    keep_bytes = total_bytes - reclaim_bytes

    return {
        "ok": True,
        "policy": {"keep_daily": keep_daily, "keep_weekly": keep_weekly, "keep_monthly": keep_monthly},
        "total_archives": len(candidates),
        "ignored_non_dr_files": len(ignored),
        "keep_count": len(kept_names),
        "prune_count": len(prune),
        "total_bytes": total_bytes,
        "keep_bytes": keep_bytes,
        "reclaimable_bytes": reclaim_bytes,
        "total_gb": round(total_bytes / (1024**3), 2),
        "reclaimable_gb": round(reclaim_bytes / (1024**3), 2),
        "keep": {
            "daily": [r["Name"] for r in kept_daily],
            "weekly": [r["Name"] for r in kept_weekly],
            "monthly": [r["Name"] for r in kept_monthly],
        },
        "prune_candidates": [r["Name"] for r in prune],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Safe Google Drive DR retention planner (dry-run default).")
    parser.add_argument("--remote", default="Ralphi-IA-Gdrive:RalphiIA_Backups/disaster_recovery")
    parser.add_argument("--keep-daily", type=int, default=3)
    parser.add_argument("--keep-weekly", type=int, default=1)
    parser.add_argument("--keep-monthly", type=int, default=1)
    parser.add_argument("--apply-trash-only", action="store_true", help="Move prune candidates to Drive Trash (never hard delete).")
    parser.add_argument("--confirm-trash", default="", help="Must equal MOVE_DR_CANDIDATES_TO_TRASH to mutate Drive.")
    args = parser.parse_args()

    proc = subprocess.run(
        ["rclone", "lsjson", args.remote, "--files-only"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if proc.returncode != 0:
        print(json.dumps({"ok": False, "error": "rclone_lsjson_failed", "stderr": proc.stderr[-400:]}))
        return 2

    rows = json.loads(proc.stdout or "[]")
    plan = plan_retention(
        rows,
        keep_daily=args.keep_daily,
        keep_weekly=args.keep_weekly,
        keep_monthly=args.keep_monthly,
    )
    plan["dry_run"] = not (args.apply_trash_only and args.confirm_trash == "MOVE_DR_CANDIDATES_TO_TRASH")
    plan["trashed"] = []

    if not plan["dry_run"] and plan["prune_candidates"]:
        import tempfile
        from pathlib import Path

        keep_names = set(plan["keep"]["daily"] + plan["keep"]["weekly"] + plan["keep"]["monthly"])
        prune_unique = sorted({n for n in plan["prune_candidates"] if n not in keep_names})
        with tempfile.NamedTemporaryFile("w", delete=False, encoding="utf-8") as tf:
            tf.write("\n".join(prune_unique) + "\n")
            list_path = tf.name
        try:
            res = subprocess.run(
                [
                    "rclone",
                    "delete",
                    args.remote,
                    "--files-from",
                    list_path,
                    "--drive-use-trash=true",
                    "--transfers=8",
                    "--checkers=8",
                ],
                capture_output=True,
                text=True,
                timeout=240,
                check=False,
            )
            plan["batch_trash"] = {
                "ok": res.returncode == 0,
                "returncode": res.returncode,
                "unique_candidates": len(prune_unique),
                "stderr_tail": (res.stderr or "")[-400:],
            }
            plan["trashed"] = [{"name": n, "ok": res.returncode == 0} for n in prune_unique]
        finally:
            Path(list_path).unlink(missing_ok=True)
    print(json.dumps(plan, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
