"""Command-line interface tests."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

import eqsl_core
import eqsl_download

ROOT = Path(__file__).resolve().parents[1]


def _parse(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["eqsl_download.py", *argv])
    return eqsl_download.parse_args()


def test_year_shortcut(monkeypatch):
    args = _parse(monkeypatch, "--year", "2024")
    assert args.from_date.isoformat() == "2024-01-01"
    assert args.to_date.isoformat() == "2024-12-31"


def test_explicit_range(monkeypatch):
    args = _parse(monkeypatch, "--from", "2024-01-01", "--to", "2024-06-30")
    assert args.from_date.isoformat() == "2024-01-01"
    assert args.to_date.isoformat() == "2024-06-30"


def test_custom_dest(monkeypatch):
    args = _parse(monkeypatch, "--year", "2024", "--dest", "/tmp/cards")
    assert args.dest == Path("/tmp/cards")


@pytest.mark.parametrize(
    "argv",
    [
        (),  # no dates, not validate-only
        ("--from", "2024-01-01"),  # from without to
        ("--to", "2024-01-01"),  # to without from
        ("--year", "2024", "--from", "2024-01-01"),  # both shortcuts
        ("--year", "2024", "--workers", "0"),  # bad worker count
        ("--from", "2024-13-01", "--to", "2024-12-31"),  # invalid date
        ("--from", "2024-06-30", "--to", "2024-01-01"),  # reversed range
    ],
)
def test_invalid_arguments_exit(monkeypatch, argv):
    with pytest.raises(SystemExit):
        _parse(monkeypatch, *argv)


def test_validate_only_allows_missing_dates(monkeypatch):
    args = _parse(monkeypatch, "--validate-only")
    assert args.validate_only is True
    assert args.from_date is None


def _run_cli(*argv):
    return subprocess.run(
        [sys.executable, "eqsl_download.py", *argv],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _run_main(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["eqsl_download.py", *argv])
    return eqsl_download.main()


def test_validate_only_subprocess_reports_corrupt(tmp_path, jpeg_bytes):
    (tmp_path / "good-20240101_0000-X-20m-FT8.jpg").write_bytes(jpeg_bytes)
    (tmp_path / "bad-20240102_0000-Y-20m-FT8.jpg").write_bytes(b"broken")

    proc = _run_cli("--validate-only", "--dest", str(tmp_path))

    assert proc.returncode == 1
    assert "corrupt" in proc.stdout.lower()
    assert "bad-20240102_0000-Y-20m-FT8.jpg" in proc.stdout


def test_validate_only_subprocess_clean_exit_zero(tmp_path):
    proc = _run_cli("--validate-only", "--dest", str(tmp_path))
    assert proc.returncode == 0
    assert "total=0" in proc.stdout


def test_version_subprocess():
    proc = _run_cli("--version")
    assert proc.returncode == 0
    assert "eQSL Card Downloader" in proc.stdout
    assert (ROOT / "VERSION").read_text(encoding="utf-8").strip() in proc.stdout


def test_validate_only_writes_log_file(tmp_path):
    logfile = tmp_path / "validate.log"
    proc = _run_cli("--validate-only", "--dest", str(tmp_path), "--log-file", str(logfile))
    assert proc.returncode == 0
    assert logfile.exists()
    assert "validate-only" in logfile.read_text(encoding="utf-8")
    assert "validate-only" in proc.stdout


def test_validate_only_in_process_reports_corrupt_and_mismatch(monkeypatch, tmp_path, jpeg_bytes):
    (tmp_path / "good-20240101_0000-X-20m-FT8.jpg").write_bytes(jpeg_bytes)
    (tmp_path / "bad-20240102_0000-Y-20m-FT8.jpg").write_bytes(b"broken")
    (tmp_path / "mismatch-20240103_0000-Z-20m-FT8.png").write_bytes(jpeg_bytes)

    assert _run_main(monkeypatch, "--validate-only", "--dest", str(tmp_path)) == 1


def test_validate_only_in_process_empty(monkeypatch, tmp_path):
    assert _run_main(monkeypatch, "--validate-only", "--dest", str(tmp_path)) == 0


def test_validate_only_in_process_missing_destination(monkeypatch, tmp_path):
    missing = tmp_path / "missing"
    assert _run_main(monkeypatch, "--validate-only", "--dest", str(missing)) == 1


def test_normalize_extensions_in_process(monkeypatch, tmp_path, png_bytes):
    (tmp_path / "LU1-20240101_0000-X-20m-FT8.jpg").write_bytes(png_bytes)
    assert _run_main(monkeypatch, "--normalize-extensions", "--dest", str(tmp_path)) == 0
    assert (tmp_path / "LU1-20240101_0000-X-20m-FT8.png").exists()


def test_normalize_missing_destination_in_process(monkeypatch, tmp_path):
    missing = tmp_path / "missing"
    assert _run_main(monkeypatch, "--normalize-extensions", "--dest", str(missing)) == 1


def _patch_download_run(monkeypatch, tmp_path, adif_text, *extra_argv):
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "eqsl_download.py",
            "--year",
            "2024",
            "--dest",
            str(tmp_path),
            "--delay",
            str(eqsl_core.GET_DELAY_SEC),
            *extra_argv,
        ],
    )
    monkeypatch.setattr(eqsl_core, "_sleep_with_cancel", lambda seconds, should_cancel: True)
    monkeypatch.setattr(eqsl_download, "resolve_credentials", lambda args: ("LU1ABC", "pw", ""))
    monkeypatch.setattr(eqsl_core, "fetch_inbox_adif", lambda *a, **k: adif_text)


def test_main_reports_fetch_error(monkeypatch, tmp_path, sample_adif):
    _patch_download_run(monkeypatch, tmp_path, sample_adif)

    def boom(*args, **kwargs):
        raise eqsl_download.EQSLError("server said no")

    monkeypatch.setattr(eqsl_core, "fetch_inbox_adif", boom)
    assert eqsl_download.main() == 1


def test_main_handles_empty_adif(monkeypatch, tmp_path):
    _patch_download_run(monkeypatch, tmp_path, "<EOH>\n")
    assert eqsl_download.main() == 0


def test_main_treats_no_qsos_as_success(monkeypatch, tmp_path, sample_adif, capsys):
    _patch_download_run(monkeypatch, tmp_path, sample_adif)

    def no_qsos(*args, **kwargs):
        raise eqsl_download.EQSLNoQSOError("No QSOs were found")

    monkeypatch.setattr(eqsl_core, "fetch_inbox_adif", no_qsos)
    assert eqsl_download.main() == 0
    assert "Nothing to download" in capsys.readouterr().out
    assert not list(tmp_path.glob("eqsl_failed_*.txt"))


def test_main_reports_destination_creation_error(monkeypatch, tmp_path, sample_adif):
    _patch_download_run(monkeypatch, tmp_path / "new", sample_adif)

    def boom(*args, **kwargs):
        raise OSError("permission denied")

    monkeypatch.setattr(Path, "mkdir", boom)
    assert eqsl_download.main() == 1


def test_main_reports_unusable_log_file(monkeypatch, tmp_path, sample_adif):
    log_path = tmp_path / "logdir"
    log_path.mkdir()
    _patch_download_run(monkeypatch, tmp_path, sample_adif, "--log-file", str(log_path))
    assert eqsl_download.main() == 1


def test_dry_run_does_not_download(monkeypatch, tmp_path, sample_adif):
    _patch_download_run(monkeypatch, tmp_path, sample_adif, "--dry-run")
    calls = {"n": 0}

    def fake_download(*a, **k):
        calls["n"] += 1
        return True, "ok"

    monkeypatch.setattr(eqsl_core, "download_card", fake_download)
    assert eqsl_download.main() == 0
    assert calls["n"] == 0


def test_failed_downloads_are_exported(monkeypatch, tmp_path, sample_adif):
    _patch_download_run(monkeypatch, tmp_path, sample_adif)
    monkeypatch.setattr(eqsl_core, "download_card", lambda *a, **k: (False, "boom"))

    assert eqsl_download.main() == 1
    failures = list(tmp_path.glob("eqsl_failed_*.txt"))
    assert failures
    text = failures[0].read_text(encoding="utf-8")
    assert "LU1ABC-20240315_1423-W1AW-20m-FT8" in text


def test_download_creates_missing_destination(monkeypatch, tmp_path, sample_adif):
    dest = tmp_path / "nested" / "cards"
    _patch_download_run(monkeypatch, dest, sample_adif)

    def fake_download(session, u, p, qso, dest_dir, base, log=None, **kwargs):
        assert dest_dir.is_dir()
        (dest_dir / (base + ".jpg")).write_bytes(b"ok")
        return True, "ok"

    monkeypatch.setattr(eqsl_core, "download_card", fake_download)
    assert eqsl_download.main() == 0
    assert dest.is_dir()


def test_download_oserror_is_recorded_not_fatal(monkeypatch, tmp_path, sample_adif):
    _patch_download_run(monkeypatch, tmp_path, sample_adif)

    def fake_download(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(eqsl_core, "download_card", fake_download)
    assert eqsl_download.main() == 1
    assert list(tmp_path.glob("eqsl_failed_*.txt"))


def test_validate_only_missing_destination_fails(tmp_path):
    missing = tmp_path / "does-not-exist"
    proc = _run_cli("--validate-only", "--dest", str(missing))
    assert proc.returncode == 1
    assert "does not exist" in proc.stderr


def test_normalize_missing_destination_fails(tmp_path):
    missing = tmp_path / "does-not-exist"
    proc = _run_cli("--normalize-extensions", "--dest", str(missing))
    assert proc.returncode == 1
    assert "does not exist" in proc.stderr


def test_new_cli_flags(monkeypatch):
    args = _parse(
        monkeypatch,
        "--year",
        "2024",
        "--callsign",
        "LU1ABC",
        "--qth",
        "Home",
        "--password-stdin",
        "--retries",
        "3",
        "--delay",
        "12",
    )
    assert args.callsign == "LU1ABC"
    assert args.qth == "Home"
    assert args.password_stdin is True
    assert args.retries == 3
    assert args.delay == 12.0


@pytest.mark.parametrize(
    "argv",
    [
        ("--year", "2024", "--retries", "0"),
        ("--year", "2024", "--delay", "-1"),
        ("--year", "2024", "--delay", "0"),
        ("--year", "2024", "--delay", "9.9"),
    ],
)
def test_bad_retries_or_delay(monkeypatch, argv):
    with pytest.raises(SystemExit):
        _parse(monkeypatch, *argv)


def test_resolve_credentials_stdin(monkeypatch):
    import io
    from types import SimpleNamespace

    monkeypatch.setattr(sys, "stdin", io.StringIO("secret\n"))
    args = SimpleNamespace(password_stdin=True, callsign="LU1ABC", qth="Home")
    assert eqsl_download.resolve_credentials(args) == ("LU1ABC", "secret", "Home")


def test_resolve_credentials_stdin_requires_callsign(monkeypatch):
    import io
    from types import SimpleNamespace

    monkeypatch.setattr(sys, "stdin", io.StringIO("secret\n"))
    args = SimpleNamespace(password_stdin=True, callsign=None, qth=None)
    with pytest.raises(SystemExit):
        eqsl_download.resolve_credentials(args)


def test_resolve_credentials_interactive(monkeypatch):
    from types import SimpleNamespace

    answers = iter(["LU1ABC", "Home"])
    monkeypatch.setattr("builtins.input", lambda *a: next(answers))
    monkeypatch.setattr(eqsl_download.getpass, "getpass", lambda *a: "pw")
    args = SimpleNamespace(password_stdin=False, callsign=None, qth=None)
    assert eqsl_download.resolve_credentials(args) == ("LU1ABC", "pw", "Home")


def test_resolve_credentials_interactive_uses_flags(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(eqsl_download.getpass, "getpass", lambda *a: "pw")

    def no_input(*a):
        raise AssertionError("should not prompt")

    monkeypatch.setattr("builtins.input", no_input)
    args = SimpleNamespace(password_stdin=False, callsign="LU1ABC", qth="Home")
    assert eqsl_download.resolve_credentials(args) == ("LU1ABC", "pw", "Home")


def test_resolve_credentials_rejects_empty_stdin_password(monkeypatch):
    import io
    from types import SimpleNamespace

    monkeypatch.setattr(sys, "stdin", io.StringIO("\n"))
    args = SimpleNamespace(password_stdin=True, callsign="LU1ABC", qth=None)
    with pytest.raises(SystemExit):
        eqsl_download.resolve_credentials(args)


def test_resolve_credentials_rejects_empty_interactive_callsign(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr("builtins.input", lambda *a: "")
    args = SimpleNamespace(password_stdin=False, callsign=None, qth=None)
    with pytest.raises(SystemExit):
        eqsl_download.resolve_credentials(args)


def test_resolve_credentials_rejects_empty_interactive_password(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr("builtins.input", lambda *a: "LU1ABC")
    monkeypatch.setattr(eqsl_download.getpass, "getpass", lambda *a: "")
    args = SimpleNamespace(password_stdin=False, callsign=None, qth=None)
    with pytest.raises(SystemExit):
        eqsl_download.resolve_credentials(args)


def test_force_and_only_missing_are_exclusive(monkeypatch):
    with pytest.raises(SystemExit):
        _parse(monkeypatch, "--year", "2024", "--force", "--only-missing")


@pytest.mark.parametrize(
    "argv",
    [
        ("--validate-only", "--normalize-extensions"),
        ("--validate-only", "--force"),
        ("--validate-only", "--only-missing"),
        ("--validate-only", "--dry-run"),
        ("--normalize-extensions", "--force"),
        ("--normalize-extensions", "--only-missing"),
        ("--normalize-extensions", "--year", "2024"),
        ("--normalize-extensions", "--from", "2024-01-01", "--to", "2024-12-31"),
    ],
)
def test_ignored_flag_combinations_are_rejected(monkeypatch, argv):
    with pytest.raises(SystemExit):
        _parse(monkeypatch, *argv)


_NAME_A = "LU1ABC-20240315_1423-W1AW-20m-FT8.jpg"
_NAME_B = "LU1ABC-20240316_1423-LU1ABC-40m-JT65.jpg"
_BASE_A = _NAME_A[:-4]
_BASE_B = _NAME_B[:-4]


def test_force_redownloads_even_when_valid(monkeypatch, tmp_path, sample_adif, jpeg_bytes):
    (tmp_path / _NAME_A).write_bytes(jpeg_bytes)
    _patch_download_run(monkeypatch, tmp_path, sample_adif, "--force")
    calls = []

    def fake_download(session, u, p, qso, dest_dir, base, log=None, **kwargs):
        calls.append(base)
        (dest_dir / (base + ".jpg")).write_bytes(jpeg_bytes)
        return True, "ok"

    monkeypatch.setattr(eqsl_core, "download_card", fake_download)
    assert eqsl_download.main() == 0
    assert set(calls) == {_BASE_A, _BASE_B}


def test_only_missing_skips_valid(monkeypatch, tmp_path, sample_adif, jpeg_bytes):
    (tmp_path / _NAME_A).write_bytes(jpeg_bytes)  # valid, must be skipped
    _patch_download_run(monkeypatch, tmp_path, sample_adif, "--only-missing")
    calls = []

    def fake_download(session, u, p, qso, dest_dir, base, log=None, **kwargs):
        calls.append(base)
        (dest_dir / (base + ".jpg")).write_bytes(jpeg_bytes)
        return True, "ok"

    monkeypatch.setattr(eqsl_core, "download_card", fake_download)
    assert eqsl_download.main() == 0
    assert calls == [_BASE_B]


def test_only_missing_does_not_redownload_corrupt(monkeypatch, tmp_path, sample_adif, jpeg_bytes):
    (tmp_path / _NAME_A).write_bytes(jpeg_bytes)  # valid
    (tmp_path / _NAME_B).write_bytes(b"broken")  # corrupt -> left untouched
    _patch_download_run(monkeypatch, tmp_path, sample_adif, "--only-missing")
    calls = []

    def fake_download(session, u, p, qso, dest_dir, base, log=None, **kwargs):
        calls.append(base)
        (dest_dir / (base + ".jpg")).write_bytes(jpeg_bytes)
        return True, "ok"

    monkeypatch.setattr(eqsl_core, "download_card", fake_download)
    assert eqsl_download.main() == 0
    assert calls == []
    assert (tmp_path / _NAME_B).read_bytes() == b"broken"


def test_quiet_flag_parse(monkeypatch):
    args = _parse(monkeypatch, "--year", "2024", "--quiet")
    assert args.quiet is True


def test_quiet_validate_only_prints_summary_only(tmp_path):
    proc = _run_cli("--validate-only", "--dest", str(tmp_path), "--quiet")
    assert proc.returncode == 0
    assert "Done. validate_only" in proc.stdout
    assert "files to check" not in proc.stdout


def test_normalize_extensions_cli(tmp_path, png_bytes):
    (tmp_path / "LU1-20240101_0000-X-20m-FT8.jpg").write_bytes(png_bytes)
    proc = _run_cli("--normalize-extensions", "--dest", str(tmp_path))
    assert proc.returncode == 0
    assert "renamed=1" in proc.stdout
    assert (tmp_path / "LU1-20240101_0000-X-20m-FT8.png").exists()


def test_validate_only_reports_extension_mismatch(tmp_path, jpeg_bytes):
    (tmp_path / "LU1-20240101_0000-X-20m-FT8.png").write_bytes(jpeg_bytes)
    proc = _run_cli("--validate-only", "--dest", str(tmp_path))
    assert proc.returncode == 0
    assert "extension mismatches" in proc.stdout
    assert "-> .jpg" in proc.stdout


def test_normalize_reports_would_rename_in_dry_run(tmp_path, png_bytes):
    (tmp_path / "LU1-20240101_0000-X-20m-FT8.jpg").write_bytes(png_bytes)
    proc = _run_cli("--normalize-extensions", "--dry-run", "--dest", str(tmp_path))
    assert proc.returncode == 0
    assert "would_rename=1" in proc.stdout


def test_normalize_invalid_file_returns_one(tmp_path):
    (tmp_path / "LU1-20240101_0000-X-20m-FT8.jpg").write_bytes(b"\xff\xd8\xff\xe0broken")
    proc = _run_cli("--normalize-extensions", "--dest", str(tmp_path))
    assert proc.returncode == 1
    assert "invalid=1" in proc.stdout


def test_dry_run_does_not_create_missing_destination(monkeypatch, tmp_path, sample_adif):
    dest = tmp_path / "missing" / "cards"
    _patch_download_run(monkeypatch, dest, sample_adif, "--dry-run")
    assert eqsl_download.main() == 0
    assert not dest.exists()


@pytest.mark.parametrize("value", ["nan", "inf", "-inf"])
def test_delay_must_be_finite(monkeypatch, value):
    with pytest.raises(SystemExit):
        _parse(monkeypatch, "--year", "2024", "--delay", value)


def test_resolve_credentials_stdin_strips_crlf(monkeypatch):
    import io
    from types import SimpleNamespace

    monkeypatch.setattr(sys, "stdin", io.StringIO("secret\r\n"))
    args = SimpleNamespace(password_stdin=True, callsign="LU1ABC", qth="Home")
    assert eqsl_download.resolve_credentials(args) == ("LU1ABC", "secret", "Home")


def test_main_error_is_written_to_log_file(monkeypatch, tmp_path, sample_adif):
    logfile = tmp_path / "run.log"
    _patch_download_run(monkeypatch, tmp_path, sample_adif, "--log-file", str(logfile))

    def boom(*args, **kwargs):
        raise eqsl_download.EQSLError(
            "failed https://www.eqsl.cc/x?Username=LU1ABC&Password=SUPERSECRET"
        )

    monkeypatch.setattr(eqsl_core, "fetch_inbox_adif", boom)
    assert eqsl_download.main() == 1
    text = logfile.read_text(encoding="utf-8")
    assert "SUPERSECRET" not in text
    assert "Password=***" in text


def test_validate_only_with_date_filter(monkeypatch, tmp_path, jpeg_bytes, capsys):
    old = tmp_path / "LU1-20230101_0000-X-20m-FT8.jpg"
    new = tmp_path / "LU1-20240101_0000-X-20m-FT8.jpg"
    old.write_bytes(jpeg_bytes)
    new.write_bytes(jpeg_bytes)
    assert (
        _run_main(
            monkeypatch,
            "--validate-only",
            "--dest",
            str(tmp_path),
            "--from",
            "2024-01-01",
            "--to",
            "2024-12-31",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "total=1" in out


def test_quiet_download_prints_summary_only(monkeypatch, tmp_path, sample_adif, jpeg_bytes, capsys):
    _patch_download_run(monkeypatch, tmp_path, sample_adif, "--quiet")

    def fake_download(session, u, p, qso, dest_dir, base, log=None, **kwargs):
        (dest_dir / (base + ".jpg")).write_bytes(jpeg_bytes)
        return True, "ok"

    monkeypatch.setattr(eqsl_core, "download_card", fake_download)
    assert eqsl_download.main() == 0
    out = capsys.readouterr().out
    assert "Done. downloaded=2" in out


def test_validate_only_does_not_suggest_normalize_for_corrupt_file(tmp_path):
    (tmp_path / "LU1-20240101_0000-X-20m-FT8.png").write_bytes(b"\xff\xd8\xff\xe0broken")
    proc = _run_cli("--validate-only", "--dest", str(tmp_path))
    assert proc.returncode == 1
    assert "corrupt" in proc.stdout.lower()
    assert "extension mismatches" not in proc.stdout


def test_keyboard_interrupt_is_reported_cleanly(monkeypatch, tmp_path, sample_adif, capsys):
    _patch_download_run(monkeypatch, tmp_path, sample_adif)

    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(eqsl_download, "run_download", interrupt)
    assert eqsl_download.main() == 1
    assert "Cancelled by user." in capsys.readouterr().out
