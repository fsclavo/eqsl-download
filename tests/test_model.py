"""QSO model and callsign sanitisation tests."""

from __future__ import annotations

import pytest

from eqsl_core import QSO, sanitize_call


def test_sanitize_call_uppercases_and_replaces_separators():
    assert sanitize_call("lu1abc/p") == "LU1ABC_P"
    assert sanitize_call("w1\\aw") == "W1_AW"


def test_time_hhmm_short_and_long():
    assert QSO("W1AW", "20240315", "1423", "20m", "FT8").time_hhmm == "1423"
    assert QSO("W1AW", "20240315", "142300", "20m", "FT8").time_hhmm == "1423"


def test_time_hhmm_pads_short_values():
    assert QSO("W1AW", "20240315", "9", "20m", "FT8").time_hhmm == "0009"


def test_filename_format_and_sanitisation():
    qso = QSO("w1aw/1", "20240315", "1423", "20M", "FT8")
    assert qso.filename("lu1abc/p") == "LU1ABC_P-20240315_1423-W1AW_1-20m-FT8.jpg"


def test_get_mode_normalizes_jt9_submode():
    qso = QSO("W1AW", "20240315", "1423", "20m", "MFSK", "JT9")
    assert qso.get_mode() == "JT9"


def test_get_mode_passthrough_for_regular_modes():
    qso = QSO("W1AW", "20240315", "1423", "20m", "SSB")
    assert qso.get_mode() == "SSB"


@pytest.mark.parametrize(
    ("mode", "submode", "expected"),
    [
        ("JT65", "JT65A", "JT65"),
        ("jt65", "", "JT65"),
        ("", "JT65A", "JT65"),
        ("CW", "JT65", "JT65"),
        ("MFSK", "jt9-1", "JT9"),
        ("jt9", "", "JT9"),
        ("", "JT9-1", "JT9"),
        ("MFSK", "JT9", "JT9"),
        ("JT65", "JT9", "JT65"),
        ("", "PSK31", "PSK31"),
        ("FT8", "", "FT8"),
        ("", "", ""),
    ],
)
def test_get_mode_mixes_mode_and_submode(mode, submode, expected):
    qso = QSO("W1AW", "20240315", "1423", "20m", mode, submode)
    assert qso.get_mode() == expected


def test_base_name_has_no_extension():
    qso = QSO("w1aw/1", "20240315", "1423", "20M", "FT8")
    base = "LU1ABC_P-20240315_1423-W1AW_1-20m-FT8"
    assert qso.base_name("lu1abc/p") == base
    assert qso.filename("lu1abc/p") == base + ".jpg"


def test_base_name_sanitizes_backslashes_in_all_fields():
    qso = QSO("w1aw/1\\x", "20240315", "1423", "20/M", "FT8\\X")
    base = "LU1ABC_P_Q-20240315_1423-W1AW_1_X-20_m-FT8_X"
    assert qso.base_name("lu1abc/p\\q") == base
    assert qso.filename("lu1abc/p\\q") == base + ".jpg"
