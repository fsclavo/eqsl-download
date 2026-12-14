"""Regression tests for security, validation, pacing and filesystem hardening."""

from __future__ import annotations

import io
import struct
import zlib
from datetime import date
from pathlib import Path

import pytest
import requests

import eqsl_core
from eqsl_core import (
    DOWNLOAD_INBOX,
    GET_EQSL,
    EQSLAuthError,
    EQSLError,
    EQSLNoQSOError,
    DownloadOptions,
    QSO,
    _download_cards,
    _is_valid_image_bytes,
    _is_valid_png_bytes,
    _sleep_with_cancel,
    archive_other_variants,
    download_card,
    fetch_inbox_adif,
    list_local_images,
    make_session,
    normalize_extensions,
    parse_adif,
)

ADIF_URL = "https://www.eqsl.cc/qslcard/download.cfm?file=123.adi"
IMG_URL = "https://www.eqsl.cc/qslcard/CFFileServlet/_cf_image/abc.png"
ADIF_BODY = (
    "<EOH>\n<CALL:5>W1AW <QSO_DATE:8>20240315 <TIME_ON:4>1200 <BAND:3>20m <MODE:3>FT8 <EOR>\n"
)
QSO_UNDER_TEST = QSO("W1AW", "20240315", "1423", "20m", "FT8")


def _png_chunk(ctype: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + ctype
        + data
        + struct.pack(">I", zlib.crc32(ctype + data) & 0xFFFFFFFF)
    )


class FailingSession:
    def __init__(self, error: Exception):
        self.error = error
        self.calls = 0

    def get(self, *args, **kwargs):
        self.calls += 1
        raise self.error


def test_fetch_network_error_redacts_password_in_message_and_url():
    secret_url = (
        "https://www.eqsl.cc/qslcard/DownloadInBox.cfm"
        "?UserName=LU1ABC&Password=SUPERSECRET&QTHNickname=Home"
    )
    error = requests.ConnectionError(f"connection failed for {secret_url}")
    error.request = requests.Request("GET", secret_url).prepare()

    with pytest.raises(requests.ConnectionError) as excinfo:
        fetch_inbox_adif(
            FailingSession(error),
            "LU1ABC",
            "SUPERSECRET",
            "Home",
            date(2024, 1, 1),
            date(2024, 12, 31),
        )

    exc = excinfo.value
    assert "SUPERSECRET" not in str(exc)
    assert "Password=***" in str(exc)
    assert "SUPERSECRET" not in exc.request.url
    assert "Password=***" in exc.request.url


def test_download_network_error_redacts_password():
    secret_url = "https://www.eqsl.cc/qslcard/GeteQSL.cfm?Username=LU1ABC&Password=SUPERSECRET"
    error = requests.ConnectTimeout(f"timeout on {secret_url}")

    with pytest.raises(requests.ConnectTimeout) as excinfo:
        download_card(
            FailingSession(error), "LU1ABC", "SUPERSECRET", QSO_UNDER_TEST, Path("/tmp"), "x"
        )

    assert "SUPERSECRET" not in str(excinfo.value)
    assert "Password=***" in str(excinfo.value)


def test_http_error_redacts_response_and_request_urls(requests_mock):
    requests_mock.get(DOWNLOAD_INBOX, status_code=500)
    with pytest.raises(requests.HTTPError) as excinfo:
        fetch_inbox_adif(
            make_session(), "LU1ABC", "SUPERSECRET", "", date(2024, 1, 1), date(2024, 12, 31)
        )
    exc = excinfo.value
    assert "SUPERSECRET" not in str(exc)
    assert "SUPERSECRET" not in exc.response.url
    assert "SUPERSECRET" not in exc.request.url


def test_fetch_rejects_html_on_second_download(requests_mock):
    requests_mock.get(
        DOWNLOAD_INBOX,
        text=f'<a href="{ADIF_URL}">Your ADIF log file has been built</a>',
    )
    requests_mock.get(ADIF_URL, text="<html><body>Invalid UserName or Password</body></html>")
    with pytest.raises(EQSLAuthError):
        fetch_inbox_adif(make_session(), "u", "p", "", date(2024, 1, 1), date(2024, 12, 31))


def test_fetch_rejects_generic_html_on_second_download(requests_mock):
    requests_mock.get(
        DOWNLOAD_INBOX,
        text=f'<a href="{ADIF_URL}">Your ADIF log file has been built</a>',
    )
    requests_mock.get(ADIF_URL, text="<html><body>Unexpected maintenance page</body></html>")
    with pytest.raises(EQSLError, match="HTML"):
        fetch_inbox_adif(make_session(), "u", "p", "", date(2024, 1, 1), date(2024, 12, 31))


