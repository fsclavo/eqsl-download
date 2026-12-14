#!/usr/bin/env python3
"""eQSL Card Downloader — graphical front-end for the eQSL.cc card downloader.

Tkinter GUI sharing all logic with the CLI via :mod:`eqsl_core`. Runs the
network work in a background thread so the window stays responsive, and reports
progress/log lines back to the widget thread through a queue.
"""

from __future__ import annotations

import json
import multiprocessing
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from datetime import date, datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Optional

import requests

from eqsl_core import (
    DEFAULT_SCAN_WORKERS,
    GET_DELAY_SEC,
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
import eqsl_download

APP_NAME = "eQSL Card Downloader"
APP_VERSION = get_version()

SCRIPT_DIR = Path(__file__).resolve().parent

PREFS_KEYS = (
    "callsign",
    "qth",
    "dest",
    "date_mode",
    "year",
    "from",
    "to",
    "geometry",
)


def _resource_path(relative: str) -> Path:
    """Resolve a bundled resource path (PyInstaller _MEIPASS aware)."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / relative
    return SCRIPT_DIR / relative


def _default_dest() -> Path:
    """Default destination path; created lazily when a download starts."""
    return Path.home() / "eQSL-Card-Downloader"


def _config_path() -> Path:
    """Per-user config file location using only the standard library."""
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return base / "eQSL-Card-Downloader" / "config.json"


def load_prefs(path: Optional[Path] = None) -> dict:
    """Load saved preferences, returning {} when missing or corrupt."""
    path = path or _config_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if k in PREFS_KEYS}


def save_prefs(prefs: dict, path: Optional[Path] = None) -> bool:
    """Persist only allow-listed keys (never the password)."""
    path = path or _config_path()
    clean = {k: prefs[k] for k in PREFS_KEYS if k in prefs}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(clean, indent=2), encoding="utf-8")
        return True
    except OSError:
        return False


def format_summary(summary: dict) -> str:
    """Human-readable end-of-run summary for the GUI dialog."""
    dest = summary.get("dest", "")
    if summary.get("kind") == "validate":
        title = "Validation cancelled." if summary.get("cancelled") else "Validation finished."
        return (
            f"{title}\n\n"
            f"Valid: {summary.get('ok', 0)}\n"
            f"Corrupt: {summary.get('corrupt', 0)}\n"
            f"Total: {summary.get('total', 0)}\n\n"
            f"Folder:\n{dest}"
        )
    if summary.get("kind") == "normalize":
        if summary.get("cancelled"):
            title = "Extension normalization cancelled."
        elif summary.get("dry_run"):
            title = "Extension normalization preview (nothing was renamed)."
        else:
            title = "Extension normalization finished."
        return (
            f"{title}\n\n"
            f"Checked: {summary.get('checked', 0)}\n"
            f"Renamed: {summary.get('renamed', 0)}\n"
            f"Would rename: {summary.get('would_rename', 0)}\n"
            f"Already OK: {summary.get('ok', 0)}\n"
            f"Conflicts: {summary.get('conflicts', 0)}\n"
            f"Unsupported: {summary.get('unsupported', 0)}\n"
            f"Invalid: {summary.get('invalid', 0)}\n"
            f"Unreadable: {summary.get('unreadable', 0)}\n"
            f"Errors: {summary.get('errors', 0)}\n\n"
            f"Folder:\n{dest}"
        )
    if summary.get("kind") == "no_qso":
        return f"No QSOs were found for the selected date range.\n\nFolder:\n{dest}"
    failure_note = ""
    if summary.get("failures_error"):
        failure_note = f"\n\nFailure list error:\n{summary['failures_error']}"
    elif summary.get("failures_file"):
        failure_note = f"\n\nFailure list:\n{summary['failures_file']}"

    if summary.get("dry_run"):
        return (
            "Download preview (nothing was downloaded).\n\n"
            f"Pending: {summary.get('pending', 0)}\n"
            f"Skipped (already valid): {summary.get('skipped', 0)}\n"
            f"Corrupt found: {summary.get('corrupt', 0)}\n"
            f"Total unique: {summary.get('total', 0)}\n\n"
            f"Folder:\n{dest}"
        )
    if summary.get("cancelled"):
        return (
            "Download cancelled.\n\n"
            f"Downloaded: {summary.get('downloaded', 0)}\n"
            f"Pending: {summary.get('pending', 0)}\n"
            f"Skipped (already valid): {summary.get('skipped', 0)}\n"
            f"Corrupt found: {summary.get('corrupt', 0)}\n"
            f"Failed: {summary.get('failed', 0)}\n"
            f"Total unique: {summary.get('total', 0)}\n\n"
            f"Folder:\n{dest}{failure_note}"
        )
    return (
        "Download finished.\n\n"
        f"Downloaded: {summary.get('downloaded', 0)}\n"
        f"Skipped (already valid): {summary.get('skipped', 0)}\n"
        f"Corrupt found: {summary.get('corrupt', 0)}\n"
        f"Failed: {summary.get('failed', 0)}\n"
        f"Total unique: {summary.get('total', 0)}\n\n"
        f"Folder:\n{dest}{failure_note}"
    )


def _configure_dialog_font(root: tk.Tk) -> None:
    """Use the application's default font for native message-box text.

    Tk on X11 uses ``TkCaptionFont`` (larger and bold) for ``tk_messageBox``
    bodies by default; that makes summaries look unlike the rest of the app.
    """
    root.option_add("*Dialog.msg.font", "TkDefaultFont")


def open_path(path: Path) -> bool:
    """Open a folder in the platform file manager; return False on failure."""
    try:
        if os.name == "nt":
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "--", str(path)])
        else:
            subprocess.Popen(["xdg-open", "--", str(path)])
    except OSError:
        return False
    return True


def _sanitize_for_display(message: str, password: str = "") -> str:
    cleaned = sanitize_error(str(message))
    if password:
        cleaned = cleaned.replace(password, "***")
    return cleaned


class EQSLCardGUI:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        _configure_dialog_font(root)
        self.msg_queue: "queue.Queue[tuple]" = queue.Queue()
        self.worker: Optional[threading.Thread] = None
        self.cancel_event = threading.Event()
        self.busy = False
        self._close_requested = False
        self.prefs = load_prefs()

        self._build_ui()
        self._apply_prefs()
        self._set_icon()
        self.callsign_entry.focus_set()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<Control-q>", lambda _event: self._on_close())
        self.root.bind("<Control-Return>", lambda _event: self._on_download())
        self.root.bind("<Control-s>", lambda _event: self._save_log())
        self.root.bind("<Escape>", lambda _event: self._on_cancel())
        self.root.after(100, self._drain_queue)

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        self.root.title(APP_NAME)
        self.root.minsize(720, 560)

        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Header.TLabel", font=("TkDefaultFont", 15, "bold"))
        style.configure("Sub.TLabel", foreground="#555555")

        outer = ttk.Frame(self.root, padding=12)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)

        header = ttk.Frame(outer)
        header.grid(row=0, column=0, sticky="ew")
        ttk.Label(header, text=APP_NAME, style="Header.TLabel").pack(anchor="w")
        ttk.Label(header, text=f"v{APP_VERSION}", style="Sub.TLabel").pack(anchor="w")
        ttk.Label(
            header,
            text="Download your eQSL.cc QSL cards as images",
            style="Sub.TLabel",
        ).pack(anchor="w")

        # ---- Credentials ----
        cred = ttk.LabelFrame(outer, text="eQSL credentials", padding=10)
        cred.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        cred.columnconfigure(1, weight=1)

        ttk.Label(cred, text="Callsign:").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.callsign_var = tk.StringVar()
        self.callsign_entry = ttk.Entry(cred, textvariable=self.callsign_var)
        self.callsign_entry.grid(row=0, column=1, sticky="ew")

        ttk.Label(cred, text="Password:").grid(
            row=1, column=0, sticky="w", padx=(0, 8), pady=(6, 0)
        )
        self.password_var = tk.StringVar()
        self.show_pass_var = tk.BooleanVar(value=False)
        pass_frame = ttk.Frame(cred)
        pass_frame.grid(row=1, column=1, sticky="ew", pady=(6, 0))
        pass_frame.columnconfigure(0, weight=1)
        self.pass_entry = ttk.Entry(pass_frame, textvariable=self.password_var, show="*")
        self.pass_entry.grid(row=0, column=0, sticky="ew")
        ttk.Checkbutton(
            pass_frame,
            text="Show",
            variable=self.show_pass_var,
            command=self._toggle_password,
        ).grid(row=0, column=1, padx=(6, 0))

        ttk.Label(cred, text="QTH (optional):").grid(
            row=2, column=0, sticky="w", padx=(0, 8), pady=(6, 0)
        )
        self.qth_var = tk.StringVar()
        self.qth_entry = ttk.Entry(cred, textvariable=self.qth_var)
        self.qth_entry.grid(row=2, column=1, sticky="ew", pady=(6, 0))

        # ---- Date range ----
        rng = ttk.LabelFrame(outer, text="QSO date range", padding=10)
        rng.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        rng.columnconfigure(3, weight=1)

        self.date_mode_var = tk.StringVar(value="year")
        self.year_radio = ttk.Radiobutton(
            rng,
            text="Full year",
            value="year",
            variable=self.date_mode_var,
            command=self._update_date_mode,
        )
        self.year_radio.grid(row=0, column=0, sticky="w")
        self.year_var = tk.StringVar(value=str(date.today().year))
        self.year_entry = ttk.Entry(rng, textvariable=self.year_var, width=8)
        self.year_entry.grid(row=0, column=1, sticky="w", padx=(6, 20))

        self.range_radio = ttk.Radiobutton(
            rng,
            text="From:",
            value="range",
            variable=self.date_mode_var,
            command=self._update_date_mode,
        )
        self.range_radio.grid(row=0, column=2, sticky="w")
        self.from_var = tk.StringVar(value=f"{date.today().year}-01-01")
        self.from_entry = ttk.Entry(rng, textvariable=self.from_var, width=12)
        self.from_entry.grid(row=0, column=3, sticky="w", padx=(6, 10))

        ttk.Label(rng, text="To:").grid(row=0, column=4, sticky="w")
        self.to_var = tk.StringVar(value=date.today().strftime("%Y-%m-%d"))
        self.to_entry = ttk.Entry(rng, textvariable=self.to_var, width=12)
        self.to_entry.grid(row=0, column=5, sticky="w", padx=(6, 0))

        ttk.Label(rng, text="Date format: YYYY-MM-DD", style="Sub.TLabel").grid(
            row=1, column=0, columnspan=6, sticky="w", pady=(6, 0)
        )

        # ---- Destination ----
        dest = ttk.LabelFrame(outer, text="Destination folder", padding=10)
        dest.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        dest.columnconfigure(0, weight=1)
        self.dest_var = tk.StringVar(value=str(_default_dest()))
        self.dest_entry = ttk.Entry(dest, textvariable=self.dest_var)
        self.dest_entry.grid(row=0, column=0, sticky="ew")
        self.choose_btn = ttk.Button(dest, text="Choose…", command=self._choose_dest)
        self.choose_btn.grid(row=0, column=1, padx=(8, 0))
        self.open_btn = ttk.Button(dest, text="Open", command=self._open_dest)
        self.open_btn.grid(row=0, column=2, padx=(8, 0))

        # ---- Download options ----
        options = ttk.LabelFrame(outer, text="Download options", padding=10)
        options.grid(row=4, column=0, sticky="ew", pady=(10, 0))
        self.force_var = tk.BooleanVar(value=False)
        self.only_missing_var = tk.BooleanVar(value=False)
        self.force_check = ttk.Checkbutton(
            options,
            text="Force re-download (ignore valid files)",
            variable=self.force_var,
            command=self._on_force_toggle,
        )
        self.force_check.grid(row=0, column=0, sticky="w", padx=(0, 20))
        self.only_missing_check = ttk.Checkbutton(
            options,
            text="Only missing (leave corrupt files untouched)",
            variable=self.only_missing_var,
            command=self._on_only_missing_toggle,
        )
        self.only_missing_check.grid(row=0, column=1, sticky="w")
        self.preview_var = tk.BooleanVar(value=False)
        self.preview_check = ttk.Checkbutton(
            options,
            text="Preview only (no download or rename)",
            variable=self.preview_var,
        )
        self.preview_check.grid(row=0, column=2, sticky="w", padx=(20, 0))

        # ---- Actions ----
        actions = ttk.Frame(outer)
        actions.grid(row=5, column=0, sticky="ew", pady=(12, 0))
        self.download_btn = ttk.Button(actions, text="Download cards", command=self._on_download)
        self.download_btn.pack(side="left")
        self.validate_btn = ttk.Button(actions, text="Validate folder", command=self._on_validate)
        self.validate_btn.pack(side="left", padx=(8, 0))
        self.normalize_btn = ttk.Button(
            actions, text="Normalize extensions", command=self._on_normalize
        )
        self.normalize_btn.pack(side="left", padx=(8, 0))
        self.cancel_btn = ttk.Button(
            actions, text="Stop", command=self._on_cancel, state="disabled"
        )
        self.cancel_btn.pack(side="left", padx=(8, 0))
        ttk.Button(actions, text="Save log…", command=self._save_log).pack(
            side="right", padx=(0, 8)
        )
        ttk.Button(actions, text="Quit", command=self._on_close).pack(side="right")

        # ---- Progress + log ----
        prog = ttk.Frame(outer)
        prog.grid(row=6, column=0, sticky="ew", pady=(12, 0))
        prog.columnconfigure(0, weight=1)
        self.progress = ttk.Progressbar(prog, mode="determinate", maximum=100)
        self.progress.grid(row=0, column=0, sticky="ew")
        self.status_var = tk.StringVar(value="Ready.")
        ttk.Label(prog, textvariable=self.status_var).grid(row=1, column=0, sticky="w", pady=(4, 0))

        log_frame = ttk.LabelFrame(outer, text="Log", padding=6)
        log_frame.grid(row=7, column=0, sticky="nsew", pady=(10, 0))
        outer.rowconfigure(7, weight=1)
        log_frame.rowconfigure(0, weight=1)
        log_frame.columnconfigure(0, weight=1)
        self.log_text = tk.Text(
            log_frame,
            height=10,
            wrap="none",
            state="disabled",
            background="#111111",
            foreground="#dddddd",
            insertbackground="#dddddd",
        )
        self.log_text.grid(row=0, column=0, sticky="nsew")
        self.log_scroll_y = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        self.log_scroll_y.grid(row=0, column=1, sticky="ns")
        self.log_scroll_x = ttk.Scrollbar(
            log_frame, orient="horizontal", command=self.log_text.xview
        )
        self.log_scroll_x.grid(row=1, column=0, sticky="ew")
        self.log_text.configure(
            yscrollcommand=self.log_scroll_y.set, xscrollcommand=self.log_scroll_x.set
        )

        self._update_date_mode()

    def _apply_prefs(self) -> None:
        p = self.prefs
        if p.get("callsign"):
            self.callsign_var.set(str(p["callsign"]))
        if p.get("qth"):
            self.qth_var.set(str(p["qth"]))
        if p.get("dest"):
            self.dest_var.set(str(p["dest"]))
        if p.get("date_mode") in ("year", "range"):
            self.date_mode_var.set(str(p["date_mode"]))
        if p.get("year"):
            self.year_var.set(str(p["year"]))
        if p.get("from"):
            self.from_var.set(str(p["from"]))
        if p.get("to"):
            self.to_var.set(str(p["to"]))
        geometry = p.get("geometry")
        if isinstance(geometry, str) and re.fullmatch(r"\d+x\d+(?:[+-]-?\d+){0,2}", geometry):
            try:
                self.root.geometry(geometry)
            except tk.TclError:
                self.root.geometry("820x720")
        else:
            self.root.geometry("820x720")
        self._update_date_mode()

    def _current_prefs(self) -> dict:
        geometry = ""
        try:
            geometry = self.root.geometry()
        except tk.TclError:
            pass
        return {
            "callsign": self.callsign_var.get().strip(),
            "qth": self.qth_var.get().strip(),
            "dest": self.dest_var.get().strip(),
            "date_mode": self.date_mode_var.get(),
            "year": self.year_var.get().strip(),
            "from": self.from_var.get().strip(),
            "to": self.to_var.get().strip(),
            "geometry": geometry,
        }

    def _set_icon(self) -> None:
        for name in ("eqsl-card-downloader.png", "icon.png"):
            icon_path = _resource_path(os.path.join("assets", name))
            if icon_path.is_file():
                try:
                    self._icon_image = tk.PhotoImage(file=str(icon_path))
                    self.root.iconphoto(True, self._icon_image)
                    return
                except tk.TclError:
                    pass

    def _toggle_password(self) -> None:
        self.pass_entry.configure(show="" if self.show_pass_var.get() else "*")

    def _update_date_mode(self) -> None:
        if self.busy:
            self.year_entry.configure(state="disabled")
            self.from_entry.configure(state="disabled")
            self.to_entry.configure(state="disabled")
            return
        is_year = self.date_mode_var.get() == "year"
        self.year_entry.configure(state="normal" if is_year else "disabled")
        state = "disabled" if is_year else "normal"
        self.from_entry.configure(state=state)
        self.to_entry.configure(state=state)

    def _on_force_toggle(self) -> None:
        if self.force_var.get():
            self.only_missing_var.set(False)

    def _on_only_missing_toggle(self) -> None:
        if self.only_missing_var.get():
            self.force_var.set(False)

    def _choose_dest(self) -> None:
        initial = Path(self.dest_var.get() or str(Path.home())).expanduser()
        chosen = filedialog.askdirectory(
            title="Choose destination folder",
            initialdir=str(initial),
            parent=self.root,
        )
        if chosen:
            self.dest_var.set(chosen)

    def _open_dest(self) -> None:
        dest = Path(self.dest_var.get().strip() or _default_dest()).expanduser()
        if not dest.is_dir():
            messagebox.showerror(APP_NAME, f"The folder does not exist:\n{dest}", parent=self.root)
        elif open_path(dest) is False:
            messagebox.showerror(APP_NAME, f"Could not open the folder:\n{dest}", parent=self.root)

    # -------------------------------------------------------------- helpers
    def _log(self, message: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", message + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _save_log(self) -> None:
        chosen = filedialog.asksaveasfilename(
            title="Save log",
            parent=self.root,
            defaultextension=".txt",
            filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
        )
        if not chosen:
            return
        text = self.log_text.get("1.0", "end-1c").rstrip("\n")
        try:
            Path(chosen).expanduser().write_text(text + ("\n" if text else ""), encoding="utf-8")
        except OSError as exc:
            messagebox.showerror(APP_NAME, f"Could not save the log:\n{exc}", parent=self.root)
            return
        self.status_var.set(f"Log saved to {chosen}")

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        state = "disabled" if busy else "normal"
        for widget in (
            self.download_btn,
            self.validate_btn,
            self.normalize_btn,
            self.force_check,
            self.only_missing_check,
            self.preview_check,
            self.callsign_entry,
            self.qth_entry,
            self.pass_entry,
            self.dest_entry,
            self.choose_btn,
            self.open_btn,
            self.year_radio,
            self.range_radio,
        ):
            widget.configure(state=state)
        self.cancel_btn.configure(state="normal" if busy else "disabled")
        for entry in (self.year_entry, self.from_entry, self.to_entry):
            entry.configure(state="disabled" if busy else "normal")
        self._update_date_mode()

    def _resolve_dates(self) -> Optional[tuple[date, date]]:
        if self.date_mode_var.get() == "year":
            raw = self.year_var.get().strip()
            if not re.fullmatch(r"[0-9]{4}", raw):
                messagebox.showerror(APP_NAME, "Enter a valid 4-digit year.", parent=self.root)
                return None
            year = int(raw)
            if not 1900 <= year <= 2100:
                messagebox.showerror(
                    APP_NAME, "Enter a year between 1900 and 2100.", parent=self.root
                )
                return None
            return date(year, 1, 1), date(year, 12, 31)
        try:
            d_from = datetime.strptime(self.from_var.get().strip(), "%Y-%m-%d").date()
            d_to = datetime.strptime(self.to_var.get().strip(), "%Y-%m-%d").date()
        except ValueError:
            messagebox.showerror(
                APP_NAME,
                "Invalid dates. Use the YYYY-MM-DD format.",
                parent=self.root,
            )
            return None
        if not (1900 <= d_from.year <= 2100 and 1900 <= d_to.year <= 2100):
            messagebox.showerror(APP_NAME, "Enter dates between 1900 and 2100.", parent=self.root)
            return None
        if d_to < d_from:
            messagebox.showerror(APP_NAME, "'To' must be on or after 'From'.", parent=self.root)
            return None
        return d_from, d_to

    # -------------------------------------------------------------- actions
    def _on_download(self) -> None:
        if self.busy:
            return
        callsign = self.callsign_var.get().strip()
        password = self.password_var.get()
        qth = self.qth_var.get().strip()
        if not callsign:
            messagebox.showerror(APP_NAME, "Enter your callsign.", parent=self.root)
            return
        if not password:
            messagebox.showerror(APP_NAME, "Enter your password.", parent=self.root)
            return
        dates = self._resolve_dates()
        if dates is None:
            return
        dest = Path(self.dest_var.get().strip() or _default_dest()).expanduser()
        try:
            dest.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror(APP_NAME, f"Could not create the folder:\n{exc}", parent=self.root)
            return

        force = bool(self.force_var.get())
        only_missing = bool(self.only_missing_var.get())
        preview = bool(self.preview_var.get())
        self._log("")
        mode = " preview" if preview else ""
        self._log(f"=== Download{mode} {dates[0]} .. {dates[1]} -> {dest} ===")
        self._start_worker(
            self._download_worker,
            callsign,
            password,
            qth,
            dates,
            dest,
            force,
            only_missing,
            preview,
        )

    def _on_validate(self) -> None:
        if self.busy:
            return
        dest = Path(self.dest_var.get().strip() or _default_dest()).expanduser()
        if not dest.is_dir():
            messagebox.showerror(APP_NAME, f"The folder does not exist:\n{dest}", parent=self.root)
            return
        dates = self._resolve_dates()
        if dates is None:
            return
        self._log("")
        self._log(f"=== Local validation {dates[0]} .. {dates[1]} -> {dest} ===")
        self._start_worker(self._validate_worker, dest, dates)

    def _on_normalize(self) -> None:
        if self.busy:
            return
        dest = Path(self.dest_var.get().strip() or _default_dest()).expanduser()
        if not dest.is_dir():
            messagebox.showerror(APP_NAME, f"The folder does not exist:\n{dest}", parent=self.root)
            return
        preview = bool(self.preview_var.get())
        if not preview and not messagebox.askyesno(
            APP_NAME,
            f"Rename card files whose extension does not match their content?\n\nFolder:\n{dest}",
            parent=self.root,
        ):
            return
        self._log("")
        mode = " (preview)" if preview else ""
        self._log(f"=== Normalize extensions{mode} -> {dest} ===")
        self._start_worker(self._normalize_worker, dest, preview)

    def _on_cancel(self) -> None:
        if self.busy:
            self.cancel_event.set()
            self.status_var.set("Cancelling…")
            self._log("Cancellation requested (stops after the current step).")

    def _start_worker(self, target, *args) -> None:
        self.cancel_event.clear()
        self._close_requested = False
        self._set_busy(True)
        self.progress.configure(value=0)

        def run_guarded() -> None:
            try:
                target(*args)
            except Exception as exc:  # noqa: BLE001 - guarantee a terminal message
                message = f"Unexpected error: {sanitize_error(str(exc))}"
                self._emit("error", message)

        self.worker = threading.Thread(target=run_guarded, daemon=True)
        self.worker.start()

    # -------------------------------------------------------------- workers
    def _emit(self, kind: str, *payload) -> None:
        self.msg_queue.put((kind, *payload))

    def _progress_cb(self, done: int, total: int, text: str) -> None:
        self._emit("progress", done, total, text)

    def _stage_progress(self, _stage: str, done: int, total: int, text: str) -> None:
        self._progress_cb(done, total, text)

    def _validate_worker(self, dest: Path, dates: tuple[date, date]) -> None:
        try:
            paths = list_local_images(dest, dates[0], dates[1])
            self._emit("log", f"image files in range: {len(paths)}")
            if not paths:
                self._emit(
                    "done",
                    "Validation: no files to check in the selected range.",
                    {"kind": "validate", "ok": 0, "corrupt": 0, "total": 0, "dest": str(dest)},
                )
                return
            ok, corrupt, corrupt_names = validate_local_paths(
                paths,
                min(DEFAULT_SCAN_WORKERS, os.cpu_count() or 4),
                progress=self._progress_cb,
                should_cancel=self.cancel_event.is_set,
            )
            if self.cancel_event.is_set():
                summary = {
                    "kind": "validate",
                    "ok": ok,
                    "corrupt": corrupt,
                    "total": len(paths),
                    "cancelled": True,
                    "dest": str(dest),
                }
                self._emit(
                    "done",
                    f"Validation cancelled — checked={ok + corrupt} of {len(paths)}",
                    summary,
                )
                return
            for name in sorted(corrupt_names):
                self._emit("log", f"  CORRUPT: {name}")
            mismatches = [
                (p.name, want) for p in paths if (want := extension_mismatch(p)) is not None
            ]
            for name, want in mismatches:
                self._emit(
                    "log",
                    f"  EXTENSION: {name} -> {want} (use --normalize-extensions)",
                )
            self._emit(
                "done",
                f"Validation finished — ok={ok} corrupt={corrupt} total={len(paths)}",
                {
                    "kind": "validate",
                    "ok": ok,
                    "corrupt": corrupt,
                    "total": len(paths),
                    "dest": str(dest),
                },
            )
        except Exception as exc:  # noqa: BLE001 - surface any error to the user
            self._emit("error", f"Validation error: {sanitize_error(str(exc))}")

    def _normalize_worker(self, dest: Path, dry_run: bool = False) -> None:
        try:
            self._emit(
                "status",
                "Previewing image extensions…" if dry_run else "Normalizing image extensions…",
            )
            stats = normalize_extensions(
                dest,
                dry_run=dry_run,
                log=lambda message: self._emit("log", message),
                should_cancel=self.cancel_event.is_set,
            )
            cancelled = self.cancel_event.is_set()
            summary = {"kind": "normalize", "dest": str(dest), **stats}
            if dry_run:
                summary["dry_run"] = True
            if cancelled:
                summary["cancelled"] = True
                self._emit(
                    "done",
                    f"Normalization cancelled — checked={stats['checked']} "
                    f"renamed={stats['renamed']}",
                    summary,
                )
                return
            if dry_run:
                self._emit(
                    "done",
                    f"Preview finished — would_rename={stats.get('would_rename', 0)} "
                    f"conflicts={stats['conflicts']} errors={stats['errors']}",
                    summary,
                )
                return
            self._emit(
                "done",
                f"Normalization finished — renamed={stats['renamed']} "
                f"conflicts={stats['conflicts']} errors={stats['errors']}",
                summary,
            )
        except Exception as exc:  # noqa: BLE001 - surface any error to the user
            self._emit("error", f"Normalization error: {sanitize_error(str(exc))}")

    def _download_worker(
        self,
        callsign: str,
        password: str,
        qth: str,
        dates: tuple[date, date],
        dest: Path,
        force: bool = False,
        only_missing: bool = False,
        dry_run: bool = False,
    ) -> None:
        d_from, d_to = dates
        try:
            options = DownloadOptions(
                force=force,
                only_missing=only_missing,
                dry_run=dry_run,
                retries=2,
                delay=float(GET_DELAY_SEC),
                workers=min(DEFAULT_SCAN_WORKERS, os.cpu_count() or 4),
            )
            session = make_session()
            result = run_download(
                session,
                callsign,
                password,
                qth,
                d_from,
                d_to,
                dest,
                options,
                log=lambda message: self._emit("log", message),
                progress=self._stage_progress,
                should_cancel=self.cancel_event.is_set,
            )
            summary = result.as_summary(dest)
            if result.cancelled:
                self._emit(
                    "done",
                    f"Cancelled — downloaded={result.downloaded} of {result.total} "
                    f"(pending={result.pending}, failed={result.failed_count})",
                    summary,
                )
                return
            if result.total == 0:
                summary["kind"] = "no_qso"
                self._emit("done", "No QSOs in the selected range.", summary)
                return
            if dry_run:
                summary["dry_run"] = True
                self._emit(
                    "done",
                    f"Preview finished — pending={result.pending} total={result.total}",
                    summary,
                )
                return
            if (
                result.downloaded == 0
                and result.failed_count == 0
                and result.pending == 0
                and result.skipped > 0
            ):
                self._emit(
                    "done",
                    "Nothing pending: everything is downloaded and valid.",
                    summary,
                )
                return
            self._emit(
                "done",
                f"Download finished — new={result.downloaded} valid={result.skipped} "
                f"failed={result.failed_count} total={result.total}",
                summary,
            )
        except EQSLNoQSOError:
            self._emit(
                "done",
                "No QSOs found for the selected date range.",
                {"kind": "no_qso", "dest": str(dest)},
            )
        except (requests.RequestException, EQSLError, OSError) as exc:
            self._emit("error", _sanitize_for_display(str(exc), password))
        except Exception as exc:  # noqa: BLE001 - surface any error to the user
            self._emit("error", f"Unexpected error: {_sanitize_for_display(str(exc), password)}")

    # ------------------------------------------------------------ queue pump
    def _drain_queue(self) -> None:
        try:
            while True:
                msg = self.msg_queue.get_nowait()
                kind = msg[0]
                if kind == "log":
                    self._log(msg[1])
                elif kind == "status":
                    self.status_var.set(msg[1])
                elif kind == "progress":
                    done, total, text = msg[1], msg[2], msg[3]
                    if total > 0:
                        self.progress.configure(mode="determinate", maximum=total, value=done)
                    if text:
                        self.status_var.set(text)
                elif kind == "done":
                    self._log(msg[1])
                    self.status_var.set(msg[1])
                    summary = msg[2] if len(msg) > 2 and isinstance(msg[2], dict) else None
                    if not (summary and summary.get("cancelled")):
                        # A cancelled run must not look like a completed one.
                        self.progress.configure(mode="determinate", value=self.progress["maximum"])
                    self._set_busy(False)
                    if summary is not None and not self._close_requested:
                        messagebox.showinfo(APP_NAME, format_summary(summary), parent=self.root)
                elif kind == "error":
                    self._log("ERROR: " + msg[1])
                    self.status_var.set("Error.")
                    self._set_busy(False)
                    if not self._close_requested:
                        messagebox.showerror(APP_NAME, msg[1], parent=self.root)
        except queue.Empty:
            pass
        if self._close_requested and not self.busy:
            self._finish_close()
            return
        self.root.after(100, self._drain_queue)

    def _finish_close(self) -> None:
        if not save_prefs(self._current_prefs()):
            self._log("Warning: could not save preferences.")
        self.root.destroy()

    def _on_close(self) -> None:
        if self.busy:
            if not messagebox.askyesno(
                APP_NAME,
                "A task is running. Cancel and quit?",
                parent=self.root,
            ):
                return
            self._close_requested = True
            self.cancel_event.set()
            self.status_var.set("Cancelling — waiting for the current step to finish…")
            self._log("Cancellation requested (stops after the current step).")
            return
        self._finish_close()


def main() -> int:
    # Allow the bundled binary to double as the command-line tool, e.g.:
    #   eQSL_Card_Downloader --validate-only --dest ~/cards
    if len(sys.argv) > 1:
        if sys.stdout is None:
            # Windowed Windows build: there is no console to print to. Do not
            # silently run the CLI; explain that this build is GUI-only.
            root = tk.Tk()
            root.withdraw()
            _configure_dialog_font(root)
            messagebox.showinfo(
                APP_NAME,
                "This build is GUI-only. Run the application without arguments.",
                parent=root,
            )
            root.destroy()
            return 2
        return eqsl_download.main()

    root = tk.Tk(className="eQSL-Card-Downloader")
    EQSLCardGUI(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
