#!/usr/bin/env python3
"""Push GitHub origin/main to gitlab remote for one repo (vault auth)."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from inneros_core_runtime import local_gitlab_plane as gl


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-path", required=True, help="Git checkout with origin + gitlab remotes")
    ap.add_argument("--branch", default="main")
    args = ap.parse_args()
    repo = Path(args.repo_path).expanduser()
    if not (repo / ".git").exists():
        print({"ok": False, "error": "not_a_git_repo", "path": str(repo)})
        return 2
    fetch = gl._run(["git", "-C", str(repo), "fetch", "origin", args.branch, "--tags"], timeout=180)
    if not fetch.get("ok"):
        print({"ok": False, "stage": "fetch_origin", "detail": fetch})
        return 1
    with gl._gitlab_git_auth_env() as env:
        push = gl._run_with_env(
            ["git", "-C", str(repo), "push", "gitlab", f"refs/remotes/origin/{args.branch}:refs/heads/{args.branch}"],
            env,
            timeout=600,
        )
    sha = gl._run(["git", "-C", str(repo), "rev-parse", f"origin/{args.branch}"], timeout=15)
    print({"ok": bool(push.get("ok")), "push": push, "origin_sha": (sha.get("stdout") or "").strip()})
    return 0 if push.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())