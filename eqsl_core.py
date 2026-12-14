#!/usr/bin/env python3
"""Reusable core logic for the eQSL.cc card downloader.

Presentation-free: no argparse, no input()/getpass, no sys.exit. All terminal
or GUI output is emitted through optional callbacks so both the CLI
(``eqsl_download.py``) and the GUI (``eqsl_gui.py``) can share this module.
"""

from __future__ import annotations

import io
import math
import multiprocessing
import os
import re
import struct
import sys
import time
import warnings
import zlib
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date, datetime
from html import unescape
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urljoin, urlsplit

import requests
from PIL import Image
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

BASE = "https://www.eqsl.cc"
DOWNLOAD_INBOX = f"{BASE}/qslcard/DownloadInBox.cfm"
GET_EQSL = f"{BASE}/qslcard/GeteQSL.cfm"

# Official limit is slower than 6/min; 11s ≈ 5.4/min.
GET_DELAY_SEC = 11
MIN_GET_DELAY_SEC = 10
THROTTLE_WAIT_SEC = 20
DEFAULT_SCAN_WORKERS = max(1, min(8, os.cpu_count() or 4))

# Retry policy for transient network failures (all calls are idempotent GETs).
RETRY_TOTAL = 4
RETRY_BACKOFF_FACTOR = 0.5
RETRY_STATUS_FORCELIST = (429, 500, 502, 503, 504)

USER_AGENT = "fer-eqsl-downloader/1.0 (personal use; rate-limited)"

# Refuse to fully decode images above this pixel count (decompression-bomb guard).
MAX_IMAGE_PIXELS = 25_000_000
MAX_COLLISION_LOG_LINES = 10

# ``spawn`` is the portable choice and avoids forking a process that already
# holds threads (the GUI runs its worker in a thread). Required for frozen
# builds on Windows/macOS and safe everywhere.
MP_CONTEXT = multiprocessing.get_context("spawn")

# Callback signatures (all optional).
LogFn = Callable[[str], None]
# progress(done, total, text); total == 0 means "unknown / indeterminate".
ProgressFn = Callable[[int, int, str], None]
# download_progress(stage, done, total, text); stage is fetch|scan|download|retry.
DownloadProgressFn = Callable[[str, int, int, str], None]
ShouldCancelFn = Callable[[], bool]

ADIF_TAG_RE = re.compile(
    r"<([A-Z0-9_]+)(?::(\d+)(?::[A-Z])?)?>([^<]*)",
    re.IGNORECASE,
)
IMG_SRC_RE = re.compile(
    r"""<img[^>]+src\s*=\s*["']?([^"'\s>]*CFFileServlet/_cf_image/[^"'\s>]+)["']?""",
    re.IGNORECASE,
)
HREF_ADI_RE = re.compile(
    r"""href\s*=\s*["']?([^"'\s>]+\.(?:adi|txt)(?:\?[^"'\s>]*)?)["']?""",
    re.IGNORECASE,
)
# MYCALL-YYYYMMDD_HHMM-THEIRCALL-band-MODE.<jpg|png>
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png")
IMAGE_EXT_BY_KIND = {"jpeg": ".jpg", "png": ".png"}
# Extensions that are acceptable on disk for a given content kind.
ALLOWED_EXT_BY_KIND = {"jpeg": (".jpg", ".jpeg"), "png": (".png",)}

LOCAL_IMAGE_DATE_RE = re.compile(
    r"^.+?-(\d{8})_\d{4}-.+\.(?:jpe?g|png)$",
    re.IGNORECASE,
)
# Backwards-compatible alias for older imports.
LOCAL_JPG_DATE_RE = LOCAL_IMAGE_DATE_RE

# Phrases that indicate eQSL rejected the credentials (login page / error).
AUTH_ERROR_RE = re.compile(
    r"(invalid|incorrect|wrong|bad)\s+(user\s*name|username|password|login|callsign)"
    r"|login\s+(failed|error|invalid)"
    r"|not\s+(a\s+)?valid\s+(user\s*name|username|password|login)"
    r"|must\s+(be\s+)?log(?:ged)?\s*in"
    r"|no\s+match\s+on\s+.*(?:eqsl[_ ]?user|eqsl[_ ]?pswd|username|password)"
    r"|(?:e?qsl)[_ ]?(?:user(?:name)?|pswd|password)",
    re.IGNORECASE,
)

# Phrases that indicate the range simply has no matching QSOs.
NO_QSO_RE = re.compile(
    r"no\s+(?:matching\s+|new\s+|incoming\s+)?"
    r"(?:qso|qsos|records?|matches|log\s*entries|eqsls?|(?:qsl\s+)?cards?|confirmations?)"
    r"|nothing\s+(?:was\s+)?found"
    r"|no\s+(?:data|results?)\s+(?:found|available)",
    re.IGNORECASE,
)

# Query parameters that must never be echoed back in errors or logs.
_SECRET_QUERY_RE = re.compile(r"(?i)\b(password|pswd|username|user|qthnickname)=([^&\s)\]>]+)")

_SCRIPT_STYLE_RE = re.compile(r"(?is)<(script|style)[^>]*>.*?</\1>")
_TAG_RE = re.compile(r"(?s)<[^>]+>")


class EQSLError(RuntimeError):
    """Raised for expected, user-facing failures (bad login, HTML changes...)."""


class EQSLAuthError(EQSLError):
    """Raised when eQSL rejects the supplied credentials."""


class EQSLNoQSOError(EQSLError):
    """Raised when the selected range contains no matching QSOs."""


def _visible_text(markup: str) -> str:
    """Strip tags/scripts and collapse whitespace for a readable snippet."""
    text = _SCRIPT_STYLE_RE.sub(" ", markup)
    text = _TAG_RE.sub(" ", text)
    text = unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _log(log: Optional[LogFn], message: str) -> None:
    if log is not None:
        log(message)


