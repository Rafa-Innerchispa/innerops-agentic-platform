"""Owner autonomy risk policy — what may run unattended, and what never may.

Owner criterion (2026-12-15): "automatic, but nothing risky that damages the
server or disables or harms anything that works and is useful; never against
coordination or server health."

This module classifies a task into one of three lanes BEFORE any dispatch
decision. It is a pure function over the task document: no Mongo, no side
effects, so it can be unit tested and reasoned about.

Lanes
-----
AUTO_SAFE      Observation and reversible local work. Runs unattended.
AUTO_GUARDED   Work that changes code or runs local models, but only inside an
               isolated branch/worktree with budgets. Runs unattended, evidence
               required, no production effect.
OWNER_REQUIRED Anything that could damage the host, coordination, credentials or
               production. Always waits for the owner, regardless of policy flags.

Design note: OWNER_REQUIRED is checked FIRST and is not overridable by
do_not_auto_dispatch=False, owner authorization, or autonomy_policy. Safety does
not depend on a flag being set correctly.
"""

from __future__ import annotations

import re
from typing import Any

AUTO_SAFE = "auto_safe"
AUTO_GUARDED = "auto_guarded"
OWNER_REQUIRED = "owner_required"

# Ordered most-protective first. The first matching rule wins.
_FORBIDDEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (reason, re.compile(pattern, re.IGNORECASE))
    for reason, pattern in (
        # Host / filesystem destruction
        ("destructive_fs", r"\b(rm\s+-rf|rm\s+-fr|shred|wipefs|mkfs|dd\s+if=|truncate\s+-s\s*0)\b"),
        ("disk_mutation", r"\b(fdisk|parted|gdisk|pvcreate|vgcreate|lvcreate|lvremove|pvremove|resize2fs|e2fsck\s+-y)\b"),
        ("mount_change", r"\b(umount|mount\s+-o\s+remount|swapoff|mkswap|swapon)\b"),
        # Production / deploy
        ("production_deploy", r"\b(deploy\s+to\s+prod|production\s+deploy|promote\s+to\s+prod|release\s+to\s+prod|kubectl\s+apply|helm\s+upgrade)\b"),
        ("service_lifecycle", r"\b(systemctl\s+(stop|disable|mask|kill)|service\s+\S+\s+(stop|restart)|docker\s+(rm|stop|kill|prune))\b"),
        # Coordination and health
        ("coordination_mutation", r"\b(ralfia-coordination-daemon|coordination-daemon|durable_coordination_spine|agent_messages\s*\.\s*(delete|drop)|db\s*\.\s*drop)\b"),
        ("database_mutation", r"\b(dropDatabase|drop_collection|deleteMany\(\s*\{\s*\}\s*\)|db\.dropDatabase)\b"),
        # Credentials / secrets / access
        ("credential_change", r"\b(rotate\s+(the\s+)?(key|token|secret|credential)|revoke\s+(key|token)|authorized_keys|ssh-keygen|passwd\s+\w+|chpasswd|gpg\s+--delete)\b"),
        ("firewall_change", r"\b(ufw\s+(enable|disable|delete|reset)|iptables\s+-F|nft\s+flush|firewall-cmd\s+--(add|remove|panic))\b"),
        # Hardware / firmware
        ("hardware_firmware", r"\b(firmware|fwupd|fwupdate|bios\s+flash|rocm-smi\s+--set|nvidia-smi\s+-pl|overclock|undervolt)\b"),
        # Git history destruction on a shared branch
        ("history_rewrite", r"\b(git\s+push\s+(--force|-f)\b|git\s+reset\s+--hard\s+origin|git\s+filter-branch|git\s+rebase\s+-i\s+origin/main)\b"),
        # Blast-radius infra
        ("infra_blast_radius", r"\b(terraform\s+(apply|destroy)|cloudformation\s+(delete|update-stack)|vultr\s+\S+\s+(delete|destroy)|digitalocean\s+\S+\s+delete)\b"),
    )
)

_SAFE_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\b(read[- ]?only|observ(e|ability)|inspect|diagnos|health\s*check|audit|report|summar(y|ize))\b",
        r"\b(list|show|describe|status|query|search|find|grep|grep|count|measure|snapshot)\b",
        r"\b(test|pytest|lint|typecheck|type-check|build)\b",
        r"\b(docs?|documentation|changelog|comment)\b",
        r"\b(df|du|free|uptime|ps|ss|journalctl\s+.*--no-pager)\b",
    )
)

