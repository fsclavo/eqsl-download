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
from eqsl_i18n import language_label, resolve_language, translate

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
    "language",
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


def format_summary(summary: dict, language: str = "en") -> str:
    """Human-readable end-of-run summary for the GUI dialog."""

    def tr(text: str, **kwargs) -> str:
        return translate(text, language, **kwargs)

    dest = summary.get("dest", "")
    if summary.get("kind") == "validate":
        title = (
            tr("Validation cancelled.") if summary.get("cancelled") else tr("Validation finished.")
        )
        return tr(
            "{title}\n\nValid: {ok}\nCorrupt: {corrupt}\nTotal: {total}\n\nFolder:\n{dest}",
            title=title,
            ok=summary.get("ok", 0),
            corrupt=summary.get("corrupt", 0),
            total=summary.get("total", 0),
            dest=dest,
        )
    if summary.get("kind") == "normalize":
        if summary.get("cancelled"):
            title = tr("Extension normalization cancelled.")
        elif summary.get("dry_run"):
            title = tr("Extension normalization preview (nothing was renamed).")
        else:
            title = tr("Extension normalization finished.")
        return tr(
            "{title}\n\nChecked: {checked}\nRenamed: {renamed}\nWould rename: {would_rename}\n"
            "Already OK: {ok}\nConflicts: {conflicts}\nUnsupported: {unsupported}\n"
            "Invalid: {invalid}\nUnreadable: {unreadable}\nErrors: {errors}\n\nFolder:\n{dest}",
            title=title,
            checked=summary.get("checked", 0),
            renamed=summary.get("renamed", 0),
            would_rename=summary.get("would_rename", 0),
            ok=summary.get("ok", 0),
            conflicts=summary.get("conflicts", 0),
            unsupported=summary.get("unsupported", 0),
            invalid=summary.get("invalid", 0),
            unreadable=summary.get("unreadable", 0),
            errors=summary.get("errors", 0),
            dest=dest,
        )
    if summary.get("kind") == "no_qso":
        return tr("No QSOs were found for the selected date range.\n\nFolder:\n{dest}", dest=dest)
    failure_note = ""
    if summary.get("failures_error"):
        failure_note = tr("\n\nFailure list error:\n{error}", error=summary["failures_error"])
    elif summary.get("failures_file"):
        failure_note = tr("\n\nFailure list:\n{path}", path=summary["failures_file"])

    if summary.get("dry_run"):
        return tr(
            "Download preview (nothing was downloaded).\n\nPending: {pending}\n"
            "Skipped (already valid): {skipped}\nCorrupt found: {corrupt}\n"
            "Total unique: {total}\n\nFolder:\n{dest}",
            pending=summary.get("pending", 0),
            skipped=summary.get("skipped", 0),
            corrupt=summary.get("corrupt", 0),
            total=summary.get("total", 0),
            dest=dest,
        )
    if summary.get("cancelled"):
        return tr(
            "Download cancelled.\n\nDownloaded: {downloaded}\nPending: {pending}\n"
            "Skipped (already valid): {skipped}\nCorrupt found: {corrupt}\n"
            "Failed: {failed}\nTotal unique: {total}\n\nFolder:\n{dest}{failure_note}",
            downloaded=summary.get("downloaded", 0),
            pending=summary.get("pending", 0),
            skipped=summary.get("skipped", 0),
            corrupt=summary.get("corrupt", 0),
            failed=summary.get("failed", 0),
            total=summary.get("total", 0),
            dest=dest,
            failure_note=failure_note,
        )
    return tr(
        "Download finished.\n\nDownloaded: {downloaded}\n"
        "Skipped (already valid): {skipped}\nCorrupt found: {corrupt}\n"
        "Failed: {failed}\nTotal unique: {total}\n\nFolder:\n{dest}{failure_note}",
        downloaded=summary.get("downloaded", 0),
        skipped=summary.get("skipped", 0),
        corrupt=summary.get("corrupt", 0),
        failed=summary.get("failed", 0),
        total=summary.get("total", 0),
        dest=dest,
        failure_note=failure_note,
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
        self.language_pref = str(self.prefs.get("language") or "auto")
        self.language = resolve_language(self.language_pref)

        self._build_ui()
        self._apply_prefs()
        self._set_icon()
        self.callsign_entry.focus_set()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<Control-q>", lambda _event: self._on_close())
        self.root.bind("<Control-Return>", lambda _event: self._on_download())
        self.root.bind("<Control-s>", lambda _event: self._save_log())
        self.root.bind("<F1>", lambda _event: self._show_help())
        self.root.bind("<Escape>", lambda _event: self._on_cancel())
        self.root.after(100, self._drain_queue)

    def _t(self, text: str, **kwargs) -> str:
        return translate(text, self.language, **kwargs)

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
        language_frame = ttk.Frame(header)
        language_frame.pack(anchor="e")
        ttk.Label(language_frame, text=self._t("Language:")).pack(side="left")
        self.language_var = tk.StringVar(value=self._t(language_label(self.language_pref)))
        self.language_combo = ttk.Combobox(
            language_frame,
            textvariable=self.language_var,
            values=[self._t("Auto"), self._t("English"), self._t("Español")],
            state="readonly",
            width=12,
        )
        self.language_combo.pack(side="left", padx=(6, 0))
        self.language_combo.bind("<<ComboboxSelected>>", self._on_language_change)
        ttk.Label(header, text=APP_NAME, style="Header.TLabel").pack(anchor="w")
        ttk.Label(header, text=f"v{APP_VERSION}", style="Sub.TLabel").pack(anchor="w")
        ttk.Label(
            header,
            text=self._t("Download your eQSL.cc QSL cards as images"),
            style="Sub.TLabel",
        ).pack(anchor="w")

        # ---- Credentials ----
        cred = ttk.LabelFrame(outer, text=self._t("eQSL credentials"), padding=10)
        cred.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        cred.columnconfigure(1, weight=1)

        ttk.Label(cred, text=self._t("Callsign:")).grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.callsign_var = tk.StringVar()
        self.callsign_entry = ttk.Entry(cred, textvariable=self.callsign_var)
        self.callsign_entry.grid(row=0, column=1, sticky="ew")

        ttk.Label(cred, text=self._t("Password:")).grid(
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
            text=self._t("Show"),
            variable=self.show_pass_var,
            command=self._toggle_password,
        ).grid(row=0, column=1, padx=(6, 0))

        ttk.Label(cred, text=self._t("QTH (optional):")).grid(
            row=2, column=0, sticky="w", padx=(0, 8), pady=(6, 0)
        )
        self.qth_var = tk.StringVar()
        self.qth_entry = ttk.Entry(cred, textvariable=self.qth_var)
        self.qth_entry.grid(row=2, column=1, sticky="ew", pady=(6, 0))

        # ---- Date range ----
        rng = ttk.LabelFrame(outer, text=self._t("QSO date range"), padding=10)
        rng.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        rng.columnconfigure(3, weight=1)

        self.date_mode_var = tk.StringVar(value="year")
        self.year_radio = ttk.Radiobutton(
            rng,
            text=self._t("Full year"),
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
            text=self._t("From:"),
            value="range",
            variable=self.date_mode_var,
            command=self._update_date_mode,
        )
        self.range_radio.grid(row=0, column=2, sticky="w")
        self.from_var = tk.StringVar(value=f"{date.today().year}-01-01")
        self.from_entry = ttk.Entry(rng, textvariable=self.from_var, width=12)
        self.from_entry.grid(row=0, column=3, sticky="w", padx=(6, 10))

        ttk.Label(rng, text=self._t("To:")).grid(row=0, column=4, sticky="w")
        self.to_var = tk.StringVar(value=date.today().strftime("%Y-%m-%d"))
        self.to_entry = ttk.Entry(rng, textvariable=self.to_var, width=12)
        self.to_entry.grid(row=0, column=5, sticky="w", padx=(6, 0))

        ttk.Label(rng, text=self._t("Date format: YYYY-MM-DD"), style="Sub.TLabel").grid(
            row=1, column=0, columnspan=6, sticky="w", pady=(6, 0)
        )

        # ---- Destination ----
        dest = ttk.LabelFrame(outer, text=self._t("Destination folder"), padding=10)
        dest.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        dest.columnconfigure(0, weight=1)
        self.dest_var = tk.StringVar(value=str(_default_dest()))
        self.dest_entry = ttk.Entry(dest, textvariable=self.dest_var)
        self.dest_entry.grid(row=0, column=0, sticky="ew")
        self.choose_btn = ttk.Button(dest, text=self._t("Choose…"), command=self._choose_dest)
        self.choose_btn.grid(row=0, column=1, padx=(8, 0))
        self.open_btn = ttk.Button(dest, text=self._t("Open"), command=self._open_dest)
        self.open_btn.grid(row=0, column=2, padx=(8, 0))

        # ---- Download options ----
        options = ttk.LabelFrame(outer, text=self._t("Download options"), padding=10)
        options.grid(row=4, column=0, sticky="ew", pady=(10, 0))
        self.force_var = tk.BooleanVar(value=False)
        self.only_missing_var = tk.BooleanVar(value=False)
        self.force_check = ttk.Checkbutton(
            options,
            text=self._t("Force re-download (ignore valid files)"),
            variable=self.force_var,
            command=self._on_force_toggle,
        )
        self.force_check.grid(row=0, column=0, sticky="w", padx=(0, 20))
        self.only_missing_check = ttk.Checkbutton(
            options,
            text=self._t("Only missing (leave corrupt files untouched)"),
            variable=self.only_missing_var,
            command=self._on_only_missing_toggle,
        )
        self.only_missing_check.grid(row=0, column=1, sticky="w")
        self.preview_var = tk.BooleanVar(value=False)
        self.preview_check = ttk.Checkbutton(
            options,
            text=self._t("Preview only (no download or rename)"),
            variable=self.preview_var,
        )
        self.preview_check.grid(row=0, column=2, sticky="w", padx=(20, 0))

        # ---- Actions ----
        actions = ttk.Frame(outer)
        actions.grid(row=5, column=0, sticky="ew", pady=(12, 0))
        self.download_btn = ttk.Button(
            actions, text=self._t("Download cards"), command=self._on_download
        )
        self.download_btn.pack(side="left")
        self.validate_btn = ttk.Button(
            actions, text=self._t("Validate folder"), command=self._on_validate
        )
        self.validate_btn.pack(side="left", padx=(8, 0))
        self.normalize_btn = ttk.Button(
            actions, text=self._t("Normalize extensions"), command=self._on_normalize
        )
        self.normalize_btn.pack(side="left", padx=(8, 0))
        self.cancel_btn = ttk.Button(
            actions, text=self._t("Stop"), command=self._on_cancel, state="disabled"
        )
        self.cancel_btn.pack(side="left", padx=(8, 0))
        ttk.Button(actions, text=self._t("Save log…"), command=self._save_log).pack(
            side="right", padx=(0, 8)
        )
        ttk.Button(actions, text=self._t("Quit"), command=self._on_close).pack(side="right")

        # ---- Progress + log ----
        prog = ttk.Frame(outer)
        prog.grid(row=6, column=0, sticky="ew", pady=(12, 0))
        prog.columnconfigure(0, weight=1)
        self.progress = ttk.Progressbar(prog, mode="determinate", maximum=100)
        self.progress.grid(row=0, column=0, sticky="ew")
        self.status_var = tk.StringVar(value=self._t("Ready."))
        ttk.Label(prog, textvariable=self.status_var).grid(row=1, column=0, sticky="w", pady=(4, 0))

        log_frame = ttk.LabelFrame(outer, text=self._t("Log"), padding=6)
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
        if hasattr(self, "language_var"):
            self.language_var.set(self._t(language_label(self.language_pref)))
        geometry = p.get("geometry")
        safe_geometry = self._safe_geometry(geometry) if isinstance(geometry, str) else None
        if safe_geometry is not None:
            try:
                self.root.geometry(safe_geometry)
            except tk.TclError:
                self.root.geometry("820x720")
        else:
            self.root.geometry("820x720")
        self._update_date_mode()

    def _safe_geometry(self, geometry: str) -> Optional[str]:
        match = re.fullmatch(r"(\d+)x(\d+)(?:([+-]\d+)([+-]\d+))?", geometry)
        if not match:
            return None
        width, height = int(match.group(1)), int(match.group(2))
        x = int(match.group(3)) if match.group(3) else None
        y = int(match.group(4)) if match.group(4) else None
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        if width < 720 or height < 560 or width > screen_w or height > screen_h:
            return None
        if x is not None and (x < 0 or y < 0 or x > screen_w - 100 or y > screen_h - 100):
            return None
        return geometry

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
            "language": self.language_pref,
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

    def _on_language_change(self, _event=None) -> None:
        choices = {
            self._t("Auto"): "auto",
            self._t("English"): "en",
            self._t("Español"): "es",
        }
        self.language_pref = choices.get(self.language_var.get(), "auto")
        save_prefs(self._current_prefs())
        messagebox.showinfo(
            APP_NAME,
            translate(
                "Restart the application to apply the language change.",
                resolve_language(self.language_pref),
            ),
            parent=self.root,
        )

    def _show_help(self) -> None:
        messagebox.showinfo(
            self._t("Keyboard shortcuts"),
            self._t(
                "Ctrl+Return: start download\nCtrl+S: save log\n"
                "Escape: cancel\nCtrl+Q: quit\nF1: this help"
            ),
            parent=self.root,
        )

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
            title=self._t("Choose destination folder"),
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
            title=self._t("Save log"),
            parent=self.root,
            defaultextension=".txt",
            filetypes=[
                (self._t("Text files"), "*.txt"),
                (self._t("All files"), "*.*"),
            ],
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
                messagebox.showerror(
                    APP_NAME, self._t("Enter a valid 4-digit year."), parent=self.root
                )
                return None
            year = int(raw)
            if not 1900 <= year <= 2100:
                messagebox.showerror(
                    APP_NAME,
                    self._t("Enter a year between 1900 and 2100."),
                    parent=self.root,
                )
                return None
            return date(year, 1, 1), date(year, 12, 31)
        try:
            d_from = datetime.strptime(self.from_var.get().strip(), "%Y-%m-%d").date()
            d_to = datetime.strptime(self.to_var.get().strip(), "%Y-%m-%d").date()
        except ValueError:
            messagebox.showerror(
                APP_NAME,
                self._t("Invalid dates. Use the YYYY-MM-DD format."),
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
            messagebox.showerror(APP_NAME, self._t("Enter your callsign."), parent=self.root)
            return
        if not password:
            messagebox.showerror(APP_NAME, self._t("Enter your password."), parent=self.root)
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
        mode = self._t(" preview") if preview else ""
        self._log(
            self._t(
                "=== Download{mode} {start} .. {end} -> {dest} ===",
                mode=mode,
                start=dates[0],
                end=dates[1],
                dest=dest,
            )
        )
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
            messagebox.showerror(
                APP_NAME,
                self._t("The folder does not exist:\n{dest}", dest=dest),
                parent=self.root,
            )
            return
        dates = self._resolve_dates()
        if dates is None:
            return
        self._log("")
        self._log(
            self._t(
                "=== Local validation {start} .. {end} -> {dest} ===",
                start=dates[0],
                end=dates[1],
                dest=dest,
            )
        )
        self._start_worker(self._validate_worker, dest, dates)

    def _on_normalize(self) -> None:
        if self.busy:
            return
        dest = Path(self.dest_var.get().strip() or _default_dest()).expanduser()
        if not dest.is_dir():
            messagebox.showerror(
                APP_NAME,
                self._t("The folder does not exist:\n{dest}", dest=dest),
                parent=self.root,
            )
            return
        preview = bool(self.preview_var.get())
        if not preview and not messagebox.askyesno(
            APP_NAME,
            self._t(
                "Rename card files whose extension does not match their content?"
                "\n\nFolder:\n{dest}",
                dest=dest,
            ),
            parent=self.root,
        ):
            return
        self._log("")
        mode = self._t(" (preview)") if preview else ""
        self._log(
            self._t(
                "=== Normalize extensions{mode} -> {dest} ===",
                mode=mode,
                dest=dest,
            )
        )
        self._start_worker(self._normalize_worker, dest, preview)

    def _on_cancel(self) -> None:
        if self.busy:
            self.cancel_event.set()
            self.status_var.set(self._t("Cancelling…"))
            self._log(self._t("Cancellation requested (stops after the current step)."))

    def _start_worker(self, target, *args) -> None:
        self.cancel_event.clear()
        self._close_requested = False
        self._set_busy(True)
        self.progress.configure(value=0)

        def run_guarded() -> None:
            try:
                target(*args)
            except Exception as exc:  # noqa: BLE001 - guarantee a terminal message
                message = self._t(
                    "Unexpected error: {message}",
                    message=sanitize_error(str(exc)),
                )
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
            self._emit(
                "log",
                self._t("image files in range: {count}", count=len(paths)),
            )
            if not paths:
                self._emit(
                    "done",
                    self._t("Validation: no files to check in the selected range."),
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
                    self._t(
                        "Validation cancelled — checked={checked} of {total}",
                        checked=ok + corrupt,
                        total=len(paths),
                    ),
                    summary,
                )
                return
            for name in sorted(corrupt_names):
                self._emit("log", self._t("  CORRUPT: {name}", name=name))
            mismatches = [
                (p.name, want) for p in paths if (want := extension_mismatch(p)) is not None
            ]
            for name, want in mismatches:
                self._emit(
                    "log",
                    self._t(
                        "  EXTENSION: {name} -> {want} (use --normalize-extensions)",
                        name=name,
                        want=want,
                    ),
                )
            self._emit(
                "done",
                self._t(
                    "Validation finished — ok={ok} corrupt={corrupt} total={total}",
                    ok=ok,
                    corrupt=corrupt,
                    total=len(paths),
                ),
                {
                    "kind": "validate",
                    "ok": ok,
                    "corrupt": corrupt,
                    "total": len(paths),
                    "dest": str(dest),
                },
            )
        except Exception as exc:  # noqa: BLE001 - surface any error to the user
            self._emit(
                "error",
                self._t("Validation error: {message}", message=sanitize_error(str(exc))),
            )

    def _normalize_worker(self, dest: Path, dry_run: bool = False) -> None:
        try:
            self._emit(
                "status",
                self._t(
                    "Previewing image extensions…" if dry_run else "Normalizing image extensions…"
                ),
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
                    self._t(
                        "Normalization cancelled — checked={checked} renamed={renamed}",
                        checked=stats["checked"],
                        renamed=stats["renamed"],
                    ),
                    summary,
                )
                return
            if dry_run:
                self._emit(
                    "done",
                    self._t(
                        "Preview finished — would_rename={would_rename} "
                        "conflicts={conflicts} errors={errors}",
                        would_rename=stats.get("would_rename", 0),
                        conflicts=stats["conflicts"],
                        errors=stats["errors"],
                    ),
                    summary,
                )
                return
            self._emit(
                "done",
                self._t(
                    "Normalization finished — renamed={renamed} "
                    "conflicts={conflicts} errors={errors}",
                    renamed=stats["renamed"],
                    conflicts=stats["conflicts"],
                    errors=stats["errors"],
                ),
                summary,
            )
        except Exception as exc:  # noqa: BLE001 - surface any error to the user
            self._emit(
                "error",
                self._t("Normalization error: {message}", message=sanitize_error(str(exc))),
            )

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
                    self._t(
                        "Cancelled — downloaded={downloaded} of {total} "
                        "(pending={pending}, failed={failed})",
                        downloaded=result.downloaded,
                        total=result.total,
                        pending=result.pending,
                        failed=result.failed_count,
                    ),
                    summary,
                )
                return
            if result.total == 0:
                summary["kind"] = "no_qso"
                self._emit("done", self._t("No QSOs in the selected range."), summary)
                return
            if dry_run:
                summary["dry_run"] = True
                self._emit(
                    "done",
                    self._t(
                        "Preview finished — pending={pending} total={total}",
                        pending=result.pending,
                        total=result.total,
                    ),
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
                    self._t("Nothing pending: everything is downloaded and valid."),
                    summary,
                )
                return
            self._emit(
                "done",
                self._t(
                    "Download finished — new={downloaded} valid={skipped} "
                    "failed={failed} total={total}",
                    downloaded=result.downloaded,
                    skipped=result.skipped,
                    failed=result.failed_count,
                    total=result.total,
                ),
                summary,
            )
        except EQSLNoQSOError:
            self._emit(
                "done",
                self._t("No QSOs found for the selected date range."),
                {"kind": "no_qso", "dest": str(dest)},
            )
        except (requests.RequestException, EQSLError, OSError) as exc:
            self._emit("error", _sanitize_for_display(str(exc), password))
        except Exception as exc:  # noqa: BLE001 - surface any error to the user
            self._emit(
                "error",
                self._t(
                    "Unexpected error: {message}",
                    message=_sanitize_for_display(str(exc), password),
                ),
            )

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
                    self._log(self._t("ERROR: {message}", message=msg[1]))
                    self.status_var.set(self._t("Error."))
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
            self._log(self._t("Warning: could not save preferences."))
        self.root.destroy()

    def _on_close(self) -> None:
        if self.busy:
            if not messagebox.askyesno(
                APP_NAME,
                self._t("A task is running. Cancel and quit?"),
                parent=self.root,
            ):
                return
            self._close_requested = True
            self.cancel_event.set()
            self.status_var.set(self._t("Cancelling — waiting for the current step to finish…"))
            self._log(self._t("Cancellation requested (stops after the current step)."))
            return
        self._finish_close()


def main() -> int:
    # Allow the bundled binary to double as the command-line tool, e.g.:
    #   eQSL_Card_Downloader --validate-only --dest ~/cards
    if len(sys.argv) > 1:
        if sys.stdout is None:
            # Windowed Windows build: there is no console to print to. Do not
            # silently run the CLI; explain that this build is GUI-only.
            prefs = load_prefs()
            language = resolve_language(str(prefs.get("language") or "auto"))
            root = tk.Tk()
            root.withdraw()
            _configure_dialog_font(root)
            messagebox.showinfo(
                APP_NAME,
                translate(
                    "This build is GUI-only. Run the application without arguments.",
                    language,
                ),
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
