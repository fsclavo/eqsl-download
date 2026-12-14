"""Tests for small helpers: dates, ETA, progress bar, logger, CLI helpers."""

from __future__ import annotations

import os
from datetime import date

import pytest
import requests

import eqsl_core
import eqsl_download
from eqsl_core import QSO, eqsl_date, format_eta, sanitize_error, write_failures


def test_eqsl_date():
    assert eqsl_date(date(2024, 3, 5)) == "03/05/2024"
    assert eqsl_date(date(2024, 12, 31)) == "12/31/2024"


def test_default_scan_workers_in_range():
    import eqsl_core

    assert 1 <= eqsl_core.DEFAULT_SCAN_WORKERS <= 8


@pytest.mark.parametrize(
    ("remaining", "expected"),
    [
        (0, "0s"),
        (-3, "0s"),
        (1, "11s"),
        (10, "1m 50s"),
        (100, "18m 20s"),
        (1000, "3h 03m"),
    ],
)
def test_format_eta(remaining, expected):
    assert format_eta(remaining) == expected


def test_progress_bar_render_update_note_finish(monkeypatch, capsys):
    monkeypatch.setattr(
        eqsl_download.shutil,
        "get_terminal_size",
        lambda *a, **k: os.terminal_size((30, 20)),
    )
    bar = eqsl_download.ProgressBar(10)
    bar.update(5, "half way through a long suffix that will be truncated")
    bar.note("a note")
    bar.finish("done")
    out = capsys.readouterr().out
    assert "a note" in out


def test_progress_bar_unknown_total(capsys):
    bar = eqsl_download.ProgressBar(0)
    bar.update(3, "spinner")
    bar.finish()
    assert "spinner" in capsys.readouterr().out


def test_logger_prints_and_writes_file(tmp_path, capsys):
    logfile = tmp_path / "run.log"
    log = eqsl_download.Logger(logfile)
    log("hello world")
    log.close()
    assert "hello world" in capsys.readouterr().out
    assert "hello world" in logfile.read_text(encoding="utf-8")


def test_logger_without_file(capsys):
    log = eqsl_download.Logger(None)
    log("only console")
    log.close()
    assert "only console" in capsys.readouterr().out


def test_prompt_credentials(monkeypatch):
    answers = iter(["LU1ABC", "Home"])
    monkeypatch.setattr("builtins.input", lambda *a: next(answers))
    monkeypatch.setattr(eqsl_download.getpass, "getpass", lambda *a: "secret")
    assert eqsl_download.prompt_credentials() == ("LU1ABC", "secret", "Home")


def test_prompt_requires_callsign(monkeypatch):
    monkeypatch.setattr("builtins.input", lambda *a: "")
    with pytest.raises(SystemExit):
        eqsl_download.prompt_credentials()


def test_prompt_requires_password(monkeypatch):
    answers = iter(["LU1ABC", ""])
    monkeypatch.setattr("builtins.input", lambda *a: next(answers))
    monkeypatch.setattr(eqsl_download.getpass, "getpass", lambda *a: "")
    with pytest.raises(SystemExit):
        eqsl_download.prompt_credentials()


def test_write_failures_empty(tmp_path):
    assert write_failures(tmp_path, []) == (None, None)


def test_write_failures_lists_names(tmp_path):
    qso = QSO("W1AW", "20240101", "1200", "20m", "FT8")
    out, error = write_failures(tmp_path, [("a.jpg", qso, "err")])
    assert error is None
    assert out is not None
    assert "a.jpg" in out.read_text(encoding="utf-8")


def test_write_failures_handles_oserror(tmp_path):
    qso = QSO("W1AW", "20240101", "1200", "20m", "FT8")
    target = tmp_path / f"eqsl_failed_{date.today():%Y%m%d}.txt"
    target.mkdir()
    out, error = write_failures(tmp_path, [("a.jpg", qso, "err")])
    assert out is None
    assert error


def _download_one(*args):
    return eqsl_core._download_one(*args, max_attempts=2)


def test_download_one_passes_dest_dir_and_base(monkeypatch, tmp_path):
    captured = {}

    def fake_download(session, u, p, qso, dest_dir, base, log=None, **kwargs):
        captured["args"] = (dest_dir, base)
        return True, "ok"

    monkeypatch.setattr(eqsl_core, "download_card", fake_download)
    ok, msg = _download_one(
        None,
        "u",
        "p",
        QSO("W1AW", "20240101", "1200", "20m", "FT8"),
        tmp_path,
        "base",
        None,
    )
    assert (ok, msg) == (True, "ok")
    assert captured["args"] == (tmp_path, "base")


