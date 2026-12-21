"""InnerOS Control Center — Canonical Dual-Node Control Plane (Intel + AMD).

Consolidates dual-node observability (CPU/RAM/Disk/GPU/VRAM), unified services & safe
allowlisted logs, LLM/vLLM & Audiovisual Studio status, allowlisted read-only file
explorer, MCP catalog/agents, Backup/HA readiness, multi-tenant RBAC (owner/operator/client),
human-in-the-loop sensitive action approvals (TTL <= 120s, atomic CAS), and a SHA-256
chained audit trail.

Security invariants:
- Unconditional fail-closed authentication (Bearer/X-InnerOS-Token or verified SSO session).
- URL query tokens (?token=...) unconditionally rejected with HTTP 400.
- Strict RBAC: client < operator < owner; client-supplied role headers are never trusted.
- Zero unrestricted shell/terminal execution; logs and files strictly allowlisted.
- Zero secrets/tokens/private biometric paths returned in API responses.
- Honest provenance on every card: LIVE, STALE, OFFLINE, or DEMO (never fakes healthy).
"""

from __future__ import annotations

import concurrent.futures
import datetime
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from fastapi import APIRouter, Body, Cookie, FastAPI, Header, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

UI_DIR = Path(__file__).resolve().parent / "control_center_ui"

ROLE_RANK: Dict[str, int] = {
    "client": 1,
    "operator": 2,
    "owner": 3,
}

MIN_APPROVAL_TTL = 1
MAX_APPROVAL_TTL = 120

ALLOWED_LOG_UNITS = frozenset(
    {
        "ralfia-portal.service",
        "inneros-control-center.service",
        "ralfia-app.service",
        "ralfia-auth.service",
        "ralfia-mcp.service",
        "ralfia-mcp-profile@chatgpt_compact.service",
        "inneros-mcp-router-gateway.service",
        "ralfia-filebrowser-sso.service",
        "ralfia-voice-gateway.service",
        "ghostbridge-homelab.service",
    }
)

ALLOWED_SENSITIVE_ACTIONS = frozenset(
    {
        "service.restart_allowlisted",
        "backup.trigger_snapshot",
        "mcp.reload_profiles",
        "recovery.verify_ledger",
    }
)

FORBIDDEN_PATH_SEGMENTS = frozenset(
    {
        ".env",
        ".git",
        ".ssh",
        ".aws",
        ".uipath",
        "GhostBridge-privado",
        "voice_models",
        "refs",
        "secrets",
        "credentials",
        "private",
    }
)

_SECRET_SUBSTRINGS = (
    "token",
    "secret",
    "password",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "private_key",
)


def _now_dt() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _now_iso() -> str:
    return _now_dt().isoformat()


def redact_secrets(obj: Any) -> Any:
    """Recursively strips secret-like keys and bearer/JWT tokens from outbound payloads."""
    if isinstance(obj, dict):
        out: Dict[str, Any] = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(s in kl for s in _SECRET_SUBSTRINGS) and kl not in {"token_configured", "url_tokens_rejected"}:
                out[k] = "[REDACTED]"
            else:
                out[k] = redact_secrets(v)
        return out
    if isinstance(obj, list):
        return [redact_secrets(x) for x in obj]
    if isinstance(obj, str):
        if re.search(r"eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}", obj):
            return "[REDACTED_JWT]"
        if re.search(r"\b(AKIA|ASIA|sk-)[A-Za-z0-9_-]{12,}\b", obj):
            return "[REDACTED_CREDENTIAL]"
    return obj


# =============================================================================
# Durable Approval & SHA-256 Chained Audit Store (SQLite, thread-safe)
# =============================================================================


class ConflictError(RuntimeError):
    """Raised on concurrent/replay state transition conflicts."""


