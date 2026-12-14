# eQSL Card Downloader

[![CI](https://github.com/fsclavo/eqsl-download/actions/workflows/ci.yml/badge.svg)](https://github.com/fsclavo/eqsl-download/actions/workflows/ci.yml)
[![Release](https://github.com/fsclavo/eqsl-download/actions/workflows/release.yml/badge.svg)](https://github.com/fsclavo/eqsl-download/actions/workflows/release.yml)

**Developed by LU2EFI** — amateur radio operator · [QRZ](https://www.qrz.com/db/LU2EFI)

Personal toolkit that downloads [eQSL.cc](https://www.eqsl.cc) QSL card images
for a QSO date range, using the official **DownloadInBox** and **GeteQSL**
endpoints. It skips valid local files, re-downloads corrupt ones, and
rate-limits GeteQSL to stay under the site's ~6 requests/minute limit. The
CLI rejects unsafe `--delay` values below 10 seconds, and `GeteQSL` requests
do not use automatic transport retries so retries always go through the paced
runner.

It ships in several shapes, all backed by the same core:

| Entry point | Description |
|-------------|-------------|
| `eqsl_download.py` | Command-line tool |
| `eqsl_gui.py` | Tkinter desktop app (**eQSL Card Downloader**) |
| `Releases/*.AppImage` | Prebuilt Linux AppImage |
| `Releases/*.deb` | Prebuilt Debian/Ubuntu package |
| `Releases/*_Setup.exe` | Prebuilt Windows installer |

## Requirements

- Python 3.12+
- Two third-party runtime packages: [`requests`](https://pypi.org/project/requests/)
  and [`Pillow`](https://pypi.org/project/pillow/) (`requirements.txt`). Everything
  else is the standard library. Pillow is used to fully decode downloaded images
  in addition to the structural JPEG/PNG checks.
- Tkinter for the GUI (usually packaged with Python; on Debian/Ubuntu:
  `sudo apt install python3-tk`).

```bash
python3 -m pip install -r requirements.txt
```

## Graphical app

```bash
python3 eqsl_gui.py
```

The window asks for your callsign, password, optional QTH nickname, a date
range (whole year or a custom range), and the destination folder. The GUI is
available in **English and Spanish**: it auto-detects the system locale, stores
an explicit `language` preference, and lets you switch from the selector at the
top (the change applies after restart). It shows a progress bar and a live log,
can save the log to a file, and includes keyboard shortcuts (`Ctrl+Return`,
`Ctrl+S`, `Escape`, `Ctrl+Q`, `F1` for help). It can run a local
**validation** pass (honouring the selected date range) or **normalize image
extensions** without logging in.
**Stop** cancels after the current step and reports how many cards are still
pending; a cancelled run is never presented as a completed download. The
**Force re-download** and **Only missing** checkboxes mirror the CLI modes and
are mutually exclusive. **Preview only** runs a dry-run of downloads or
extension normalization without changing files; `Ctrl+Return` starts a
download, `Escape` requests cancellation and `Ctrl+Q` closes the window.
Callsign, QTH, folder, date mode
and window geometry are remembered between runs in a per-user config file
(`~/.config/eQSL-Card-Downloader/config.json` on Linux,
`%APPDATA%\eQSL-Card-Downloader\config.json` on Windows); the password is never
stored. When a run finishes, a summary dialog shows the counts, and the
**Open** button next to the destination opens that folder in your file manager.

The bundled Linux AppImage (and running from source) can still act as the CLI,
e.g.:

```bash
eqsl-card-downloader --validate-only --dest ~/tarjetas
```

The Windows installer is GUI-only: the executable is built without a console,
so it cannot behave as a terminal CLI. CLI output and core log messages remain
in English so scripts and logs stay stable; GUI labels, dialogs and summaries
are localized.

Supported desktop platforms are **Linux** (AppImage and `.deb`) and **Windows**
(installer). macOS is not officially supported or packaged.

On Debian/Ubuntu the release `.deb` can be installed with:

```bash
sudo apt install ./Releases/eqsl-card-downloader_*.deb
```

## Command line

```bash
# Full calendar year
python3 eqsl_download.py --year 2024

# Custom QSO date range
python3 eqsl_download.py --from 2024-01-01 --to 2024-06-30

# Custom destination folder
python3 eqsl_download.py --year 2024 --dest ~/tarjetas

# Validate local images only (no login, no download)
python3 eqsl_download.py --validate-only
python3 eqsl_download.py --validate-only --year 2024 --dest ~/tarjetas
```

On download runs you will be prompted for:

| Prompt | Required | Notes |
|--------|----------|-------|
| Callsign | yes | Used as eQSL `UserName` and in output filenames |
| Password | yes | Entered via `getpass` (not echoed) |
| QTH Nickname | no | Passed as `QTHNickname` when set |

### CLI options

| Option | Description |
|--------|-------------|
| `--year YYYY` | Shortcut for `--from YYYY-01-01 --to YYYY-12-31` |
| `--from YYYY-MM-DD` | Start QSO date (must be used with `--to`) |
| `--to YYYY-MM-DD` | End QSO date |
| `--dest DIR` | Destination folder (created for download runs if missing; default: script directory, or current directory in frozen builds) |
| `--validate-only` | Structural image check of local images (`.jpg`, `.jpeg`, `.png`) |
| `--dry-run` | Fetch the ADIF and list pending cards without downloading (or preview `--normalize-extensions`) |
| `--force` | Re-download every card, ignoring valid files already on disk |
| `--only-missing` | Download only absent cards (leave corrupt files untouched) |
| `--normalize-extensions` | Rename cards so the extension matches the real image format, folder-wide (preview with `--dry-run`) |
| `--log-file PATH` | Append a timestamped log of the run to `PATH` |
| `--workers N` | Processes for local image validation (default: `min(8, CPU)`) |
| `--callsign CALL` | eQSL callsign (default: prompt); required with `--password-stdin` |
| `--qth NAME` | QTH nickname (optional; suppresses the prompt when given) |
| `--password-stdin` | Read the password from the first line of stdin (non-interactive) |
| `--retries N` | Attempts per card on throttle / no-image (default: `2`) |
| `--delay SECONDS` | Delay between GeteQSL calls (default: `11`; minimum: `10`) |
| `--quiet` | Suppress progress bars and step messages (errors + final summary still print) |
| `--version` | Print the version and exit |

Rules:

- Use either `--year` **or** `--from`/`--to`, not both.
- Download mode requires a date range.
- `--validate-only` may omit dates (scans every supported image in the folder).
- `--validate-only` and `--normalize-extensions` are mutually exclusive.
- `--force` and `--only-missing` only apply to download runs.
- `--normalize-extensions` is folder-wide: it does not accept a date range.

Non-interactive example (e.g. cron; keep the secret out of the command line):

```bash
printf '%s\n' "$EQSL_PASSWORD" | python3 eqsl_download.py --year 2024 \
  --callsign LU1ABC --qth Home --password-stdin --delay 12 --retries 3
```

Exit codes: `0` on success (including “no QSOs found”); `1` if any download
failed, if `--validate-only` found corrupt files, or if
`--normalize-extensions` found conflicts, invalid/unreadable files or rename
errors.

After the main pass, failed downloads are retried once; anything still failing
is written to `eqsl_failed_YYYYMMDD.txt` in the destination folder. If a run is
cancelled, no failure list is written: the pending cards are reported instead.
Exact duplicate ADIF rows are ignored and reported as a count. Filenames
still have minute precision, so genuinely distinct QSOs that share
call/date/band/mode/minute map to the same file — the tool keeps one card and
prints a capped collision warning (first 10 groups plus the remaining count).

When a re-download changes the real image extension (for example a legacy
`.jpg` that now arrives as `.png`), the previous variant is renamed to
`<name>.bak` so the folder keeps one active card per QSO without deleting the
old file.

## Pipeline (download mode)

```
[1/4] DownloadInBox  →  HTML with ADIF link  →  fetch .adi/.txt
[2/4] Parse ADIF     →  QSO list, dedupe by target filename
[3/4] Local scan     →  ok | corrupt | missing  (multiprocess image check)
[4/4] GeteQSL        →  card HTML → CF image URL → save .jpg/.png  (rate-limited)
```

- **Inbox ADIF:** `GET DownloadInBox.cfm` with `UserName`, `Password`,
  `LimitDateLo`/`LimitDateHi` (`MM/DD/YYYY`) and optional `QTHNickname`
  (`Archive` omitted → Inbox **and** Archive). Success page contains
  *"Your ADIF log file has been built"*.
- **ADIF parsing:** minimal tag parser extracting `CALL`, `QSO_DATE`, `TIME_ON`,
  `BAND`, `MODE` (+ optional `SUBMODE`); JT65/JT9 submodes normalize to the
  major mode.
- **Local classification:** `ok` (valid → skip), `corrupt` (re-download),
  `missing` (download). Validation is content-based: structural **JPEG**
  (SOI → SOS → EOI, trailing padding allowed) and **PNG** (signature,
  per-chunk **CRC** checks, IHDR first, `IDAT` + `IEND`), followed by a full
  Pillow decode with a pixel-count limit to reject truncated or malformed
  images that only look structurally valid. `.jpg`, `.jpeg` and `.png` are
  recognised (case-insensitively); `--validate-only` also warns when the
  extension does not match the real content (fix with `--normalize-extensions`).
- **Card download:** `GET GeteQSL.cfm`, scrape the ColdFusion image servlet URL,
  save it. Delay **11 s** between calls (~5.4/min); on *"Throttling invoked"*
  wait **20 s** and retry, using the image URL if the throttle page still
  contains one. Downloaded bytes failing validation are discarded without
  writing a file. Only HTTP(S) links staying on `eqsl.cc` are followed; a link
  pointing to another host is rejected as an error.

## Output filenames

```
MYCALL-YYYYMMDD_HHMM-THEIRCALL-band-MODE.<jpg|png>
```

Example: `LU1ABC-20240315_1423-W1AW-20m-FT8.jpg`.
Callsigns are uppercased; `/` and `\` become `_`.

The extension reflects the **real image format** returned by eQSL: JPEG is
saved as `.jpg` and PNG as `.png`, with the bytes stored unchanged (no
re-encoding). The QSO identity is the filename **without** the extension, so a
card is recognised whether it is `.jpg` or `.png`.

Legacy note: older versions always wrote `.jpg`, even for PNG content. Those
files are still recognised; run `--normalize-extensions` (preview with
`--dry-run`) to rename them to the correct extension.

## Project structure

```
eqsl_core.py            # shared logic (no UI): ADIF, validation, HTTP, scan
eqsl_download.py        # CLI front-end
eqsl_gui.py             # Tkinter GUI front-end (eQSL Card Downloader)
eqsl_i18n.py            # English/Spanish GUI translations (CLI stays English)
VERSION                 # single source of truth for the version
requirements-build.txt  # human-readable list of pinned build dependencies
requirements-build.lock # hashed Linux x86_64/aarch64 + Windows x64 build lock
requirements-qa.txt     # optional mutation-testing tooling
assets/                 # generated app icons (PNG + ICO)
packaging/
  make_icons.py         # regenerates assets/
  linux/                # AppRun, .desktop, build_bundle/build_appimage/build_deb
  windows/              # eqsl_win.spec (PyInstaller), installer.iss (Inno Setup)
tests/                  # pytest suite (unit + HTTP mocks + GUI smoke)
.github/workflows/      # ci.yml (lint/tests) and release.yml (tag -> artifacts)
Releases/               # built artifacts land here (binaries are git-ignored)
```

`eqsl_core.py` has no `argparse`/`input()`/`sys.exit`; all output goes through
optional `log`/`progress` callbacks, which is what lets the CLI and GUI share
it. Local image checks run through a `ProcessPoolExecutor` using the `spawn`
context (required for frozen builds and safe when the GUI forks from a thread).

## Testing

QA runs on every push/PR via `.github/workflows/ci.yml` with the same jobs on
Linux and Windows: lint/format, tests on Python 3.12–3.14 with coverage
thresholds, GUI tests with `eqsl_gui` coverage, and platform packaging smoke
tests (AppImage + `.deb` clean install on Linux, silent installer + GUI launch
on Windows). The release workflow reuses the CI workflow as a mandatory gate,
validates that a `vX.Y.Z` tag matches `VERSION`, and can also be tested after
publication with the manual `.github/workflows/windows-smoke.yml` workflow.
Locally:

```bash
python3 -m pip install -r requirements-dev.txt
ruff check .                                   # lint
ruff format --check .                          # formatting
pytest                                         # all tests
pytest tests/test_properties.py                # property-based core tests
pytest -m "not gui" --cov=eqsl_core --cov=eqsl_download   # tests + coverage
xvfb-run -a pytest tests/test_gui_smoke.py     # GUI smoke (needs a display)
```

The release workflow runs the same installer/GUI smoke test before publishing
the Windows installer. The suite never talks to eQSL: HTTP is mocked with `requests-mock`, and retry
behaviour is exercised against a throwaway local HTTP server. Coverage includes
the ADIF parser, the `QSO` model, structural JPEG/PNG validation, local file
classification/scanning, filename-collision detection, the download pipeline
(success, throttling, errors, retries, failure export), request parameters,
golden HTML fixtures for the scraper, the CLI (`--validate-only`, `--dry-run`,
`--version`, `--log-file`, exit codes), GUI startup/validation/normalization
and saved preferences. Property-based tests with Hypothesis cover arbitrary ADIF text,
length-prefixed records, path-safe filenames and image-validator invariants.
Fault-injection tests cover network exceptions, HTTP status failures, disk
write/destination errors and corrupt payloads. CI enforces **≥95% on
`eqsl_core`**, **≥95% on `eqsl_download`** and **≥85% on `eqsl_gui`**.

## Mutation testing

Mutation testing is not a PR gate. `.github/workflows/mutation.yml` runs
weekly and on manual dispatch against `eqsl_core.py`, using the core test
selection configured in `pyproject.toml` (including runner, helper, fault
injection and hardening tests); the workflow fails if the results artifact is
missing, compares the score against the versioned `mutation-baseline.json`
(current baseline: 72.49 %, allowing a 0.5-point drop), writes a summary in the
job output and uploads the JSON stats
as `mutation-results`. Use surviving mutants to add assertions, not as a hard
score target. After a deliberate improvement, update the baseline with a new
run's `mutmut-cicd-stats.json`.

Locally:

```bash
python3 -m pip install -r requirements-qa.txt
mutmut run --max-children 2
mutmut results
mutmut export-cicd-stats
```

## Building releases

All builds are wired for CI (`.github/workflows/release.yml`):

- **Linux AppImage** — `packaging/linux/build_appimage.sh` (works locally too).
  It builds a throwaway virtualenv, runs PyInstaller, assembles an AppDir and
  calls `appimagetool`; the result lands in `Releases/`.
- **Debian package** — `packaging/linux/build_deb.sh` wraps the same PyInstaller
  bundle in a `.deb`. Use `--reuse-bundle` after an AppImage build to avoid
  rebuilding; the result lands in `Releases/`.
- **Windows installer** — `pyinstaller packaging/windows/eqsl_win.spec`, then
  Inno Setup compiles `packaging/windows/installer.iss` (`iscc`). The installer
  lands in `Releases/`.

Both Linux builds share `packaging/linux/build_bundle.sh`. Build dependencies
are pinned in `requirements-build.txt` and installed through the hashed
`requirements-build.lock` on Linux and Windows. `appimagetool` is pinned to 1.9.1
for x86_64/aarch64 and verified against its SHA256 before use. Linux builds are
native: PyInstaller does not cross-compile, so `ARCH` must match the build host.
The local build needs Python 3.12+,
`venv`, Tkinter, `dpkg-deb` and network access (dependencies are downloaded into
a throwaway build environment). The `.deb` is built on Ubuntu 22.04 and requires
`libc6 >= 2.35` (Ubuntu 22.04+/Debian 12+); use the AppImage on older systems.

The release gate calls the full CI workflow (Linux + Windows tests, coverage,
GUI and packaging smokes) before building/publishing. A preflight job rejects
tags that are not `vX.Y.Z` or do not match `VERSION`. Linux packages are smoke
tested by running the AppImage and by installing the `.deb` in a clean runner
with `--no-install-recommends` and launching its GUI under `xvfb`. Releases
include CycloneDX SBOMs and GitHub build-provenance attestations; the manual
release/smoke checklist lives in `docs/qa-checklist.md`.

To publish a release, bump `VERSION`, tag and push:

```bash
VERSION=1.9.0
printf '%s\n' "$VERSION" > VERSION
git add VERSION
git commit -m "Bump version to $VERSION"
git tag "v$VERSION"
git push origin main --tags
```

The tag is the version that the release workflow writes into the built
artifacts; the `VERSION` file is what `--version` reports when running from
source. The workflow builds the AppImage, the `.deb` and the Windows
`Setup.exe`, then attaches all of them to the GitHub Release together with a
`SHA256SUMS` file. To verify a download:

```bash
sha256sum -c SHA256SUMS
```

Local Linux builds:

```bash
bash packaging/linux/build_appimage.sh
bash packaging/linux/build_deb.sh --reuse-bundle
```

Or, for a `.deb` only:

```bash
bash packaging/linux/build_deb.sh
```

> AppImages need FUSE (`libfuse2`) on modern distros, or run with
> `APPIMAGE_EXTRACT_AND_RUN=1`.

## Limitations / caveats

- Credentials are never stored. They are prompted interactively by default;
  use `--callsign` and `--password-stdin` for cron. eQSL's documented API puts
  them in the query string, so always use HTTPS and avoid sharing logs; the
  program redacts credential-like values from its own error messages.
- The ADIF parser is intentionally minimal; unusual ADIF layouts may be skipped.
- Relies on eQSL HTML phrases and img URL patterns; site markup changes can
  break parsing.
- Downloads are strictly sequential after the local scan because of rate
  limits; large backlogs take ~11 s per card.
- The Windows installer must be built on Windows (PyInstaller cannot
  cross-compile); use the CI workflow or a Windows machine.

## Author

Developed and maintained by **LU2EFI** ([fsclavo](https://github.com/fsclavo)),
an amateur radio operator. Shared in case it helps other hams keep their
eQSL.cc archive in order.

- GitHub: [@fsclavo](https://github.com/fsclavo)
- QRZ: [LU2EFI](https://www.qrz.com/db/LU2EFI)

73 de LU2EFI.

## License / use

Intended for personal use against your own eQSL account. Respect eQSL's rate
limits and terms of service. See `LICENSE`.