def test_fetch_rejects_empty_and_non_adif_second_download(requests_mock):
    requests_mock.get(
        DOWNLOAD_INBOX,
        text=f'<a href="{ADIF_URL}">Your ADIF log file has been built</a>',
    )
    requests_mock.get(ADIF_URL, text="")
    with pytest.raises(EQSLError, match="empty"):
        fetch_inbox_adif(make_session(), "u", "p", "", date(2024, 1, 1), date(2024, 12, 31))


def test_fetch_rejects_plain_text_second_download(requests_mock):
    requests_mock.get(
        DOWNLOAD_INBOX,
        text=f'<a href="{ADIF_URL}">Your ADIF log file has been built</a>',
    )
    requests_mock.get(ADIF_URL, text="just some text, not an ADIF file")
    with pytest.raises(EQSLError, match="ADIF"):
        fetch_inbox_adif(make_session(), "u", "p", "", date(2024, 1, 1), date(2024, 12, 31))


def test_fetch_accepts_legit_empty_adif(requests_mock):
    requests_mock.get(
        DOWNLOAD_INBOX,
        text=f'<a href="{ADIF_URL}">Your ADIF log file has been built</a>',
    )
    requests_mock.get(ADIF_URL, text="eQSL.cc downloaded file\n<EOH>\n")
    out = fetch_inbox_adif(make_session(), "u", "p", "", date(2024, 1, 1), date(2024, 12, 31))
    assert out.startswith("eQSL.cc")
    assert parse_adif(out) == []


def test_fetch_second_download_no_qso_html(requests_mock):
    requests_mock.get(
        DOWNLOAD_INBOX,
        text=f'<a href="{ADIF_URL}">Your ADIF log file has been built</a>',
    )
    requests_mock.get(ADIF_URL, text="<html><body>No QSOs found for that range</body></html>")
    with pytest.raises(EQSLNoQSOError):
        fetch_inbox_adif(make_session(), "u", "p", "", date(2024, 1, 1), date(2024, 12, 31))


def test_full_image_validation_rejects_synthetic_png(png_bytes):
    synthetic = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", b"\x00" * 13)
        + _png_chunk(b"IDAT", b"payload")
        + _png_chunk(b"IEND", b"")
    )
    assert _is_valid_png_bytes(synthetic) is True
    assert _is_valid_image_bytes(synthetic) is False
    assert _is_valid_image_bytes(b"garbage") is False
    assert _is_valid_image_bytes(png_bytes) is True


def test_full_image_validation_rejects_corrupt_real_png(png_bytes, monkeypatch):
    data = bytearray(png_bytes)
    data[50] ^= 0xFF
    assert _is_valid_image_bytes(bytes(data)) is False
    monkeypatch.setattr(eqsl_core, "MAX_IMAGE_PIXELS", 10)
    assert _is_valid_image_bytes(png_bytes) is False


def test_download_card_cancel_before_request(requests_mock, tmp_path):
    ok, message = download_card(
        make_session(),
        "u",
        "p",
        QSO_UNDER_TEST,
        tmp_path,
        "card",
        should_cancel=lambda: True,
    )
    assert (ok, message) == (False, "Cancelled")
    assert requests_mock.call_count == 0


def test_download_card_throttle_waits_and_cancels(requests_mock, tmp_path, png_bytes, monkeypatch):
    waits = []

    checks = iter([False, True])

    def fake_sleep(seconds, should_cancel):
        waits.append(seconds)
        return not (should_cancel and should_cancel())

    monkeypatch.setattr(eqsl_core, "_sleep_with_cancel", fake_sleep)
    requests_mock.get(GET_EQSL, text="<html>Throttling invoked</html>")
    ok, message = download_card(
        make_session(),
        "u",
        "p",
        QSO_UNDER_TEST,
        tmp_path,
        "card",
        should_cancel=lambda: next(checks),
    )
    assert (ok, message) == (False, "Cancelled")
    assert waits == [eqsl_core.THROTTLE_WAIT_SEC]


def test_download_card_throttle_waits_then_downloads(
    requests_mock, tmp_path, png_bytes, monkeypatch
):
    waits = []
    monkeypatch.setattr(
        eqsl_core, "_sleep_with_cancel", lambda seconds, cancel: waits.append(seconds) or True
    )
    requests_mock.get(
        GET_EQSL,
        [
            {"text": "<html>Throttling invoked</html>"},
            {"text": f'<html><img src="{IMG_URL}"></html>'},
        ],
    )
    requests_mock.get(IMG_URL, content=png_bytes)
    ok, _ = download_card(
        make_session(), "u", "p", QSO_UNDER_TEST, tmp_path, "card", throttle_wait=7.5
    )
    assert ok is True
    assert waits == [7.5]