def sanitize_error(message: str) -> str:
    """Redact credential-like query values from errors before display/logging."""
    return _SECRET_QUERY_RE.sub(lambda match: f"{match.group(1)}=***", message)


def _sanitize_exception(exc: BaseException, password: str = "") -> None:
    """Redact secrets from an exception message and its attached URL objects."""
    message = sanitize_error(str(exc))
    if password:
        message = message.replace(password, "***")
    if exc.args:
        exc.args = (message, *exc.args[1:])
    else:
        exc.args = (message,)

    seen: set[int] = set()
    response = getattr(exc, "response", None)
    candidates = [getattr(exc, "request", None), response, getattr(response, "request", None)]
    for obj in candidates:
        if obj is None or id(obj) in seen:
            continue
        seen.add(id(obj))
        url = getattr(obj, "url", None)
        if isinstance(url, str):
            redacted = sanitize_error(url)
            if password:
                redacted = redacted.replace(password, "***")
            try:
                obj.url = redacted
            except Exception:
                pass


def _raise_for_status(response: requests.Response, password: str = "") -> None:
    """``response.raise_for_status()`` with credential-like URL values redacted.

    The HTTP exception type is preserved so callers can still distinguish
    network/HTTP failures from filesystem errors.
    """
    try:
        response.raise_for_status()
    except requests.HTTPError as exc:
        _sanitize_exception(exc, password)
        raise


def _http_get(
    session: requests.Session,
    url: str,
    *,
    password: str = "",
    **kwargs,
) -> requests.Response:
    """GET with credential redaction on both network and HTTP exceptions."""
    try:
        response = session.get(url, **kwargs)
    except requests.RequestException as exc:
        _sanitize_exception(exc, password)
        raise
    _raise_for_status(response, password)
    return response


def _resolve_adif_url(page_url: str, link: str) -> str:
    """Resolve eQSL's ADIF link, normalising HTML entities and backslashes."""
    link = unescape(link).strip().replace("\\", "/")
    return urljoin(page_url, link)


def _is_allowed_eqsl_url(url: str) -> bool:
    """Only follow HTTP(S) links that stay on eQSL.cc."""
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    if parsed.scheme.lower() not in {"http", "https"}:
        return False
    host = (parsed.hostname or "").lower()
    return host == "eqsl.cc" or host.endswith(".eqsl.cc")