def test_download_one_wraps_request_exception(monkeypatch, tmp_path):
    def fake_download(*a, **k):
        raise requests.RequestException("boom")

    monkeypatch.setattr(eqsl_core, "download_card", fake_download)
    ok, msg = _download_one(
        None,
        "u",
        "p",
        QSO("W1AW", "20240101", "1200", "20m", "FT8"),
        tmp_path,
        "x",
        None,
    )
    assert ok is False
    assert "boom" in msg


def test_download_one_wraps_oserror(monkeypatch, tmp_path):
    def fake_download(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(eqsl_core, "download_card", fake_download)
    ok, msg = _download_one(
        None,
        "u",
        "p",
        QSO("W1AW", "20240101", "1200", "20m", "FT8"),
        tmp_path,
        "x",
        None,
    )
    assert ok is False
    assert "disk full" in msg


def test_download_one_redacts_credentials(monkeypatch, tmp_path):
    def fake_download(*a, **k):
        raise requests.RequestException(
            "connection failed: https://www.eqsl.cc/qslcard/GeteQSL.cfm"
            "?Username=LU1ABC&Password=SUPERSECRET"
        )

    monkeypatch.setattr(eqsl_core, "download_card", fake_download)
    ok, msg = _download_one(
        None,
        "u",
        "p",
        QSO("W1AW", "20240101", "1200", "20m", "FT8"),
        tmp_path,
        "x",
        None,
    )
    assert ok is False
    assert "SUPERSECRET" not in msg
    assert "Username=***" in msg
    assert "Password=***" in msg


def test_sanitize_error_handles_encoded_values():
    message = "GET /x?UserName=LU2EFI&Password=p%26secret&QTHNickname=Home"
    cleaned = sanitize_error(message)
    assert "LU2EFI" not in cleaned
    assert "p%26secret" not in cleaned
    assert "Home" not in cleaned
    assert cleaned.count("=***") == 3


def test_logger_quiet_suppresses_but_summary_prints(tmp_path, capsys):
    logfile = tmp_path / "run.log"
    log = eqsl_download.Logger(logfile, quiet=True)
    log("step message")
    log.summary("Done. final")
    log.close()

    out = capsys.readouterr().out
    assert "step message" not in out
    assert "Done. final" in out
    text = logfile.read_text(encoding="utf-8")
    assert "step message" in text
    assert "Done. final" in text


def test_progress_bar_disabled_prints_notes_only(capsys):
    bar = eqsl_download.ProgressBar(5, enabled=False)
    bar.update(2, "working")
    bar.note("FAILED something")
    bar.finish("done")
    out = capsys.readouterr().out
    assert "FAILED something" in out
    assert "━" not in out


def test_cli_progress_bar_is_ascii_safe(monkeypatch):
    monkeypatch.setattr(
        eqsl_download.shutil, "get_terminal_size", lambda *a, **k: os.terminal_size((80, 20))
    )
    bar = eqsl_download.ProgressBar(10)
    rendered = bar._render(5, "card-name")
    rendered.encode("ascii")
    assert "#" in rendered and "|" in rendered


@pytest.mark.parametrize(("remaining", "expected"), [(60, "1m 00s"), (3600, "1h 00m")])
def test_format_eta_boundaries(remaining, expected):
    assert format_eta(remaining, delay_sec=1) == expected


def test_write_failures_exact_content(tmp_path):
    qso = QSO("W1AW", "20240101", "1200", "20m", "FT8")
    out, error = write_failures(tmp_path, [("a.jpg", qso, "err1"), ("b.png", qso, "err2")])
    assert error is None and out is not None
    assert out.read_text(encoding="utf-8") == "a.jpg\nb.png\n"


def test_download_one_forwards_all_arguments(monkeypatch, tmp_path):
    captured = {}

    def fake_download(*args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return True, "ok"

    monkeypatch.setattr(eqsl_core, "download_card", fake_download)
    cancel = lambda: False  # noqa: E731
    qso = QSO("W1AW", "20240101", "1200", "20m", "FT8")
    ok, msg = eqsl_core._download_one("sess", "user", "pw", qso, tmp_path, "base", print, 3, cancel)
    assert (ok, msg) == (True, "ok")
    assert captured["args"][:6] == ("sess", "user", "pw", qso, tmp_path, "base")
    assert captured["kwargs"] == {
        "log": print,
        "max_attempts": 3,
        "should_cancel": cancel,
    }
