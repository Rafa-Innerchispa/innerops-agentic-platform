"""Fase 1 — capturar oportunidades GitLab upstream y encolarlas en contributions.json."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any

from inneros_core_runtime import gitlab_contributor_policy as gcp
from inneros_core_runtime import gitlab_contributorops_manifest_sync as ms
from inneros_core_runtime import local_gitlab_plane as gl


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def scout_enabled() -> bool:
    return os.environ.get("GITLAB_CONTRIBUTOROPS_SCOUT", "1").strip().lower() not in {"0", "false", "no", "off"}


def auto_start_enabled() -> bool:
    return os.environ.get("GITLAB_CONTRIBUTOROPS_SCOUT_AUTO_START", "0").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _manifest_items() -> tuple[dict[str, Any], list[dict[str, Any]], set[str]]:
    manifest = ms._load_manifest()
    items = list(manifest.get("items") or [])
    keys = ms._existing_keys(items)
    return manifest, items, keys


def _save_items(manifest: dict[str, Any], items: list[dict[str, Any]], *, dry_run: bool) -> None:
    if dry_run:
        return
    manifest["items"] = items
    ms._save_manifest(manifest)


def capture_opportunities(*, limit: int = 15, dry_run: bool = False) -> dict[str, Any]:
    """Busca issues abiertos en gitlab-org/gitlab y encola los que pasan competencia + duplicado propio."""
    if not scout_enabled():
        return {"ok": True, "skipped": True, "reason": "scout_disabled"}

    project = gcp.UPSTREAM_PROJECT
    labels = os.environ.get("GITLAB_CONTRIBUTOROPS_SCOUT_LABELS", "").strip()
    search = os.environ.get("GITLAB_CONTRIBUTOROPS_SCOUT_SEARCH", "community contribution").strip()
    capped = max(3, min(int(os.environ.get("GITLAB_CONTRIBUTOROPS_SCOUT_LIMIT", str(limit))), 40))

    encoded = gl.project_api_path(project)
    query: dict[str, Any] = {"state": "opened", "per_page": capped, "order_by": "updated_at", "sort": "desc"}
    if labels:
        query["labels"] = labels
    if search:
        query["search"] = search
    res = gl._request("GET", f"/projects/{encoded}/issues", query=query)
    if not res.get("ok"):
        return {"ok": False, "stage": "list_issues", "detail": res}

    rows = res.get("data") if isinstance(res.get("data"), list) else []
    manifest, items, keys = _manifest_items()
    queued: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for raw in rows:
        if not isinstance(raw, dict):
            continue
        iid = int(raw.get("iid") or 0)
        if iid <= 0:
            continue
        key = f"issue:{project}:{iid}"
        if key in keys:
            continue

        dup = gcp.issue_work_duplicate_check(project, iid)
        if not dup.get("ok"):
            skipped.append({"issue_iid": iid, "reason": "duplicate_check_failed", "detail": dup})
            continue
        if dup.get("duplicate_open_work"):
            skipped.append({"issue_iid": iid, "reason": "duplicate_open_work"})
            continue

        comp = gcp.issue_competition_check(project, iid)
        if not comp.get("ok"):
            skipped.append({"issue_iid": iid, "reason": "competition_check_failed", "detail": comp})
            continue
        if comp.get("contested"):
            skipped.append(
                {
                    "issue_iid": iid,
                    "reason": "contested",
                    "foreign_mrs": len(comp.get("foreign_open_mrs") or []),
                    "blocked_assignee": comp.get("blocked_assignee"),
                }
            )
            continue

        entry = {
            "kind": "issue",
            "project": project,
            "iid": iid,
            "phase": "queued",
            "source": "scout",
            "title": (raw.get("title") or "")[:200],
            "web_url": raw.get("web_url"),
            "scout_at": _now(),
        }
        items.append(entry)
        keys.add(key)
        queued.append(entry)

    if queued:
        _save_items(manifest, items, dry_run=dry_run)

    started: list[dict[str, Any]] = []
    if auto_start_enabled() and queued and not dry_run:
        from inneros_core_runtime import gitlab_contributorops_autopilot as autopilot

        max_starts = int(os.environ.get("GITLAB_CONTRIBUTOROPS_SCOUT_AUTO_START_MAX", "1"))
        for entry in queued[:max_starts]:
            out = autopilot.bootstrap_quick_win_issue(int(entry["iid"]), dry_run=False)
            started.append({"issue_iid": entry["iid"], "bootstrap": out})
            for it in items:
                if it.get("iid") == entry["iid"] and it.get("kind") == "issue":
                    it["phase"] = "bootstrap_started" if out.get("ok") else "bootstrap_failed"
                    it["bootstrap_at"] = _now()
            _save_items(manifest, items, dry_run=False)

    return {
        "ok": True,
        "dry_run": dry_run,
        "project": project,
        "search": search,
        "labels": labels,
        "scanned": len(rows),
        "queued": queued,
        "skipped": skipped[:25],
        "auto_start": auto_start_enabled(),
        "started": started,
        "total_manifest_items": len(items),
    }