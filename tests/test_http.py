"""HTTP layer tests using mocked responses (no real network)."""

from __future__ import annotations

import re
from datetime import date

import pytest
import requests

import eqsl_core
from eqsl_core import (
    DOWNLOAD_INBOX,
    GET_EQSL,
    EQSLAuthError,
    EQSLError,
    EQSLNoQSOError,
    QSO,
    download_card,
    extract_image_url,
    fetch_inbox_adif,
    make_session,
)

ADIF_URL = "https://www.eqsl.cc/qslcard/download.cfm?file=123.adi"
IMG_URL = "https://www.eqsl.cc/qslcard/CFFileServlet/_cf_image/abc.png"
ADIF_BODY = "<EOH>\n<CALL:5>W1AW <QSO_DATE:8>20240315 <EOR>\n"


def test_make_session_sets_user_agent():
    session = make_session()
    assert "fer-eqsl-downloader" in session.headers["User-Agent"]


def test_fetch_inbox_adif_success(requests_mock):
    requests_mock.get(
        DOWNLOAD_INBOX,
        text=f'<html><a href="{ADIF_URL}">Your ADIF log file has been built</a></html>',
    )
    requests_mock.get(ADIF_URL, text=ADIF_BODY)

    out = fetch_inbox_adif(make_session(), "user", "pass", "", date(2024, 1, 1), date(2024, 12, 31))
    assert "W1AW" in out


def test_fetch_inbox_adif_missing_success_phrase(requests_mock):
    requests_mock.get(DOWNLOAD_INBOX, text="<html>Wrong password</html>")
    with pytest.raises(EQSLError):
        fetch_inbox_adif(make_session(), "user", "bad", "", date(2024, 1, 1), date(2024, 12, 31))


def test_fetch_inbox_adif_missing_link(requests_mock):
    requests_mock.get(DOWNLOAD_INBOX, text="Your ADIF log file has been built")
    with pytest.raises(EQSLError):
        fetch_inbox_adif(make_session(), "user", "pass", "", date(2024, 1, 1), date(2024, 12, 31))


def test_fetch_inbox_adif_bad_credentials_is_friendly(requests_mock):
    requests_mock.get(
        DOWNLOAD_INBOX,
        text="<html><body><h2>Invalid UserName or Password</h2></body></html>",
    )
    with pytest.raises(EQSLAuthError) as excinfo:
        fetch_inbox_adif(make_session(), "user", "wrong", "", date(2024, 1, 1), date(2024, 12, 31))
    message = str(excinfo.value)
    assert "Login failed" in message
    assert "<" not in message


def test_fetch_inbox_adif_recognises_official_auth_error(requests_mock):
    requests_mock.get(
        DOWNLOAD_INBOX,
        text="<html><body>Error: No match on eQSL_User/eQSL_Pswd</body></html>",
    )
    with pytest.raises(EQSLAuthError):
        fetch_inbox_adif(make_session(), "user", "wrong", "", date(2024, 1, 1), date(2024, 12, 31))


def test_fetch_inbox_adif_sorry_no_qsos_is_not_an_auth_error(requests_mock):
    requests_mock.get(
        DOWNLOAD_INBOX,
        text="<html><body><h2>Sorry, no QSOs found for that date range.</h2></body></html>",
    )
    with pytest.raises(EQSLNoQSOError):
        fetch_inbox_adif(make_session(), "user", "pass", "", date(2024, 1, 1), date(2024, 12, 31))


def test_fetch_inbox_adif_no_incoming_eqsls_is_no_qso(requests_mock):
    requests_mock.get(
        DOWNLOAD_INBOX,
        text="<html><body>You have no incoming eQSLs at this time.</body></html>",
    )
    with pytest.raises(EQSLNoQSOError):
        fetch_inbox_adif(make_session(), "user", "pass", "", date(2024, 1, 1), date(2024, 12, 31))


