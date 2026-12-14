"""Tests for the small GUI translation layer."""

from __future__ import annotations

import pytest

from eqsl_i18n import language_label, resolve_language, translate


def test_translate_known_unknown_and_placeholders():
    assert translate("Callsign:", "es") == "Indicativo:"
    assert translate("Ready.", "es") == "Listo."
    assert translate("Unknown string", "es") == "Unknown string"
    assert translate("Log saved to {path}", "es", path="/tmp/x") == "Registro guardado en /tmp/x"


@pytest.mark.parametrize(
    ("preference", "locale", "expected"),
    [
        (None, "es_AR.UTF-8", "es"),
        ("es", "en_US.UTF-8", "es"),
        ("en", "es_AR.UTF-8", "en"),
        ("auto", "en_US.UTF-8", "en"),
        (None, "C.UTF-8", "en"),
    ],
)
def test_resolve_language(monkeypatch, preference, locale, expected):
    monkeypatch.setenv("LANG", locale)
    monkeypatch.delenv("LC_ALL", raising=False)
    monkeypatch.delenv("LC_MESSAGES", raising=False)
    assert resolve_language(preference) == expected


def test_language_label():
    assert language_label("auto") == "Auto"
    assert language_label("en") == "English"
    assert language_label("es") == "Español"
    assert language_label("other") == "Auto"
