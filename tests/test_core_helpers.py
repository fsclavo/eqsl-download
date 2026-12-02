"""Focused tests for core helpers exercised by mutation testing."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from eqsl_core import _log, _visible_text, get_version, sanitize_error


def test_get_version_reads_meipass_file(monkeypatch, tmp_path):
    (tmp_path / "VERSION").write_text(" 9.8.7 \n", encoding="utf-8")
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)

    assert get_version() == "9.8.7"


def test_get_version_missing_file_falls_back(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)

    assert get_version() == "0.0.0"


def test_get_version_empty_file_falls_back(monkeypatch, tmp_path):
    (tmp_path / "VERSION").write_text("\n", encoding="utf-8")
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)

    assert get_version() == "0.0.0"


def test_get_version_directory_instead_of_file_falls_back(monkeypatch, tmp_path):
    (tmp_path / "VERSION").mkdir()
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)

    assert get_version() == "0.0.0"


def test_get_version_source_tree_fallback(monkeypatch):
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    expected = (Path(__file__).resolve().parents[1] / "VERSION").read_text(encoding="utf-8")
    assert get_version() == expected.strip()


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (
            "GET /x?UserName=LU2EFI&Password=s3cret&QTHNickname=Home",
            "GET /x?UserName=***&Password=***&QTHNickname=***",
        ),
        ("https://example.test/?user=abc&pswd=def", "https://example.test/?user=***&pswd=***"),
        ("Password=abc)", "Password=***)"),
        ("no query parameters here", "no query parameters here"),
        ("username without value = is unchanged", "username without value = is unchanged"),
    ],
)
def test_sanitize_error_redacts_query_secrets(message, expected):
    assert sanitize_error(message) == expected


@pytest.mark.parametrize(
    ("markup", "expected"),
    [
        ("<html><body>Hello <b>world</b></body></html>", "Hello world"),
        ("<script>alert(1)</script><p>Hi &amp; bye</p>", "Hi & bye"),
        ("<style>.x { color: red; }</style><p>  a\n b </p>", "a b"),
        ("", ""),
    ],
)
def test_visible_text_strips_markup_and_collapses_space(markup, expected):
    assert _visible_text(markup) == expected


def test_log_invokes_callback_and_accepts_none():
    messages = []
    _log(messages.append, "hello")
    _log(None, "ignored")
    assert messages == ["hello"]