class ControlCenterStore:
    """SQLite store for human approval requests and SHA-256 chained audit trail."""

    def __init__(self, db_path: str):
        self._path = str(db_path)
        Path(self._path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS cc_approvals (
                    approval_id TEXT PRIMARY KEY,
                    action TEXT NOT NULL,
                    target TEXT NOT NULL,
                    node TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    requestor TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    ttl_seconds INTEGER NOT NULL,
                    nonce TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    resolved_at TEXT,
                    approver TEXT,
                    decision_note TEXT,
                    receipt_hash TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS cc_audit_trail (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT UNIQUE NOT NULL,
                    at TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    role TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    target TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    details_json TEXT NOT NULL,
                    prev_hash TEXT NOT NULL,
                    hash TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def _append_audit_locked(
        self,
        conn: sqlite3.Connection,
        *,
        actor: str,
        role: str,
        tenant_id: str,
        event_type: str,
        target: str,
        outcome: str,
        details: Dict[str, Any],
    ) -> Dict[str, Any]:
        last = conn.execute("SELECT hash FROM cc_audit_trail ORDER BY seq DESC LIMIT 1").fetchone()
        prev_hash = str(last["hash"]) if last else "0" * 64
        event_id = f"aud_{secrets.token_hex(8)}"
        at = _now_iso()
        safe_details = redact_secrets(details)
        details_json = json.dumps(safe_details, sort_keys=True, separators=(",", ":"))
        payload = json.dumps(
            {
                "event_id": event_id,
                "at": at,
                "actor": actor,
                "role": role,
                "tenant_id": tenant_id,
                "event_type": event_type,
                "target": target,
                "outcome": outcome,
                "details": safe_details,
                "prev_hash": prev_hash,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        conn.execute(
            """
            INSERT INTO cc_audit_trail (
                event_id, at, actor, role, tenant_id, event_type,
                target, outcome, details_json, prev_hash, hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (event_id, at, actor, role, tenant_id, event_type, target, outcome, details_json, prev_hash, digest),
        )
        return {
            "event_id": event_id,
            "at": at,
            "actor": actor,
            "role": role,
            "tenant_id": tenant_id,
            "event_type": event_type,
            "target": target,
            "outcome": outcome,
            "details": safe_details,
            "prev_hash": prev_hash,
            "hash": digest,
        }

    def record_audit(
        self,
        *,
        actor: str,
        role: str,
        tenant_id: str,
        event_type: str,
        target: str,
        outcome: str,
        details: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        with self._lock, self._conn() as conn:
            rec = self._append_audit_locked(
                conn,
                actor=actor,
                role=role,
                tenant_id=tenant_id,
                event_type=event_type,
                target=target,
                outcome=outcome,
                details=details or {},
            )
            conn.commit()
            return rec

    def verify_audit_chain(self) -> Dict[str, Any]:
        with self._lock, self._conn() as conn:
            rows = conn.execute("SELECT * FROM cc_audit_trail ORDER BY seq ASC").fetchall()
        expected_prev = "0" * 64
        head = expected_prev
        for row in rows:
            r = dict(row)
            if r["prev_hash"] != expected_prev:
                return {"valid": False, "checked": r["seq"], "head": head, "broken_at_seq": r["seq"]}
            payload = json.dumps(
                {
                    "event_id": r["event_id"],
                    "at": r["at"],
                    "actor": r["actor"],
                    "role": r["role"],
                    "tenant_id": r["tenant_id"],
                    "event_type": r["event_type"],
                    "target": r["target"],
                    "outcome": r["outcome"],
                    "details": json.loads(r["details_json"]),
                    "prev_hash": r["prev_hash"],
                },
                sort_keys=True,
                separators=(",", ":"),
            )
            calc = hashlib.sha256(payload.encode("utf-8")).hexdigest()
            if not hmac.compare_digest(calc, r["hash"]):
                return {"valid": False, "checked": r["seq"], "head": head, "broken_at_seq": r["seq"]}
            expected_prev = calc
            head = calc
        return {"valid": True, "checked": len(rows), "head": head}

    def list_audit(self, limit: int = 50, tenant_id: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            if tenant_id:
                rows = conn.execute(
                    "SELECT * FROM cc_audit_trail WHERE tenant_id = ? ORDER BY seq DESC LIMIT ?",
                    (tenant_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM cc_audit_trail ORDER BY seq DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        out = []
        for row in rows:
            d = dict(row)
            d["details"] = json.loads(d.pop("details_json"))
            out.append(d)
        return out

    def _expire_pending_locked(self, conn: sqlite3.Connection, now_iso: str) -> None:
        conn.execute(
            "UPDATE cc_approvals SET status = 'EXPIRED' WHERE status = 'PENDING_APPROVAL' AND expires_at < ?",
            (now_iso,),
        )

    def create_approval_request(
        self,
        *,
        action: str,
        target: str,
        node: str,
        tenant_id: str,
        requestor: str,
        requestor_role: str,
        reason: str = "",
        ttl_seconds: int = 120,
    ) -> Dict[str, Any]:
        if action not in ALLOWED_SENSITIVE_ACTIONS:
            raise ValueError(f"Action {action!r} is not on the governed sensitive action allowlist")
        if node not in {"intel", "amd"}:
            raise ValueError(f"Node must be 'intel' or 'amd', got {node!r}")
        if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int):
            raise ValueError(f"ttl_seconds must be an integer between {MIN_APPROVAL_TTL} and {MAX_APPROVAL_TTL}")
        if ttl_seconds < MIN_APPROVAL_TTL or ttl_seconds > MAX_APPROVAL_TTL:
            raise ValueError(f"ttl_seconds={ttl_seconds} violates policy ({MIN_APPROVAL_TTL}..{MAX_APPROVAL_TTL}s)")
        target_clean = str(target or "").strip()
        if not target_clean or len(target_clean) > 120:
            raise ValueError("target must be a non-empty identifier (<= 120 chars)")
        if action == "service.restart_allowlisted" and target_clean not in ALLOWED_LOG_UNITS:
            raise ValueError(f"Service {target_clean!r} is not on the allowlisted service list")

        now = _now_dt()
        now_iso = now.isoformat()
        expires_iso = (now + datetime.timedelta(seconds=ttl_seconds)).isoformat()
        approval_id = f"cc_appr_{secrets.token_hex(8)}"
        nonce = secrets.token_hex(16)
        rec = {
            "approval_id": approval_id,
            "action": action,
            "target": target_clean,
            "node": node,
            "tenant_id": tenant_id,
            "requestor": requestor,
            "reason": (reason or "").strip() or "Operational request",
            "ttl_seconds": ttl_seconds,
            "nonce": nonce,
            "status": "PENDING_APPROVAL",
            "created_at": now_iso,
            "expires_at": expires_iso,
            "resolved_at": None,
            "approver": None,
            "decision_note": None,
            "receipt_hash": None,
        }
        with self._lock, self._conn() as conn:
            self._expire_pending_locked(conn, now_iso)
            conn.execute(
                """
                INSERT INTO cc_approvals (
                    approval_id, action, target, node, tenant_id, requestor, reason,
                    ttl_seconds, nonce, status, created_at, expires_at, resolved_at,
                    approver, decision_note, receipt_hash
                ) VALUES (
                    :approval_id, :action, :target, :node, :tenant_id, :requestor, :reason,
                    :ttl_seconds, :nonce, :status, :created_at, :expires_at, :resolved_at,
                    :approver, :decision_note, :receipt_hash
                )
                """,
                rec,
            )
            audit = self._append_audit_locked(
                conn,
                actor=requestor,
                role=requestor_role,
                tenant_id=tenant_id,
                event_type="approval.requested",
                target=f"{node}:{action}:{target_clean}",
                outcome="PENDING_APPROVAL",
                details={"approval_id": approval_id, "ttl_seconds": ttl_seconds, "nonce_prefix": nonce[:10]},
            )
            conn.commit()
        rec["audit_hash"] = audit["hash"]
        return rec

    def list_approvals(self, limit: int = 50, tenant_id: Optional[str] = None) -> List[Dict[str, Any]]:
        now_iso = _now_iso()
        with self._lock, self._conn() as conn:
            self._expire_pending_locked(conn, now_iso)
            conn.commit()
            if tenant_id:
                rows = conn.execute(
                    "SELECT * FROM cc_approvals WHERE tenant_id = ? ORDER BY created_at DESC LIMIT ?",
                    (tenant_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM cc_approvals ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    def resolve_approval(
        self,
        *,
        approval_id: str,
        approver: str,
        decision: str,
        note: str = "",
        expected_nonce: Optional[str] = None,
    ) -> Dict[str, Any]:
        if decision not in {"APPROVED", "REJECTED"}:
            raise ValueError("decision must be APPROVED or REJECTED")
        now_iso = _now_iso()
        with self._lock, self._conn() as conn:
            self._expire_pending_locked(conn, now_iso)
            row = conn.execute("SELECT * FROM cc_approvals WHERE approval_id = ?", (approval_id,)).fetchone()
            if not row:
                conn.commit()
                raise KeyError(f"Approval {approval_id!r} not found")
            req = dict(row)
            if expected_nonce is not None and not hmac.compare_digest(str(req["nonce"]), str(expected_nonce)):
                conn.commit()
                raise ValueError("Approval binding mismatch: nonce does not match request")
            cur = conn.execute(
                """
                UPDATE cc_approvals
                SET status = ?, resolved_at = ?, approver = ?, decision_note = ?
                WHERE approval_id = ? AND status = 'PENDING_APPROVAL' AND expires_at >= ?
                """,
                (decision, now_iso, approver, (note or "").strip(), approval_id, now_iso),
            )
            if cur.rowcount == 0:
                conn.commit()
                st = req["status"]
                if st == "EXPIRED" or req["expires_at"] < now_iso:
                    raise ValueError(f"Approval {approval_id!r} has expired")
                raise ConflictError(f"Approval {approval_id!r} was already resolved (status={st})")

            receipt_body = {
                "approval_id": approval_id,
                "action": req["action"],
                "target": req["target"],
                "node": req["node"],
                "tenant_id": req["tenant_id"],
                "requestor": req["requestor"],
                "approver": approver,
                "decision": decision,
                "resolved_at": now_iso,
                "nonce": req["nonce"],
                "note": (note or "").strip(),
            }
            receipt_hash = hashlib.sha256(
                json.dumps(receipt_body, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            conn.execute(
                "UPDATE cc_approvals SET receipt_hash = ? WHERE approval_id = ?",
                (receipt_hash, approval_id),
            )
            audit = self._append_audit_locked(
                conn,
                actor=approver,
                role="owner",
                tenant_id=req["tenant_id"],
                event_type=f"approval.{decision.lower()}",
                target=f"{req['node']}:{req['action']}:{req['target']}",
                outcome=decision,
                details={"approval_id": approval_id, "receipt_hash": receipt_hash},
            )
            conn.commit()
        receipt_body["receipt_hash"] = receipt_hash
        receipt_body["audit_hash"] = audit["hash"]
        return receipt_body


# =============================================================================
# Real Dual-Node Telemetry Collectors (Intel 1.4 + AMD 1.5, bounded timeouts)
# =============================================================================


def _tcp_open(host: str, port: int, timeout: float = 0.6) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _http_probe(url: str, timeout: float = 1.5) -> Tuple[bool, Optional[int], Optional[str]]:
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return (200 <= r.status < 400), r.status, None
    except urllib.error.HTTPError as exc:
        # 401/403/405 still proves HTTP server is alive & listening
        return (exc.code in {401, 403, 405}), exc.code, None
    except Exception as exc:
        return False, None, type(exc).__name__


def _read_local_memory() -> Dict[str, Any]:
    mem: Dict[str, int] = {}
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            parts = line.split(":")
            if len(parts) == 2:
                val = parts[1].strip().split()[0]
                if val.isdigit():
                    mem[parts[0].strip()] = int(val)
        total_gb = round(mem.get("MemTotal", 0) / (1024 * 1024), 2)
        avail_gb = round(mem.get("MemAvailable", 0) / (1024 * 1024), 2)
        used_gb = round(max(0.0, total_gb - avail_gb), 2)
        pct = round((used_gb / total_gb) * 100, 1) if total_gb > 0 else 0.0
        return {"total_gb": total_gb, "used_gb": used_gb, "available_gb": avail_gb, "percent": pct}
    except Exception:
        return {"total_gb": 0.0, "used_gb": 0.0, "available_gb": 0.0, "percent": 0.0}


def _read_local_nvidia_gpu() -> Dict[str, Any]:
    try:
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=2.5,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return {"available": False, "reason": "nvidia_smi_unavailable"}
        parts = [p.strip() for p in proc.stdout.strip().splitlines()[0].split(",")]
        if len(parts) >= 5:
            used_mib = float(parts[1])
            total_mib = float(parts[2])
            return {
                "available": True,
                "vendor": "NVIDIA",
                "name": parts[0],
                "vram_used_gb": round(used_mib / 1024.0, 2),
                "vram_total_gb": round(total_mib / 1024.0, 2),
                "vram_percent": round((used_mib / total_mib) * 100, 1) if total_mib > 0 else 0.0,
                "utilization_percent": float(parts[3]),
                "temperature_c": float(parts[4]),
            }
    except Exception:
        pass
    return {"available": False, "reason": "no_nvidia_gpu"}


def _current_node_id() -> str:
    """Identifies whether this Control Center instance is hosted on Intel or AMD."""
    override = os.environ.get("INNEROS_CC_HOST_NODE", "").strip().lower()
    if override in {"intel", "amd"}:
        return override
    short_host = socket.gethostname().split(".", 1)[0].lower()
    if "amd" in short_host:
        return "amd"
    return "intel"


def _mongo_uri() -> str:
    explicit = os.environ.get("INNEROS_MONGO_URI", "").strip()
    if explicit:
        return explicit
    if _current_node_id() == "amd":
        intel_ip = os.environ.get("INNEROS_INTEL_HOST", "192.168.1.4").strip()
        return f"mongodb://{intel_ip}:27017/"
    return "mongodb://localhost:27017/"


def _read_local_amd_gpu() -> Dict[str, Any]:
    try:
        proc = subprocess.run(
            ["rocm-smi", "--showmeminfo", "vram", "--showuse", "--showtemp", "--json"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout)
            card = data.get("card0") or {}
            vt = float(card.get("VRAM Total Memory (B)", 0))
            vu = float(card.get("VRAM Total Used Memory (B)", 0))
            if vt > 0:
                return {
                    "available": True,
                    "vendor": "AMD",
                    "name": "AMD Radeon AI PRO R9700 32GB",
                    "vram_used_gb": round(vu / 1073741824, 2),
                    "vram_total_gb": round(vt / 1073741824, 2),
                    "vram_percent": round((vu / vt) * 100, 1),
                    "utilization_percent": float(card.get("GPU use (%)", 0)),
                    "temperature_c": float(card.get("Temperature (Sensor edge) (C)", 0)),
                }
    except Exception:
        pass
    return {"available": False, "reason": "rocm_smi_unavailable"}


def _http_probe_body(url: str, timeout: float = 1.5, max_bytes: int = 8192) -> Tuple[bool, Optional[int], str]:
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return (200 <= r.status < 400), r.status, r.read().decode("utf-8", "replace")[:max_bytes]
    except urllib.error.HTTPError as exc:
        return (exc.code in {401, 403, 405}), exc.code, ""
    except Exception as exc:
        return False, None, type(exc).__name__


def _collect_local_intel_telemetry() -> Dict[str, Any]:
    now_iso = _now_iso()
    cpu_cores = os.cpu_count() or 0
    try:
        load1, load5, load15 = os.getloadavg()
    except OSError:
        load1 = load5 = load15 = 0.0
    du = shutil.disk_usage("/")
    disk = {
        "total_gb": round(du.total / (1024**3), 1),
        "used_gb": round(du.used / (1024**3), 1),
        "free_gb": round(du.free / (1024**3), 1),
        "percent": round((du.used / du.total) * 100, 1) if du.total else 0.0,
    }
    probes = [
        ("portal", "Ralphi IA Portal (:2002)", "http://127.0.0.1:2002/api/ops/health"),
        ("oauth", "Unified SSO OAuth (:8103)", "http://127.0.0.1:8103/health"),
        ("mcp_router", "MCP Router Gateway (:8250)", "http://127.0.0.1:8250/health"),
        ("ralfia_app", "Editorial & Health Hub (:8101)", "http://127.0.0.1:8101/status"),
        ("voice_pwa", "Voice Gateway PWA (:8200)", "http://127.0.0.1:8200/api/voice/health"),
        ("filebrowser", "FileBrowser SSO (:8081)", "http://127.0.0.1:8081/_sso/health"),
        ("whisper", "Whisper ASR (:9001)", "http://127.0.0.1:9001/docs"),
    ]
    services = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(probes)) as pool:
        futs = {pool.submit(_http_probe, url): (sid, label) for sid, label, url in probes}
        for fut in concurrent.futures.as_completed(futs):
            sid, label = futs[fut]
            ok, code, err = fut.result()
            services.append(
                {
                    "id": sid,
                    "name": label,
                    "ok": ok,
                    "http_status": code,
                    "error": err,
                    "provenance": "LIVE" if ok else "OFFLINE",
                }
            )
    services.sort(key=lambda x: x["id"])
    up_cnt = sum(1 for s in services if s["ok"])
    return {
        "node_id": "intel",
        "label": "Intel Primary Node",
        "hostname": socket.gethostname(),
        "role": "control_plane_&_studio",
        "provenance": "LIVE",
        "observed_at": now_iso,
        "cpu": {"cores": cpu_cores, "load_1m": round(load1, 2), "load_5m": round(load5, 2), "load_15m": round(load15, 2)},
        "ram": _read_local_memory(),
        "disk": disk,
        "gpu": _read_local_nvidia_gpu(),
        "services": services,
        "services_summary": f"{up_cnt}/{len(services)} healthy",
    }


def _collect_remote_intel_telemetry() -> Dict[str, Any]:
    """Collects authentic telemetry from Intel peer via bounded SSH; fails honestly to OFFLINE."""
    now_iso = _now_iso()
    intel_target = os.environ.get("INNEROS_INTEL_SSH_TARGET", "rlopez@192.168.1.4").strip()
    remote_script = """
import json, os, shutil, socket, subprocess, urllib.request, urllib.error

mem = {}
with open('/proc/meminfo') as f:
    for l in f:
        if ':' in l:
            k, v = l.split(':', 1)
            toks = v.strip().split()
            if toks and toks[0].isdigit():
                mem[k.strip()] = int(toks[0])

t_gb = round(mem.get('MemTotal', 0) / 1048576, 2)
a_gb = round(mem.get('MemAvailable', 0) / 1048576, 2)
u_gb = round(max(0.0, t_gb - a_gb), 2)
du = shutil.disk_usage('/')
l1, l5, l15 = os.getloadavg()

gpu = {'available': False, 'reason': 'no_nvidia_gpu'}
try:
    p = subprocess.run(
        ['nvidia-smi', '--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu', '--format=csv,noheader,nounits'],
        capture_output=True, text=True, timeout=2.5,
    )
    if p.returncode == 0 and p.stdout.strip():
        parts = [x.strip() for x in p.stdout.strip().splitlines()[0].split(',')]
        if len(parts) >= 5:
            um, tm = float(parts[1]), float(parts[2])
            gpu = {
                'available': True,
                'vendor': 'NVIDIA',
                'name': parts[0],
                'vram_used_gb': round(um / 1024.0, 2),
                'vram_total_gb': round(tm / 1024.0, 2),
                'vram_percent': round((um / tm) * 100, 1) if tm > 0 else 0.0,
                'utilization_percent': float(parts[3]),
                'temperature_c': float(parts[4]),
            }
except Exception:
    pass

def hp(u):
    try:
        with urllib.request.urlopen(u, timeout=1.5) as r:
            return (200 <= r.status < 400), r.status
    except urllib.error.HTTPError as e:
        return (e.code in (401, 403, 405)), e.code
    except Exception:
        return False, None

probes = [
    ('filebrowser', 'FileBrowser SSO (:8081)', 'http://127.0.0.1:8081/_sso/health'),
    ('mcp_router', 'MCP Router Gateway (:8250)', 'http://127.0.0.1:8250/health'),
    ('oauth', 'Unified SSO OAuth (:8103)', 'http://127.0.0.1:8103/health'),
    ('portal', 'Ralphi IA Portal (:2002)', 'http://127.0.0.1:2002/api/ops/health'),
    ('ralfia_app', 'Editorial & Health Hub (:8101)', 'http://127.0.0.1:8101/status'),
    ('voice_pwa', 'Voice Gateway PWA (:8200)', 'http://127.0.0.1:8200/api/voice/health'),
    ('whisper', 'Whisper ASR (:9001)', 'http://127.0.0.1:9001/docs'),
]
svcs = []
for sid, label, url in probes:
    ok, st = hp(url)
    svcs.append({'id': sid, 'name': label, 'ok': ok, 'http_status': st, 'provenance': 'LIVE' if ok else 'OFFLINE'})

print(json.dumps({
    'hostname': socket.gethostname(),
    'cpu': {'cores': os.cpu_count(), 'load_1m': round(l1, 2), 'load_5m': round(l5, 2), 'load_15m': round(l15, 2)},
    'ram': {'total_gb': t_gb, 'used_gb': u_gb, 'available_gb': a_gb, 'percent': round((u_gb / t_gb) * 100, 1) if t_gb else 0.0},
    'disk': {'total_gb': round(du.total / 1073741824, 1), 'used_gb': round(du.used / 1073741824, 1), 'free_gb': round(du.free / 1073741824, 1), 'percent': round((du.used / du.total) * 100, 1)},
    'gpu': gpu,
    'services': svcs,
}))
"""
    try:
        proc = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=3", intel_target, "python3", "-"],
            input=remote_script,
            capture_output=True,
            text=True,
            timeout=6,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            svcs = data.get("services", [])
            up_cnt = sum(1 for s in svcs if s.get("ok"))
            return {
                "node_id": "intel",
                "label": "Intel Primary Node",
                "hostname": data.get("hostname", "intel-peer"),
                "role": "control_plane_&_studio",
                "provenance": "LIVE",
                "observed_at": now_iso,
                "cpu": data.get("cpu", {}),
                "ram": data.get("ram", {}),
                "disk": data.get("disk", {}),
                "gpu": data.get("gpu", {"available": False}),
                "services": svcs,
                "services_summary": f"{up_cnt}/{len(svcs)} healthy",
            }
    except Exception:
        pass
    return {
        "node_id": "intel",
        "label": "Intel Primary Node",
        "hostname": "unreachable",
        "role": "control_plane_&_studio",
        "provenance": "OFFLINE",
        "observed_at": now_iso,
        "cpu": {"cores": 0, "load_1m": 0.0, "load_5m": 0.0, "load_15m": 0.0},
        "ram": {"total_gb": 0.0, "used_gb": 0.0, "available_gb": 0.0, "percent": 0.0},
        "disk": {"total_gb": 0.0, "used_gb": 0.0, "free_gb": 0.0, "percent": 0.0},
        "gpu": {"available": False, "reason": "peer_offline"},
        "services": [],
        "services_summary": "0/0 (peer unreachable)",
    }


def collect_intel_node_telemetry() -> Dict[str, Any]:
    if _current_node_id() == "amd":
        return _collect_remote_intel_telemetry()
    return _collect_local_intel_telemetry()


def _collect_local_amd_telemetry() -> Dict[str, Any]:
    """Collects AMD node telemetry locally with zero dependency on Intel."""
    now_iso = _now_iso()
    cpu_cores = os.cpu_count() or 0
    try:
        load1, load5, load15 = os.getloadavg()
    except OSError:
        load1 = load5 = load15 = 0.0
    du = shutil.disk_usage("/")
    disk = {
        "total_gb": round(du.total / (1024**3), 1),
        "used_gb": round(du.used / (1024**3), 1),
        "free_gb": round(du.free / (1024**3), 1),
        "percent": round((du.used / du.total) * 100, 1) if du.total else 0.0,
    }
    v_ok, v_st, v_body = _http_probe_body("http://127.0.0.1:8000/v1/models", timeout=1.5)
    models: List[str] = []
    try:
        if v_ok and v_body:
            models = [m.get("id") for m in json.loads(v_body).get("data", []) if m.get("id")]
    except Exception:
        pass

    other_probes = [
        ("cc_amd", "Control Center Standby (:2002)", "http://127.0.0.1:2002/api/control-center/livez"),
        ("mcp_amd", "RalfIA MCP AMD (:8102)", "http://127.0.0.1:8102/mcp"),
        ("ghostbridge", "GhostBridge Lab (:8770)", "http://127.0.0.1:8770/livez"),
        ("whisper_amd", "Whisper ASR AMD (:9001)", "http://127.0.0.1:9001/docs"),
        ("open_webui", "Open WebUI AMD (:3000)", "http://127.0.0.1:3000/"),
    ]
    services = [
        {
            "id": "vllm_qwen",
            "name": "vLLM Qwen3-Coder 30B (:8000)",
            "ok": v_ok,
            "http_status": v_st,
            "provenance": "LIVE" if v_ok else "OFFLINE",
        }
    ]
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(other_probes)) as pool:
        futs = {pool.submit(_http_probe, url): (sid, label) for sid, label, url in other_probes}
        for fut in concurrent.futures.as_completed(futs):
            sid, label = futs[fut]
            ok, code, err = fut.result()
            services.append(
                {
                    "id": sid,
                    "name": label,
                    "ok": ok,
                    "http_status": code,
                    "error": err,
                    "provenance": "LIVE" if ok else "OFFLINE",
                }
            )
    services.sort(key=lambda x: x["id"])
    up_cnt = sum(1 for s in services if s["ok"])
    return {
        "node_id": "amd",
        "label": "AMD AI Compute Node",
        "hostname": socket.gethostname(),
        "role": "llm_single_writer_&_compute",
        "provenance": "LIVE",
        "observed_at": now_iso,
        "cpu": {"cores": cpu_cores, "load_1m": round(load1, 2), "load_5m": round(load5, 2), "load_15m": round(load15, 2)},
        "ram": _read_local_memory(),
        "disk": disk,
        "gpu": _read_local_amd_gpu(),
        "vllm_models": models,
        "services": services,
        "services_summary": f"{up_cnt}/{len(services)} healthy",
    }


def _collect_remote_amd_telemetry() -> Dict[str, Any]:
    """Collects authentic telemetry from AMD peer via bounded SSH probe; fails honestly to OFFLINE."""
    now_iso = _now_iso()
    amd_target = os.environ.get("INNEROS_AMD_SSH_TARGET", "rlopez@192.168.1.5").strip()
    remote_script = """
import json, os, shutil, socket, subprocess, urllib.request, urllib.error

mem = {}
with open('/proc/meminfo') as f:
    for l in f:
        if ':' in l:
            k, v = l.split(':', 1)
            toks = v.strip().split()
            if toks and toks[0].isdigit():
                mem[k.strip()] = int(toks[0])

t_gb = round(mem.get('MemTotal', 0) / 1048576, 2)
a_gb = round(mem.get('MemAvailable', 0) / 1048576, 2)
u_gb = round(max(0.0, t_gb - a_gb), 2)
du = shutil.disk_usage('/')
l1, l5, l15 = os.getloadavg()

gpu = {'available': False}
try:
    p = subprocess.run(['rocm-smi', '--showmeminfo', 'vram', '--showuse', '--showtemp', '--json'], capture_output=True, text=True, timeout=3)
    if p.returncode == 0 and p.stdout.strip():
        d = json.loads(p.stdout)
        c = d.get('card0') or {}
        vt = float(c.get('VRAM Total Memory (B)', 0))
        vu = float(c.get('VRAM Total Used Memory (B)', 0))
        if vt > 0:
            gpu = {
                'available': True,
                'vendor': 'AMD',
                'name': 'AMD Radeon AI PRO R9700 32GB',
                'vram_used_gb': round(vu / 1073741824, 2),
                'vram_total_gb': round(vt / 1073741824, 2),
                'vram_percent': round((vu / vt) * 100, 1),
                'utilization_percent': float(c.get('GPU use (%)', 0)),
                'temperature_c': float(c.get('Temperature (Sensor edge) (C)', 0)),
            }
except Exception:
    pass

def hp(u):
    try:
        with urllib.request.urlopen(u, timeout=1.5) as r:
            return True, r.status, r.read().decode('utf-8', 'replace')[:8192]
    except urllib.error.HTTPError as e:
        return (e.code in (401, 403, 405)), e.code, ''
    except Exception as e:
        return False, None, type(e).__name__

v_ok, v_st, v_body = hp('http://127.0.0.1:8000/v1/models')
models = []
try:
    if v_ok and v_body:
        models = [m.get('id') for m in json.loads(v_body).get('data', [])]
except Exception:
    pass
cc_ok, cc_st, _ = hp('http://127.0.0.1:2002/api/control-center/livez')
gb_ok, gb_st, _ = hp('http://127.0.0.1:8770/livez')
wh_ok, wh_st, _ = hp('http://127.0.0.1:9001/docs')
mcp_ok, mcp_st, _ = hp('http://127.0.0.1:8102/mcp')
ow_ok, ow_st, _ = hp('http://127.0.0.1:3000/')

print(json.dumps({
    'hostname': socket.gethostname(),
    'cpu': {'cores': os.cpu_count(), 'load_1m': round(l1, 2), 'load_5m': round(l5, 2), 'load_15m': round(l15, 2)},
    'ram': {'total_gb': t_gb, 'used_gb': u_gb, 'available_gb': a_gb, 'percent': round((u_gb / t_gb) * 100, 1) if t_gb else 0.0},
    'disk': {'total_gb': round(du.total / 1073741824, 1), 'used_gb': round(du.used / 1073741824, 1), 'free_gb': round(du.free / 1073741824, 1), 'percent': round((du.used / du.total) * 100, 1)},
    'gpu': gpu,
    'vllm_models': models,
    'services': [
        {'id': 'cc_amd', 'name': 'Control Center Standby (:2002)', 'ok': cc_ok, 'http_status': cc_st, 'provenance': 'LIVE' if cc_ok else 'OFFLINE'},
        {'id': 'ghostbridge', 'name': 'GhostBridge Lab (:8770)', 'ok': gb_ok, 'http_status': gb_st, 'provenance': 'LIVE' if gb_ok else 'OFFLINE'},
        {'id': 'mcp_amd', 'name': 'RalfIA MCP AMD (:8102)', 'ok': mcp_ok, 'http_status': mcp_st, 'provenance': 'LIVE' if mcp_ok else 'OFFLINE'},
        {'id': 'open_webui', 'name': 'Open WebUI AMD (:3000)', 'ok': ow_ok, 'http_status': ow_st, 'provenance': 'LIVE' if ow_ok else 'OFFLINE'},
        {'id': 'vllm_qwen', 'name': 'vLLM Qwen3-Coder 30B (:8000)', 'ok': v_ok, 'http_status': v_st, 'provenance': 'LIVE' if v_ok else 'OFFLINE'},
        {'id': 'whisper_amd', 'name': 'Whisper ASR AMD (:9001)', 'ok': wh_ok, 'http_status': wh_st, 'provenance': 'LIVE' if wh_ok else 'OFFLINE'},
    ],
}))
"""
    try:
        proc = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=3", amd_target, "python3", "-"],
            input=remote_script,
            capture_output=True,
            text=True,
            timeout=6,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            svcs = data.get("services", [])
            up_cnt = sum(1 for s in svcs if s.get("ok"))
            return {
                "node_id": "amd",
                "label": "AMD AI Compute Node",
                "hostname": data.get("hostname", "amd-peer"),
                "role": "llm_single_writer_&_compute",
                "provenance": "LIVE",
                "observed_at": now_iso,
                "cpu": data.get("cpu", {}),
                "ram": data.get("ram", {}),
                "disk": data.get("disk", {}),
                "gpu": data.get("gpu", {"available": False}),
                "vllm_models": data.get("vllm_models", []),
                "services": svcs,
                "services_summary": f"{up_cnt}/{len(svcs)} healthy",
            }
    except Exception:
        pass
    return {
        "node_id": "amd",
        "label": "AMD AI Compute Node",
        "hostname": "unreachable",
        "role": "llm_single_writer_&_compute",
        "provenance": "OFFLINE",
        "observed_at": now_iso,
        "cpu": {"cores": 0, "load_1m": 0.0, "load_5m": 0.0, "load_15m": 0.0},
        "ram": {"total_gb": 0.0, "used_gb": 0.0, "available_gb": 0.0, "percent": 0.0},
        "disk": {"total_gb": 0.0, "used_gb": 0.0, "free_gb": 0.0, "percent": 0.0},
        "gpu": {"available": False, "reason": "peer_offline"},
        "vllm_models": [],
        "services": [],
        "services_summary": "0/0 (peer unreachable)",
    }


def collect_amd_node_telemetry() -> Dict[str, Any]:
    if _current_node_id() == "amd":
        return _collect_local_amd_telemetry()
    return _collect_remote_amd_telemetry()


def collect_studio_status() -> Dict[str, Any]:
    """Reads Audiovisual Studio capabilities without exposing private biometric paths."""
    now_iso = _now_iso()
    try:
        from inneros_core_runtime import studio_media_service as sms

        raw = sms.list_voice_models()
        # Strip host filesystem paths so no private dirs leak into UI
        safe_voice = [
            {
                "id": m.get("id"),
                "name": m.get("name"),
                "type": m.get("type"),
                "status": m.get("status"),
                "hardware": m.get("hardware"),
                "languages": m.get("languages", []),
            }
            for m in raw.get("voice_synthesis_models", [])
        ]
        safe_asr = [
            {"id": m.get("id"), "name": m.get("name"), "status": m.get("status"), "hardware": m.get("hardware")}
            for m in raw.get("speech_recognition_models", [])
        ]
        safe_video = [
            {
                "id": m.get("id"),
                "name": m.get("name"),
                "status": m.get("status"),
                "hardware": m.get("hardware"),
                "max_duration_seconds": m.get("max_duration_seconds"),
            }
            for m in raw.get("video_lipsync_models", [])
        ]
        return {
            "provenance": "LIVE",
            "observed_at": now_iso,
            "privacy_policy": "Reference voice samples are isolated on host storage and never exposed to UI.",
            "voice_models": safe_voice,
            "asr_models": safe_asr,
            "video_models": safe_video,
        }
    except Exception:
        return {
            "provenance": "OFFLINE",
            "observed_at": now_iso,
            "privacy_policy": "Reference voice samples are isolated on host storage and never exposed to UI.",
            "voice_models": [],
            "asr_models": [],
            "video_models": [],
        }


def collect_mcp_catalog_status() -> Dict[str, Any]:
    now_iso = _now_iso()
    if _current_node_id() == "amd":
        intel_host = os.environ.get("INNEROS_INTEL_HOST", "192.168.1.4").strip()
        router_ok, router_status, _ = _http_probe(f"http://{intel_host}:8250/health", timeout=1.5)
        local_mcp_ok, _, _ = _http_probe("http://127.0.0.1:8102/mcp", timeout=1.5)
    else:
        router_ok, router_status, _ = _http_probe("http://127.0.0.1:8250/health", timeout=1.5)
        local_mcp_ok = router_ok
    profiles: List[Dict[str, Any]] = []
    catalog_version = "unknown"
    total_tools = 0
    try:
        from inneros_core_runtime import mcp_profiles, tool_catalog

        catalog_version = getattr(tool_catalog, "MCP_VERSION", "unknown")
        total_tools = len(getattr(tool_catalog, "ALL_MCP_TOOL_NAMES", []))
        raw_profiles = getattr(mcp_profiles, "PROFILES", getattr(mcp_profiles, "MCP_PROFILES", {}))
        for pname, spec in sorted(raw_profiles.items()):
            tools = list(spec.get("tools", [])) if isinstance(spec, dict) else []
            profiles.append(
                {
                    "id": pname,
                    "label": spec.get("label", pname) if isinstance(spec, dict) else pname,
                    "tool_count": len(tools),
                }
            )
    except Exception:
        pass
    return {
        "provenance": "LIVE" if (router_ok or local_mcp_ok) else "STALE",
        "observed_at": now_iso,
        "catalog_version": catalog_version,
        "total_tools": total_tools,
        "router_gateway_ok": router_ok,
        "router_http_status": router_status,
        "local_mcp_ok": local_mcp_ok,
        "profiles": profiles,
    }


def collect_ha_backup_status() -> Dict[str, Any]:
    now_iso = _now_iso()
    mongo_ok = False
    c = None
    try:
        import pymongo

        c = pymongo.MongoClient(_mongo_uri(), serverSelectionTimeoutMS=1500)
        c.admin.command("ping")
        mongo_ok = True
    except Exception:
        mongo_ok = False
    finally:
        if c is not None:
            try:
                c.close()
            except Exception:
                pass
    bus_host = os.environ.get("INNEROS_INTEL_HOST", "192.168.1.4").strip() if _current_node_id() == "amd" else "127.0.0.1"
    temporal_ok = _tcp_open(bus_host, 7233, timeout=0.8)
    nats_ok = _tcp_open(bus_host, 4222, timeout=0.8)
    return {
        "provenance": "LIVE" if (mongo_ok or temporal_ok or nats_ok) else "OFFLINE",
        "observed_at": now_iso,
        "hosted_node": _current_node_id(),
        "hosted_on": socket.gethostname(),
        "mongodb_ok": mongo_ok,
        "temporal_ok": temporal_ok,
        "nats_ok": nats_ok,
        "dual_node_mode": "active_standby_dual_control_plane",
    }


# =============================================================================
# Secure Allowlisted File Explorer (Zero Traversal / Zero Private Leakage)
# =============================================================================


def _allowed_file_roots() -> Dict[str, Path]:
    custom = os.environ.get("INNEROS_CC_FILE_ROOTS", "").strip()
    if custom:
        roots: Dict[str, Path] = {}
        for item in custom.split(","):
            if "=" in item:
                alias, raw_path = item.split("=", 1)
                p = Path(raw_path.strip()).resolve()
                if p.is_dir():
                    roots[alias.strip()] = p
        return roots
    candidates = {
        "studio_outputs": Path.home() / "data" / "ralfia" / "studio_outputs",
        "platform_docs": Path(__file__).resolve().parent.parent / "docs",
    }
    return {k: v.resolve() for k, v in candidates.items() if v.is_dir()}


def list_safe_files(root_id: str, rel_path: str = "") -> Dict[str, Any]:
    roots = _allowed_file_roots()
    if root_id not in roots:
        raise PermissionError(f"File root {root_id!r} is not on the allowlist")
    base = roots[root_id]
    rel = (rel_path or "").strip().lstrip("/")
    if ".." in Path(rel).parts:
        raise PermissionError("Path traversal ('..') is forbidden")
    for part in Path(rel).parts:
        if part.startswith(".") or part in FORBIDDEN_PATH_SEGMENTS:
            raise PermissionError(f"Access to restricted path segment {part!r} is forbidden")
    target = (base / rel).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        raise PermissionError("Resolved path escapes allowlisted root")
    if target.is_symlink() or not target.is_dir():
        raise FileNotFoundError("Directory not found")

    entries = []
    for child in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))[:100]:
        if child.name.startswith(".") or child.name in FORBIDDEN_PATH_SEGMENTS or child.is_symlink():
            continue
        try:
            st = child.stat()
            entries.append(
                {
                    "name": child.name,
                    "kind": "dir" if child.is_dir() else "file",
                    "size_bytes": 0 if child.is_dir() else st.st_size,
                    "modified_at": datetime.datetime.fromtimestamp(st.st_mtime, tz=datetime.timezone.utc).isoformat(),
                }
            )
        except OSError:
            continue
    return {
        "provenance": "LIVE",
        "observed_at": _now_iso(),
        "root_id": root_id,
        "available_roots": sorted(roots.keys()),
        "relative_path": rel,
        "entries": entries,
        "sso_filebrowser_url": "https://archivos.pcdoctor.ai",
    }


def read_safe_unit_logs(unit: str, lines: int = 25) -> Dict[str, Any]:
    if unit not in ALLOWED_LOG_UNITS:
        raise PermissionError(f"Unit {unit!r} is not on the allowlisted systemd log list")
    safe_lines = max(1, min(100, int(lines)))
    try:
        proc = subprocess.run(
            ["journalctl", "--user", "-u", unit, "-n", str(safe_lines), "--no-pager"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        raw_lines = proc.stdout.splitlines() if proc.returncode == 0 else []
        cleaned = [redact_secrets(line) for line in raw_lines]
        return {
            "provenance": "LIVE" if proc.returncode == 0 else "STALE",
            "observed_at": _now_iso(),
            "unit": unit,
            "lines": cleaned,
        }
    except Exception:
        return {
            "provenance": "OFFLINE",
            "observed_at": _now_iso(),
            "unit": unit,
            "lines": [],
        }


# =============================================================================
# Authentication & Multi-Tenant RBAC (Unconditional Fail-Closed)
# =============================================================================

_store_instance: Optional[ControlCenterStore] = None
_node_collectors: Dict[str, Callable[[], Dict[str, Any]]] = {
    "intel": collect_intel_node_telemetry,
    "amd": collect_amd_node_telemetry,
}


def get_control_center_store() -> ControlCenterStore:
    global _store_instance
    if _store_instance is None:
        default_db = os.environ.get(
            "INNEROS_CC_DB_PATH",
            str(Path.home() / ".local" / "share" / "inneros_control_center" / "control_center.sqlite3"),
        )
        _store_instance = ControlCenterStore(default_db)
    return _store_instance


def _lookup_sso_session(session_token: str) -> Optional[Dict[str, Any]]:
    if not session_token:
        return None
    client = None
    try:
        import pymongo

        client = pymongo.MongoClient(_mongo_uri(), serverSelectionTimeoutMS=1000)
        db = client["hackathon_autopilot"]
        sess = db.sessions.find_one({"session_token": session_token})
        if not sess:
            return None
        username = str(sess.get("username") or "")
        user = db.users.find_one({"username": username}, {"password_hash": 0}) or {}
        raw_role = str(user.get("role") or "").lower()
        if username in {"admin", "rlopez", "rafagye"} or raw_role == "admin":
            role = "owner"
        elif raw_role in {"operator", "tech"}:
            role = "operator"
        else:
            role = "client"
        tenant_id = str(user.get("tenant_id") or ("innerchispa" if role != "client" else f"tenant:{username}"))
        return {"actor": username, "role": role, "tenant_id": tenant_id, "auth_method": "sso_session"}
    except Exception:
        return None
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass


def authenticate_control_center(
    request: Request,
    min_role: str = "client",
    x_inneros_token: Optional[str] = None,
    authorization: Optional[str] = None,
    session_token: Optional[str] = None,
) -> Dict[str, Any]:
    """Fail-closed RBAC authentication.

    - Rejects ?token= in URL with HTTP 400.
    - Never trusts client-supplied role headers.
    - Enforces distinct owner/operator/client credentials.
    """
    if "token" in request.query_params:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Insecure access rejected: authentication tokens in URL query parameters are forbidden.",
        )

    owner_tok = os.environ.get("INNEROS_CC_OWNER_TOKEN", "").strip()
    op_tok = os.environ.get("INNEROS_CC_OPERATOR_TOKEN", "").strip()
    client_tok = os.environ.get("INNEROS_CC_CLIENT_TOKEN", "").strip()

    # Reject colliding configured tokens (fail-closed)
    non_empty = [t for t in (owner_tok, op_tok, client_tok) if t]
    if len(non_empty) != len(set(non_empty)):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Security misconfiguration: owner, operator, and client tokens must be distinct (fail-closed).",
        )

    provided = None
    if x_inneros_token and x_inneros_token.strip():
        provided = x_inneros_token.strip()
    elif authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip() or None

    principal: Optional[Dict[str, Any]] = None
    if provided:
        if owner_tok and hmac.compare_digest(provided, owner_tok):
            principal = {"actor": "owner_token_principal", "role": "owner", "tenant_id": "innerchispa", "auth_method": "header_token"}
        elif op_tok and hmac.compare_digest(provided, op_tok):
            principal = {"actor": "operator_token_principal", "role": "operator", "tenant_id": "innerchispa", "auth_method": "header_token"}
        elif client_tok and hmac.compare_digest(provided, client_tok):
            tenant = (request.headers.get("x-inneros-tenant") or "client_default").strip()[:64] or "client_default"
            principal = {"actor": "client_token_principal", "role": "client", "tenant_id": tenant, "auth_method": "header_token"}
        else:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Unauthorized: invalid authentication token.",
                headers={"WWW-Authenticate": "Bearer"},
            )
    elif session_token:
        principal = _lookup_sso_session(session_token)
        if not principal:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Unauthorized: invalid or expired SSO session.",
            )
    else:
        if not non_empty and os.environ.get("INNEROS_CC_DISABLE_SSO", "") == "1":
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Authentication not configured on host (fail-closed).",
            )
        if not non_empty:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Authentication tokens not configured on host (fail-closed).",
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized: missing authentication token or SSO session.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if ROLE_RANK.get(principal["role"], 0) < ROLE_RANK.get(min_role, 99):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Forbidden: role {principal['role']!r} lacks required privilege {min_role!r}.",
        )
    return principal


# =============================================================================
# FastAPI Router & Standalone Preview App
# =============================================================================

router = APIRouter(tags=["InnerOS Control Center"])


class ApprovalCreateBody(BaseModel):
    action: str = Field(..., description="Allowlisted sensitive action")
    target: str = Field(..., description="Target unit/resource")
    node: str = Field("intel", description="Target node: intel or amd")
    reason: Optional[str] = Field("", description="Operational justification")
    ttl_seconds: int = Field(120, description="Strict TTL 1..120 seconds")


class ApprovalDecisionBody(BaseModel):
    note: Optional[str] = Field("", description="Owner decision note")
    nonce: Optional[str] = Field(None, description="Optional binding nonce verification")


@router.get("/api/control-center/livez")
def cc_livez() -> Dict[str, Any]:
    """Minimal unauthenticated liveness check with zero internal metadata."""
    return {"status": "ok"}


@router.get("/api/control-center/me")
def cc_me(
    request: Request,
    x_inneros_token: Optional[str] = Header(None, alias="X-InnerOS-Token"),
    authorization: Optional[str] = Header(None),
    session_token: Optional[str] = Cookie(None),
) -> Dict[str, Any]:
    p = authenticate_control_center(
        request,
        min_role="client",
        x_inneros_token=x_inneros_token,
        authorization=authorization,
        session_token=session_token,
    )
    return {
        "authenticated": True,
        "hosted_node": _current_node_id(),
        "hosted_on": socket.gethostname(),
        "actor": p["actor"],
        "role": p["role"],
        "tenant_id": p["tenant_id"],
        "auth_method": p["auth_method"],
        "rbac_capabilities": {
            "can_view_fleet": ROLE_RANK[p["role"]] >= ROLE_RANK["operator"],
            "can_view_logs": ROLE_RANK[p["role"]] >= ROLE_RANK["operator"],
            "can_view_files": ROLE_RANK[p["role"]] >= ROLE_RANK["operator"],
            "can_request_approval": ROLE_RANK[p["role"]] >= ROLE_RANK["operator"],
            "can_approve_sensitive": ROLE_RANK[p["role"]] >= ROLE_RANK["owner"],
        },
    }


@router.get("/api/control-center/overview")
def cc_overview(
    request: Request,
    x_inneros_token: Optional[str] = Header(None, alias="X-InnerOS-Token"),
    authorization: Optional[str] = Header(None),
    session_token: Optional[str] = Cookie(None),
) -> Dict[str, Any]:
    p = authenticate_control_center(
        request,
        min_role="client",
        x_inneros_token=x_inneros_token,
        authorization=authorization,
        session_token=session_token,
    )
    store = get_control_center_store()
    hosted_node = _current_node_id()
    hosted_on = socket.gethostname()
    if p["role"] == "client":
        approvals = store.list_approvals(limit=10, tenant_id=p["tenant_id"])
        return redact_secrets(
            {
                "provenance": "LIVE",
                "observed_at": _now_iso(),
                "hosted_node": hosted_node,
                "hosted_on": hosted_on,
                "scope": "tenant_client",
                "tenant_id": p["tenant_id"],
                "role": p["role"],
                "studio": collect_studio_status(),
                "approvals_count": len(approvals),
            }
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f_intel = pool.submit(_node_collectors["intel"])
        f_amd = pool.submit(_node_collectors["amd"])
        intel = f_intel.result()
        amd = f_amd.result()

    audit_chain = store.verify_audit_chain()
    pending_approvals = [a for a in store.list_approvals(limit=50) if a["status"] == "PENDING_APPROVAL"]
    if intel["provenance"] == "LIVE" and amd["provenance"] == "LIVE":
        overall_prov = "LIVE"
    elif intel["provenance"] == "LIVE" or amd["provenance"] == "LIVE":
        overall_prov = "STALE"
    else:
        overall_prov = "OFFLINE"
    return redact_secrets(
        {
            "provenance": overall_prov,
            "observed_at": _now_iso(),
            "hosted_node": hosted_node,
            "hosted_on": hosted_on,
            "scope": "dual_node_control_center",
            "role": p["role"],
            "tenant_id": p["tenant_id"],
            "nodes": [intel, amd],
            "studio": collect_studio_status(),
            "mcp": collect_mcp_catalog_status(),
            "ha_backup": collect_ha_backup_status(),
            "security": {
                "fail_closed": True,
                "url_tokens_rejected": True,
                "unrestricted_terminal": False,
                "audit_chain_valid": audit_chain["valid"],
                "audit_chain_blocks": audit_chain["checked"],
                "pending_approvals": len(pending_approvals),
            },
        }
    )


@router.get("/api/control-center/nodes")
def cc_nodes(
    request: Request,
    x_inneros_token: Optional[str] = Header(None, alias="X-InnerOS-Token"),
    authorization: Optional[str] = Header(None),
    session_token: Optional[str] = Cookie(None),
) -> Dict[str, Any]:
    authenticate_control_center(
        request,
        min_role="operator",
        x_inneros_token=x_inneros_token,
        authorization=authorization,
        session_token=session_token,
    )
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        intel = pool.submit(_node_collectors["intel"]).result()
        amd = pool.submit(_node_collectors["amd"]).result()
    return redact_secrets({"observed_at": _now_iso(), "nodes": [intel, amd]})


@router.get("/api/control-center/logs/{unit}")
def cc_logs(
    unit: str,
    request: Request,
    lines: int = Query(25, ge=1, le=100),
    x_inneros_token: Optional[str] = Header(None, alias="X-InnerOS-Token"),
    authorization: Optional[str] = Header(None),
    session_token: Optional[str] = Cookie(None),
) -> Dict[str, Any]:
    authenticate_control_center(
        request,
        min_role="operator",
        x_inneros_token=x_inneros_token,
        authorization=authorization,
        session_token=session_token,
    )
    try:
        return redact_secrets(read_safe_unit_logs(unit, lines=lines))
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))


@router.get("/api/control-center/studio")
def cc_studio(
    request: Request,
    x_inneros_token: Optional[str] = Header(None, alias="X-InnerOS-Token"),
    authorization: Optional[str] = Header(None),
    session_token: Optional[str] = Cookie(None),
) -> Dict[str, Any]:
    authenticate_control_center(
        request,
        min_role="client",
        x_inneros_token=x_inneros_token,
        authorization=authorization,
        session_token=session_token,
    )
    return redact_secrets(collect_studio_status())


@router.get("/api/control-center/mcp")
def cc_mcp(
    request: Request,
    x_inneros_token: Optional[str] = Header(None, alias="X-InnerOS-Token"),
    authorization: Optional[str] = Header(None),
    session_token: Optional[str] = Cookie(None),
) -> Dict[str, Any]:
    authenticate_control_center(
        request,
        min_role="operator",
        x_inneros_token=x_inneros_token,
        authorization=authorization,
        session_token=session_token,
    )
    return redact_secrets(collect_mcp_catalog_status())


@router.get("/api/control-center/files")
def cc_files(
    request: Request,
    root: str = Query("studio_outputs"),
    path: str = Query(""),
    x_inneros_token: Optional[str] = Header(None, alias="X-InnerOS-Token"),
    authorization: Optional[str] = Header(None),
    session_token: Optional[str] = Cookie(None),
) -> Dict[str, Any]:
    authenticate_control_center(
        request,
        min_role="operator",
        x_inneros_token=x_inneros_token,
        authorization=authorization,
        session_token=session_token,
    )
    try:
        return redact_secrets(list_safe_files(root, path))
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@router.get("/api/control-center/ha-backup")
def cc_ha_backup(
    request: Request,
    x_inneros_token: Optional[str] = Header(None, alias="X-InnerOS-Token"),
    authorization: Optional[str] = Header(None),
    session_token: Optional[str] = Cookie(None),
) -> Dict[str, Any]:
    authenticate_control_center(
        request,
        min_role="operator",
        x_inneros_token=x_inneros_token,
        authorization=authorization,
        session_token=session_token,
    )
    return redact_secrets(collect_ha_backup_status())


@router.get("/api/control-center/approvals")
def cc_list_approvals(
    request: Request,
    limit: int = Query(50, ge=1, le=200),
    x_inneros_token: Optional[str] = Header(None, alias="X-InnerOS-Token"),
    authorization: Optional[str] = Header(None),
    session_token: Optional[str] = Cookie(None),
) -> List[Dict[str, Any]]:
    p = authenticate_control_center(
        request,
        min_role="operator",
        x_inneros_token=x_inneros_token,
        authorization=authorization,
        session_token=session_token,
    )
    tenant = p["tenant_id"] if p["role"] == "client" else None
    return redact_secrets(get_control_center_store().list_approvals(limit=limit, tenant_id=tenant))


@router.post("/api/control-center/approvals/request", status_code=status.HTTP_201_CREATED)
def cc_request_approval(
    body: ApprovalCreateBody,
    request: Request,
    x_inneros_token: Optional[str] = Header(None, alias="X-InnerOS-Token"),
    authorization: Optional[str] = Header(None),
    session_token: Optional[str] = Cookie(None),
) -> Dict[str, Any]:
    p = authenticate_control_center(
        request,
        min_role="operator",
        x_inneros_token=x_inneros_token,
        authorization=authorization,
        session_token=session_token,
    )
    try:
        return redact_secrets(
            get_control_center_store().create_approval_request(
                action=body.action,
                target=body.target,
                node=body.node,
                tenant_id=p["tenant_id"],
                requestor=p["actor"],
                requestor_role=p["role"],
                reason=body.reason or "",
                ttl_seconds=body.ttl_seconds,
            )
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post("/api/control-center/approvals/{approval_id}/approve")
def cc_approve(
    approval_id: str,
    request: Request,
    body: Optional[ApprovalDecisionBody] = Body(default=None),
    x_inneros_token: Optional[str] = Header(None, alias="X-InnerOS-Token"),
    authorization: Optional[str] = Header(None),
    session_token: Optional[str] = Cookie(None),
) -> Dict[str, Any]:
    p = authenticate_control_center(
        request,
        min_role="owner",
        x_inneros_token=x_inneros_token,
        authorization=authorization,
        session_token=session_token,
    )
    try:
        return redact_secrets(
            get_control_center_store().resolve_approval(
                approval_id=approval_id,
                approver=p["actor"],
                decision="APPROVED",
                note=body.note if body else "",
                expected_nonce=body.nonce if body else None,
            )
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except ConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post("/api/control-center/approvals/{approval_id}/reject")
def cc_reject(
    approval_id: str,
    request: Request,
    body: Optional[ApprovalDecisionBody] = Body(default=None),
    x_inneros_token: Optional[str] = Header(None, alias="X-InnerOS-Token"),
    authorization: Optional[str] = Header(None),
    session_token: Optional[str] = Cookie(None),
) -> Dict[str, Any]:
    p = authenticate_control_center(
        request,
        min_role="owner",
        x_inneros_token=x_inneros_token,
        authorization=authorization,
        session_token=session_token,
    )
    try:
        return redact_secrets(
            get_control_center_store().resolve_approval(
                approval_id=approval_id,
                approver=p["actor"],
                decision="REJECTED",
                note=body.note if body else "",
                expected_nonce=body.nonce if body else None,
            )
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except ConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.get("/api/control-center/audit")
def cc_audit(
    request: Request,
    limit: int = Query(50, ge=1, le=200),
    x_inneros_token: Optional[str] = Header(None, alias="X-InnerOS-Token"),
    authorization: Optional[str] = Header(None),
    session_token: Optional[str] = Cookie(None),
) -> Dict[str, Any]:
    authenticate_control_center(
        request,
        min_role="operator",
        x_inneros_token=x_inneros_token,
        authorization=authorization,
        session_token=session_token,
    )
    store = get_control_center_store()
    return {
        "chain": store.verify_audit_chain(),
        "events": redact_secrets(store.list_audit(limit=limit)),
    }


@router.get("/control-center", response_class=HTMLResponse)
def serve_control_center_ui():
    idx = UI_DIR / "index.html"
    if idx.is_file():
        return FileResponse(idx)
    return HTMLResponse("<h1>InnerOS Control Center UI unavailable</h1>", status_code=404)


def create_control_center_app() -> FastAPI:
    app = FastAPI(
        title="InnerOS Control Center",
        description="Unified Dual-Node Control Plane (Intel + AMD) with RBAC, Provenance Badges & Human Approval Gate.",
        version="1.0.0-p0",
    )

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next):
        if "token" in request.query_params:
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={"detail": "Insecure access rejected: URL query tokens are forbidden."},
            )
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    app.include_router(router)
    if UI_DIR.is_dir():
        app.mount("/control-center/assets", StaticFiles(directory=str(UI_DIR)), name="control_center_assets")

    @app.get("/")
    def root_redirect():
        return serve_control_center_ui()

    return app


app = create_control_center_app()
