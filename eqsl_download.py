#!/usr/bin/env python3
"""Download eQSL.cc QSL card images for a date range (command line).

Uses the official DownloadInBox + GeteQSL API. Skips files that already
exist in the destination folder, re-downloads corrupt ones, and rate-limits
GeteQSL to under 6 requests/minute. Accepts JPEG or PNG payloads.

All download/parse/validation logic lives in :mod:`eqsl_core`; this module only
handles the command-line interface.
"""

from __future__ import annotations

import argparse
import getpass
import math
import multiprocessing
import shutil
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Optional

import requests

from eqsl_core import (
    DEFAULT_SCAN_WORKERS,
    GET_DELAY_SEC,
    MIN_GET_DELAY_SEC,
    EQSLError,
    EQSLNoQSOError,
    DownloadOptions,
    extension_mismatch,
    get_version,
    list_local_images,
    make_session,
    normalize_extensions,
    run_download,
    sanitize_error,
    validate_local_paths,
)

SCRIPT_DIR = Path(__file__).resolve().parent
# In a frozen AppImage the script directory is read-only; use the current
# directory for the CLI unless the user passes --dest explicitly.
DEFAULT_DEST = Path.cwd() if getattr(sys, "frozen", False) else SCRIPT_DIR


class ProgressBar:
    """Single-line progress bar (stdlib), similar to pip's style."""

    def __init__(self, total: int, width: int = 36, enabled: bool = True) -> None:
        self.total = max(int(total), 0)
        self.width = width
        self.current = 0
        self._last_len = 0
        self.enabled = enabled

    def _render(self, current: int, suffix: str = "") -> str:
        total = self.total if self.total > 0 else 1
        cur = min(max(current, 0), total) if self.total > 0 else current
        pct = 100 * cur // total if self.total > 0 else 100
        filled = self.width * cur // total if self.total > 0 else self.width
        bar = "#" * filled + "-" * (self.width - filled)
        if self.total > 0:
            core = f"  {bar} {pct:3d}% {cur}/{self.total}"
        else:
            core = f"  {bar} {cur}"
        if suffix:
            core = f"{core} | {suffix}"
        cols = shutil.get_terminal_size((100, 20)).columns
        max_len = max(cols - 1, 40)
        if len(core) > max_len:
            core = core[: max_len - 3] + "..."
        return core

    def update(self, current: int, suffix: str = "") -> None:
        self.current = current
        if not self.enabled:
            return
        line = self._render(current, suffix)
        pad = max(self._last_len - len(line), 0)
        sys.stdout.write("\r" + line + (" " * pad))
        sys.stdout.flush()
        self._last_len = len(line)

    def note(self, message: str) -> None:
        """Print a message on its own line (clears the bar line first)."""
        if not self.enabled:
            print(f"  {message}")
            return
        sys.stdout.write("\r" + (" " * self._last_len) + "\r")
        print(f"  {message}")
        self._last_len = 0
        sys.stdout.flush()

    def finish(self, suffix: str = "") -> None:
        if not self.enabled:
            return
        if self.total > 0:
            self.update(self.total, suffix)
        else:
            self.update(self.current, suffix)
        sys.stdout.write("\n")
        sys.stdout.flush()
        self._last_len = 0


class DownloadProgress:
    """Route stage-aware core progress events to one terminal bar per stage."""

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled
        self.stage: Optional[str] = None
        self.bar: Optional[ProgressBar] = None

    def __call__(self, stage: str, done: int, total: int, text: str) -> None:
        if not self.enabled:
            return
        if stage != self.stage:
            if self.bar is not None:
                self.bar.finish()
            self.bar = ProgressBar(total)
            self.stage = stage
        self.bar.update(done, text)

    def finish(self) -> None:
        if self.bar is not None:
            self.bar.finish()
            self.bar = None
            self.stage = None


