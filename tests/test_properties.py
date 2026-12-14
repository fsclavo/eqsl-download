"""Property-based tests for the pure core logic (Hypothesis)."""

from __future__ import annotations

from hypothesis import HealthCheck, given, settings, strategies as st

from eqsl_core import (
    QSO,
    _is_valid_image_bytes,
    _is_valid_jpeg_bytes,
    _is_valid_png_bytes,
    detect_image_kind,
    parse_adif,
    sanitize_call,
)

CALL = st.from_regex(r"[A-Z0-9/]{1,12}", fullmatch=True)
DATE = st.from_regex(r"[0-9]{8}", fullmatch=True)
TIME = st.from_regex(r"[0-9]{4,6}", fullmatch=True)
BAND = st.from_regex(r"[0-9]{1,3}[mM]", fullmatch=True)
MODE = st.from_regex(r"[A-Z0-9]{1,8}", fullmatch=True)
IMAGE_KINDS = {"empty", "jpeg", "png", "gif", "webp", "html", "unknown"}


@settings(max_examples=50, deadline=None)
@given(text=st.text(max_size=500))
def test_parse_adif_never_raises_on_arbitrary_text(text):
    records = parse_adif(text)
    assert isinstance(records, list)
    assert all(isinstance(qso, QSO) for qso in records)


@settings(max_examples=100, deadline=None)
@given(call=CALL, qso_date=DATE, time_on=TIME, band=BAND, mode=MODE)
def test_parse_adif_round_trips_complete_records(call, qso_date, time_on, band, mode):
    adif = (
        "<EOH>\n"
        f"<CALL:{len(call)}>{call} "
        f"<QSO_DATE:{len(qso_date)}>{qso_date} "
        f"<TIME_ON:{len(time_on)}>{time_on} "
        f"<BAND:{len(band)}>{band} "
        f"<MODE:{len(mode)}>{mode} "
        "<EOR>\n"
    )

    records = parse_adif(adif)

    assert len(records) == 1
    qso = records[0]
    assert (qso.call, qso.qso_date, qso.time_on, qso.band, qso.mode) == (
        call,
        qso_date,
        time_on,
        band,
        mode,
    )


@settings(max_examples=100, deadline=None)
@given(call=st.text(max_size=50))
def test_sanitize_call_removes_path_separators(call):
    sanitized = sanitize_call(call)
    assert sanitized == sanitized.upper()
    assert sanitized == sanitize_call(sanitized)
    assert not any(ch in sanitized for ch in '/\\<>:"|?*')
    assert not any(ord(ch) < 32 or ord(ch) == 127 for ch in sanitized)


@settings(max_examples=100, deadline=None)
@given(
    call=st.text(max_size=20),
    mycall=st.text(max_size=20),
    band=st.text(max_size=20),
    mode=st.text(max_size=20),
)
def test_qso_filenames_are_path_safe_and_deterministic(call, mycall, band, mode):
    qso = QSO(call, "20240101", "1200", band, mode)

    name = qso.base_name(mycall)
    filename = qso.filename(mycall)

    assert name == qso.base_name(mycall)
    assert not any(ch in name for ch in '/\\<>:"|?*')
    assert not any(ord(ch) < 32 or ord(ch) == 127 for ch in name)
    assert not any(ch in filename for ch in '/\\<>:"|?*')
    assert filename == name + ".jpg"


@settings(max_examples=100, deadline=None)
@given(time_on=st.text(max_size=20))
def test_time_hhmm_always_has_four_characters(time_on):
    qso = QSO("W1AW", "20240101", time_on, "20m", "FT8")
    assert len(qso.time_hhmm) == 4


@settings(max_examples=100, deadline=None)
@given(data=st.binary(max_size=2000))
def test_image_detection_and_validation_never_raise(data):
    kind = detect_image_kind(data)
    valid = _is_valid_image_bytes(data)
    assert kind in IMAGE_KINDS
    assert isinstance(valid, bool)
    if valid:
        assert kind in {"jpeg", "png"}
    assert isinstance(_is_valid_jpeg_bytes(data), bool)
    assert isinstance(_is_valid_png_bytes(data), bool)


@settings(
    max_examples=100,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(trailing=st.binary(max_size=64))
def test_valid_images_allow_arbitrary_trailing_padding(jpeg_bytes, png_bytes, trailing):
    # The fixtures are deterministic and read-only, so reusing them across
    # generated inputs is intentional.
    assert _is_valid_jpeg_bytes(jpeg_bytes + trailing)
    assert _is_valid_png_bytes(png_bytes + trailing)