def test_download_cards_paces_between_cards(monkeypatch, tmp_path):
    items = [
        ("a", QSO("W1AW", "20240315", "1423", "20m", "FT8")),
        ("b", QSO("K1ZZ", "20240315", "1424", "20m", "FT8")),
    ]
    monkeypatch.setattr(eqsl_core, "_download_one", lambda *a, **k: (True, "ok"))
    sleeps = []
    monkeypatch.setattr(
        eqsl_core, "_sleep_with_cancel", lambda seconds, cancel: sleeps.append(seconds) or True
    )
    options = DownloadOptions(delay=11, retries=2, workers=1)
    downloaded, failed, attempted = _download_cards(
        make_session(), "u", "p", items, tmp_path, options
    )
    assert (downloaded, failed, attempted) == (2, [], 2)
    assert sleeps == [11]


def test_sleep_with_cancel_positive_cancel_and_finish(monkeypatch):
    now = [0.0]
    sleeps = []
    monkeypatch.setattr(eqsl_core.time, "monotonic", lambda: now[0])

    def fake_sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    monkeypatch.setattr(eqsl_core.time, "sleep", fake_sleep)
    assert _sleep_with_cancel(0.5, None) is True
    assert sleeps == pytest.approx([0.2, 0.2, 0.1])
    sleeps.clear()
    now[0] = 0.0
    calls = iter([False, True])
    assert _sleep_with_cancel(0.5, lambda: next(calls)) is False
    assert len(sleeps) == 1


def test_download_options_reject_non_finite_delay():
    with pytest.raises(ValueError):
        DownloadOptions(delay=float("nan"))
    with pytest.raises(ValueError):
        DownloadOptions(delay=float("inf"))


def test_parse_adif_rejects_empty_required_fields_and_truncates_real():
    empty = "<CALL:0><QSO_DATE:0><TIME_ON:0><BAND:0><MODE:0><EOR>"
    assert parse_adif(empty) == []
    truncated = "<CALL:4>W1AW<QSO_DATE:8>20240101<TIME_ON:4>1200<BAND:3>20m<MODE:3>FT8X<EOR>"
    assert parse_adif(truncated)[0].mode == "FT8"


def test_filename_sanitization_and_callsign_with_dash(tmp_path, jpeg_bytes, png_bytes):
    qso = QSO("W1AW", "20240315", "1423", "20m", "FT8")
    name = qso.base_name("LU1-ABC")
    path = tmp_path / (name + ".jpg")
    path.write_bytes(jpeg_bytes)
    assert path.name in [
        p.name for p in list_local_images(tmp_path, date(2024, 1, 1), date(2024, 12, 31))
    ]

    unsafe = QSO("A\nB", "20240315", "1423", "20m", "FT:8")
    base = unsafe.base_name("LU1\x00ABC")
    assert "\x00" not in base and "\n" not in base and ":" not in base


def test_download_card_sanitizes_output_base_name(requests_mock, tmp_path, png_bytes):
    requests_mock.get(GET_EQSL, text=f'<html><img src="{IMG_URL}"></html>')
    requests_mock.get(IMG_URL, content=png_bytes)
    outside = tmp_path.parent / "evil.png"
    ok, _ = download_card(make_session(), "u", "p", QSO_UNDER_TEST, tmp_path, "../evil<bad>")
    assert ok is True
    assert not outside.exists()
    files = list(tmp_path.iterdir())
    assert len(files) == 1 and files[0].suffix == ".png"


def test_uppercase_extension_is_listed_classified_and_normalized(tmp_path, jpeg_bytes):
    qso = QSO("W1AW", "20240315", "1423", "20m", "FT8")
    path = tmp_path / (qso.base_name("LU1ABC") + ".JPG")
    path.write_bytes(jpeg_bytes)
    assert list_local_images(tmp_path) == [path]
    status, base, _qso = eqsl_core.classify_local_file(path.name, qso, tmp_path)
    assert status == "ok"
    assert base == qso.base_name("LU1ABC")
    stats = normalize_extensions(tmp_path)
    assert stats["ok"] == 1