def get_version() -> str:
    """Application version, read from the bundled VERSION file when present."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    try:
        return (base / "VERSION").read_text(encoding="utf-8").strip() or "0.0.0"
    except OSError:
        return "0.0.0"


@dataclass
class QSO:
    call: str
    qso_date: str  # YYYYMMDD
    time_on: str  # HHMM or HHMMSS
    band: str
    mode: str
    submode: str = ""

    @property
    def time_hhmm(self) -> str:
        t = self.time_on.strip()
        if len(t) >= 4:
            return t[:4]
        return t.zfill(4)

    def get_mode(self) -> str:
        """Mode for GeteQSL: major mode for JT65/JT9 submodes."""
        sub = (self.submode or "").upper()
        mode = (self.mode or "").upper()
        if sub.startswith("JT65") or mode.startswith("JT65"):
            return "JT65"
        if sub.startswith("JT9") or mode.startswith("JT9"):
            return "JT9"
        return self.mode or self.submode

    def base_name(self, mycall: str) -> str:
        """Canonical QSO identity: filename without extension."""
        my = sanitize_call(mycall)
        their = sanitize_call(self.call)
        band = _sanitize_name_part(self.band.lower())
        mode = _sanitize_name_part(self.get_mode())
        qso_date = _sanitize_name_part(self.qso_date)
        time_hhmm = _sanitize_name_part(self.time_hhmm)
        return f"{my}-{qso_date}_{time_hhmm}-{their}-{band}-{mode}"

    def filename(self, mycall: str) -> str:
        """Legacy helper; the real extension depends on the downloaded bytes."""
        return self.base_name(mycall) + ".jpg"


@dataclass(frozen=True)
class DownloadOptions:
    """Options for one download run (shared by CLI and GUI)."""

    force: bool = False
    only_missing: bool = False
    dry_run: bool = False
    retries: int = 2
    delay: float = float(GET_DELAY_SEC)
    workers: int = DEFAULT_SCAN_WORKERS

    def __post_init__(self) -> None:
        if self.retries < 1:
            raise ValueError("retries must be >= 1")
        if not math.isfinite(self.delay) or self.delay < 0:
            raise ValueError("delay must be a finite value >= 0")
        if self.workers < 1:
            raise ValueError("workers must be >= 1")
        if self.force and self.only_missing:
            raise ValueError("force and only_missing are mutually exclusive")


@dataclass
class DownloadResult:
    """Outcome of a download run, shared by CLI and GUI."""

    downloaded: int = 0
    skipped: int = 0
    corrupt: int = 0
    missing: int = 0
    failed: list[tuple[str, QSO, str]] = field(default_factory=list)
    total: int = 0
    pending: int = 0
    cancelled: bool = False
    failures_file: Optional[Path] = None
    failures_error: Optional[str] = None

    @property
    def failed_count(self) -> int:
        return len(self.failed)

    def as_summary(self, dest: Path) -> dict:
        """Summary dictionary consumed by the GUI (and available to other callers)."""
        return {
            "kind": "download",
            "downloaded": self.downloaded,
            "skipped": self.skipped,
            "corrupt": self.corrupt,
            "missing": self.missing,
            "failed": self.failed_count,
            "total": self.total,
            "pending": self.pending,
            "cancelled": self.cancelled,
            "failures_file": str(self.failures_file) if self.failures_file else "",
            "failures_error": self.failures_error or "",
            "dest": str(dest),
        }


_INVALID_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')


def _sanitize_name_part(value: str) -> str:
    """Make a string safe as a filename component on Linux and Windows."""
    cleaned = _INVALID_FILENAME_RE.sub("_", str(value))
    return cleaned.strip(" .")


def sanitize_call(call: str) -> str:
    return _sanitize_name_part(call.upper())


def _is_valid_jpeg_bytes(data: bytes) -> bool:
    """Structural JPEG check: SOI, parse markers, require EOI (no Pillow).

    Trailing bytes after EOI are allowed — some encoders/servers pad the file.
    """
    if len(data) < 4 or data[0:2] != b"\xff\xd8":
        return False

    i = 2
    n = len(data)
    saw_sos = False

    while i < n:
        # Skip fill bytes 0xFF
        if data[i] != 0xFF:
            return False
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            return False
        marker = data[i]
        i += 1

        # EOI — accept even if a few trailing bytes follow
        if marker == 0xD9:
            return saw_sos

        # Standalone markers without length
        if marker in (0x01, 0xD0, 0xD1, 0xD2, 0xD3, 0xD4, 0xD5, 0xD6, 0xD7):
            continue
        # Unexpected SOI mid-stream
        if marker == 0xD8:
            return False

        if i + 2 > n:
            return False
        seglen = struct.unpack(">H", data[i : i + 2])[0]
        if seglen < 2 or i + seglen > n:
            return False

        # SOS: entropy-coded data until next marker (FF not followed by 00/RST)
        if marker == 0xDA:
            saw_sos = True
            i += seglen
            while i < n:
                if data[i] != 0xFF:
                    i += 1
                    continue
                # Count FFs; stuffed FF00 or RST continue scan
                j = i
                while j < n and data[j] == 0xFF:
                    j += 1
                if j >= n:
                    return False
                nxt = data[j]
                if nxt == 0x00 or 0xD0 <= nxt <= 0xD7:
                    i = j + 1
                    continue
                # Real marker (often EOI / DNL); reprocess from this FF
                i = j - 1
                # rewind to first FF of the run
                while i > 0 and data[i - 1] == 0xFF:
                    i -= 1
                break
            else:
                return False
            continue

        i += seglen

    return False


def _is_valid_png_bytes(data: bytes) -> bool:
    """Structural PNG check: signature, chunk CRCs, IHDR first, IDAT + IEND.

    Requires the first chunk to be a 13-byte IHDR, at least one IDAT, and a
    zero-length IEND; every chunk CRC is verified. Trailing bytes after IEND are
    allowed (some encoders/servers pad the file), mirroring the JPEG check.
    """
    signature = b"\x89PNG\r\n\x1a\n"
    if len(data) < 45 or data[:8] != signature:
        return False

    pos = 8
    n = len(data)
    first = True
    saw_idat = False
    while pos + 12 <= n:
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        ctype = data[pos + 4 : pos + 8]
        data_start = pos + 8
        data_end = data_start + length
        crc_end = data_end + 4
        if crc_end > n:
            return False

        chunk_data = data[data_start:data_end]
        expected_crc = struct.unpack(">I", data[data_end:crc_end])[0]
        actual_crc = zlib.crc32(ctype + chunk_data) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            return False

        if first:
            if ctype != b"IHDR" or length != 13:
                return False
            first = False
        if ctype == b"IDAT":
            saw_idat = True
        if ctype == b"IEND":
            return length == 0 and saw_idat

        pos = crc_end

    return False


def detect_image_kind(data: bytes) -> str:
    """Return jpeg|png|gif|webp|html|empty|unknown for diagnostics."""
    if not data:
        return "empty"
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    head = data.lstrip()[:64].lower()
    if head.startswith(b"<!doctype") or head.startswith(b"<html") or head.startswith(b"<"):
        return "html"
    return "unknown"


def _decode_image_fully(data: bytes, kind: str) -> bool:
    """Fully decode a JPEG/PNG with Pillow, with resource limits."""
    expected_formats = {"JPEG", "MPO"} if kind == "jpeg" else {"PNG"}
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            with Image.open(io.BytesIO(data)) as image:
                if image.format not in expected_formats:
                    return False
                width, height = image.size
                if width <= 0 or height <= 0 or width * height > MAX_IMAGE_PIXELS:
                    return False
                image.verify()
            with Image.open(io.BytesIO(data)) as image:
                if image.format not in expected_formats:
                    return False
                image.load()
        return True
    except Exception:
        return False


def _is_valid_image_bytes(data: bytes) -> bool:
    """Validate JPEG/PNG structurally and by decoding the full pixel data."""
    kind = detect_image_kind(data)
    if kind == "jpeg":
        return _is_valid_jpeg_bytes(data) and _decode_image_fully(data, kind)
    if kind == "png":
        return _is_valid_png_bytes(data) and _decode_image_fully(data, kind)
    return False


def is_valid_image(path: Path) -> bool:
    """Valid eQSL card graphic (JPEG or PNG), detected by content."""
    try:
        data = path.read_bytes()
    except OSError:
        return False
    if not data:
        return False
    return _is_valid_image_bytes(data)


# Backwards-compatible alias (the old name was misleading).
is_valid_jpeg = is_valid_image


def image_extension(kind: str) -> Optional[str]:
    """Map a detected content kind to the canonical file extension."""
    return IMAGE_EXT_BY_KIND.get(kind)


def extension_mismatch(path: Path) -> Optional[str]:
    """Return the canonical extension if the file's suffix contradicts content.

    Returns None when the extension is acceptable (``.jpg``/``.jpeg`` for JPEG,
    ``.png`` for PNG) or when the content kind is unknown.
    """
    try:
        data = path.read_bytes()
    except OSError:
        return None
    kind = detect_image_kind(data)
    allowed = ALLOWED_EXT_BY_KIND.get(kind)
    if allowed is None or path.suffix.lower() in allowed:
        return None
    return IMAGE_EXT_BY_KIND.get(kind)


def _strip_image_extension(name: str) -> str:
    """Accept either a base name or a legacy filename and return the base."""
    lowered = name.lower()
    for ext in IMAGE_EXTENSIONS:
        if lowered.endswith(ext):
            return name[: -len(ext)]
    return name


def _list_supported_images(dest_dir: Path) -> list[Path]:
    """List supported image files case-insensitively, ignoring unreadable dirs."""
    try:
        entries = list(dest_dir.iterdir())
    except OSError:
        return []
    files: list[Path] = []
    for path in entries:
        if path.suffix.lower() in IMAGE_EXTENSIONS:
            files.append(path)
    return sorted(files)


def existing_image_paths(dest_dir: Path, base_name: str) -> list[Path]:
    """Return all existing files for a base name across supported extensions."""
    base = _strip_image_extension(base_name).lower()
    wanted = {base + ext for ext in IMAGE_EXTENSIONS}
    paths: list[Path] = []
    for path in _list_supported_images(dest_dir):
        if path.name.lower() not in wanted:
            continue
        try:
            if path.is_file():
                paths.append(path)
        except OSError:
            continue
    return paths


def archive_other_variants(
    dest_dir: Path,
    base_name: str,
    keep: Path,
    log: Optional[LogFn] = None,
) -> list[Path]:
    """Archive other supported-extension variants of the same card.

    A card re-downloaded with a different real extension (for example a legacy
    ``.jpg`` that now arrives as ``.png``) would otherwise leave two files for
    the same QSO. Variants are renamed to ``<name>.bak`` instead of deleted so
    the user can recover them if needed.
    """
    archived: list[Path] = []
    for old in existing_image_paths(dest_dir, base_name):
        if old == keep:
            continue
        backup = old.with_name(old.name + ".bak")
        counter = 1
        while backup.exists():
            backup = old.with_name(f"{old.name}.bak.{counter}")
            counter += 1
        try:
            os.replace(old, backup)
        except OSError as exc:
            _log(log, f"  warning: could not archive {old.name}: {exc}")
            continue
        archived.append(old)
        _log(log, f"  archived previous variant {old.name} -> {backup.name}")
    return archived


def classify_local_file(name: str, qso: QSO, dest_dir: Path) -> tuple[str, str, QSO]:
    """Return (status, base_name, qso) where status is ok|corrupt|missing.

    A QSO is satisfied if any supported extension exists and is a valid image.
    """
    base = _strip_image_extension(name)
    candidates = existing_image_paths(dest_dir, base)
    if not candidates:
        return "missing", base, qso
    for path in candidates:
        try:
            if path.stat().st_size > 0 and is_valid_image(path):
                return "ok", base, qso
        except OSError:
            continue
    return "corrupt", base, qso


def parse_adif(text: str, log: Optional[LogFn] = None) -> list[QSO]:
    """Minimal ADIF body parser into QSO records."""
    upper = text.upper()
    eoh = upper.find("<EOH>")
    body = text[eoh + 5 :] if eoh >= 0 else text

    records: list[QSO] = []
    current: dict[str, str] = {}
    skipped = 0

    for match in ADIF_TAG_RE.finditer(body):
        tag = match.group(1).upper()
        length = int(match.group(2) or 0)
        raw = match.group(3)
        value = raw[:length] if length else raw.strip()

        if tag == "EOR":
            required = ("CALL", "QSO_DATE", "TIME_ON", "BAND", "MODE")
            if all(k in current and current[k].strip() for k in required):
                records.append(
                    QSO(
                        call=current["CALL"].strip(),
                        qso_date=current["QSO_DATE"].strip(),
                        time_on=current["TIME_ON"].strip(),
                        band=current["BAND"].strip(),
                        mode=current["MODE"].strip(),
                        submode=current.get("SUBMODE", "").strip(),
                    )
                )
            elif current:
                skipped += 1
            current = {}
        else:
            current[tag] = value

    if current:
        skipped += 1
    if skipped:
        _log(log, f"  warning: skipped {skipped} incomplete ADIF record(s)")
    return records


def _normalize_time_on(value: str) -> str:
    """Normalize ADIF HHMM / HHMMSS times to a comparable HHMMSS key."""
    text = value.strip()
    if len(text) == 4 and text.isdigit():
        return text + "00"
    return text


def qso_identity(qso: QSO) -> tuple[str, str, str, str, str, str]:
    """Normalized identity of an ADIF record for exact-duplicate detection."""
    return (
        qso.call.strip().upper(),
        qso.qso_date.strip(),
        _normalize_time_on(qso.time_on),
        qso.band.strip().upper(),
        qso.mode.strip().upper(),
        qso.submode.strip().upper(),
    )


def dedupe_qsos(qsos: list[QSO]) -> tuple[list[QSO], int]:
    """Drop exact duplicate ADIF records, preserving order and counting them."""
    unique: list[QSO] = []
    seen: set[tuple[str, str, str, str, str, str]] = set()
    duplicates = 0
    for qso in qsos:
        identity = qso_identity(qso)
        if identity in seen:
            duplicates += 1
            continue
        seen.add(identity)
        unique.append(qso)
    return unique, duplicates


def build_by_name(qsos: list[QSO], mycall: str) -> tuple[dict[str, QSO], list[str]]:
    """Map canonical base name (no extension) -> QSO, reporting real collisions.

    Exact duplicate ADIF rows are ignored first. Names carry minute precision,
    so distinct QSOs sharing call, date, band, mode and minute map to the same
    base name. The last record of a real collision group wins (legacy
    behaviour); each affected base name is returned once so callers can warn
    without flooding the log with repeated entries.
    """
    unique_qsos, _duplicates = dedupe_qsos(qsos)
    by_name: dict[str, QSO] = {}
    collisions: list[str] = []
    colliding: set[str] = set()
    for qso in unique_qsos:
        name = qso.base_name(mycall)
        if name in by_name and name not in colliding:
            collisions.append(name)
            colliding.add(name)
        by_name[name] = qso
    return by_name, collisions


def list_local_images(
    dest_dir: Path,
    d_from: Optional[date] = None,
    d_to: Optional[date] = None,
) -> list[Path]:
    """List supported image files; optional filter by QSO date in the name."""
    files = _list_supported_images(dest_dir)
    if d_from is None and d_to is None:
        return files

    selected: list[Path] = []
    for path in files:
        m = LOCAL_IMAGE_DATE_RE.match(path.name)
        if not m:
            continue
        try:
            qdate = datetime.strptime(m.group(1), "%Y%m%d").date()
        except ValueError:
            # Skip files whose embedded date is not a real calendar date.
            continue
        if d_from is not None and qdate < d_from:
            continue
        if d_to is not None and qdate > d_to:
            continue
        selected.append(path)
    return selected


# Backwards-compatible alias.
list_local_jpgs = list_local_images


def normalize_extensions(
    dest_dir: Path,
    dry_run: bool = False,
    log: Optional[LogFn] = None,
    should_cancel: Optional[ShouldCancelFn] = None,
) -> dict[str, int]:
    """Rename card files whose extension does not match their real content.

    Only files following the card naming pattern are touched, and an existing
    target is never overwritten (reported as a conflict).
    """
    stats = {
        "checked": 0,
        "renamed": 0,
        "would_rename": 0,
        "ok": 0,
        "conflicts": 0,
        "unsupported": 0,
        "invalid": 0,
        "unreadable": 0,
        "errors": 0,
    }
    paths = _list_supported_images(dest_dir)
    for path in paths:
        if should_cancel and should_cancel():
            _log(log, "  normalization cancelled")
            break
        if not LOCAL_IMAGE_DATE_RE.match(path.name):
            continue
        stats["checked"] += 1
        try:
            data = path.read_bytes()
        except OSError as exc:
            stats["unreadable"] += 1
            _log(log, f"  unreadable {path.name}: {exc}")
            continue

        kind = detect_image_kind(data)
        want = image_extension(kind)
        if want is None:
            stats["unsupported"] += 1
            continue
        if not _is_valid_image_bytes(data):
            # A known signature is not enough: the content must validate.
            stats["invalid"] += 1
            _log(log, f"  invalid image content: {path.name}")
            continue
        if path.suffix.lower() in ALLOWED_EXT_BY_KIND.get(kind, ()):
            stats["ok"] += 1
            continue

        base = path.name[: -len(path.suffix)]
        target = dest_dir / (base + want)
        if target.exists():
            stats["conflicts"] += 1
            _log(log, f"  conflict: {path.name} (target {target.name} exists)")
            continue
        if dry_run:
            stats["would_rename"] += 1
            _log(log, f"  would rename {path.name} -> {target.name}")
            continue
        try:
            os.replace(path, target)
        except OSError as exc:
            stats["errors"] += 1
            _log(log, f"  error renaming {path.name} -> {target.name}: {exc}")
            continue
        _log(log, f"  renamed {path.name} -> {target.name}")
        stats["renamed"] += 1
    return stats


def validate_local_paths(
    paths: list[Path],
    workers: int,
    progress: Optional[ProgressFn] = None,
    should_cancel: Optional[ShouldCancelFn] = None,
) -> tuple[int, int, list[str]]:
    """Multiprocess image check of existing files. Returns ok, corrupt, names."""
    total = len(paths)
    if total == 0:
        return 0, 0, []

    ok = 0
    corrupt = 0
    corrupt_names: list[str] = []
    done = 0

    with ProcessPoolExecutor(max_workers=workers, mp_context=MP_CONTEXT) as pool:
        futures = {pool.submit(is_valid_image, path): path for path in paths}
        for fut in as_completed(futures):
            if should_cancel and should_cancel():
                for pending in futures:
                    pending.cancel()
                break
            path = futures[fut]
            if fut.result():
                ok += 1
            else:
                corrupt += 1
                corrupt_names.append(path.name)
            done += 1
            if progress and (done == total or done % 25 == 0):
                progress(done, total, f"ok={ok} corrupt={corrupt}")

    if progress and done == total:
        progress(total, total, f"ok={ok} corrupt={corrupt}")
    return ok, corrupt, corrupt_names


def eqsl_date(d: date) -> str:
    """MM/DD/YYYY for LimitDateLo / LimitDateHi."""
    return d.strftime("%m/%d/%Y")


def format_eta(remaining: int, delay_sec: float = GET_DELAY_SEC) -> str:
    """Rough ETA for remaining downloads given a fixed delay between them."""
    if remaining <= 0:
        return "0s"
    secs = int(remaining * delay_sec)
    if secs < 60:
        return f"{secs}s"
    mins, sec = divmod(secs, 60)
    if mins < 60:
        return f"{mins}m {sec:02d}s"
    hours, mins = divmod(mins, 60)
    return f"{hours}h {mins:02d}m"


def write_failures(
    dest: Path,
    failed: list[tuple[str, QSO, str]],
    log: Optional[LogFn] = None,
) -> tuple[Optional[Path], Optional[str]]:
    """Write the failed-card list used to resume a run later.

    Returns ``(path, error)``. ``path`` is ``None`` when there is nothing to
    write; ``error`` is set when the file could not be written.
    """
    if not failed:
        return None, None
    failures_file = dest / f"eqsl_failed_{date.today():%Y%m%d}.txt"
    try:
        failures_file.write_text(
            "\n".join(name for name, _qso, _msg in failed) + "\n", encoding="utf-8"
        )
    except OSError as exc:
        message = f"could not write failures list: {exc}"
        _log(log, f"  {message}")
        return None, message
    _log(log, f"  {len(failed)} card(s) still failing; list written to {failures_file}")
    return failures_file, None


def make_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})

    retry = Retry(
        total=RETRY_TOTAL,
        connect=RETRY_TOTAL,
        read=RETRY_TOTAL,
        status=RETRY_TOTAL,
        backoff_factor=RETRY_BACKOFF_FACTOR,
        status_forcelist=RETRY_STATUS_FORCELIST,
        allowed_methods=frozenset({"GET"}),
        respect_retry_after_header=True,
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    # GeteQSL is the rate-limited endpoint. Disable urllib3's automatic
    # retries there: the download runner handles retries with paced waits so a
    # 429/5xx cannot turn into a burst of requests within one delay interval.
    session.mount(GET_EQSL, HTTPAdapter(max_retries=0))
    return session


def _validate_adif_response(response: requests.Response, password: str = "") -> str:
    """Return the ADIF text only when the download looks like a valid ADIF body."""
    body = response.text
    if not body or not body.strip():
        raise EQSLError("Downloaded ADIF file is empty (unexpected server response).")
    looks_html = bool(re.match(r"\s*<(?:!doctype\s+html|html|body)\b", body[:2000], re.IGNORECASE))
    if looks_html:
        text = _visible_text(body)
        lowered = text.lower()
        if NO_QSO_RE.search(text):
            raise EQSLNoQSOError(
                "No QSOs were found for the selected date range (nothing to download)."
            )
        if AUTH_ERROR_RE.search(text) or ("username" in lowered and "password" in lowered):
            raise EQSLAuthError(
                "Login failed: eQSL rejected your callsign or password. "
                "Check your credentials (and the QTH nickname, if set) and try again."
            )
        snippet = sanitize_error(text[:200] or "(empty response)")
        if password:
            snippet = snippet.replace(password, "***")
        raise EQSLError(
            f"Downloaded ADIF response was HTML, not an ADIF file. Server response: {snippet}"
        )
    if not re.search(r"<[A-Za-z][A-Za-z0-9_]*(?::\d+)?(?::[A-Za-z])?>", body):
        text = _visible_text(body)
        lowered = text.lower()
        if NO_QSO_RE.search(text):
            raise EQSLNoQSOError(
                "No QSOs were found for the selected date range (nothing to download)."
            )
        if AUTH_ERROR_RE.search(text) or ("username" in lowered and "password" in lowered):
            raise EQSLAuthError(
                "Login failed: eQSL rejected your callsign or password. "
                "Check your credentials (and the QTH nickname, if set) and try again."
            )
        raise EQSLError("Downloaded file does not look like an ADIF document.")
    return body


def fetch_inbox_adif(
    session: requests.Session,
    username: str,
    password: str,
    qth: str,
    d_from: date,
    d_to: date,
    log: Optional[LogFn] = None,
    progress: Optional[ProgressFn] = None,
) -> str:
    """Download the Inbox+Archive ADIF for the date range. Returns ADIF text."""
    params: dict[str, str] = {
        "UserName": username,
        "Password": password,
        "LimitDateLo": eqsl_date(d_from),
        "LimitDateHi": eqsl_date(d_to),
        # Omit Archive → Inbox + Archive
    }
    if qth:
        params["QTHNickname"] = qth

    _log(log, f"Downloading ADIF ({d_from} .. {d_to})")
    if progress:
        progress(0, 3, "requesting list")
    r = _http_get(session, DOWNLOAD_INBOX, password=password, params=params, timeout=120)
    html = r.text
    visible = _visible_text(html)

    if "your adif log file has been built" not in visible.lower():
        text = visible
        lowered = text.lower()
        # Check the benign "empty range" page first: eQSL sometimes prefixes it
        # with "Sorry", which is also a common login-error word.
        if NO_QSO_RE.search(text):
            raise EQSLNoQSOError(
                "No QSOs were found for the selected date range (nothing to download)."
            )
        if AUTH_ERROR_RE.search(text) or ("username" in lowered and "password" in lowered):
            raise EQSLAuthError(
                "Login failed: eQSL rejected your callsign or password. "
                "Check your credentials (and the QTH nickname, if set) and try again."
            )
        snippet = sanitize_error(text[:200] or "(empty response)")
        if password:
            snippet = snippet.replace(password, "***")
        raise EQSLError(f"DownloadInBox did not return an ADIF file. Server response: {snippet}")

    if progress:
        progress(1, 3, "locating link")
    m = HREF_ADI_RE.search(html)
    if not m:
        raise EQSLError("Could not find ADIF download link in DownloadInBox response.")

    adif_url = _resolve_adif_url(r.url, m.group(1))
    if not _is_allowed_eqsl_url(adif_url):
        raise EQSLError("ADIF download link points outside eQSL.cc; refusing to follow it.")
    if progress:
        progress(2, 3, "downloading file")
    ar = _http_get(session, adif_url, password=password, timeout=120)
    adif_text = _validate_adif_response(ar, password)
    size_kb = max(1, len(ar.content) // 1024)
    if progress:
        progress(3, 3, f"{size_kb} KB")
    return adif_text


def extract_image_url(html: str, page_url: str) -> Optional[str]:
    if re.search(r"\berror:", html, re.IGNORECASE):
        return None
    m = IMG_SRC_RE.search(html)
    if not m:
        return None
    link = unescape(m.group(1)).strip().replace("\\", "/")
    resolved = urljoin(page_url, link)
    if not _is_allowed_eqsl_url(resolved):
        return None
    return resolved


def download_card(
    session: requests.Session,
    username: str,
    password: str,
    qso: QSO,
    dest_dir: Path,
    base_name: str,
    log: Optional[LogFn] = None,
    max_attempts: int = 2,
    throttle_wait: Optional[float] = None,
    should_cancel: Optional[ShouldCancelFn] = None,
) -> tuple[bool, str]:
    """Fetch one card graphic and save it with its real extension.

    The bytes are written unchanged; the extension is derived from the detected
    content kind (``.jpg`` for JPEG, ``.png`` for PNG).
    """
    params = {
        "Username": username,
        "Password": password,
        "CallsignFrom": qso.call,
        "QSOYear": qso.qso_date[0:4],
        "QSOMonth": qso.qso_date[4:6],
        "QSODay": qso.qso_date[6:8],
        "QSOHour": qso.time_hhmm[0:2],
        "QSOMinute": qso.time_hhmm[2:4],
        "QSOBand": qso.band,
        "QSOMode": qso.get_mode(),
    }

    wait = THROTTLE_WAIT_SEC if throttle_wait is None else throttle_wait
    attempts = max(1, int(max_attempts))
    for attempt in range(attempts):
        if should_cancel and should_cancel():
            return False, "Cancelled"
        r = _http_get(session, GET_EQSL, password=password, params=params, timeout=60)
        html = r.text

        throttled = "throttling invoked" in html.lower()
        if throttled:
            _log(log, f"Throttling detected; waiting {wait}s before continuing...")
            if not _sleep_with_cancel(wait, should_cancel):
                return False, "Cancelled"

        error_match = re.search(r"\berror:.*", html, re.IGNORECASE)
        if error_match:
            msg = error_match.group(0).strip()
            msg = sanitize_error(msg)
            if password:
                msg = msg.replace(password, "***")
            return False, msg

        img_url = extract_image_url(html, r.url)
        if not img_url:
            if attempt == 0 and attempts > 1:
                # The throttle page may still contain the image; only sleep
                # here when we have not already waited above.
                if not throttled and not _sleep_with_cancel(wait, should_cancel):
                    return False, "Cancelled"
                continue
            return False, "No image URL in GeteQSL response"

        ir = _http_get(session, img_url, password=password, timeout=60)
        content = ir.content
        if not content or len(content) < 100:
            return False, "Image download too small / empty"

        kind = detect_image_kind(content)
        extension = image_extension(kind)
        if extension is None:
            return False, f"Unsupported image format ({kind})"
        if not _is_valid_image_bytes(content):
            return False, (f"Downloaded image failed validation (kind={kind}, size={len(content)})")

        dest_dir.mkdir(parents=True, exist_ok=True)
        raw_stem = _strip_image_extension(base_name).replace("\\", "/").split("/")[-1]
        safe_stem = _sanitize_name_part(raw_stem) or "card"
        dest = dest_dir / (safe_stem + extension)
        # Atomic write: never leave a half-written card behind.
        tmp = dest.with_name(dest.name + ".part")
        try:
            tmp.write_bytes(content)
            os.replace(tmp, dest)
        except OSError:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        # Keep one file per QSO when the server changes the real extension.
        archive_other_variants(dest_dir, safe_stem, dest, log=log)
        return True, "ok"

    return False, f"Failed after {attempts} attempt(s)"


def scan_local_qsos(
    by_name: dict[str, QSO],
    dest_dir: Path,
    workers: int,
    progress: Optional[ProgressFn] = None,
    should_cancel: Optional[ShouldCancelFn] = None,
) -> tuple[int, int, int, list[tuple[str, QSO]], list[str], list[str]]:
    """Multiprocess local scan. Returns ok, corrupt, missing, to_fetch,

    corrupt_names, missing_names.
    """
    total = len(by_name)
    skipped = 0
    corrupt = 0
    missing = 0
    to_fetch: list[tuple[str, QSO]] = []
    corrupt_names: list[str] = []
    missing_names: list[str] = []
    done = 0

    with ProcessPoolExecutor(max_workers=workers, mp_context=MP_CONTEXT) as pool:
        futures = [
            pool.submit(classify_local_file, name, qso, dest_dir) for name, qso in by_name.items()
        ]
        for fut in as_completed(futures):
            if should_cancel and should_cancel():
                for pending in futures:
                    pending.cancel()
                break
            status, name, qso = fut.result()
            if status == "ok":
                skipped += 1
            elif status == "corrupt":
                corrupt += 1
                corrupt_names.append(name)
                to_fetch.append((name, qso))
            else:
                missing += 1
                missing_names.append(name)
                to_fetch.append((name, qso))
            done += 1
            if progress and (done == total or done % 25 == 0):
                progress(done, total, f"ok={skipped} corrupt={corrupt} missing={missing}")

    if progress and done == total:
        progress(total, total, f"ok={skipped} corrupt={corrupt} missing={missing}")
    return skipped, corrupt, missing, to_fetch, corrupt_names, missing_names


def _sleep_with_cancel(seconds: float, should_cancel: Optional[ShouldCancelFn]) -> bool:
    """Sleep, returning False when cancellation is requested before the end."""
    if seconds <= 0:
        return not (should_cancel and should_cancel())
    end = time.monotonic() + seconds
    while True:
        if should_cancel and should_cancel():
            return False
        remaining = end - time.monotonic()
        if remaining <= 0:
            return True
        time.sleep(min(0.2, remaining))


def _download_one(
    session: requests.Session,
    username: str,
    password: str,
    qso: QSO,
    dest_dir: Path,
    base_name: str,
    log: Optional[LogFn],
    max_attempts: int,
    should_cancel: Optional[ShouldCancelFn] = None,
) -> tuple[bool, str]:
    """Call ``download_card`` and turn expected failures into a message."""
    try:
        return download_card(
            session,
            username,
            password,
            qso,
            dest_dir,
            base_name,
            log=log,
            max_attempts=max_attempts,
            should_cancel=should_cancel,
        )
    except (requests.RequestException, OSError, EQSLError, ValueError) as exc:
        message = sanitize_error(str(exc))
        if password:
            message = message.replace(password, "***")
        return False, message


def _download_cards(
    session: requests.Session,
    username: str,
    password: str,
    items: list[tuple[str, QSO]],
    dest_dir: Path,
    options: DownloadOptions,
    log: Optional[LogFn] = None,
    progress: Optional[DownloadProgressFn] = None,
    should_cancel: Optional[ShouldCancelFn] = None,
    stage: str = "download",
) -> tuple[int, list[tuple[str, QSO, str]], int]:
    """Download one pass over ``items``.

    Returns ``(downloaded, failed, attempted)``. ``attempted`` is lower than
    ``len(items)`` only when cancellation interrupted the pass.
    """
    downloaded = 0
    failed: list[tuple[str, QSO, str]] = []
    total = len(items)
    attempted = 0

    for i, (name, qso) in enumerate(items, start=1):
        if should_cancel and should_cancel():
            break
        attempted = i
        if progress is not None:
            eta = format_eta(total - i, options.delay) if total > i else "0s"
            progress(stage, i - 1, total, f"ETA {eta} | {name}")

        ok, message = _download_one(
            session,
            username,
            password,
            qso,
            dest_dir,
            name,
            log,
            options.retries,
            should_cancel,
        )
        if ok:
            downloaded += 1
        else:
            failed.append((name, qso, message))
            _log(log, f"  FAILED {name}: {message}")

        if progress is not None:
            eta = format_eta(total - i, options.delay) if total > i else "0s"
            progress(
                stage,
                i,
                total,
                f"ok={downloaded} fail={len(failed)} ETA {eta} | {name}",
            )
        if i < total and not _sleep_with_cancel(options.delay, should_cancel):
            break
    return downloaded, failed, attempted


def run_download(
    session: requests.Session,
    username: str,
    password: str,
    qth: str,
    d_from: date,
    d_to: date,
    dest_dir: Path,
    options: Optional[DownloadOptions] = None,
    log: Optional[LogFn] = None,
    progress: Optional[DownloadProgressFn] = None,
    should_cancel: Optional[ShouldCancelFn] = None,
) -> DownloadResult:
    """Run the complete download pipeline once, from ADIF to failure list.

    This is the single orchestration used by both the CLI and the GUI:

    fetch ADIF -> parse -> scan local folder -> download -> retry -> failures.

    ``should_cancel`` is polled between steps and during delays. When it
    returns true, the result is marked ``cancelled`` and no failure list is
    written. The low-level ``download_card`` is still available for callers
    that need a single card.
    """
    options = options or DownloadOptions()
    result = DownloadResult()
    is_cancelled = should_cancel or (lambda: False)
    if is_cancelled():
        result.cancelled = True
        return result

    adif_text = fetch_inbox_adif(
        session,
        username,
        password,
        qth,
        d_from,
        d_to,
        log=log,
        progress=(
            (lambda done, total, text: progress("fetch", done, total, text))
            if progress is not None
            else None
        ),
    )
    if is_cancelled():
        result.cancelled = True
        return result

    _log(log, "Parsing ADIF ...")
    qsos = parse_adif(adif_text, log=log)
    _log(log, f"  records parsed: {len(qsos)}")
    qsos, duplicate_count = dedupe_qsos(qsos)
    if duplicate_count:
        _log(log, f"  duplicate ADIF rows ignored: {duplicate_count}")
    if not qsos:
        _log(log, "Nothing to download.")
        return result

    by_name, collisions = build_by_name(qsos, username)
    result.total = len(by_name)
    _log(log, f"  unique files: {result.total}")
    if collisions:
        _log(
            log,
            f"  WARNING: {len(collisions)} filename collision group(s) "
            "(same call/date/band/mode/minute); keeping one card per name",
        )
        for name in sorted(collisions)[:MAX_COLLISION_LOG_LINES]:
            _log(log, f"    collision: {name}")
        remaining = len(collisions) - MAX_COLLISION_LOG_LINES
        if remaining > 0:
            _log(log, f"    ... and {remaining} more collision(s)")

    if options.force:
        _log(log, f"Force mode: skipping local scan; re-downloading {result.total} card(s)")
        to_fetch = list(by_name.items())
    else:
        _log(log, f"Scanning local folder ({dest_dir.name}/) ...")
        (
            result.skipped,
            result.corrupt,
            result.missing,
            to_fetch,
            _corrupt_names,
            missing_names,
        ) = scan_local_qsos(
            by_name,
            dest_dir,
            options.workers,
            progress=(
                (lambda done, total, text: progress("scan", done, total, text))
                if progress is not None
                else None
            ),
            should_cancel=should_cancel,
        )
        if is_cancelled():
            result.cancelled = True
            result.pending = max(
                0,
                result.total - result.skipped - result.corrupt - result.missing,
            )
            return result
        if options.only_missing:
            missing_set = set(missing_names)
            to_fetch = [(name, qso) for name, qso in to_fetch if name in missing_set]
        _log(
            log,
            f"  summary - valid: {result.skipped} | corrupt: {result.corrupt} | "
            f"missing: {result.missing} | to download: {len(to_fetch)}",
        )

    if options.dry_run:
        _log(log, "[dry-run] Nothing will be downloaded.")
        for name, _qso in to_fetch:
            _log(log, f"  pending: {name}")
        result.pending = len(to_fetch)
        _log(log, f"[dry-run] pending={len(to_fetch)} total_unique={result.total}")
        return result

    if not to_fetch:
        _log(log, "Nothing pending to download.")
        return result

    pending = len(to_fetch)
    _log(log, f"Downloading pending cards ({pending}) ...")
    downloaded, failed, attempted = _download_cards(
        session,
        username,
        password,
        to_fetch,
        dest_dir,
        options,
        log=log,
        progress=progress,
        should_cancel=should_cancel,
    )
    if is_cancelled() or attempted < pending:
        result.downloaded = downloaded
        result.failed = failed
        result.cancelled = True
        result.pending = max(0, pending - attempted)
        return result

    if failed:
        if not _sleep_with_cancel(options.delay, should_cancel):
            result.downloaded = downloaded
            result.failed = failed
            result.cancelled = True
            return result
        _log(log, f"Retrying {len(failed)} failed download(s) ...")
        retry_items = [(name, qso) for name, qso, _msg in failed]
        retry_downloaded, still_failed, retry_attempted = _download_cards(
            session,
            username,
            password,
            retry_items,
            dest_dir,
            options,
            log=log,
            progress=progress,
            should_cancel=should_cancel,
            stage="retry",
        )
        downloaded += retry_downloaded
        if is_cancelled() or retry_attempted < len(retry_items):
            # Items not retried remain in the failed list from the first pass.
            result.downloaded = downloaded
            result.failed = still_failed + failed[retry_attempted:]
            result.cancelled = True
            return result
        failed = still_failed

    result.downloaded = downloaded
    result.failed = failed
    if failed:
        result.failures_file, result.failures_error = write_failures(dest_dir, failed, log=log)
    return result
