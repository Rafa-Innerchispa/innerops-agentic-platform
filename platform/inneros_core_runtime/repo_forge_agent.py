"""Agente forja dual: GitHub (canónico) + GitLab (espejo + ContributorOps).

Un solo ciclo autónomo; mismas notificaciones owner (ntfy) que OPS InnerOS.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

DEPLOY_MAIN = Path(
    os.getenv(
        "INNEROS_FORGE_DEPLOY_CLONE",
        "/home/rlopez/inneros/inneros_core/var/deploy-clones/innerops-agentic-platform-main",
    )
)


def github_gitlab_main_alignment(*, auto_push: bool = False) -> dict[str, Any]:
    """Compara origin/main vs gitlab/main en el clone de deploy (innerops)."""
    from inneros_core_runtime import local_gitlab_plane as gl

    repo = DEPLOY_MAIN
    if not (repo / ".git").exists():
        return {"ok": False, "error": "deploy_clone_missing", "path": str(repo)}

    fetch = gl._run(["git", "-C", str(repo), "fetch", "origin", "main"], timeout=120)
    if not fetch.get("ok"):
        return {"ok": False, "stage": "fetch_origin", "detail": fetch}

    origin_sha = _rev(repo, "origin/main")
    gitlab_sha = _rev(repo, "gitlab/main")
    out: dict[str, Any] = {
        "ok": True,
        "repo_path": str(repo),
        "origin_main_sha": origin_sha,
        "gitlab_main_sha": gitlab_sha,
        "aligned": bool(origin_sha and origin_sha == gitlab_sha),
    }
    if auto_push and origin_sha and not out["aligned"]:
        from inneros_core_runtime import local_gitlab_plane as gl_mod

        with gl_mod._gitlab_git_auth_env() as env:
            push = gl_mod._run_with_env(
                [
                    "git",
                    "-C",
                    str(repo),
                    "push",
                    "gitlab",
                    f"refs/remotes/origin/main:refs/heads/main",
                ],
                env,
                timeout=600,
            )
        out["push_main"] = push
        out["aligned"] = bool(push.get("ok"))
    return out


def _rev(repo: Path, ref: str) -> str:
    from inneros_core_runtime import local_gitlab_plane as gl

    r = gl._run(["git", "-C", str(repo), "rev-parse", ref], timeout=15)
    return str(r.get("stdout") or "").strip() if r.get("ok") else ""


def forge_status_summary() -> dict[str, Any]:
    from inneros_core_runtime import local_github_plane as gh
    from inneros_core_runtime import local_gitlab_plane as gl

    return {
        "github": gh.github_status(),
        "gitlab": gl.gitlab_status(),
        "main_alignment": github_gitlab_main_alignment(auto_push=False),
    }