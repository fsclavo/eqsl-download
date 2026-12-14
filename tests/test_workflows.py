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
    needs = jobs["release"]["needs"]
    assert {"preflight", "linux", "windows"}.issubset(needs)
    assert {"preflight", "gate"}.issubset(jobs["linux"]["needs"])
    assert {"preflight", "gate"}.issubset(jobs["windows"]["needs"])
    assert jobs["gate"]["uses"] == "./.github/workflows/ci.yml"


def test_ci_has_expected_jobs():
    data = _load("ci.yml")
    assert {"lint", "test", "gui", "package", "package-windows"}.issubset(set(data["jobs"]))


def test_ci_is_homogeneous_across_supported_platforms():
    data = _load("ci.yml")
    platforms = {"ubuntu-24.04", "windows-2022"}
    assert set(data["jobs"]["test"]["strategy"]["matrix"]["os"]) == platforms
    assert set(data["jobs"]["gui"]["strategy"]["matrix"]["os"]) == platforms
    assert data["jobs"]["test"]["strategy"]["matrix"]["python-version"] == [
        "3.12",
        "3.13",
        "3.14",
    ]
    runs = "\n".join(step.get("run", "") for step in data["jobs"]["gui"]["steps"])
    assert "--cov=eqsl_gui" in runs
    assert "--fail-under=80" in runs
    assert "tkinter.Tk()" in runs
    test_runs = "\n".join(step.get("run", "") for step in data["jobs"]["test"]["steps"])
    assert "--fail-under=93" in test_runs


def test_ci_permissions_are_read_only():
    data = _load("ci.yml")
    assert data["permissions"] == {"contents": "read"}


def test_runner_images_are_pinned():
    for workflow in WORKFLOWS.glob("*.yml"):
        text = workflow.read_text(encoding="utf-8")
        assert "ubuntu-latest" not in text, workflow.name
        assert "windows-latest" not in text, workflow.name


def test_build_tooling_is_pinned_and_no_pip_upgrade():
    root = WORKFLOWS.parents[1]
    for workflow in WORKFLOWS.glob("*.yml"):
        text = workflow.read_text(encoding="utf-8")
        assert "--upgrade pip" not in text, workflow.name
    release = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
    ci = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
    assert "innosetup --version=6.7.1" in release
    assert "innosetup --version=6.7.1" in ci
    build_bundle = (root / "packaging" / "linux" / "build_bundle.sh").read_text(encoding="utf-8")
    assert "--upgrade pip" not in build_bundle
    assert "pip check" in build_bundle


def test_runtime_dependencies_include_pinned_transitives():
    root = WORKFLOWS.parents[1]
    text = (root / "requirements.txt").read_text(encoding="utf-8")
    for name in ("requests", "certifi", "charset-normalizer", "idna", "urllib3", "pillow"):
        assert f"{name}==" in text
    dev = (root / "requirements-dev.txt").read_text(encoding="utf-8")
    for name in ("coverage", "iniconfig", "packaging", "pluggy", "pygments", "sortedcontainers"):
        assert f"{name}==" in dev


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
    assert "desktop-file-validate" in runs
    assert "apt-get install -y --no-install-recommends ./Releases/*.deb" in runs
    assert "xvfb-run" in runs


def test_deb_declares_fontconfig_for_tk():
    root = WORKFLOWS.parents[1]
    text = (root / "packaging" / "linux" / "build_deb.sh").read_text(encoding="utf-8")
    depends = next(line for line in text.splitlines() if line.startswith("Depends:"))
    assert "fontconfig-config" in depends
    assert "xdg-utils" in depends


def test_release_gate_runs_gui_smoke_test():
    release = _load("release.yml")
    assert release["jobs"]["gate"]["uses"] == "./.github/workflows/ci.yml"
    data = _load("ci.yml")
    runs = "\n".join(step.get("run", "") for step in data["jobs"]["gui"]["steps"])
    assert "tests/test_gui_smoke.py" in runs
    assert "xvfb-run" in runs


def test_release_validates_tag_and_version():
    data = _load("release.yml")
    runs = "\n".join(step.get("run", "") for step in data["jobs"]["preflight"]["steps"])
    assert "VERSION" in runs
    assert "GITHUB_REF_NAME" in runs
    assert "does not match VERSION" in runs
    assert data["jobs"]["preflight"]["outputs"]["version"]


