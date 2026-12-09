#!/usr/bin/env python3
"""Classify remote branches and optionally delete only safe merged heads.

Safe delete policy (InnerOS):
- DELETE_MERGED: tip is an ancestor of origin/main (--merged) and no open PR on that head.
- Never deletes main, default branch, or heads with open PRs.
- RESCUE and HISTORIA_SEPARADA require human triage (ledger / recovery queue).

Dry-run by default. Use --apply-delete-merged to call GitHub ref delete API.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

REPO_DEFAULT = "Rafa-Innerchispa/innerops-agentic-platform"
MANIFEST = Path("docs/inneros-branch-hygiene-manifest.json")


def run(cmd: list[str], *, check: bool = True) -> str:
    p = subprocess.run(cmd, capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RuntimeError(f"cmd failed: {' '.join(cmd)}\n{p.stderr or p.stdout}")
    return (p.stdout or "").strip()


def git_merged_remote_branches() -> list[str]:
    out = run(["git", "branch", "-r", "--merged", "origin/main"])
    names: list[str] = []
    for line in out.splitlines():
        line = line.strip()
        if not line or "->" in line:
            continue
        if not line.startswith("origin/"):
            continue
        name = line.removeprefix("origin/")
        if name in ("main", "HEAD"):
            continue
        names.append(name)
    return sorted(set(names))


def git_zero_tree_diff_vs_main(branches: list[str]) -> list[str]:
    empty: list[str] = []
    for name in branches:
        rc = subprocess.run(
            ["git", "diff", "--quiet", "origin/main", f"origin/{name}"],
            capture_output=True,
        )
        if rc.returncode == 0:
            empty.append(name)
    return empty


def open_pr_heads(repo: str) -> set[str]:
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        return set()
    import urllib.request

    heads: set[str] = set()
    page = 1
    while page < 20:
        url = (
            f"https://api.github.com/repos/{repo}/pulls?state=open&per_page=100&page={page}"
        )
        req = urllib.request.Request(
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {token}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            batch = json.load(resp)
        if not batch:
            break
        for pr in batch:
            head = (pr.get("head") or {}).get("ref") or ""
            if head:
                heads.add(head)
        if len(batch) < 100:
            break
        page += 1
    return heads


def delete_remote_ref(repo: str, branch: str) -> None:
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        raise RuntimeError("GITHUB_TOKEN required for --apply-delete-merged")
    import urllib.error
    import urllib.request

    url = f"https://api.github.com/repos/{repo}/git/refs/heads/{branch}"
    req = urllib.request.Request(
        url,
        method="DELETE",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30):
            pass
    except urllib.error.HTTPError as exc:
        if exc.code == 422:
            return
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description="InnerOS branch hygiene")
    parser.add_argument("--repo", default=REPO_DEFAULT)
    parser.add_argument(
        "--apply-delete-merged",
        action="store_true",
        help="Delete merged remote branches (needs GITHUB_TOKEN)",
    )
    parser.add_argument("--write-manifest", action="store_true")
    args = parser.parse_args()

    run(["git", "fetch", "origin", "main", "--prune"])
    merged = git_merged_remote_branches()
    zero_tree = git_zero_tree_diff_vs_main(merged)
    pr_heads = open_pr_heads(args.repo)
    deletable = [b for b in merged if b not in pr_heads]

    report = {
        "schema": "inneros-branch-hygiene-v1",
        "merged_into_main": len(merged),
        "zero_tree_diff_subset": len(zero_tree),
        "open_pr_heads_skipped": sorted(pr_heads),
        "delete_candidates_merged_no_open_pr": deletable,
    }
    print(json.dumps({k: v for k, v in report.items() if k != "delete_candidates_merged_no_open_pr"}, indent=2))
    print(f"delete_candidates={len(deletable)}")

    if args.write_manifest:
        MANIFEST.parent.mkdir(parents=True, exist_ok=True)
        MANIFEST.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {MANIFEST}")

    if args.apply_delete_merged:
        deleted = 0
        for branch in deletable:
            delete_remote_ref(args.repo, branch)
            deleted += 1
            print(f"deleted origin/{branch}")
        print(f"deleted_total={deleted}")
    else:
        print("dry-run: pass --apply-delete-merged to delete merged branches on GitHub")

    return 0


if __name__ == "__main__":
    sys.exit(main())