class Logger:
    """Console logger that optionally mirrors every line to a file.

    With ``quiet`` only ``summary()`` lines reach the console (errors are
    printed separately by the caller); the log file still gets everything.
    """

    def __init__(self, path: Optional[Path] = None, quiet: bool = False) -> None:
        self._fh = None
        self.quiet = quiet
        if path is not None:
            path = path.expanduser()
            path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = open(path, "a", encoding="utf-8")

    def _write(self, message: str) -> None:
        if self._fh is not None:
            try:
                stamp = datetime.now().isoformat(timespec="seconds")
                self._fh.write(f"{stamp} {message}\n")
                self._fh.flush()
            except OSError:
                pass

    def __call__(self, message: str = "") -> None:
        if not self.quiet:
            print(message)
        self._write(message)

    def summary(self, message: str = "") -> None:
        """Always print (even in quiet mode) and mirror to the log file."""
        print(message)
        self._write(message)

    def error(self, message: str) -> None:
        """Print an error to stderr and mirror it to the log file."""
        print(message, file=sys.stderr)
        self._write(message)

    def close(self) -> None:
        if self._fh is not None:
            try:
                self._fh.close()
            except OSError:
                pass
            self._fh = None


def prompt_credentials() -> tuple[str, str, str]:
    callsign = input("Callsign: ").strip()
    if not callsign:
        sys.exit("Callsign is required.")
    password = getpass.getpass("Password: ")
    if not password:
        sys.exit("Password is required.")
    qth = input("QTH Nickname (optional, Enter to skip): ").strip()
    return callsign, password, qth


def resolve_credentials(args: argparse.Namespace) -> tuple[str, str, str]:
    """Get credentials from flags/stdin or fall back to interactive prompts.

    ``--password-stdin`` makes the run fully non-interactive: ``--callsign`` is
    then required and the QTH nickname is optional (no prompt).
    """
    if args.password_stdin:
        callsign = (args.callsign or "").strip()
        if not callsign:
            sys.exit("--callsign is required with --password-stdin.")
        password = sys.stdin.readline().rstrip("\r\n")
        if not password:
            sys.exit("Password is required (read from stdin).")
        return callsign, password, (args.qth or "").strip()

    callsign = (args.callsign or "").strip() or input("Callsign: ").strip()
    if not callsign:
        sys.exit("Callsign is required.")
    password = getpass.getpass("Password: ")
    if not password:
        sys.exit("Password is required.")
    if args.qth is not None:
        qth = args.qth.strip()
    else:
        qth = input("QTH Nickname (optional, Enter to skip): ").strip()
    return callsign, password, qth


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Download eQSL.cc card images for a QSO date range.")
    p.add_argument(
        "--version",
        action="version",
        version=f"eQSL Card Downloader {get_version()}",
    )
    p.add_argument("--year", type=int, help="Shortcut: that calendar year")
    p.add_argument("--from", dest="date_from", metavar="YYYY-MM-DD", help="Start QSO date")
    p.add_argument("--to", dest="date_to", metavar="YYYY-MM-DD", help="End QSO date")
    p.add_argument(
        "--dest",
        type=Path,
        default=DEFAULT_DEST,
        metavar="DIR",
        help=f"Destination folder for card images (default: {DEFAULT_DEST})",
    )
    p.add_argument(
        "--validate-only",
        action="store_true",
        help="Validate local card images only (no login, no download). Dates optional.",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview: list pending cards (or files to rename) without changing anything.",
    )
    select = p.add_mutually_exclusive_group()
    select.add_argument(
        "--force",
        action="store_true",
        help="Re-download every card, ignoring valid files already on disk.",
    )
    select.add_argument(
        "--only-missing",
        action="store_true",
        help="Download only absent cards (leave corrupt files untouched).",
    )
    p.add_argument(
        "--normalize-extensions",
        action="store_true",
        help="Rename cards so the extension matches the real image format "
        "(combine with --dry-run to preview).",
    )
    p.add_argument(
        "--log-file",
        type=Path,
        default=None,
        metavar="PATH",
        help="Append a timestamped log of the run to PATH.",
    )
    p.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress progress bars and step messages (errors and the final summary still print).",
    )
    p.add_argument(
        "--workers",
        type=int,
        default=DEFAULT_SCAN_WORKERS,
        metavar="N",
        help=f"Processes for local image validation (default: {DEFAULT_SCAN_WORKERS})",
    )
    p.add_argument(
        "--callsign",
        metavar="CALL",
        help="eQSL callsign (default: prompt). Required with --password-stdin.",
    )
    p.add_argument(
        "--qth",
        metavar="NAME",
        help="QTH nickname (optional; no prompt when given).",
    )
    p.add_argument(
        "--password-stdin",
        action="store_true",
        help="Read the password from the first line of stdin (non-interactive).",
    )
    p.add_argument(
        "--retries",
        type=int,
        default=2,
        metavar="N",
        help="Attempts per card when GeteQSL throttles or returns no image (default: 2)",
    )
    p.add_argument(
        "--delay",
        type=float,
        default=float(GET_DELAY_SEC),
        metavar="SECONDS",
        help=(
            f"Delay between GeteQSL calls in seconds "
            f"(default: {GET_DELAY_SEC}, minimum: {MIN_GET_DELAY_SEC})"
        ),
    )
    args = p.parse_args()

    if args.workers < 1:
        p.error("--workers must be >= 1")
    if args.retries < 1:
        p.error("--retries must be >= 1")
    if not math.isfinite(args.delay) or args.delay < MIN_GET_DELAY_SEC:
        p.error(f"--delay must be a finite value >= {MIN_GET_DELAY_SEC} seconds")

    if args.validate_only and args.normalize_extensions:
        p.error("--validate-only and --normalize-extensions are mutually exclusive.")
    if args.validate_only and (args.force or args.only_missing):
        p.error("--force/--only-missing only apply to download runs.")
    if args.normalize_extensions and (args.force or args.only_missing):
        p.error("--force/--only-missing cannot be combined with --normalize-extensions.")
    if args.validate_only and args.dry_run:
        p.error("--dry-run only applies to download runs or --normalize-extensions.")
    if args.normalize_extensions and (args.year is not None or args.date_from or args.date_to):
        p.error("--normalize-extensions is folder-wide and does not accept a date range.")

    if args.year is not None:
        if args.date_from or args.date_to:
            p.error("Use either --year or --from/--to, not both.")
        args.date_from = f"{args.year:04d}-01-01"
        args.date_to = f"{args.year:04d}-12-31"

    has_from = bool(args.date_from)
    has_to = bool(args.date_to)
    if has_from ^ has_to:
        p.error("Provide both --from and --to, or neither (with --validate-only).")

    if not args.validate_only and not args.normalize_extensions and not (has_from and has_to):
        p.error(
            "Provide --year YEAR or both --from and --to "
            "(unless --validate-only or --normalize-extensions)."
        )

    args.from_date: Optional[date] = None
    args.to_date: Optional[date] = None
    if has_from and has_to:
        try:
            d_from = datetime.strptime(args.date_from, "%Y-%m-%d").date()
            d_to = datetime.strptime(args.date_to, "%Y-%m-%d").date()
        except ValueError as exc:
            p.error(f"Invalid date: {exc}")
        if d_to < d_from:
            p.error("--to must be on or after --from.")
        args.from_date = d_from
        args.to_date = d_to

    return args