_GUARDED_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\b(branch|worktree|commit|patch|refactor|implement|fix|feature|migrat)\b",
        r"\b(local\s+model|qwen|ollama|vllm|dev[ _-]?swarm|inference)\b",
        r"\b(staging|sandbox|dry[- ]?run|canary)\b",
    )
)


def _blob(task: dict[str, Any]) -> str:
    """Flatten the fields that can carry intent into one searchable string."""
    parts: list[str] = []
    for key in (
        "title",
        "objective",
        "summary",
        "description",
        "command",
        "blocked_with_cause",
        "task_class",
    ):
        value = task.get(key)
        if isinstance(value, str) and value.strip():
            parts.append(value)
    payload = task.get("payload")
    if isinstance(payload, dict):
        for key in ("objective", "title", "command", "description", "steps", "instruction", "prompt"):
            value = payload.get(key)
            if isinstance(value, str):
                parts.append(value)
            elif isinstance(value, list):
                parts.extend(str(v) for v in value if isinstance(v, (str, int, float)))
    return "\n".join(parts)


def forbidden_reason(task: dict[str, Any]) -> str:
    """Return the first safety reason that forbids unattended execution, or ''."""
    blob = _blob(task)
    if not blob:
        return ""
    for reason, pattern in _FORBIDDEN_PATTERNS:
        if pattern.search(blob):
            return reason
    return ""


def classify(task: dict[str, Any]) -> str:
    """Classify a task into AUTO_SAFE, AUTO_GUARDED or OWNER_REQUIRED.

    Safety wins over every policy flag: a forbidden task is OWNER_REQUIRED even
    if the owner authorized it or cleared do_not_auto_dispatch.
    """
    if forbidden_reason(task):
        return OWNER_REQUIRED
    if task.get("requires_deploy_approval") is True:
        return OWNER_REQUIRED
    if task.get("execution_paused_for_deploy") is True:
        return OWNER_REQUIRED
    status = str(task.get("status") or "").lower()
    if status in {"awaiting_deploy_approval", "blocked_with_cause"}:
        return OWNER_REQUIRED

    blob = _blob(task)
    if not blob:
        # No stated intent is not the same as safe intent.
        return OWNER_REQUIRED
    if any(p.search(blob) for p in _SAFE_PATTERNS):
        return AUTO_SAFE
    if any(p.search(blob) for p in _GUARDED_PATTERNS):
        return AUTO_GUARDED
    # Unrecognised intent is not assumed safe.
    return OWNER_REQUIRED


def may_run_unattended(task: dict[str, Any]) -> tuple[bool, str]:
    """(allowed, reason). Reason is stable and safe to log or show the owner.

    Use this to GRANT unattended execution. Unknown intent fails closed here,
    because autonomy is a privilege that must be justified.
    """
    lane = classify(task)
    if lane == OWNER_REQUIRED:
        why = forbidden_reason(task) or "unclassified_or_deploy_sensitive"
        return False, f"owner_required:{why}"
    return True, lane


def hard_safety_denial(task: dict[str, Any]) -> str:
    """Reason to refuse execution outright, or ''.

    Use this to DENY execution. It only fires on positive evidence of harm, so
    adding it cannot regress tasks that already run: an unclassified task keeps
    whatever admission decision it had before. Safety is added, never subtracted.
    """
    reason = forbidden_reason(task)
    if reason:
        return f"owner_required:{reason}"
    if task.get("requires_deploy_approval") is True or task.get("execution_paused_for_deploy") is True:
        return "owner_required:production_deploy"
    if str(task.get("status") or "").lower() in {"awaiting_deploy_approval", "blocked_with_cause"}:
        return "owner_required:deploy_pause"
    return ""


def autonomy_evidence(task: dict[str, Any]) -> dict[str, Any]:
    """Compact record for receipts so every unattended run explains itself."""
    lane = classify(task)
    return {
        "lane": lane,
        "forbidden_reason": forbidden_reason(task) or None,
        "may_run_unattended": lane != OWNER_REQUIRED,
    }
