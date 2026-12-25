"""Tests for InnerOS Universal Artifact Delivery V1 and IS01 Wan 2.2 incident fix."""

from __future__ import annotations

import base64
import hashlib
import time
import urllib.parse
from pathlib import Path

import pytest

from inneros_core_runtime import capability_gateway as cg
from inneros_core_runtime import studio_media_service as sms
from inneros_core_runtime import universal_artifacts as ua


@pytest.fixture()
def isolated_artifact_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("INNEROS_ARTIFACTS_DISABLE_MONGO", "1")
    monkeypatch.setattr(ua, "ARTIFACT_STORAGE_ROOT", tmp_path)
    monkeypatch.setattr(ua, "ARTIFACT_BLOBS_DIR", tmp_path / "blobs")
    monkeypatch.setattr(ua, "ARTIFACT_INDEX_FILE", tmp_path / "artifacts_index.json")
    monkeypatch.setattr(ua, "ARTIFACT_SHARES_FILE", tmp_path / "artifact_shares.json")
    monkeypatch.setattr(ua, "ARTIFACT_ACCESS_LOG_FILE", tmp_path / "artifact_access.jsonl")
    return tmp_path


def test_all_nine_artifact_capabilities_registered():
    expected = {
        "artifacts.register.v1",
        "artifacts.get.v1",
        "artifacts.list.v1",
        "artifacts.download.v1",
        "artifacts.preview.v1",
        "artifacts.share.v1",
        "artifacts.backup.v1",
        "artifacts.link.v1",
        "artifacts.versions.v1",
        "artifacts.revoke.v1",
    }
    caps = set(cg._CAPABILITY_REGISTRY.keys())
    missing = expected - caps
    assert not missing, f"Missing capabilities: {missing}"


def test_register_base64_pdf_dedup_versions_link_share_and_security(isolated_artifact_store: Path):
    pdf_bytes = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
    expected_sha = hashlib.sha256(pdf_bytes).hexdigest()
    b64 = base64.b64encode(pdf_bytes).decode("ascii")

    res = ua.register_artifact(
        content_base64=b64,
        original_filename="Cotizacion_IS01.pdf",
        download_filename="Cotizacion_IS01.pdf",
        tenant_id="innerchispa",
        project_id="InnerSpark_IS01",
        customer_id="cust_001",
        author_agent="antigravity",
        source_app="quoteops",
    )
    assert res["ok"] is True
    assert res["sha256"] == expected_sha
    assert res["size_bytes"] == len(pdf_bytes)
    assert res["mime_type"] == "application/pdf"
    assert res["preview_mode"] == "pdf"
    assert res["download_url"].startswith("https://studio-privado.creatorcore.ai/api/v1/artifacts/")
    assert res["playback_url"].startswith("https://studio-privado.creatorcore.ai/api/v1/artifacts/")
    assert "storage_location" not in res["artifact"]
    aid = res["artifact_id"]

    # Deduplication on identical SHA-256
    dup = ua.register_artifact(
        content_base64=b64,
        original_filename="Cotizacion_IS01_copia.pdf",
        tenant_id="innerchispa",
    )
    assert dup["ok"] is True
    assert dup["deduplicated"] is True
    assert dup["artifact_id"] == aid

    # Versioning preserves v1
    v2_bytes = pdf_bytes + b"% v2\n"
    v2 = ua.register_artifact(
        artifact_id=aid,
        content_base64=base64.b64encode(v2_bytes).decode("ascii"),
        original_filename="Cotizacion_IS01_v2.pdf",
        tenant_id="innerchispa",
    )
    assert v2["ok"] is True
    assert v2["version"] == 2
    vers = ua.list_artifact_versions(artifact_id=aid, tenant_id="innerchispa")
    assert vers["ok"] is True
    assert len(vers["versions"]) == 2
    assert vers["versions"][0]["sha256"] == expected_sha

    # Tenant isolation
    denied = ua.get_artifact(artifact_id=aid, tenant_id="other_tenant")
    assert denied["ok"] is False
    assert denied["error"] == "tenant_forbidden"

    # Link to Notion & Share
    lnk = ua.link_artifact(
        artifact_id=aid,
        target_type="notion",
        target_id="page_123",
        target_url="https://notion.so/page_123",
        label="Cotizacion IS01",
        tenant_id="innerchispa",
    )
    assert lnk["ok"] is True
    shr = ua.share_artifact(artifact_id=aid, tenant_id="innerchispa", ttl_sec=300)
    assert shr["ok"] is True
    assert "/api/v1/artifacts/share/" in shr["share_url"]

    # Reject non-allowlisted internal path
    bad_path = ua.register_artifact(internal_path="/etc/passwd", tenant_id="innerchispa")
    assert bad_path["ok"] is False
    assert bad_path["error"] == "internal_path_not_allowlisted"


