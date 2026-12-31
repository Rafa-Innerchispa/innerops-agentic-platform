"""SRI received-invoice continuity if Intel Mongo (.4) dies.

XML/PDF live on disk. Ingest is read-only against that tree. Mongo is a mirror,
not the source of truth for downloaded comprobantes.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

DEFAULT_SRI_DIR = "/home/rlopez/data/sri_comprobantes"


def sri_storage_root() -> Path:
    return Path(os.getenv("INNEROS_SRI_COMPROBANTES_DIR", DEFAULT_SRI_DIR))


def continuity_report() -> dict[str, Any]:
    root = sri_storage_root()
    xml_n = pdf_n = 0
    exists = root.is_dir()
    if exists:
        xml_n = sum(1 for p in root.rglob("*.xml") if p.is_file())
        pdf_n = sum(1 for p in root.rglob("*.pdf") if p.is_file())
    return {
        "ok": exists,
        "source_of_truth": "filesystem",
        "mongo_required_for_download": False,
        "intel_mongo_required_for_ingest_scan": True,
        "path": str(root),
        "exists": exists,
        "xml_count": xml_n,
        "pdf_count": pdf_n,
        "fallback": "If Intel .4 Mongo dies, keep downloading to this disk; resume scan when Mongo returns. Do not stop SRI portal downloads.",
    }
