"""Tests for the shared download runner in eqsl_core."""

from __future__ import annotations

import threading
from datetime import date

import pytest

import eqsl_core
from eqsl_core import QSO, DownloadOptions, build_by_name, parse_adif, run_download, write_failures


def _patch_adif(monkeypatch, adif_text: str) -> None:
    monkeypatch.setattr(eqsl_core, "fetch_inbox_adif", lambda *a, **k: adif_text)


def _options(**kwargs) -> DownloadOptions:
    return DownloadOptions(delay=0, workers=1, **kwargs)


def _successful_download(jpeg_bytes: bytes):
    def fake_download(session, username, password, qso, dest_dir, base, log=None, **kwargs):
        (dest_dir / (base + ".jpg")).write_bytes(jpeg_bytes)
        return True, "ok"

    return fake_download


def test_run_download_full_flow(monkeypatch, tmp_path, sample_adif, jpeg_bytes):
    _patch_adif(monkeypatch, sample_adif)
    monkeypatch.setattr(eqsl_core, "download_card", _successful_download(jpeg_bytes))

    result = run_download(
        object(),
        "LU1ABC",
        "pw",
        "",
        date(2024, 1, 1),
        date(2024, 12, 31),
        tmp_path,
        _options(),
    )

    assert result.downloaded == 2
    assert result.total == 2
    assert result.failed_count == 0
    assert result.cancelled is False
    assert not list(tmp_path.glob("eqsl_failed_*.txt"))


def test_run_download_dry_run_lists_without_downloading(monkeypatch, tmp_path, sample_adif):
    _patch_adif(monkeypatch, sample_adif)
    calls = []
    monkeypatch.setattr(eqsl_core, "download_card", lambda *a, **k: calls.append(1))

    result = run_download(
        object(),
        "LU1ABC",
        "pw",
        "",
        date(2024, 1, 1),
        date(2024, 12, 31),
        tmp_path,
        _options(dry_run=True),
    )

    assert calls == []
    assert result.pending == 2
    assert result.downloaded == 0


def test_run_download_cancels_mid_pass(monkeypatch, tmp_path, sample_adif, jpeg_bytes):
    _patch_adif(monkeypatch, sample_adif)
    cancel = threading.Event()
    calls = []

    def fake_download(session, username, password, qso, dest_dir, base, log=None, **kwargs):
        calls.append(base)
        (dest_dir / (base + ".jpg")).write_bytes(jpeg_bytes)
        cancel.set()
        return True, "ok"

    monkeypatch.setattr(eqsl_core, "download_card", fake_download)

    result = run_download(
        object(),
        "LU1ABC",
        "pw",
        "",
        date(2024, 1, 1),
        date(2024, 12, 31),
        tmp_path,
        _options(),
        should_cancel=cancel.is_set,
    )

    assert len(calls) == 1
    assert result.cancelled is True
    assert result.downloaded == 1
    assert result.pending == 1
    assert not list(tmp_path.glob("eqsl_failed_*.txt"))


def test_run_download_cancelled_before_start(monkeypatch, tmp_path, sample_adif):
    _patch_adif(monkeypatch, sample_adif)
    calls = []
    monkeypatch.setattr(eqsl_core, "download_card", lambda *a, **k: calls.append(1))

    result = run_download(
        object(),
        "LU1ABC",
        "pw",
        "",
        date(2024, 1, 1),
        date(2024, 12, 31),
        tmp_path,
        _options(),
        should_cancel=lambda: True,
    )

    assert calls == []
    assert result.cancelled is True
    assert result.total == 0


def test_run_download_retries_and_writes_failures(monkeypatch, tmp_path, sample_adif):
    _patch_adif(monkeypatch, sample_adif)
    calls = []

    def failing(*args, **kwargs):
        calls.append(1)
        return False, "boom"

    monkeypatch.setattr(eqsl_core, "download_card", failing)

    result = run_download(
        object(),
        "LU1ABC",
        "pw",
        "",
        date(2024, 1, 1),
        date(2024, 12, 31),
        tmp_path,
        _options(),
    )

    assert result.downloaded == 0
    assert result.failed_count == 2
    assert len(calls) == 4  # first pass + one retry pass
    assert result.failures_file is not None
    assert result.failures_file.exists()


def test_run_download_no_qsos(monkeypatch, tmp_path):
    _patch_adif(monkeypatch, "<EOH>\n")
    calls = []
    monkeypatch.setattr(eqsl_core, "download_card", lambda *a, **k: calls.append(1))

    result = run_download(
        object(),
        "LU1ABC",
        "pw",
        "",
        date(2024, 1, 1),
        date(2024, 12, 31),
        tmp_path,
        _options(),
    )

    assert result.total == 0
    assert result.downloaded == 0
    assert calls == []


