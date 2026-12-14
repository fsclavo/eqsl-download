"""Fault-injection matrix for network, HTTP, filesystem and payload failures."""

from __future__ import annotations

from pathlib import Path

import pytest
import requests

from eqsl_core import GET_EQSL, QSO, _download_one, download_card, make_session

IMG_URL = "https://www.eqsl.cc/qslcard/CFFileServlet/_cf_image/abc.png"
QSO_UNDER_TEST = QSO("W1AW", "20240315", "1423", "20m", "FT8")
NETWORK_FAULTS = [
    requests.exceptions.ConnectTimeout,
    requests.exceptions.ReadTimeout,
    requests.exceptions.ConnectionError,
    requests.exceptions.SSLError,
]


def _mock_success(requests_mock, content: bytes) -> None:
    requests_mock.get(GET_EQSL, text=f'<html><img src="{IMG_URL}"></html>')
    requests_mock.get(IMG_URL, content=content)


def _raise_on_get(fault):
    def _raise(*args, **kwargs):
        raise fault("injected fault")

    return _raise


@pytest.mark.parametrize("fault", NETWORK_FAULTS)
def test_card_request_network_faults_propagate(monkeypatch, tmp_path, fault):
    session = make_session()
    monkeypatch.setattr(session, "get", _raise_on_get(fault))

    with pytest.raises(fault):
        download_card(session, "u", "p", QSO_UNDER_TEST, tmp_path, "card")


@pytest.mark.parametrize("fault", NETWORK_FAULTS)
def test_download_one_wraps_network_faults(monkeypatch, tmp_path, fault):
    import eqsl_core

    monkeypatch.setattr(eqsl_core, "download_card", _raise_on_get(fault))

    ok, message = _download_one(
        None,
        "u",
        "p",
        QSO_UNDER_TEST,
        tmp_path,
        "card",
        None,
        2,
    )

    assert ok is False
    assert "injected fault" in message


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_card_http_status_faults_propagate(requests_mock, tmp_path, status):
    requests_mock.get(GET_EQSL, status_code=status)

    with pytest.raises(requests.HTTPError):
        download_card(make_session(), "u", "p", QSO_UNDER_TEST, tmp_path, "card")


def test_card_write_fault_leaves_no_partial_file(monkeypatch, requests_mock, tmp_path, png_bytes):
    _mock_success(requests_mock, png_bytes)

    def fail_write(self, data):
        with open(self, "wb") as handle:
            handle.write(data[:10])
        raise OSError("disk full")

    monkeypatch.setattr(Path, "write_bytes", fail_write)

    with pytest.raises(OSError):
        download_card(make_session(), "u", "p", QSO_UNDER_TEST, tmp_path, "card")

    assert not list(tmp_path.iterdir())


def test_card_destination_creation_fault_propagates(
    monkeypatch, requests_mock, tmp_path, png_bytes
):
    destination = tmp_path / "missing"
    _mock_success(requests_mock, png_bytes)

    def fail_mkdir(self, *args, **kwargs):
        raise PermissionError("permission denied")

    monkeypatch.setattr(Path, "mkdir", fail_mkdir)

    with pytest.raises(PermissionError):
        download_card(make_session(), "u", "p", QSO_UNDER_TEST, destination, "card")

    assert not destination.exists()


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (b"tiny", "too small"),
        (b"GIF89a" + b"\x00" * 200, "unsupported"),
        (b"\xff\xd8\xff" + b"\x00" * 200, "validation"),
        (b"<html>" + b"x" * 200, "unsupported"),
    ],
)
def test_card_payload_faults_are_rejected(requests_mock, tmp_path, payload, expected):
    _mock_success(requests_mock, payload)

    ok, message = download_card(
        make_session(), "u", "p", QSO_UNDER_TEST, tmp_path, "card", max_attempts=1
    )

    assert ok is False
    assert expected in message.lower()
    assert not list(tmp_path.iterdir())


def test_truncated_png_payload_is_rejected(requests_mock, tmp_path, png_bytes):
    _mock_success(requests_mock, png_bytes[: len(png_bytes) // 2])

    ok, message = download_card(
        make_session(), "u", "p", QSO_UNDER_TEST, tmp_path, "card", max_attempts=1
    )

    assert ok is False
    assert "validation" in message.lower()
    assert not list(tmp_path.iterdir())
