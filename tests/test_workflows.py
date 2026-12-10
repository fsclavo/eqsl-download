"""Static checks on the GitHub Actions workflow definitions."""

from __future__ import annotations

from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


def _load(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def test_release_requires_tests_before_publishing():
    data = _load("release.yml")
    jobs = data["jobs"]
    assert "test" in jobs
    needs = jobs["release"]["needs"]
    assert "test" in needs
    assert "linux" in needs
    assert "windows" in needs


def test_ci_has_expected_jobs():
    data = _load("ci.yml")
    assert {"lint", "test", "gui", "package"}.issubset(set(data["jobs"]))


def test_release_builds_and_publishes_deb():
    data = _load("release.yml")
    linux_runs = "\n".join(step.get("run", "") for step in data["jobs"]["linux"]["steps"])
    release_runs = "\n".join(step.get("run", "") for step in data["jobs"]["release"]["steps"])
    assert "build_deb.sh" in linux_runs
    assert "*.deb" in release_runs


def test_ci_package_builds_deb():
    data = _load("ci.yml")
    runs = "\n".join(step.get("run", "") for step in data["jobs"]["package"]["steps"])
    assert "build_deb.sh" in runs
    assert "dpkg-deb --info" in runs


def test_deb_declares_fontconfig_for_tk():
    root = WORKFLOWS.parents[1]
    text = (root / "packaging" / "linux" / "build_deb.sh").read_text(encoding="utf-8")
    depends = next(line for line in text.splitlines() if line.startswith("Depends:"))
    assert "fontconfig-config" in depends


def test_release_gate_runs_gui_smoke_test():
    data = _load("release.yml")
    runs = "\n".join(step.get("run", "") for step in data["jobs"]["test"]["steps"])
    assert "tests/test_gui_smoke.py" in runs
    assert "xvfb-run" in runs


def test_release_smoke_tests_windows_installer():
    data = _load("release.yml")
    runs = "\n".join(step.get("run", "") for step in data["jobs"]["windows"]["steps"])
    assert "smoke_install.ps1" in runs
    assert "-ExpectedVersion" in runs


def test_manual_windows_smoke_workflow_uses_installer_script():
    data = _load("windows-smoke.yml")
    runs = "\n".join(step.get("run", "") for step in data["jobs"]["installed-gui"]["steps"])
    assert "smoke_install.ps1" in runs
    assert "-ExpectedVersion" in runs


def test_build_dependencies_are_pinned():
    root = WORKFLOWS.parents[1]
    text = (root / "requirements-build.txt").read_text(encoding="utf-8")
    assert "pyinstaller==" in text
    assert "pyinstaller-hooks-contrib==" in text
    assert "pillow==" in text


def test_appimagetool_download_is_pinned():
    root = WORKFLOWS.parents[1]
    text = (root / "packaging" / "linux" / "build_appimage.sh").read_text(encoding="utf-8")
    assert "APPIMAGETOOL_SHA256" in text
    assert "APPIMAGETOOL_ARCH" in text
    assert "aarch64" in text
    assert "releases/download/${APPIMAGETOOL_VERSION}" in text
    assert "releases/download/continuous" not in text
    assert "command -v appimagetool" not in text


def test_mutation_workflow_is_manual_and_scheduled():
    data = _load("mutation.yml")
    triggers = data.get("on") or data.get(True)
    assert triggers is not None
    assert "workflow_dispatch" in triggers
    assert "schedule" in triggers
    runs = "\n".join(step.get("run", "") for step in data["jobs"]["mutmut"]["steps"])
    assert "mutmut run" in runs
    assert "export-cicd-stats" in runs


def test_mutation_tool_is_pinned():
    root = WORKFLOWS.parents[1]
    text = (root / "requirements-qa.txt").read_text(encoding="utf-8")
    assert "mutmut==" in text


def test_ci_triggers_on_push_and_pr():
    data = _load("ci.yml")
    # PyYAML (YAML 1.1) parses the bare key ``on`` as boolean True.
    triggers = data.get("on") or data.get(True)
    assert triggers is not None
    assert "push" in triggers
    assert "pull_request" in triggers


def test_version_is_semi_semver():
    version = (WORKFLOWS.parents[1] / "VERSION").read_text(encoding="utf-8").strip()
    parts = version.split(".")
    assert len(parts) == 3
    assert all(p.isdigit() for p in parts)


def test_dependabot_config():
    data = yaml.safe_load((WORKFLOWS.parent / "dependabot.yml").read_text(encoding="utf-8"))
    assert data["version"] == 2
    ecosystems = {update["package-ecosystem"] for update in data["updates"]}
    assert {"github-actions", "pip"}.issubset(ecosystems)


def test_appstream_metainfo_template():
    root = WORKFLOWS.parents[1]
    template = root / "packaging" / "linux" / "eqsl-card-downloader.metainfo.xml.in"
    text = template.read_text(encoding="utf-8")
    assert "@VERSION@" in text
    assert "@DATE@" in text
    assert "io.github.fsclavo.EQSL-Card-Downloader.desktop" in text