def test_release_permissions_are_minimal():
    data = _load("release.yml")
    assert data["permissions"] == {"contents": "read"}
    assert data["jobs"]["release"]["permissions"] == {
        "contents": "write",
        "id-token": "write",
        "attestations": "write",
    }


def test_release_smoke_tests_windows_installer():
    data = _load("release.yml")
    runs = "\n".join(step.get("run", "") for step in data["jobs"]["windows"]["steps"])
    assert "smoke_install.ps1" in runs
    assert "-ExpectedVersion" in runs


def test_ci_smoke_tests_windows_installer():
    data = _load("ci.yml")
    runs = "\n".join(step.get("run", "") for step in data["jobs"]["package-windows"]["steps"])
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
    assert "|| true" not in runs
    assert "test -s mutation-artifacts/mutmut-cicd-stats.json" in runs
    assert "check_mutation.py" in runs
    assert "mutation-baseline.json" in runs
    assert "$GITHUB_STEP_SUMMARY" in runs


def test_mutation_selection_includes_runner_tests():
    import tomllib

    root = WORKFLOWS.parents[1]
    data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    selected = set(data["tool"]["mutmut"]["pytest_add_cli_args_test_selection"])
    assert "tests/test_download_runner.py" in selected
    assert "tests/test_helpers.py" in selected
    assert "tests/test_fault_injection.py" in selected
    assert "tests/test_hardening.py" in selected
    assert "eqsl_gui" in data["tool"]["coverage"]["run"]["source"]
    assert "eqsl_download.py" in data["tool"]["mutmut"]["also_copy"]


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


def test_all_github_actions_are_pinned_to_commit_shas():
    import re

    uses_pattern = re.compile(r"^[^@]+@[0-9a-f]{40}$")
    for workflow in WORKFLOWS.glob("*.yml"):
        data = _load(workflow.name)

        def walk(value, workflow_name):
            if isinstance(value, dict):
                for key, item in value.items():
                    if key == "uses" and isinstance(item, str):
                        if not item.startswith("./"):
                            assert uses_pattern.match(item), f"{workflow_name}: {item}"
                    else:
                        walk(item, workflow_name)
            elif isinstance(value, list):
                for item in value:
                    walk(item, workflow_name)

        walk(data, workflow.name)


def test_release_generates_sbom_and_attests_provenance():
    data = _load("release.yml")
    linux_runs = "\n".join(step.get("run", "") for step in data["jobs"]["linux"]["steps"])
    windows_runs = "\n".join(step.get("run", "") for step in data["jobs"]["windows"]["steps"])
    assert "make_sbom.py" in linux_runs
    assert "make_sbom.py" in windows_runs
    release_steps = data["jobs"]["release"]["steps"]
    uses = [step.get("uses", "") for step in release_steps]
    assert any(u.startswith("actions/attest-build-provenance@") for u in uses)
    perms = data["jobs"]["release"]["permissions"]
    assert perms["id-token"] == "write"
    assert perms["attestations"] == "write"


def test_requirement_files_are_pinned():
    root = WORKFLOWS.parents[1]
    for name in (
        "requirements.txt",
        "requirements-dev.txt",
        "requirements-qa.txt",
        "requirements-build.txt",
    ):
        for line in (root / name).read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or stripped.startswith("-r "):
                continue
            assert "==" in stripped, f"{name}: unpinned requirement {stripped}"


def test_mutation_baseline_is_versioned_and_consistent():
    root = WORKFLOWS.parents[1]
    import json

    baseline = json.loads((root / "mutation-baseline.json").read_text(encoding="utf-8"))
    for field in ("total", "killed", "survived", "no_tests", "timeout", "score"):
        assert field in baseline
    assert baseline["total"] > 0
    assert 0 <= baseline["score"] <= 100
    assert abs(baseline["score"] - 100 * baseline["killed"] / baseline["total"]) < 0.01


def test_build_lock_is_hashed_and_used_for_release_builds():
    root = WORKFLOWS.parents[1]
    lock = root / "requirements-build.lock"
    text = lock.read_text(encoding="utf-8")
    assert "--hash=sha256:" in text
    assert "--require-hashes" in (root / "packaging" / "linux" / "build_bundle.sh").read_text(
        encoding="utf-8"
    )
    for workflow in WORKFLOWS.glob("*.yml"):
        for line in workflow.read_text(encoding="utf-8").splitlines():
            if "pip install" in line and "requirements-build" in line:
                assert "--require-hashes" in line, workflow.name
                assert "requirements-build.lock" in line, workflow.name
