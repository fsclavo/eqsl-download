"""Deduplication / filename collision tests (H1)."""

from __future__ import annotations

from eqsl_core import QSO, build_by_name, dedupe_qsos


def test_build_by_name_without_collisions():
    qsos = [
        QSO("W1AW", "20240315", "1423", "20m", "FT8"),
        QSO("K1ZZ", "20240315", "1423", "40m", "CW"),
    ]
    by_name, collisions = build_by_name(qsos, "LU1ABC")
    assert len(by_name) == 2
    assert collisions == []


def test_build_by_name_detects_same_minute_collision():
    # Different seconds, same HHMM -> same target filename.
    q1 = QSO("W1AW", "20240315", "1423", "20m", "FT8")
    q2 = QSO("W1AW", "20240315", "142359", "20m", "FT8")
    by_name, collisions = build_by_name([q1, q2], "LU1ABC")

    expected = "LU1ABC-20240315_1423-W1AW-20m-FT8"
    assert expected in by_name
    assert collisions == [expected]
    # Last record wins (documented legacy behaviour).
    assert by_name[expected].time_on == "142359"


def test_build_by_name_empty():
    assert build_by_name([], "LU1ABC") == ({}, [])


def test_exact_duplicate_adif_rows_are_deduplicated():
    q1 = QSO("W1AW", "20240315", "1423", "20m", "FT8")
    q2 = QSO("w1aw", "20240315", "142300", "20M", "ft8")
    unique, duplicates = dedupe_qsos([q1, q2, q1])
    assert duplicates == 2
    assert unique == [q1]

    by_name, collisions = build_by_name([q1, q2], "LU1ABC")
    assert collisions == []
    assert by_name[q1.base_name("LU1ABC")] == q1


def test_same_minute_different_seconds_is_a_real_collision():
    q1 = QSO("W1AW", "20240315", "1423", "20m", "FT8")
    q2 = QSO("W1AW", "20240315", "142359", "20m", "FT8")
    by_name, collisions = build_by_name([q1, q2], "LU1ABC")
    assert len(by_name) == 1
    assert collisions == [q1.base_name("LU1ABC")]
    assert len(collisions) == 1


def test_same_minute_different_submode_is_a_real_collision():
    q1 = QSO("W1AW", "20240315", "1423", "20m", "JT65", "JT65A")
    q2 = QSO("W1AW", "20240315", "1423", "20m", "JT65", "JT65B")
    _by_name, collisions = build_by_name([q1, q2], "LU1ABC")
    assert collisions == [q1.base_name("LU1ABC")]


def test_collision_list_is_unique_per_base_name():
    records = [
        QSO("W1AW", "20240315", "1423", "20m", "FT8"),
        QSO("W1AW", "20240315", "142310", "20m", "FT8"),
        QSO("W1AW", "20240315", "142320", "20m", "FT8"),
        QSO("W1AW", "20240315", "142330", "20m", "FT8"),
    ]
    _by_name, collisions = build_by_name(records, "LU1ABC")
    assert collisions == ["LU1ABC-20240315_1423-W1AW-20m-FT8"]