def test_signed_token_validation_and_rejection(isolated_artifact_store: Path):
    res = ua.register_artifact(
        content_base64=base64.b64encode(b"hello artifact").decode("ascii"),
        original_filename="hello.txt",
        tenant_id="innerchispa",
    )
    aid = res["artifact_id"]
    tok, _, _ = ua.mint_signed_token(artifact_id=aid, action="download", tenant_id="innerchispa", ttl_sec=120)

    # Valid token succeeds
    ok = ua.resolve_file_for_http_delivery(artifact_id=aid, signed_token=tok, action="download")
    assert ok["ok"] is True
    assert ok["size_bytes"] == 14

    # Unauthenticated fails
    no_auth = ua.resolve_file_for_http_delivery(artifact_id=aid, signed_token="", action="download")
    assert no_auth["ok"] is False
    assert no_auth["status"] == 401

    # Tampered token fails
    bad_tok = tok[:-4] + "AAAA"
    tampered = ua.resolve_file_for_http_delivery(artifact_id=aid, signed_token=bad_tok, action="download")
    assert tampered["ok"] is False
    assert tampered["status"] == 401

    # Wrong tenant token fails
    wrong_tenant_tok, _, _ = ua.mint_signed_token(artifact_id=aid, action="download", tenant_id="evil_tenant", ttl_sec=120)
    wrong_tenant = ua.resolve_file_for_http_delivery(artifact_id=aid, signed_token=wrong_tenant_tok, action="download")
    assert wrong_tenant["ok"] is False
    assert wrong_tenant["status"] == 401


def test_share_link_revocation(isolated_artifact_store: Path):
    res = ua.register_artifact(
        content_base64=base64.b64encode(b"revocable artifact").decode("ascii"),
        original_filename="revocable.txt",
        tenant_id="innerchispa",
    )
    assert res["ok"] is True
    shr = ua.share_artifact(artifact_id=res["artifact_id"], tenant_id="innerchispa", ttl_sec=300)
    assert shr["ok"] is True
    assert ua.get_share_doc(shr["share_id"])["revoked"] is False
    rev = ua.revoke_share(share_id=shr["share_id"], tenant_id="innerchispa", revoked_by="test")
    assert rev["ok"] is True and rev["revoked"] is True
    assert ua.get_share_doc(shr["share_id"])["revoked"] is True
    token = urllib.parse.parse_qs(urllib.parse.urlparse(shr["share_url"]).query).get("st", [""])[0]
    direct = ua.resolve_file_for_http_delivery(artifact_id=res["artifact_id"], signed_token=token, action="share")
    assert direct["ok"] is False and direct["status"] == 403 and direct["error"] == "share_revoked"


def test_source_url_ssrf_guard(isolated_artifact_store: Path):
    for url in (
        "http://127.0.0.1/secret",
        "https://127.0.0.1/secret",
        "https://localhost/secret",
        "https://[::1]/secret",
        "https://169.254.169.254/latest/meta-data/",
    ):
        res = ua.register_artifact(source_url=url, original_filename="x.pdf", tenant_id="innerchispa")
        assert res["ok"] is False, url


def test_incident_1c0a3cba1876bf62560eb370_media_get_result_unified(isolated_artifact_store: Path):
    clip = Path("/home/rlopez/data/ralfia/creatorcore_storage/video_jobs/1c0a3cba1876bf62560eb370/clip.mp4")
    if not clip.is_file():
        pytest.skip("IS01 clip.mp4 not present on this host")

    res = sms.get_media_result("1c0a3cba1876bf62560eb370")
    assert res["ok"] is True
    assert res["size_bytes"] == 807734
    assert res["sha256"] == "10da8b06049af7260620997f35a8c36f115a01b513eed4821039900e3b0bd343"
    assert res["filename"] == "InnerSpark_IS01_prueba_heroica_chispa_1c0a3c.mp4"
    assert res["download_url"].startswith("https://studio-privado.creatorcore.ai/api/v1/artifacts/")
    assert res["playback_url"].startswith("https://studio-privado.creatorcore.ai/api/v1/artifacts/")
    assert not res["download_url"].startswith("https://creatorcore.ai/")
