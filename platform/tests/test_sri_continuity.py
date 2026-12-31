from pathlib import Path

from inneros_core_runtime import sri_continuity as sc


def test_continuity_filesystem_source(monkeypatch):
    root = Path(__file__).resolve().parent / "_scratch_sri_continuity"
    root.mkdir(parents=True, exist_ok=True)
    xml = root / "a.xml"
    xml.write_text("<xml/>", encoding="utf-8")
    monkeypatch.setenv("INNEROS_SRI_COMPROBANTES_DIR", str(root))
    try:
        out = sc.continuity_report()
        assert out["ok"] is True
        assert out["source_of_truth"] == "filesystem"
        assert out["mongo_required_for_download"] is False
        assert out["xml_count"] >= 1
    finally:
        xml.unlink(missing_ok=True)
        try:
            root.rmdir()
        except OSError:
            pass