def test_fetch_inbox_adif_accepts_an_unquoted_adif_link(requests_mock):
    requests_mock.get(
        DOWNLOAD_INBOX,
        text=(
            "<html><a HREF=../downloadedFiles/abc.adi>Your ADIF log file has been built</a></html>"
        ),
    )
    requests_mock.get(re.compile(r".*/downloadedFiles/abc\.adi"), text=ADIF_BODY)

    out = fetch_inbox_adif(make_session(), "user", "pass", "", date(2024, 1, 1), date(2024, 12, 31))
    assert "W1AW" in out


def test_fetch_inbox_adif_normalises_backslash_links(requests_mock):
    requests_mock.get(
        DOWNLOAD_INBOX,
        text=(
            r'<html><a HREF="..\downloadedFiles\abc.adi">'
            "Your ADIF log file has been built</a></html>"
        ),
    )
    requests_mock.get(re.compile(r".*/downloadedFiles/abc\.adi"), text=ADIF_BODY)

    out = fetch_inbox_adif(make_session(), "user", "pass", "", date(2024, 1, 1), date(2024, 12, 31))
    assert "W1AW" in out


def test_fetch_inbox_adif_unknown_failure_hides_html(requests_mock):
    requests_mock.get(
        DOWNLOAD_INBOX,
        text="<html><body><p>An unexpected server condition</p></body></html>",
    )
    with pytest.raises(EQSLError) as excinfo:
        fetch_inbox_adif(make_session(), "user", "pass", "", date(2024, 1, 1), date(2024, 12, 31))
    message = str(excinfo.value)
    assert "An unexpected server condition" in message
    assert "<" not in message


def test_extract_image_url():
    page = "https://www.eqsl.cc/qslcard/GeteQSL.cfm"
    html = f'<html><body><img src="{IMG_URL}"></body></html>'
    assert extract_image_url(html, page) == IMG_URL
    assert extract_image_url("<html>Error: nope</html>", page) is None
    assert extract_image_url("<html>no image here</html>", page) is None


def test_extract_image_url_accepts_unquoted_and_spaced_src():
    page = "https://www.eqsl.cc/qslcard/GeteQSL.cfm"
    html = "<html><body><IMG SRC = CFFileServlet/_cf_image/abc.png></body></html>"
    assert extract_image_url(html, page) == IMG_URL


def test_download_card_success(requests_mock, tmp_path, png_bytes):
    requests_mock.get(GET_EQSL, text=f'<html><img src="{IMG_URL}"></html>')
    requests_mock.get(IMG_URL, content=png_bytes)

    qso = QSO("W1AW", "20240315", "1423", "20m", "FT8")
    ok, msg = download_card(make_session(), "user", "pass", qso, tmp_path, "card")

    dest = tmp_path / "card.png"  # eQSL served PNG => truthful extension
    assert ok is True
    assert msg == "ok"
    assert dest.read_bytes() == png_bytes
    assert not dest.with_name(dest.name + ".part").exists()
    assert not (tmp_path / "card.jpg").exists()


def test_fetch_inbox_http_error_redacts_credentials(requests_mock):
    requests_mock.get(DOWNLOAD_INBOX, status_code=500)

    with pytest.raises(requests.HTTPError) as excinfo:
        fetch_inbox_adif(
            make_session(), "user", "SUPERSECRET", "", date(2024, 1, 1), date(2024, 12, 31)
        )

    message = str(excinfo.value)
    assert "SUPERSECRET" not in message
    assert "Password=***" in message


def test_download_card_http_error_redacts_credentials(requests_mock, tmp_path):
    requests_mock.get(GET_EQSL, status_code=500)
    qso = QSO("W1AW", "20240315", "1423", "20m", "FT8")

    with pytest.raises(requests.HTTPError) as excinfo:
        download_card(make_session(), "user", "SUPERSECRET", qso, tmp_path, "card")

    message = str(excinfo.value)
    assert "SUPERSECRET" not in message
    assert "Password=***" in message


def test_archive_other_variants_reports_oserror(tmp_path, monkeypatch):
    old = tmp_path / "card.jpg"
    old.write_bytes(b"legacy")

    def boom(*args, **kwargs):
        raise OSError("locked")

    monkeypatch.setattr(eqsl_core.os, "replace", boom)

    archived = eqsl_core.archive_other_variants(tmp_path, "card", tmp_path / "card.png")

    assert archived == []
    assert old.exists()