def test_run_download_force_skips_scan(monkeypatch, tmp_path, sample_adif, jpeg_bytes):
    _patch_adif(monkeypatch, sample_adif)
    monkeypatch.setattr(eqsl_core, "download_card", _successful_download(jpeg_bytes))

    def fail_scan(*args, **kwargs):
        raise AssertionError("scan must not run with --force")

    monkeypatch.setattr(eqsl_core, "scan_local_qsos", fail_scan)

    result = run_download(
        object(),
        "LU1ABC",
        "pw",
        "",
        date(2024, 1, 1),
        date(2024, 12, 31),
        tmp_path,
        _options(force=True),
    )

    assert result.downloaded == 2
    assert result.skipped == 0


def test_run_download_only_missing(monkeypatch, tmp_path, sample_adif, jpeg_bytes):
    _patch_adif(monkeypatch, sample_adif)
    qsos = parse_adif(sample_adif)
    by_name, _ = build_by_name(qsos, "LU1ABC")
    existing = next(iter(by_name))
    (tmp_path / (existing + ".jpg")).write_bytes(jpeg_bytes)
    calls = []

    def fake_download(session, username, password, qso, dest_dir, base, log=None, **kwargs):
        calls.append(base)
        return True, "ok"

    monkeypatch.setattr(eqsl_core, "download_card", fake_download)

    result = run_download(
        object(),
        "LU1ABC",
        "pw",
        "",
        date(2024, 1, 1),
        date(2024, 12, 31),
        tmp_path,
        _options(only_missing=True),
    )

    assert result.skipped == 1
    assert result.downloaded == 1
    assert calls and existing not in calls


def test_run_download_retry_can_succeed(monkeypatch, tmp_path, sample_adif, jpeg_bytes):
    _patch_adif(monkeypatch, sample_adif)
    calls = []

    def fail_once_then_succeed(session, username, password, qso, dest_dir, base, log=None, **kw):
        calls.append(base)
        if len(calls) <= 2:
            return False, "transient"
        (dest_dir / (base + ".jpg")).write_bytes(jpeg_bytes)
        return True, "ok"

    monkeypatch.setattr(eqsl_core, "download_card", fail_once_then_succeed)

    result = run_download(
        object(),
        "LU1ABC",
        "pw",
        "",
        date(2024, 1, 1),
        date(2024, 12, 31),
        tmp_path,
        _options(),
    )

    assert len(calls) == 4
    assert result.downloaded == 2
    assert result.failed_count == 0


def test_run_download_cancels_before_retry(monkeypatch, tmp_path, sample_adif):
    _patch_adif(monkeypatch, sample_adif)
    monkeypatch.setattr(eqsl_core, "download_card", lambda *a, **k: (False, "boom"))
    calls = []
    real_sleep = eqsl_core._sleep_with_cancel

    def sleep_once(seconds, should_cancel):
        calls.append(seconds)
        if len(calls) == 1:
            return real_sleep(seconds, should_cancel)
        return False

    monkeypatch.setattr(eqsl_core, "_sleep_with_cancel", sleep_once)

    result = run_download(
        object(),
        "LU1ABC",
        "pw",
        "",
        date(2024, 1, 1),
        date(2024, 12, 31),
        tmp_path,
        _options(force=True),
    )

    assert result.cancelled is True
    assert result.failed_count == 2
    assert not list(tmp_path.glob("eqsl_failed_*.txt"))


def test_run_download_cancels_during_retry(monkeypatch, tmp_path, sample_adif):
    _patch_adif(monkeypatch, sample_adif)
    cancel = threading.Event()
    calls = []

    def fail_until_cancelled(session, username, password, qso, dest_dir, base, log=None, **kw):
        calls.append(base)
        if len(calls) == 3:
            cancel.set()
        return False, "boom"

    monkeypatch.setattr(eqsl_core, "download_card", fail_until_cancelled)

    result = run_download(
        object(),
        "LU1ABC",
        "pw",
        "",
        date(2024, 1, 1),
        date(2024, 12, 31),
        tmp_path,
        _options(force=True),
        should_cancel=cancel.is_set,
    )

    assert result.cancelled is True
    assert result.failed_count == 2
    assert not list(tmp_path.glob("eqsl_failed_*.txt"))


def test_run_download_cancels_during_scan(monkeypatch, tmp_path, sample_adif):
    _patch_adif(monkeypatch, sample_adif)
    cancel = threading.Event()

    def fake_scan(by_name, dest_dir, workers, progress=None, should_cancel=None):
        cancel.set()
        names = list(by_name)
        return 0, 0, 1, [(names[0], by_name[names[0]])], [], [names[0]]

    monkeypatch.setattr(eqsl_core, "scan_local_qsos", fake_scan)

    result = run_download(
        object(),
        "LU1ABC",
        "pw",
        "",
        date(2024, 1, 1),
        date(2024, 12, 31),
        tmp_path,
        _options(),
        should_cancel=cancel.is_set,
    )

    assert result.cancelled is True
    assert result.total == 2
    assert result.pending == 1


