"""Tests for the release SBOM generator."""

from __future__ import annotations

import json

import make_sbom


def test_build_sbom_has_required_fields():
    data = make_sbom.build_sbom("eqsl-card-downloader", "1.2.3")
    assert data["bomFormat"] == "CycloneDX"
    assert data["specVersion"] == "1.5"
    assert data["metadata"]["component"]["version"] == "1.2.3"
    names = [component["name"] for component in data["components"]]
    assert names == sorted(names, key=str.lower)
    assert any(component["purl"].startswith("pkg:pypi/") for component in data["components"])


def test_make_sbom_cli_writes_json(tmp_path):
    out = tmp_path / "sbom.cdx.json"
    assert make_sbom.main(["--version", "9.9.9", str(out)]) == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["metadata"]["component"]["version"] == "9.9.9"
    assert isinstance(data["components"], list)