def run_validate_only(args: argparse.Namespace, log: Logger) -> int:
    """Local-only validation: no credentials, no ADIF, no download."""
    dest: Path = args.dest.expanduser()
    if not dest.is_dir():
        print(f"Destination folder does not exist: {dest}", file=sys.stderr)
        return 1
    log(f"[validate-only] Scanning local images in {dest} (no login / no download)")
    if args.from_date and args.to_date:
        log(f"  QSO date filter: {args.from_date} .. {args.to_date}")
    else:
        log("  no date filter (all image files in the folder)")

    paths = list_local_images(dest, args.from_date, args.to_date)
    log(f"  files to check: {len(paths)}")

    if not paths:
        log("  no image files to validate")
        log.summary("Done. validate_only ok=0 corrupt=0 mismatches=0 total=0")
        return 0

    log(f"  validating images (JPEG/PNG, {args.workers} processes) ...")
    bar = ProgressBar(len(paths), enabled=not args.quiet)
    ok, corrupt, corrupt_names = validate_local_paths(
        paths, args.workers, progress=lambda d, t, s: bar.update(d, s)
    )
    bar.finish(f"ok={ok} corrupt={corrupt}")

    if corrupt_names:
        log(f"  corrupt ({len(corrupt_names)}):")
        for name in sorted(corrupt_names):
            log(f"    {name}")

    corrupt_set = set(corrupt_names)
    mismatches = [
        (path.name, want)
        for path in paths
        if path.name not in corrupt_set and (want := extension_mismatch(path)) is not None
    ]
    if mismatches:
        log(f"  extension mismatches ({len(mismatches)}) - run --normalize-extensions to fix:")
        for name, want in mismatches:
            log(f"    {name} -> {want}")

    log.summary(
        f"Done. validate_only ok={ok} corrupt={corrupt} "
        f"mismatches={len(mismatches)} total={len(paths)}"
    )
    return 1 if corrupt else 0