def test_download_options_validate():
    for kwargs in (
        {"retries": 0},
        {"delay": -1},
        {"workers": 0},
        {"force": True, "only_missing": True},
    ):
        with pytest.raises(ValueError):
            DownloadOptions(**kwargs)


def test_write_failures_reports_error(tmp_path):
    qso = QSO("W1AW", "20240101", "1200", "20m", "FT8")
    target = tmp_path / f"eqsl_failed_{date.today():%Y%m%d}.txt"
    target.mkdir()

    path, error = write_failures(tmp_path, [("card", qso, "boom")])

    assert path is None
    assert error and "could not write" in error


def test_run_download_dedupes_exact_rows_without_warning(monkeypatch, tmp_path):
    row = "<CALL:5>W1AW <QSO_DATE:8>20240315 <TIME_ON:4>1200 <BAND:3>20m <MODE:3>FT8 <EOR>\n"
    _patch_adif(monkeypatch, "<EOH>\n" + row + row)
    monkeypatch.setattr(
        eqsl_core,
        "download_card",
        lambda *a, **k: (True, "ok"),
    )
    logs = []
    result = run_download(
        object(),
        "LU1ABC",
        "pw",
        "",
        date(2024, 1, 1),
        date(2024, 12, 31),
        tmp_path,
        _options(force=True),
        log=logs.append,
    )
    assert result.total == 1
    joined = "\n".join(logs)
    assert "duplicate ADIF rows ignored: 1" in joined
    assert "collision" not in joined.lower()


def test_run_download_caps_collision_log_lines(monkeypatch, tmp_path):
    # Build records that collide by filename but differ by sub-minute TIME_ON.
    records = []
    for day in range(1, 13):
        date_s = f"202401{day:02d}"
        for tm in ("1200", "120030"):
            records.append(
                f"<CALL:5>W1AW <QSO_DATE:8>{date_s} <TIME_ON:{len(tm)}>{tm} "
                "<BAND:3>20m <MODE:3>FT8 <EOR>\n"
            )
    _patch_adif(monkeypatch, "<EOH>\n" + "".join(records))
    logs = []
    result = run_download(
        object(),
        "LU1ABC",
        "pw",
        "",
        date(2024, 1, 1),
        date(2024, 1, 31),
        tmp_path,
        _options(force=True, dry_run=True),
        log=logs.append,
    )
    assert result.total == 12
    assert result.pending == 12
    joined = "\n".join(logs)
    assert "12 filename collision group(s)" in joined
    assert joined.count("    collision:") == 10
    assert "... and 2 more collision(s)" in joined


def test_download_result_as_summary_includes_all_fields(tmp_path):
    qso = QSO("W1AW", "20240101", "1200", "20m", "FT8")
    failures = tmp_path / "eqsl_failed_20240101.txt"
    result = eqsl_core.DownloadResult(
        downloaded=1,
        skipped=2,
        corrupt=3,
        missing=4,
        failed=[("a.jpg", qso, "boom")],
        total=5,
        pending=6,
        cancelled=True,
        failures_file=failures,
        failures_error="err",
    )
    summary = result.as_summary(tmp_path)
    assert summary == {
        "kind": "download",
        "downloaded": 1,
        "skipped": 2,
        "corrupt": 3,
        "missing": 4,
        "failed": 1,
        "total": 5,
        "pending": 6,
        "cancelled": True,
        "failures_file": str(failures),
        "failures_error": "err",
        "dest": str(tmp_path),
    }


def test_run_download_cancel_immediately_after_fetch(monkeypatch, tmp_path):
    cancel = threading.Event()

    def fake_fetch(*args, **kwargs):
        cancel.set()
        return "<EOH>\n<CALL:5>W1AW<QSO_DATE:8>20240101<TIME_ON:4>1200<BAND:3>20m<MODE:3>FT8<EOR>"

    monkeypatch.setattr(eqsl_core, "fetch_inbox_adif", fake_fetch)
    calls = []
    monkeypatch.setattr(eqsl_core, "download_card", lambda *a, **k: calls.append(1))
    result = run_download(
        object(),
        "LU1ABC",
        "pw",
        "",
        date(2024, 1, 1),
        date(2024, 12, 31),
        tmp_path,
        _options(),
        should_cancel=cancel.is_set,
    )
    assert result.cancelled is True
    assert calls == []