def test_normalize_honours_cancel_and_backup_is_not_overwritten(tmp_path, png_bytes):
    base = "LU1-20240315_1423-W1AW-20m-FT8"
    (tmp_path / (base + ".jpg")).write_bytes(png_bytes)
    stats = normalize_extensions(tmp_path, should_cancel=lambda: True)
    assert stats["checked"] == 0 and stats["renamed"] == 0

    keep = tmp_path / "card.png"
    keep.write_bytes(png_bytes)
    old = tmp_path / "card.jpg"
    old.write_bytes(b"first")
    assert archive_other_variants(tmp_path, "card", keep) == [old]
    old.write_bytes(b"second")
    archive_other_variants(tmp_path, "card", keep)
    old.write_bytes(b"third")
    archive_other_variants(tmp_path, "card", keep)
    assert (tmp_path / "card.jpg.bak").read_bytes() == b"first"
    assert (tmp_path / "card.jpg.bak.1").read_bytes() == b"second"
    assert (tmp_path / "card.jpg.bak.2").read_bytes() == b"third"


def test_full_image_validation_accepts_mpo_jpeg_variant():
    from PIL import Image

    frames = [Image.new("RGB", (64, 48), color=(i * 60, 20, 40)) for i in range(2)]
    buf = io.BytesIO()
    frames[0].save(buf, format="MPO", save_all=True, append_images=frames[1:])
    data = buf.getvalue()
    assert eqsl_core.detect_image_kind(data) == "jpeg"
    assert eqsl_core._is_valid_jpeg_bytes(data) is True
    assert eqsl_core._is_valid_image_bytes(data) is True


def test_sleep_with_cancel_zero_seconds_honours_cancel():
    assert _sleep_with_cancel(0.0, lambda: False) is True
    assert _sleep_with_cancel(0.0, lambda: True) is False


def test_download_card_cancelled_during_no_image_wait(requests_mock, tmp_path, monkeypatch):
    monkeypatch.setattr(eqsl_core, "_sleep_with_cancel", lambda seconds, cancel: False)
    requests_mock.get(GET_EQSL, text="<html>no image</html>")
    ok, message = download_card(
        make_session(), "u", "p", QSO_UNDER_TEST, tmp_path, "card", throttle_wait=1
    )
    assert (ok, message) == (False, "Cancelled")


def test_download_card_default_max_attempts_is_two(requests_mock, tmp_path, monkeypatch):
    monkeypatch.setattr(eqsl_core, "_sleep_with_cancel", lambda seconds, cancel: True)
    requests_mock.get(GET_EQSL, text="<html>no image</html>")
    ok, _ = download_card(make_session(), "u", "p", QSO_UNDER_TEST, tmp_path, "card")
    assert ok is False
    assert requests_mock.call_count == 2


def test_download_card_error_message_extracts_error_text(requests_mock, tmp_path):
    requests_mock.get(GET_EQSL, text="<html>Error: Invalid login details</html>")
    ok, message = download_card(
        make_session(), "u", "p", QSO_UNDER_TEST, tmp_path, "card", max_attempts=1
    )
    assert ok is False
    assert "Invalid login details" in message


def test_download_card_empty_base_name_falls_back(requests_mock, tmp_path, png_bytes):
    requests_mock.get(GET_EQSL, text=f'<html><img src="{IMG_URL}"></html>')
    requests_mock.get(IMG_URL, content=png_bytes)
    ok, _ = download_card(make_session(), "u", "p", QSO_UNDER_TEST, tmp_path, "")
    assert ok is True
    assert (tmp_path / "card.png").exists()


def test_sanitize_name_part_strips_trailing_dots_and_spaces():
    assert eqsl_core._sanitize_name_part("  name. . ") == "name"
    assert eqsl_core.sanitize_call("  lu1abc. ") == "LU1ABC"


def test_full_validation_rejects_structurally_valid_but_undecodable_jpeg():
    synthetic_jpeg = b"\xff\xd8\xff\xda\x00\x02\x00\x11\xff\x00\x22\xff\xd9"
    assert eqsl_core._is_valid_jpeg_bytes(synthetic_jpeg) is True
    assert _is_valid_image_bytes(synthetic_jpeg) is False


def test_full_validation_pixel_limit_boundary_and_one_pixel_image(monkeypatch):
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (1, 1), color=(1, 2, 3)).save(buf, format="PNG")
    tiny_png = buf.getvalue()
    monkeypatch.setattr(eqsl_core, "MAX_IMAGE_PIXELS", 1)
    assert _is_valid_image_bytes(tiny_png) is True
    monkeypatch.setattr(eqsl_core, "MAX_IMAGE_PIXELS", 0)
    assert _is_valid_image_bytes(tiny_png) is False


