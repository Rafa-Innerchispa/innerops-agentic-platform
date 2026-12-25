"""InnerOS Universal Artifact Delivery V1 — MCP Capability Gateway registration.

Exposes canonical versioned capabilities across all InnerOS apps and agents:
- artifacts.register.v1
- artifacts.get.v1
- artifacts.list.v1
- artifacts.download.v1
- artifacts.preview.v1
- artifacts.share.v1
- artifacts.backup.v1
- artifacts.link.v1
- artifacts.versions.v1
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Optional

from inneros_core_runtime import universal_artifacts as ua

logger = logging.getLogger(__name__)

_REGISTERED = False


def register_artifact_capabilities(register_fn: Optional[Callable[..., Any]] = None) -> int:
    global _REGISTERED
    if _REGISTERED and register_fn is None:
        return 0
    if register_fn is None:
        from inneros_core_runtime.capability_gateway import register_capability

        register_fn = register_capability

    count = 0

    def _add(spec: dict[str, Any], handler: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]) -> None:
        nonlocal count
        register_fn(spec, handler)
        count += 1

    # 1. artifacts.register.v1
    _add(
        {
            "capability_id": "artifacts.register.v1",
            "version": "1.0.0",
            "title": "Register Universal Artifact",
            "domain": "artifacts",
            "risk_class": "medium",
            "mode": "write",
            "description": (
                "Register any authorized file (PDF, Word, Excel, images, video, audio, CAD, archives, code, manifests) "
                "from base64, allowlisted internal path, HTTPS URL, or completed job_id. Deduplicates by SHA-256 and returns "
                "absolute signed HTTPS playback and download URLs."
            ),
            "keywords": ["artifact", "register", "upload", "file", "pdf", "video", "image", "download", "delivery"],
            "parameters_schema": {
                "type": "object",
                "properties": {
                    "internal_path": {"type": "string"},
                    "content_base64": {"type": "string"},
                    "source_url": {"type": "string"},
                    "job_id": {"type": "string"},
                    "artifact_id": {"type": "string"},
                    "asset_id": {"type": "string"},
                    "tenant_id": {"type": "string"},
                    "project_id": {"type": "string"},
                    "customer_id": {"type": "string"},
                    "document_id": {"type": "string"},
                    "original_filename": {"type": "string"},
                    "download_filename": {"type": "string"},
                    "mime_type": {"type": "string"},
                    "author_agent": {"type": "string"},
                    "source_app": {"type": "string"},
                    "retention_policy": {"type": "string"},
                    "copy_to_managed_store": {"type": "boolean"},
                    "ttl_sec": {"type": "integer"},
                },
            },
            "required_scopes": ["ralfia:write"],
            "execution_node_hint": "intel-1.4",
        },
        lambda p, ctx: ua.register_artifact(
            internal_path=str(p.get("internal_path") or ""),
            content_base64=str(p.get("content_base64") or ""),
            source_url=str(p.get("source_url") or ""),
            job_id=str(p.get("job_id") or ""),
            artifact_id=str(p.get("artifact_id") or ""),
            asset_id=str(p.get("asset_id") or ""),
            tenant_id=str(p.get("tenant_id") or ctx.get("tenant_id") or ua.DEFAULT_TENANT_ID),
            project_id=str(p.get("project_id") or ""),
            customer_id=str(p.get("customer_id") or ""),
            document_id=str(p.get("document_id") or ""),
            original_filename=str(p.get("original_filename") or ""),
            download_filename=str(p.get("download_filename") or ""),
            mime_type=str(p.get("mime_type") or ""),
            author_agent=str(p.get("author_agent") or ctx.get("actor") or "inneros"),
            source_app=str(p.get("source_app") or "inneros"),
            retention_policy=str(p.get("retention_policy") or "standard_365d"),
            copy_to_managed_store=bool(p.get("copy_to_managed_store", False)),
            ttl_sec=int(p.get("ttl_sec") or ua.DEFAULT_TTL_SEC),
        ),
    )

    # 2. artifacts.get.v1
    _add(
        {
            "capability_id": "artifacts.get.v1",
            "version": "1.0.0",
            "title": "Get Artifact Metadata and Signed URLs",
            "domain": "artifacts",
            "risk_class": "low",
            "mode": "read_only",
            "description": "Retrieve artifact metadata, permissions, versions, links, and fresh signed HTTPS playback/download URLs by artifact_id or job_id.",
            "keywords": ["artifact", "get", "metadata", "download", "job", "sha256"],
            "parameters_schema": {
                "type": "object",
                "properties": {
                    "artifact_id": {"type": "string"},
                    "job_id": {"type": "string"},
                    "tenant_id": {"type": "string"},
                    "ttl_sec": {"type": "integer"},
                },
            },
            "required_scopes": ["ralfia:read"],
            "execution_node_hint": "intel-1.4",
        },
        lambda p, ctx: ua.get_artifact(
            artifact_id=str(p.get("artifact_id") or ""),
            job_id=str(p.get("job_id") or ""),
            tenant_id=str(p.get("tenant_id") or ctx.get("tenant_id") or ua.DEFAULT_TENANT_ID),
            ttl_sec=int(p.get("ttl_sec") or ua.DEFAULT_TTL_SEC),
        ),
    )

    # 3. artifacts.list.v1
    _add(
        {
            "capability_id": "artifacts.list.v1",
            "version": "1.0.0",
            "title": "List and Search Universal Artifacts",
            "domain": "artifacts",
            "risk_class": "low",
            "mode": "read_only",
            "description": "Search registered artifacts by customer, project, date range, MIME type, source app, filename, or responsible agent.",
            "keywords": ["artifact", "list", "search", "files", "documents", "archive"],
            "parameters_schema": {
                "type": "object",
                "properties": {
                    "tenant_id": {"type": "string"},
                    "customer_id": {"type": "string"},
                    "project_id": {"type": "string"},
                    "source_app": {"type": "string"},
                    "author_agent": {"type": "string"},
                    "mime_prefix": {"type": "string"},
                    "query": {"type": "string"},
                    "date_from": {"type": "string"},
                    "date_to": {"type": "string"},
                    "limit": {"type": "integer"},
                },
            },
            "required_scopes": ["ralfia:read"],
            "execution_node_hint": "intel-1.4",
        },
        lambda p, ctx: ua.list_artifacts(
            tenant_id=str(p.get("tenant_id") or ctx.get("tenant_id") or ua.DEFAULT_TENANT_ID),
            customer_id=str(p.get("customer_id") or ""),
            project_id=str(p.get("project_id") or ""),
            source_app=str(p.get("source_app") or ""),
            author_agent=str(p.get("author_agent") or ""),
            mime_prefix=str(p.get("mime_prefix") or ""),
            query=str(p.get("query") or ""),
            date_from=str(p.get("date_from") or ""),
            date_to=str(p.get("date_to") or ""),
            limit=int(p.get("limit") or 50),
        ),
    )

    # 4. artifacts.download.v1
    _add(
        {
            "capability_id": "artifacts.download.v1",
            "version": "1.0.0",
            "title": "Get Signed Download URL for Artifact",
            "domain": "artifacts",
            "risk_class": "low",
            "mode": "read_only",
            "description": "Returns an absolute, authenticated, expiring HTTPS download URL with SHA-256, size, MIME type, and backup status.",
            "keywords": ["artifact", "download", "url", "mp4", "pdf", "file", "signed"],
            "parameters_schema": {
                "type": "object",
                "properties": {
                    "artifact_id": {"type": "string"},
                    "job_id": {"type": "string"},
                    "tenant_id": {"type": "string"},
                    "ttl_sec": {"type": "integer"},
                },
            },
            "required_scopes": ["ralfia:read"],
            "execution_node_hint": "intel-1.4",
        },
        lambda p, ctx: ua.download_artifact_url(
            artifact_id=str(p.get("artifact_id") or ""),
            job_id=str(p.get("job_id") or ""),
            tenant_id=str(p.get("tenant_id") or ctx.get("tenant_id") or ua.DEFAULT_TENANT_ID),
            ttl_sec=int(p.get("ttl_sec") or ua.DEFAULT_TTL_SEC),
        ),
    )

    # 5. artifacts.preview.v1
    _add(
        {
            "capability_id": "artifacts.preview.v1",
            "version": "1.0.0",
            "title": "Get Signed Inline Preview / Playback URL",
            "domain": "artifacts",
            "risk_class": "low",
            "mode": "read_only",
            "description": "Returns an absolute, authenticated HTTPS preview/playback URL supporting Range streaming for video/audio, PDF, images, and text.",
            "keywords": ["artifact", "preview", "playback", "stream", "video", "pdf", "image"],
            "parameters_schema": {
                "type": "object",
                "properties": {
                    "artifact_id": {"type": "string"},
                    "job_id": {"type": "string"},
                    "tenant_id": {"type": "string"},
                    "ttl_sec": {"type": "integer"},
                },
            },
            "required_scopes": ["ralfia:read"],
            "execution_node_hint": "intel-1.4",
        },
        lambda p, ctx: ua.preview_artifact_url(
            artifact_id=str(p.get("artifact_id") or ""),
            job_id=str(p.get("job_id") or ""),
            tenant_id=str(p.get("tenant_id") or ctx.get("tenant_id") or ua.DEFAULT_TENANT_ID),
            ttl_sec=int(p.get("ttl_sec") or ua.DEFAULT_TTL_SEC),
        ),
    )

    # 6. artifacts.share.v1
    _add(
        {
            "capability_id": "artifacts.share.v1",
            "version": "1.0.0",
            "title": "Create Expiring Share Link for Artifact",
            "domain": "artifacts",
            "risk_class": "medium",
            "mode": "write",
            "description": "Create a controlled, expiring, revocable shareable HTTPS link with explicit preview/download permissions.",
            "keywords": ["artifact", "share", "link", "expiring", "permissions"],
            "parameters_schema": {
                "type": "object",
                "properties": {
                    "artifact_id": {"type": "string"},
                    "job_id": {"type": "string"},
                    "tenant_id": {"type": "string"},
                    "ttl_sec": {"type": "integer"},
                    "allow_download": {"type": "boolean"},
                    "allow_preview": {"type": "boolean"},
                    "note": {"type": "string"},
                },
            },
            "required_scopes": ["ralfia:write"],
            "execution_node_hint": "intel-1.4",
        },
        lambda p, ctx: ua.share_artifact(
            artifact_id=str(p.get("artifact_id") or ""),
            job_id=str(p.get("job_id") or ""),
            tenant_id=str(p.get("tenant_id") or ctx.get("tenant_id") or ua.DEFAULT_TENANT_ID),
            ttl_sec=int(p.get("ttl_sec") or 24 * 3600),
            allow_download=bool(p.get("allow_download", True)),
            allow_preview=bool(p.get("allow_preview", True)),
            created_by=str(ctx.get("actor") or "inneros"),
            note=str(p.get("note") or ""),
        ),
    )

    # 7. artifacts.backup.v1
    _add(
        {
            "capability_id": "artifacts.backup.v1",
            "version": "1.0.0",
            "title": "Backup Artifact to Authorized Destination",
            "domain": "artifacts",
            "risk_class": "medium",
            "mode": "write",
            "description": "Back up an artifact to Google Drive (via rclone Ralphi-IA-Gdrive) or local mirror and record backup reference.",
            "keywords": ["artifact", "backup", "gdrive", "drive", "archive"],
            "parameters_schema": {
                "type": "object",
                "properties": {
                    "artifact_id": {"type": "string"},
                    "job_id": {"type": "string"},
                    "destination": {"type": "string", "enum": ["gdrive", "google_drive", "local_mirror"]},
                    "remote_folder": {"type": "string"},
                    "tenant_id": {"type": "string"},
                },
            },
            "required_scopes": ["ralfia:write"],
            "execution_node_hint": "intel-1.4",
        },
        lambda p, ctx: ua.backup_artifact(
            artifact_id=str(p.get("artifact_id") or ""),
            job_id=str(p.get("job_id") or ""),
            destination=str(p.get("destination") or "gdrive"),
            remote_folder=str(p.get("remote_folder") or "InnerOS_Artifacts"),
            tenant_id=str(p.get("tenant_id") or ctx.get("tenant_id") or ua.DEFAULT_TENANT_ID),
        ),
    )

    # 8. artifacts.link.v1
    _add(
        {
            "capability_id": "artifacts.link.v1",
            "version": "1.0.0",
            "title": "Link Artifact to Notion, Customer, Quote or Project",
            "domain": "artifacts",
            "risk_class": "low",
            "mode": "write",
            "description": "Attach structured references linking an artifact to Notion pages, customers, quotes, technical reports, or projects.",
            "keywords": ["artifact", "link", "notion", "customer", "quote", "project"],
            "parameters_schema": {
                "type": "object",
                "properties": {
                    "artifact_id": {"type": "string"},
                    "job_id": {"type": "string"},
                    "target_type": {"type": "string"},
                    "target_id": {"type": "string"},
                    "target_url": {"type": "string"},
                    "label": {"type": "string"},
                    "tenant_id": {"type": "string"},
                },
                "required": ["target_type"],
            },
            "required_scopes": ["ralfia:write"],
            "execution_node_hint": "intel-1.4",
        },
        lambda p, ctx: ua.link_artifact(
            artifact_id=str(p.get("artifact_id") or ""),
            job_id=str(p.get("job_id") or ""),
            target_type=str(p.get("target_type") or "notion"),
            target_id=str(p.get("target_id") or ""),
            target_url=str(p.get("target_url") or ""),
            label=str(p.get("label") or ""),
            tenant_id=str(p.get("tenant_id") or ctx.get("tenant_id") or ua.DEFAULT_TENANT_ID),
        ),
    )

    # 9. artifacts.versions.v1
    _add(
        {
            "capability_id": "artifacts.versions.v1",
            "version": "1.0.0",
            "title": "List Artifact Version History",
            "domain": "artifacts",
            "risk_class": "low",
            "mode": "read_only",
            "description": "List all recorded versions of an artifact without losing the original file or hash history.",
            "keywords": ["artifact", "versions", "history", "sha256"],
            "parameters_schema": {
                "type": "object",
                "properties": {
                    "artifact_id": {"type": "string"},
                    "job_id": {"type": "string"},
                    "tenant_id": {"type": "string"},
                },
            },
            "required_scopes": ["ralfia:read"],
            "execution_node_hint": "intel-1.4",
        },
        lambda p, ctx: ua.list_artifact_versions(
            artifact_id=str(p.get("artifact_id") or ""),
            job_id=str(p.get("job_id") or ""),
            tenant_id=str(p.get("tenant_id") or ctx.get("tenant_id") or ua.DEFAULT_TENANT_ID),
        ),
    )

    # 10. artifacts.revoke.v1
    _add(
        {
            "capability_id": "artifacts.revoke.v1",
            "version": "1.0.0",
            "title": "Revoke Artifact Share Link",
            "domain": "artifacts",
            "risk_class": "medium",
            "mode": "write",
            "description": "Immediately revoke an expiring artifact share link; subsequent preview/download attempts are rejected.",
            "keywords": ["artifact", "revoke", "share", "link", "security"],
            "parameters_schema": {
                "type": "object",
                "properties": {
                    "share_id": {"type": "string"},
                    "tenant_id": {"type": "string"},
                    "note": {"type": "string"},
                },
                "required": ["share_id"],
            },
            "required_scopes": ["ralfia:write"],
            "execution_node_hint": "intel-1.4",
        },
        lambda p, ctx: ua.revoke_share(
            share_id=str(p.get("share_id") or ""),
            tenant_id=str(p.get("tenant_id") or ctx.get("tenant_id") or ua.DEFAULT_TENANT_ID),
            revoked_by=str(ctx.get("actor") or "inneros"),
            note=str(p.get("note") or ""),
        ),
    )

    if register_fn is None:
        _REGISTERED = True
    _REGISTERED = True
    logger.info("Universal Artifact Delivery V1 capabilities registered (%d).", count)
    return count