def test_download_card_archives_previous_extension(requests_mock, tmp_path, png_bytes):
    old = tmp_path / "card.jpg"
    old.write_bytes(b"legacy")
    requests_mock.get(GET_EQSL, text=f'<html><img src="{IMG_URL}"></html>')
    requests_mock.get(IMG_URL, content=png_bytes)

    qso = QSO("W1AW", "20240315", "1423", "20m", "FT8")
    ok, _ = download_card(make_session(), "user", "pass", qso, tmp_path, "card")

    assert ok is True
    assert (tmp_path / "card.png").exists()
    assert not old.exists()
    assert (tmp_path / "card.jpg.bak").read_bytes() == b"legacy"


def test_download_card_creates_missing_destination(requests_mock, tmp_path, png_bytes):
    requests_mock.get(GET_EQSL, text=f'<html><img src="{IMG_URL}"></html>')
    requests_mock.get(IMG_URL, content=png_bytes)

    dest = tmp_path / "nested" / "cards"
    qso = QSO("W1AW", "20240315", "1423", "20m", "FT8")
    ok, _ = download_card(make_session(), "user", "pass", qso, dest, "card")

    assert ok is True
    assert (dest / "card.png").read_bytes() == png_bytes


def test_download_card_atomic_failure_leaves_no_partial(
    requests_mock, tmp_path, png_bytes, monkeypatch
):
    requests_mock.get(GET_EQSL, text=f'<html><img src="{IMG_URL}"></html>')
    requests_mock.get(IMG_URL, content=png_bytes)

    def boom_replace(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(eqsl_core.os, "replace", boom_replace)
    qso = QSO("W1AW", "20240315", "1423", "20m", "FT8")
    with pytest.raises(OSError):
        download_card(make_session(), "user", "pass", qso, tmp_path, "card")
    assert not (tmp_path / "card.png").exists()
    assert not (tmp_path / "card.png.part").exists()


def test_download_card_throttling_retries(requests_mock, tmp_path, png_bytes, monkeypatch):
    monkeypatch.setattr(eqsl_core, "THROTTLE_WAIT_SEC", 0)
    requests_mock.get(
        GET_EQSL,
        [
            {"text": "<html>Throttling invoked</html>"},
            {"text": f'<html><img src="{IMG_URL}"></html>'},
        ],
    )
    requests_mock.get(IMG_URL, content=png_bytes)

    qso = QSO("W1AW", "20240315", "1423", "20m", "FT8")
    ok, _ = download_card(make_session(), "user", "pass", qso, tmp_path, "card")
    assert ok is True
    assert requests_mock.call_count == 3  # throttle + retry + image


def test_download_card_uses_image_from_throttle_page(
    requests_mock, tmp_path, png_bytes, monkeypatch
):
    # eQSL documents the throttle warning as non-fatal: the page may still
    # contain the requested <img> URL, which should be used.
    monkeypatch.setattr(eqsl_core, "THROTTLE_WAIT_SEC", 0)
    requests_mock.get(
        GET_EQSL,
        text=(
            "<html><!-- Warning: Processor Overload - Throttling invoked -->"
            f'<img src="{IMG_URL}"></html>'
        ),
    )
    requests_mock.get(IMG_URL, content=png_bytes)

    qso = QSO("W1AW", "20240315", "1423", "20m", "FT8")
    ok, _ = download_card(make_session(), "user", "pass", qso, tmp_path, "card")
    assert ok is True
    assert requests_mock.call_count == 2  # GeteQSL + image, no retry needed


def test_download_card_error_response(requests_mock, tmp_path):
    requests_mock.get(GET_EQSL, text="<html>Error: Invalid login</html>")
    qso = QSO("W1AW", "20240315", "1423", "20m", "FT8")
    ok, msg = download_card(make_session(), "user", "pass", qso, tmp_path, "x")
    assert ok is False
    assert "Invalid login" in msg


def test_download_card_no_image_url(requests_mock, tmp_path, monkeypatch):
    monkeypatch.setattr(eqsl_core, "THROTTLE_WAIT_SEC", 0)
    requests_mock.get(GET_EQSL, text="<html>no image</html>")
    qso = QSO("W1AW", "20240315", "1423", "20m", "FT8")
    ok, msg = download_card(make_session(), "user", "pass", qso, tmp_path, "x")
    assert ok is False
    assert "No image URL" in msg


def test_download_card_network_error(requests_mock, tmp_path):
    requests_mock.get(GET_EQSL, exc=requests.exceptions.ConnectTimeout)
    qso = QSO("W1AW", "20240315", "1423", "20m", "FT8")
    with pytest.raises(requests.RequestException):
        download_card(make_session(), "user", "pass", qso, tmp_path, "x")


def test_download_card_too_small_image(requests_mock, tmp_path):
    requests_mock.get(GET_EQSL, text=f'<html><img src="{IMG_URL}"></html>')
    requests_mock.get(IMG_URL, content=b"tiny")
    qso = QSO("W1AW", "20240315", "1423", "20m", "FT8")
    ok, msg = download_card(make_session(), "user", "pass", qso, tmp_path, "x")
    assert ok is False
    assert "too small" in msg


def test_make_session_configures_retries():
    session = make_session()
    retries = session.get_adapter("https://example.com").max_retries
    assert retries.total == eqsl_core.RETRY_TOTAL
    assert retries.connect == eqsl_core.RETRY_TOTAL
    assert retries.read == eqsl_core.RETRY_TOTAL
    assert retries.status == eqsl_core.RETRY_TOTAL
    assert retries.backoff_factor == eqsl_core.RETRY_BACKOFF_FACTOR
    assert set(eqsl_core.RETRY_STATUS_FORCELIST) == {429, 500, 502, 503, 504}
    assert 429 in retries.status_forcelist
    assert retries.allowed_methods == frozenset({"GET"})


def test_fetch_inbox_adif_sends_expected_params(requests_mock):
    requests_mock.get(
        DOWNLOAD_INBOX,
        text=f'<a href="{ADIF_URL}">Your ADIF log file has been built</a>',
    )
    requests_mock.get(ADIF_URL, text=ADIF_BODY)

    fetch_inbox_adif(make_session(), "user", "pass", "Home", date(2024, 1, 2), date(2024, 3, 4))
    query = {k.lower(): v for k, v in requests_mock.request_history[0].qs.items()}
    assert query["username"] == ["user"]
    assert query["password"] == ["pass"]
    assert "archive" not in query
    assert query["limitdatelo"] == ["01/02/2024"]
    assert query["limitdatehi"] == ["03/04/2024"]
    assert query["qthnickname"][0].lower() == "home"


def test_download_card_sends_expected_params(requests_mock, tmp_path, png_bytes):
    requests_mock.get(GET_EQSL, text=f'<html><img src="{IMG_URL}"></html>')
    requests_mock.get(IMG_URL, content=png_bytes)

    qso = QSO("w1aw/1", "20240315", "142359", "20M", "JT65", "JT65A")
    download_card(make_session(), "user", "pass", qso, tmp_path, "c")

    query = {k.lower(): v for k, v in requests_mock.request_history[0].qs.items()}
    assert query["username"] == ["user"]
    assert query["password"] == ["pass"]
    assert query["callsignfrom"] == ["w1aw/1"]
    assert query["qsoyear"] == ["2024"]
    assert query["qsomonth"] == ["03"]
    assert query["qsoday"] == ["15"]
    assert query["qsohour"] == ["14"]
    assert query["qsominute"] == ["23"]
    assert query["qsoband"][0].lower() == "20m"
    assert query["qsomode"][0].lower() == "jt65"


@pytest.mark.slow
def test_retries_on_503_then_succeeds(http_server):
    url, state = http_server([503, 200])
    response = make_session().get(url, timeout=5)
    assert response.status_code == 200
    assert state["count"] == 2


@pytest.mark.slow
def test_does_not_retry_on_400(http_server):
    url, state = http_server([400, 200])
    response = make_session().get(url, timeout=5)
    assert response.status_code == 400
    assert state["count"] == 1


def test_download_card_max_attempts_one(requests_mock, tmp_path, monkeypatch):
    monkeypatch.setattr(eqsl_core, "THROTTLE_WAIT_SEC", 0)
    requests_mock.get(GET_EQSL, text="<html>no image</html>")
    qso = QSO("W1AW", "20240315", "1423", "20m", "FT8")
    ok, _ = download_card(make_session(), "u", "p", qso, tmp_path, "x", max_attempts=1)
    assert ok is False
    assert requests_mock.call_count == 1


def test_download_card_max_attempts_two(requests_mock, tmp_path, monkeypatch):
    monkeypatch.setattr(eqsl_core, "THROTTLE_WAIT_SEC", 0)
    requests_mock.get(GET_EQSL, text="<html>no image</html>")
    qso = QSO("W1AW", "20240315", "1423", "20m", "FT8")
    ok, _ = download_card(make_session(), "u", "p", qso, tmp_path, "x", max_attempts=2)
    assert ok is False
    assert requests_mock.call_count == 2


def test_download_card_rejects_invalid_image_content(requests_mock, tmp_path):
    requests_mock.get(GET_EQSL, text=f'<html><img src="{IMG_URL}"></html>')
    requests_mock.get(IMG_URL, content=b"\xff\xd8\xff" + b"\x00" * 200)
    qso = QSO("W1AW", "20240315", "1423", "20m", "FT8")
    ok, msg = download_card(make_session(), "user", "pass", qso, tmp_path, "x")
    assert ok is False
    assert "failed validation" in msg.lower()
    assert not any(tmp_path.iterdir())


def test_download_card_rejects_unsupported_format(requests_mock, tmp_path):
    requests_mock.get(GET_EQSL, text=f'<html><img src="{IMG_URL}"></html>')
    requests_mock.get(IMG_URL, content=b"GIF89a" + b"\x00" * 200)
    qso = QSO("W1AW", "20240315", "1423", "20m", "FT8")
    ok, msg = download_card(make_session(), "user", "pass", qso, tmp_path, "x")
    assert ok is False
    assert "Unsupported image format" in msg
    assert not any(tmp_path.iterdir())


def test_geteqsl_adapter_disables_automatic_retries():
    session = make_session()
    assert session.get_adapter(GET_EQSL).max_retries.total == 0
    inbox_adapter = session.get_adapter(DOWNLOAD_INBOX)
    assert inbox_adapter.max_retries.total == eqsl_core.RETRY_TOTAL


@pytest.mark.slow
def test_geteqsl_503_does_not_retry_automatically(http_server, monkeypatch):
    url, state = http_server([503, 200])
    monkeypatch.setattr(eqsl_core, "GET_EQSL", url)
    response = make_session().get(url, timeout=5)
    assert response.status_code == 503
    assert state["count"] == 1


def test_fetch_rejects_foreign_adif_link(requests_mock):
    requests_mock.get(
        DOWNLOAD_INBOX,
        text='<a href="https://evil.example/card.adi">Your ADIF log file has been built</a>',
    )
    with pytest.raises(EQSLError, match="outside eQSL"):
        fetch_inbox_adif(make_session(), "u", "p", "", date(2024, 1, 1), date(2024, 12, 31))


def test_fetch_accepts_uppercase_success_phrase(requests_mock):
    requests_mock.get(
        DOWNLOAD_INBOX,
        text=f'<a href="{ADIF_URL}">YOUR ADIF LOG FILE HAS BEEN BUILT</a>',
    )
    requests_mock.get(ADIF_URL, text=ADIF_BODY)
    out = fetch_inbox_adif(make_session(), "u", "p", "", date(2024, 1, 1), date(2024, 12, 31))
    assert "W1AW" in out


def test_extract_image_url_rejects_foreign_host():
    page = "https://www.eqsl.cc/qslcard/GeteQSL.cfm"
    html = '<html><img src="https://evil.example/CFFileServlet/_cf_image/abc.png"></html>'
    assert extract_image_url(html, page) is None


def test_extract_image_url_error_case_insensitive():
    page = "https://www.eqsl.cc/qslcard/GeteQSL.cfm"
    html = '<html>ERROR: no card <img src="CFFileServlet/_cf_image/abc.png"></html>'
    assert extract_image_url(html, page) is None