def run_normalize_extensions(args: argparse.Namespace, log: Logger) -> int:
    """Rename card files so their extension matches the real image content."""
    dest: Path = args.dest.expanduser()
    if not dest.is_dir():
        print(f"Destination folder does not exist: {dest}", file=sys.stderr)
        return 1
    log(f"[normalize] Checking image extensions in {dest} ...")
    if args.dry_run:
        log("  dry run: no files will be renamed")
    stats = normalize_extensions(dest, dry_run=args.dry_run, log=log)
    if not stats["checked"]:
        log.summary("Done. normalize checked=0 renamed=0")
        return 0
    log.summary(
        f"Done. normalize checked={stats['checked']} renamed={stats['renamed']} "
        f"would_rename={stats['would_rename']} ok={stats['ok']} "
        f"conflicts={stats['conflicts']} unsupported={stats['unsupported']} "
        f"invalid={stats['invalid']} unreadable={stats['unreadable']} "
        f"errors={stats['errors']}"
    )
    return (
        1 if stats["conflicts"] or stats["errors"] or stats["invalid"] or stats["unreadable"] else 0
    )


def main() -> int:
    args = parse_args()
    args.dest = args.dest.expanduser()
    dest: Path = args.dest
    try:
        log = Logger(args.log_file, quiet=args.quiet)
    except OSError as exc:
        print(f"Could not open log file: {exc}", file=sys.stderr)
        return 1

    try:
        if args.validate_only:
            return run_validate_only(args, log)
        if args.normalize_extensions:
            return run_normalize_extensions(args, log)

        if args.from_date is None or args.to_date is None:
            print("Internal error: missing date range.", file=sys.stderr)
            return 1
        username, password, qth = resolve_credentials(args)
        if not args.dry_run:
            try:
                dest.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                print(f"Could not create destination folder {dest}: {exc}", file=sys.stderr)
                return 1

        session = make_session()
        options = DownloadOptions(
            force=args.force,
            only_missing=args.only_missing,
            dry_run=args.dry_run,
            retries=args.retries,
            delay=args.delay,
            workers=args.workers,
        )
        progress = DownloadProgress(enabled=not args.quiet)

        try:
            result = run_download(
                session,
                username,
                password,
                qth,
                args.from_date,
                args.to_date,
                dest,
                options,
                log=log,
                progress=progress,
            )
        except EQSLNoQSOError:
            progress.finish()
            log.summary("Nothing to download: no QSOs found for the selected date range.")
            return 0
        except (requests.RequestException, EQSLError, OSError, ValueError) as exc:
            progress.finish()
            message = sanitize_error(str(exc))
            if password:
                message = message.replace(password, "***")
            log.error(message)
            return 1
        except KeyboardInterrupt:
            progress.finish()
            log.summary("Cancelled by user.")
            return 1
        progress.finish()

        if args.dry_run:
            log.summary(f"[dry-run] pending={result.pending} total_unique={result.total}")
            return 0
        if result.cancelled:
            log.summary(
                f"Cancelled. downloaded={result.downloaded} pending={result.pending} "
                f"skipped={result.skipped} corrupt_found={result.corrupt} "
                f"failed={result.failed_count} total_unique={result.total}"
            )
            return 1
        failures_error = (
            f" failures_error={result.failures_error!r}" if result.failures_error else ""
        )
        log.summary(
            f"Done. downloaded={result.downloaded} skipped={result.skipped} "
            f"corrupt_found={result.corrupt} failed={result.failed_count} "
            f"total_unique={result.total}{failures_error}"
        )
        return 1 if result.failed_count else 0
    finally:
        log.close()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
