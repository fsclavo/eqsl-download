"""Tests for the mutation-score gate."""

from __future__ import annotations

import json

import check_mutation


def _write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_gate_passes_at_or_above_baseline(tmp_path):
    stats = _write(
        tmp_path / "stats.json",
        {"killed": 80, "survived": 15, "total": 100, "no_tests": 3, "timeout": 2},
    )
    baseline = _write(
        tmp_path / "baseline.json",
        {"killed": 80, "survived": 15, "total": 100, "no_tests": 3, "timeout": 2, "score": 80.0},
    )
    summary = tmp_path / "summary.md"
    assert (
        check_mutation.main([str(stats), "--baseline", str(baseline), "--summary", str(summary)])
        == 0
    )
    text = summary.read_text(encoding="utf-8")
    assert "80.00%" in text
    assert "OK:" in text


def test_gate_fails_when_score_drops_too_much(tmp_path):
    stats = _write(
        tmp_path / "stats.json",
        {"killed": 70, "survived": 25, "total": 100, "no_tests": 3, "timeout": 2},
    )
    baseline = _write(
        tmp_path / "baseline.json",
        {"killed": 80, "survived": 15, "total": 100, "no_tests": 3, "timeout": 2, "score": 80.0},
    )
    assert check_mutation.main([str(stats), "--baseline", str(baseline), "--max-drop", "0.5"]) == 1


def test_gate_allows_configured_tolerance(tmp_path):
    stats = _write(
        tmp_path / "stats.json",
        {"killed": 795, "survived": 200, "total": 1000, "no_tests": 0, "timeout": 5},
    )
    baseline = _write(
        tmp_path / "baseline.json",
        {"killed": 800, "survived": 195, "total": 1000, "no_tests": 0, "timeout": 5, "score": 80.0},
    )
    assert check_mutation.main([str(stats), "--baseline", str(baseline), "--max-drop", "1.0"]) == 0


def test_gate_rejects_missing_fields_and_bad_files(tmp_path):
    stats = _write(tmp_path / "stats.json", {"killed": 1, "total": 2})
    assert check_mutation.main([str(stats), "--baseline", str(tmp_path / "none.json")]) == 2

    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    try:
        check_mutation.main([str(bad)])
    except SystemExit as exc:
        assert exc.code != 0
    else:
        raise AssertionError("expected SystemExit for invalid JSON")
