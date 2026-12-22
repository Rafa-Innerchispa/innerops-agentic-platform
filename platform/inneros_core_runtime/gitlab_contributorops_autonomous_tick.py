"""Agente forja dual: GitHub (canónico) + GitLab (espejo, MR ContributorOps, correo)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

PLATFORM = Path(__file__).resolve().parents[1]
AGENT = Path("/home/rlopez/inneros/inneros_core/workspaces/gitlab-contributorops-agent")
MANIFEST = AGENT / "contributions.json"
STATE_DIR = Path(os.environ.get("INNEROS_CORE_ROOT", "/home/rlopez/inneros/inneros_core")) / "var" / "gitlab_contributorops"


def _python() -> Path:
    venv = PLATFORM / "venv" / "bin" / "python3"
    return venv if venv.is_file() else Path(sys.executable)


def run_autonomous_tick(*, poll_email: bool = True, watch_gitlab: bool = True) -> dict[str, Any]:
    os.environ.setdefault("CONTRIBUTOROPS_INNEROS_BRIDGE", "1")
    os.environ.setdefault("GITLAB_CONTRIBUTOROPS_AUTOPILOT", "1")
    os.environ.setdefault("CONTRIBUTOROPS_EMAIL_INGRESS", "1")
    os.environ.setdefault("INNEROS_GMAIL_INTEGRATION", "1")
    os.environ.setdefault("GITLAB_CONTRIBUTOROPS_AUTO_REREVIEW", "1")
    out: dict[str, Any] = {"ok": True, "agent": "repo_forge_dual", "steps": {}}

    try:
        from inneros_core_runtime import repo_forge_agent as forge

        out["steps"]["forge_status"] = forge.forge_status_summary()
    except Exception as exc:
        out["steps"]["forge_status"] = {"ok": False, "error": str(exc)[:200]}

    auto_main = os.environ.get("REPO_FORGE_AUTO_PUSH_MAIN", "0").strip().lower() in {"1", "true", "yes", "on"}
    if auto_main:
        try:
            from inneros_core_runtime import repo_forge_agent as forge

            out["steps"]["main_github_gitlab"] = forge.github_gitlab_main_alignment(auto_push=True)
        except Exception as exc:
            out["steps"]["main_github_gitlab"] = {"ok": False, "error": str(exc)[:200]}

    try:
        from inneros_core_runtime import evolution_session_guardian as esg

        out["steps"]["evolution_guardian"] = esg.run_guardian_cycle(
            request_qr=True,
            email_owner=os.environ.get("EVOLUTION_GUARDIAN_EMAIL_OWNER", "1") != "0",
        )
    except Exception as exc:
        out["steps"]["evolution_guardian"] = {"ok": False, "error": str(exc)[:200]}

    if poll_email and os.environ.get("INNEROS_GMAIL_INTEGRATION", "1") not in {"0", "false", "no"}:
        try:
            from inneros_core_runtime.notifications import email_ag25_integration as gmail

            out["steps"]["gmail"] = gmail.run_gmail_ag25_tick(cycle=0, force_poll=poll_email)
        except Exception as exc:
            out["steps"]["gmail"] = {"ok": False, "error": str(exc)[:200]}

    try:
        from inneros_core_runtime import gitlab_contributorops_opportunity_scout as scout

        out["steps"]["opportunity_scout"] = scout.capture_opportunities(limit=15)
    except Exception as exc:
        out["steps"]["opportunity_scout"] = {"ok": False, "error": str(exc)[:200]}

    try:
        from inneros_core_runtime import gitlab_contributorops_manifest_sync as ms

        out["steps"]["manifest_sync"] = ms.sync_manifest_from_email_and_api(limit=20)
    except Exception as exc:
        out["steps"]["manifest_sync"] = {"ok": False, "error": str(exc)[:200]}

    if watch_gitlab and MANIFEST.is_file():
        env = {
            **os.environ,
            "PYTHONPATH": f"{AGENT / 'src'}:{PLATFORM}",
            "CONTRIBUTOROPS_INNEROS_BRIDGE": "1",
            "GITLAB_CONTRIBUTOROPS_AUTOPILOT": "1",
            "CONTRIBUTOROPS_EMAIL_INGRESS": "1",
        }
        proc = subprocess.run(
            [
                str(_python()),
                "-m",
                "contributorops.cli",
                "watch-once",
                "--manifest",
                str(MANIFEST),
                "--limit",
                "100",
            ],
            cwd=str(AGENT),
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        if proc.stdout.strip():
            try:
                out["steps"]["watch_once"] = json.loads(proc.stdout)
            except json.JSONDecodeError:
                out["steps"]["watch_once"] = {"ok": proc.returncode == 0, "raw": proc.stdout[:4000]}
        else:
            out["steps"]["watch_once"] = {"ok": False, "stderr": (proc.stderr or "")[:500]}

    try:
        from inneros_core_runtime import local_gitlab_plane as gl

        create_gl = os.environ.get("REPO_FORGE_CREATE_GITLAB_PROJECTS", "0").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        out["steps"]["forge_mirror_inventory"] = gl.prepare_github_mirrors(
            namespace="rafagye",
            create_missing=create_gl,
            configure_remotes=True,
            push=False,
            dry_run=False,
        )
    except Exception as exc:
        out["steps"]["forge_mirror_inventory"] = {"ok": False, "error": str(exc)[:200]}

    try:
        from inneros_core_runtime import gitlab_contributorops_notify as gl_notify

        fs = out.get("steps", {}).get("forge_status") or {}
        gh = (fs.get("github") or {}) if isinstance(fs, dict) else {}
        gl_st = (fs.get("gitlab") or {}) if isinstance(fs, dict) else {}
        align = (fs.get("main_alignment") or {}) if isinstance(fs, dict) else {}
        lines = [
            "Agente forja · GitHub + GitLab",
            f"• GitHub auth: {'ok' if gh.get('gh_auth_ok') or gh.get('env_token_present') else 'revisar'}",
            f"• GitLab auth: {'ok' if gl_st.get('auth_ok') else 'revisar'}",
        ]
        if align.get("origin_main_sha"):
            tag = "alineados" if align.get("aligned") else "main distinto"
            lines.append(f"• main innerops: {tag} ({str(align.get('origin_main_sha'))[:12]}…)")
        scout = out.get("steps", {}).get("opportunity_scout") or {}
        if isinstance(scout, dict) and scout.get("queued"):
            lines.append(f"• scout: {len(scout.get('queued') or [])} issue(s) encoladas")
        if isinstance(scout, dict) and scout.get("started"):
            lines.append(f"• scout: {len(scout.get('started') or [])} bootstrap(s) lanzados")
        for step_name, step in out.get("steps", {}).items():
            if step_name in {"forge_status", "main_github_gitlab"}:
                continue
            if not isinstance(step, dict):
                continue
            ok = step.get("ok", step.get("skipped") is not None)
            lines.append(f"• {step_name}: {'ok' if ok else 'revisar'}")
        wo = out.get("steps", {}).get("watch_once") or {}
        if isinstance(wo, dict) and wo.get("events_seen"):
            lines.append(f"• MR/eventos vistos: {wo.get('events_seen')}")
        digest = gl_notify.deliver_owner_message(
            "\n".join(lines)[:3500],
            severity="S3",
            dedupe_key=f"contribops-tick:{int(__import__('time').time()) // 900}",
        )
        out["owner_notify"] = digest
    except Exception as exc:
        out["owner_notify"] = {"ok": False, "error": str(exc)[:200]}

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    (STATE_DIR / "last-autonomous-tick.json").write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    out["ok"] = all(
        (step.get("ok", True) if isinstance(step, dict) else True)
        for key, step in out["steps"].items()
        if (key != "watch_once" or isinstance(step, dict))
        and not (isinstance(step, dict) and step.get("external"))
    )
    return out


if __name__ == "__main__":
    print(json.dumps(run_autonomous_tick(), indent=2, default=str)[:12000])