def test_validate_adif_rejects_whitespace_and_visible_empty_html(requests_mock):
    requests_mock.get(
        DOWNLOAD_INBOX,
        text=f'<a href="{ADIF_URL}">Your ADIF log file has been built</a>',
    )
    requests_mock.get(ADIF_URL, text="   \n")
    with pytest.raises(EQSLError, match="empty"):
        fetch_inbox_adif(make_session(), "u", "p", "", date(2024, 1, 1), date(2024, 12, 31))


def test_validate_adif_html_without_visible_text(requests_mock):
    requests_mock.get(
        DOWNLOAD_INBOX,
        text=f'<a href="{ADIF_URL}">Your ADIF log file has been built</a>',
    )
    requests_mock.get(ADIF_URL, text="<html><body><script>x</script></body></html>")
    with pytest.raises(EQSLError, match="empty response"):
        fetch_inbox_adif(make_session(), "u", "pw", "", date(2024, 1, 1), date(2024, 12, 31))


def test_validate_adif_html_uppercase_is_detected(requests_mock):
    requests_mock.get(
        DOWNLOAD_INBOX,
        text=f'<a href="{ADIF_URL}">Your ADIF log file has been built</a>',
    )
    requests_mock.get(ADIF_URL, text="<HTML><BODY>Maintenance</BODY></HTML>")
    with pytest.raises(EQSLError, match="HTML"):
        fetch_inbox_adif(make_session(), "u", "p", "", date(2024, 1, 1), date(2024, 12, 31))


@pytest.mark.parametrize("text", ["<html>username field only</html>", "<html>password only</html>"])
def test_validate_adif_html_requires_both_username_and_password(requests_mock, text):
    requests_mock.get(
        DOWNLOAD_INBOX,
        text=f'<a href="{ADIF_URL}">Your ADIF log file has been built</a>',
    )
    requests_mock.get(ADIF_URL, text=text)
    with pytest.raises(EQSLError) as excinfo:
        fetch_inbox_adif(make_session(), "u", "p", "", date(2024, 1, 1), date(2024, 12, 31))
    assert not isinstance(excinfo.value, EQSLAuthError)


def test_fetch_official_auth_phrase_on_second_download(requests_mock):
    requests_mock.get(
        DOWNLOAD_INBOX,
        text=f'<a href="{ADIF_URL}">Your ADIF log file has been built</a>',
    )
    requests_mock.get(ADIF_URL, text="Error: No match on eQSL_User/eQSL_Pswd")
    with pytest.raises(EQSLAuthError):
        fetch_inbox_adif(make_session(), "u", "p", "", date(2024, 1, 1), date(2024, 12, 31))


def test_make_session_retry_flags():
    retry = make_session().get_adapter("https://example.com").max_retries
    assert retry.respect_retry_after_header is True
    assert retry.raise_on_status is False


def test_download_options_boundary_values_accepted():
    assert DownloadOptions(retries=1, delay=0, workers=1).retries == 1


def test_download_card_throttle_phrase_is_case_insensitive(
    requests_mock, tmp_path, png_bytes, monkeypatch
):
    monkeypatch.setattr(eqsl_core, "_sleep_with_cancel", lambda seconds, cancel: True)
    requests_mock.get(
        GET_EQSL,
        [
            {"text": "<html>THROTTLING INVOKED</html>"},
            {"text": f'<html><img src="{IMG_URL}"></html>'},
        ],
    )
    requests_mock.get(IMG_URL, content=png_bytes)
    ok, msg = download_card(make_session(), "u", "p", QSO_UNDER_TEST, tmp_path, "card")
    assert ok is True and msg == "ok"


def test_download_card_error_phrase_is_case_insensitive(requests_mock, tmp_path):
    requests_mock.get(GET_EQSL, text="<html>ERROR: Invalid login details</html>")
    ok, message = download_card(
        make_session(), "u", "p", QSO_UNDER_TEST, tmp_path, "card", max_attempts=1
    )
    assert ok is False
    assert "Invalid login details" in message


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        ("https://www.eqsl.cc/qslcard/DownloadInBox.cfm", True),
        ("http://eqsl.cc/path", True),
        ("https://sub.eqsl.cc/path", True),
        ("https://evil.example/path", False),
        ("https://www.eqsl.cc.evil.example/path", False),
        ("ftp://www.eqsl.cc/path", False),
        ("https://eqsl.cc@evil.example/path", False),
    ],
)
def test_eqsl_url_allowlist(url, allowed):
    assert eqsl_core._is_allowed_eqsl_url(url) is allowed
