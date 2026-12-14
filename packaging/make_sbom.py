#!/usr/bin/env python3
"""Generate a small CycloneDX 1.5 JSON SBOM for the current Python environment."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path


def _purl_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def collect_components() -> list[dict[str, str]]:
    seen: dict[str, dict[str, str]] = {}
    for dist in importlib.metadata.distributions():
        name = dist.metadata.get("Name") or getattr(dist, "name", "") or "unknown"
        version = dist.version or "unknown"
        key = _purl_name(name)
        seen[key] = {
            "type": "library",
            "name": name,
            "version": version,
            "purl": f"pkg:pypi/{key}@{version}",
        }
    return [seen[key] for key in sorted(seen)]


def build_sbom(
    project_name: str = "eqsl-card-downloader", project_version: str | None = None
) -> dict:
    root = Path(__file__).resolve().parents[1]
    if project_version is None:
        version_file = root / "VERSION"
        project_version = (
            version_file.read_text(encoding="utf-8").strip() if version_file.exists() else "0.0.0"
        )
    components = collect_components()
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "tools": [{"vendor": project_name, "name": "make_sbom.py", "version": "1.0"}],
            "component": {
                "type": "application",
                "name": project_name,
                "version": project_version,
            },
        },
        "components": components,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Output .cdx.json path")
    parser.add_argument("--name", default="eqsl-card-downloader")
    parser.add_argument("--version", default=None)
    args = parser.parse_args(argv)
    sbom = build_sbom(args.name, args.version)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(sbom, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote SBOM with {len(sbom['components'])} components -> {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
