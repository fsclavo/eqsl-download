"""GUI smoke tests (need tkinter and a display; run under xvfb in CI)."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

tk = pytest.importorskip("tkinter")

import eqsl_core  # noqa: E402  (import after the tkinter guard)
import eqsl_gui  # noqa: E402  (import after the tkinter guard)

pytestmark = pytest.mark.gui


@pytest.fixture(autouse=True)
def _isolate_gui_prefs(monkeypatch, tmp_path):
    """Never read or write the developer's real GUI configuration."""
    monkeypatch.setattr(eqsl_gui, "_config_path", lambda: tmp_path / "config.json")
    monkeypatch.setattr(eqsl_gui, "_default_dest", lambda: tmp_path / "eQSL-Card-Downloader")


def _require_display():
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("no display available")


def _create_root():
    """Create a Tk root, retrying briefly for transient Windows Tcl init races."""
    last_error = None
    for _attempt in range(3):
        try:
            return tk.Tk()
        except tk.TclError as exc:
            last_error = exc
            time.sleep(0.2)
    raise last_error


def test_gui_builds_and_toggles_date_mode(gui_app):
    app, root = gui_app
    root.update()

    assert app.date_mode_var.get() == "year"
    assert str(app.year_entry["state"]) == "normal"
    assert str(app.from_entry["state"]) == "disabled"

    app.date_mode_var.set("range")
    app._update_date_mode()
    root.update()
    assert str(app.from_entry["state"]) == "normal"
    assert str(app.year_entry["state"]) == "disabled"


def test_gui_resolves_year_and_range(gui_app):
    app, _root = gui_app

    app.date_mode_var.set("year")
    app.year_var.set("2024")
    assert app._resolve_dates() == (
        eqsl_gui.date(2024, 1, 1),
        eqsl_gui.date(2024, 12, 31),
    )

    app.date_mode_var.set("range")
    app.from_var.set("2024-01-01")
    app.to_var.set("2024-06-30")
    assert app._resolve_dates() == (
        eqsl_gui.date(2024, 1, 1),
        eqsl_gui.date(2024, 6, 30),
    )


def test_gui_rejects_year_zero(monkeypatch, gui_app):
    app, _root = gui_app
    errors = []
    monkeypatch.setattr(
        eqsl_gui.messagebox, "showerror", lambda *args, **kwargs: errors.append(args)
    )
    app.date_mode_var.set("year")
    app.year_var.set("0000")
    assert app._resolve_dates() is None
    assert errors


def test_prefs_roundtrip_excludes_password(tmp_path):
    path = tmp_path / "config.json"
    prefs = {
        "callsign": "LU1ABC",
        "password": "SECRET",
        "dest": "/tmp/cards",
        "date_mode": "range",
        "year": "2024",
        "from": "2024-01-01",
        "to": "2024-12-31",
        "geometry": "800x600",
        "junk": "ignored",
    }
    assert eqsl_gui.save_prefs(prefs, path) is True
    loaded = eqsl_gui.load_prefs(path)
    assert loaded["callsign"] == "LU1ABC"
    assert "password" not in loaded
    assert "junk" not in loaded


def test_prefs_corrupt_file_returns_empty(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{not valid json", encoding="utf-8")
    assert eqsl_gui.load_prefs(path) == {}


def test_prefs_non_object_returns_empty(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("[1, 2, 3]", encoding="utf-8")
    assert eqsl_gui.load_prefs(path) == {}


def test_validate_worker_uses_date_range(monkeypatch, tmp_path, gui_app):
    app, _root = gui_app
    calls = {}

    def fake_list(dest, d_from, d_to):
        calls["args"] = (dest, d_from, d_to)
        return []

    monkeypatch.setattr(eqsl_gui, "list_local_images", fake_list)
    d_from = eqsl_gui.date(2024, 1, 1)
    d_to = eqsl_gui.date(2024, 12, 31)
    app._validate_worker(tmp_path, (d_from, d_to))

    assert calls["args"] == (tmp_path, d_from, d_to)
    messages = []
    while not app.msg_queue.empty():
        messages.append(app.msg_queue.get_nowait())
    assert messages[-1][0] == "done"


def test_format_summary_download_and_validate():
    download = eqsl_gui.format_summary(
        {
            "kind": "download",
            "downloaded": 2,
            "skipped": 1,
            "corrupt": 0,
            "failed": 1,
            "total": 4,
            "dest": "/tmp/cards",
        }
    )
    assert "Downloaded: 2" in download
    assert "Failed: 1" in download
    assert "/tmp/cards" in download

    validate = eqsl_gui.format_summary(
        {"kind": "validate", "ok": 3, "corrupt": 1, "total": 4, "dest": "/tmp/x"}
    )
    assert "Valid: 3" in validate
    assert "Corrupt: 1" in validate

    normalize = eqsl_gui.format_summary(
        {
            "kind": "normalize",
            "checked": 4,
            "renamed": 2,
            "ok": 1,
            "conflicts": 1,
            "unsupported": 0,
            "errors": 0,
            "dest": "/tmp/x",
        }
    )
    assert "Renamed: 2" in normalize
    assert "Conflicts: 1" in normalize

    no_qso = eqsl_gui.format_summary({"kind": "no_qso", "dest": "/tmp/x"})
    assert "No QSOs" in no_qso

    validate_cancelled = eqsl_gui.format_summary(
        {
            "kind": "validate",
            "ok": 1,
            "corrupt": 0,
            "total": 3,
            "cancelled": True,
            "dest": "/tmp/x",
        }
    )
    assert "cancelled" in validate_cancelled.lower()

    cancelled = eqsl_gui.format_summary(
        {
            "kind": "download",
            "downloaded": 1,
            "skipped": 0,
            "corrupt": 0,
            "failed": 0,
            "pending": 2,
            "total": 3,
            "cancelled": True,
            "dest": "/tmp/x",
        }
    )
    assert "cancelled" in cancelled.lower()
    assert "Pending: 2" in cancelled


# ---------------------------------------------------------------- GUI workers
ADIF = (
    "<EOH>\n"
    "<CALL:5>W1AW <QSO_DATE:8>20240315 <TIME_ON:4>1200 <BAND:3>20m <MODE:3>FT8 <EOR>\n"
    "<CALL:4>K1ZZ<QSO_DATE:8>20240316<TIME_ON:4>0900<BAND:3>40m<MODE:2>CW<EOR>\n"
)


@pytest.fixture
def gui_app(monkeypatch):
    _require_display()
    monkeypatch.setattr(eqsl_gui, "load_prefs", lambda *a, **k: {"language": "en"})
    root = _create_root()
    try:
        app = eqsl_gui.EQSLCardGUI(root)
        yield app, root
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def _drain(app):
    messages = []
    while not app.msg_queue.empty():
        messages.append(app.msg_queue.get_nowait())
    return messages


def _fake_session(monkeypatch):
    monkeypatch.setattr(eqsl_gui, "make_session", lambda: object())


@pytest.mark.skipif(
    sys.platform != "linux",
    reason="inspects the X11 tk_messageBox widget font",
)
def test_messagebox_uses_application_default_font(gui_app):
    app, root = gui_app
    captured = {}

    def close_messagebox():
        try:
            captured["font"] = str(root.tk.call(".__tk__messagebox.msg", "cget", "-font"))
        finally:
            root.tk.call("destroy", ".__tk__messagebox")

    root.after(100, close_messagebox)
    eqsl_gui.messagebox.showinfo("Title", "Hello world", parent=root)

    assert "TkDefaultFont" in captured["font"]


def test_toggle_password_and_prefs(gui_app):
    app, _root = gui_app
    assert str(app.pass_entry["show"]) == "*"
    app.show_pass_var.set(True)
    app._toggle_password()
    assert str(app.pass_entry["show"]) == ""
    app.show_pass_var.set(False)
    app._toggle_password()

    app.callsign_var.set("LU1ABC")
    app.qth_var.set("Home")
    app.dest_var.set("/tmp/cards")
    prefs = app._current_prefs()
    assert prefs["callsign"] == "LU1ABC"
    assert "password" not in prefs


def test_open_dest_calls_open_path(monkeypatch, gui_app, tmp_path):
    app, _root = gui_app
    called = {}
    monkeypatch.setattr(eqsl_gui, "open_path", lambda p: called.setdefault("path", p))
    app.dest_var.set(str(tmp_path))
    app._open_dest()
    assert called["path"] == tmp_path


def test_on_cancel_sets_event(gui_app):
    app, _root = gui_app
    app.busy = True
    app._on_cancel()
    assert app.cancel_event.is_set()


def test_download_options_are_exclusive(gui_app):
    app, _root = gui_app
    app.force_var.set(True)
    app._on_force_toggle()
    assert app.only_missing_var.get() is False

    app.only_missing_var.set(True)
    app._on_only_missing_toggle()
    assert app.force_var.get() is False


def test_on_download_passes_download_options(monkeypatch, gui_app, tmp_path):
    app, _root = gui_app
    app.callsign_var.set("LU1ABC")
    app.password_var.set("pw")
    app.dest_var.set(str(tmp_path))
    app.date_mode_var.set("year")
    app.year_var.set("2024")
    app.force_var.set(True)
    app._on_force_toggle()

    captured = {}
    monkeypatch.setattr(
        app,
        "_start_worker",
        lambda target, *args: captured.update(target=target, args=args),
    )
    app._on_download()

    assert captured["target"] == app._download_worker
    assert captured["args"][-3:] == (True, False, False)


def test_download_worker_passes_download_options(monkeypatch, gui_app, tmp_path):
    app, _root = gui_app
    _fake_session(monkeypatch)
    captured = {}

    def fake_run(session, username, password, qth, d_from, d_to, dest, options, **kwargs):
        captured["options"] = options
        return eqsl_core.DownloadResult(total=1, skipped=1)

    monkeypatch.setattr(eqsl_gui, "run_download", fake_run)
    app._download_worker(
        "LU1ABC",
        "pw",
        "",
        (eqsl_gui.date(2024, 1, 1), eqsl_gui.date(2024, 12, 31)),
        tmp_path,
        force=True,
        only_missing=False,
    )

    assert captured["options"].force is True
    assert captured["options"].only_missing is False


def test_download_worker_success(monkeypatch, gui_app, tmp_path, jpeg_bytes):
    app, _root = gui_app
    _fake_session(monkeypatch)
    monkeypatch.setattr(eqsl_gui, "GET_DELAY_SEC", 0)
    monkeypatch.setattr(eqsl_core, "fetch_inbox_adif", lambda *a, **k: ADIF)

    def fake_download(session, u, p, qso, dest_dir, base, log=None, **kwargs):
        (dest_dir / (base + ".jpg")).write_bytes(jpeg_bytes)
        return True, "ok"

    monkeypatch.setattr(eqsl_core, "download_card", fake_download)

    app._download_worker(
        "LU1ABC",
        "pw",
        "",
        (eqsl_gui.date(2024, 1, 1), eqsl_gui.date(2024, 12, 31)),
        tmp_path,
    )
    done = [m for m in _drain(app) if m[0] == "done"]
    assert done
    summary = done[-1][2]
    assert summary["kind"] == "download"
    assert summary["downloaded"] == 2
    assert summary["failed"] == 0


def test_download_worker_cancelled(monkeypatch, gui_app, tmp_path):
    app, _root = gui_app
    _fake_session(monkeypatch)
    monkeypatch.setattr(eqsl_core, "fetch_inbox_adif", lambda *a, **k: ADIF)
    app.cancel_event.set()

    app._download_worker(
        "LU1ABC",
        "pw",
        "",
        (eqsl_gui.date(2024, 1, 1), eqsl_gui.date(2024, 12, 31)),
        tmp_path,
    )
    done = [m for m in _drain(app) if m[0] == "done"]
    assert done and done[-1][1].startswith("Cancelled")
    assert done[-1][2]["cancelled"] is True


def test_download_worker_auth_error(monkeypatch, gui_app, tmp_path):
    app, _root = gui_app
    _fake_session(monkeypatch)

    def boom(*a, **k):
        raise eqsl_gui.EQSLError("Login failed: bad credentials")

    monkeypatch.setattr(eqsl_core, "fetch_inbox_adif", boom)

    app._download_worker(
        "LU1ABC",
        "pw",
        "",
        (eqsl_gui.date(2024, 1, 1), eqsl_gui.date(2024, 12, 31)),
        tmp_path,
    )
    errors = [m for m in _drain(app) if m[0] == "error"]
    assert errors and "Login failed" in errors[0][1]


def test_download_worker_no_qsos(monkeypatch, gui_app, tmp_path):
    app, _root = gui_app
    _fake_session(monkeypatch)
    monkeypatch.setattr(eqsl_core, "fetch_inbox_adif", lambda *a, **k: "<EOH>\n")

    app._download_worker(
        "LU1ABC",
        "pw",
        "",
        (eqsl_gui.date(2024, 1, 1), eqsl_gui.date(2024, 12, 31)),
        tmp_path,
    )
    done = [m for m in _drain(app) if m[0] == "done"]
    assert done and done[-1][2]["total"] == 0


def test_download_worker_no_qso_exception_is_success(monkeypatch, gui_app, tmp_path):
    app, _root = gui_app
    _fake_session(monkeypatch)

    def no_qsos(*args, **kwargs):
        raise eqsl_gui.EQSLNoQSOError("No QSOs were found")

    monkeypatch.setattr(eqsl_core, "fetch_inbox_adif", no_qsos)

    app._download_worker(
        "LU1ABC",
        "pw",
        "",
        (eqsl_gui.date(2024, 1, 1), eqsl_gui.date(2024, 12, 31)),
        tmp_path,
    )
    messages = _drain(app)
    assert not any(m[0] == "error" for m in messages)
    done = [m for m in messages if m[0] == "done"]
    assert done and done[-1][2]["kind"] == "no_qso"
    assert done[-1][2]["dest"] == str(tmp_path)


def test_download_worker_retries_and_writes_failures(monkeypatch, gui_app, tmp_path):
    app, _root = gui_app
    _fake_session(monkeypatch)
    monkeypatch.setattr(eqsl_gui, "GET_DELAY_SEC", 0)
    monkeypatch.setattr(eqsl_core, "fetch_inbox_adif", lambda *a, **k: ADIF)
    monkeypatch.setattr(eqsl_core, "download_card", lambda *a, **k: (False, "boom"))

    app._download_worker(
        "LU1ABC",
        "pw",
        "",
        (eqsl_gui.date(2024, 1, 1), eqsl_gui.date(2024, 12, 31)),
        tmp_path,
    )
    done = [m for m in _drain(app) if m[0] == "done"]
    assert done and done[-1][2]["failed"] == 2
    assert list(tmp_path.glob("eqsl_failed_*.txt"))


def test_validate_worker_counts(monkeypatch, gui_app, tmp_path):
    app, _root = gui_app
    monkeypatch.setattr(
        eqsl_gui, "list_local_images", lambda dest, d_from, d_to: [tmp_path / "a.jpg"]
    )
    monkeypatch.setattr(
        eqsl_gui,
        "validate_local_paths",
        lambda paths, workers, progress=None, should_cancel=None: (1, 1, ["b.jpg"]),
    )
    app._validate_worker(tmp_path, (eqsl_gui.date(2024, 1, 1), eqsl_gui.date(2024, 12, 31)))
    done = [m for m in _drain(app) if m[0] == "done"]
    assert done and done[-1][2] == {
        "kind": "validate",
        "ok": 1,
        "corrupt": 1,
        "total": 1,
        "dest": str(tmp_path),
    }


def test_drain_queue_shows_summary(monkeypatch, gui_app):
    app, root = gui_app
    monkeypatch.setattr(root, "after", lambda *a, **k: None)
    shown = {}
    monkeypatch.setattr(
        eqsl_gui.messagebox, "showinfo", lambda *a, **k: shown.setdefault("args", a)
    )
    app._set_busy(True)
    summary = {
        "kind": "download",
        "downloaded": 1,
        "skipped": 0,
        "corrupt": 0,
        "failed": 0,
        "total": 1,
        "dest": "/tmp/x",
    }
    app.msg_queue.put(("done", "Download finished", summary))
    app._drain_queue()
    assert "args" in shown
    assert app.busy is False


def test_log_scrollbars_layout(gui_app):
    app, _root = gui_app
    info_x = app.log_scroll_x.grid_info()
    info_y = app.log_scroll_y.grid_info()
    assert int(info_x["row"]) == 1
    assert int(info_x["column"]) == 0
    assert int(info_y["row"]) == 0
    assert int(info_y["column"]) == 1


def test_validate_worker_logs_extension_mismatch(monkeypatch, gui_app, tmp_path, jpeg_bytes):
    app, _root = gui_app
    path = tmp_path / "LU1-20240101_0000-X-20m-FT8.png"
    path.write_bytes(jpeg_bytes)
    monkeypatch.setattr(eqsl_gui, "list_local_images", lambda dest, d_from, d_to: [path])
    monkeypatch.setattr(
        eqsl_gui,
        "validate_local_paths",
        lambda paths, workers, progress=None, should_cancel=None: (1, 0, []),
    )
    app._validate_worker(tmp_path, (eqsl_gui.date(2024, 1, 1), eqsl_gui.date(2024, 12, 31)))
    messages = _drain(app)
    assert any(m[0] == "log" and "EXTENSION" in m[1] and "-> .jpg" in m[1] for m in messages)


def test_normalize_worker_emits_summary(monkeypatch, gui_app, tmp_path):
    app, _root = gui_app
    stats = {
        "checked": 3,
        "renamed": 2,
        "ok": 1,
        "conflicts": 0,
        "unsupported": 0,
        "errors": 0,
    }
    monkeypatch.setattr(
        eqsl_gui,
        "normalize_extensions",
        lambda dest, dry_run=False, log=None, should_cancel=None: stats,
    )

    app._normalize_worker(tmp_path)

    done = [m for m in _drain(app) if m[0] == "done"]
    assert done and done[-1][2] == {
        "kind": "normalize",
        "dest": str(tmp_path),
        **stats,
    }


def test_on_normalize_confirms_and_starts_worker(monkeypatch, gui_app, tmp_path):
    app, _root = gui_app
    app.dest_var.set(str(tmp_path))
    monkeypatch.setattr(eqsl_gui.messagebox, "askyesno", lambda *args, **kwargs: True)
    captured = {}
    monkeypatch.setattr(
        app,
        "_start_worker",
        lambda target, *args: captured.update(target=target, args=args),
    )

    app._on_normalize()

    assert captured["target"] == app._normalize_worker
    assert captured["args"] == (tmp_path, False)


# ------------------------------------------------------------ extra GUI QA


def _capture_dialogs(monkeypatch):
    calls = {"info": [], "error": [], "ask": []}
    monkeypatch.setattr(
        eqsl_gui.messagebox,
        "showinfo",
        lambda *a, **k: calls["info"].append((a, k)),
    )
    monkeypatch.setattr(
        eqsl_gui.messagebox,
        "showerror",
        lambda *a, **k: calls["error"].append((a, k)),
    )
    monkeypatch.setattr(
        eqsl_gui.messagebox,
        "askyesno",
        lambda *a, **k: calls["ask"].append((a, k)) or True,
    )
    return calls


def test_worker_exception_is_reported_and_unblocks_ui(monkeypatch, gui_app):
    app, root = gui_app
    monkeypatch.setattr(root, "after", lambda *a, **k: None)
    calls = _capture_dialogs(monkeypatch)

    def boom():
        raise RuntimeError("unexpected worker failure")

    app._start_worker(boom)
    app.worker.join(2)
    assert not app.worker.is_alive()
    app._drain_queue()

    assert app.busy is False
    assert calls["error"]
    assert "Unexpected error" in calls["error"][-1][0][1]
    assert calls["error"][-1][1]["parent"] is root


def test_download_worker_invalid_options_emits_error(gui_app, tmp_path, monkeypatch):
    app, root = gui_app
    monkeypatch.setattr(root, "after", lambda *a, **k: None)
    app._download_worker(
        "LU1ABC",
        "pw",
        "",
        (eqsl_gui.date(2024, 1, 1), eqsl_gui.date(2024, 12, 31)),
        tmp_path,
        force=True,
        only_missing=True,
    )
    errors = [m for m in _drain(app) if m[0] == "error"]
    assert errors and "mutually exclusive" in errors[-1][1]


def test_start_worker_real_thread_and_queue_pump(gui_app, monkeypatch):
    app, root = gui_app
    monkeypatch.setattr(root, "after", lambda *a, **k: None)

    def target():
        app._emit("status", "working")
        app._emit("progress", 1, 2, "half")
        app._emit("done", "finished", None)

    app._start_worker(target)
    app.worker.join(2)
    assert not app.worker.is_alive()
    assert app.busy is True
    app._drain_queue()
    assert app.busy is False
    assert app.status_var.get() == "finished"


def test_drain_queue_handles_all_message_types_and_parent(monkeypatch, gui_app):
    app, root = gui_app
    monkeypatch.setattr(root, "after", lambda *a, **k: None)
    calls = _capture_dialogs(monkeypatch)
    app._set_busy(True)
    app.msg_queue.put(("log", "hello log"))
    app.msg_queue.put(("status", "working"))
    app.msg_queue.put(("progress", 3, 4, "almost"))
    app._drain_queue()
    assert "hello log" in app.log_text.get("1.0", "end")
    assert app.status_var.get() == "almost"
    app.msg_queue.put(("error", "boom"))
    app._drain_queue()
    assert app.busy is False
    assert calls["error"][-1][1]["parent"] is root
    app._set_busy(True)
    summary = {"kind": "download", "cancelled": True, "pending": 1, "dest": "/tmp/x"}
    app.msg_queue.put(("done", "Download cancelled", summary))
    app._drain_queue()
    assert app.busy is False
    assert calls["info"] and calls["info"][-1][1]["parent"] is root


def test_on_close_idle_saves_preferences_and_destroys(monkeypatch, gui_app):
    app, root = gui_app
    saved = []
    destroyed = []
    monkeypatch.setattr(eqsl_gui, "save_prefs", lambda prefs: saved.append(prefs) or True)
    monkeypatch.setattr(root, "destroy", lambda: destroyed.append(True))

    app._on_close()

    assert saved and saved[0]["callsign"] == ""
    assert destroyed == [True]


def test_on_close_idle_warns_when_save_fails(monkeypatch, gui_app):
    app, root = gui_app
    destroyed = []
    monkeypatch.setattr(eqsl_gui, "save_prefs", lambda prefs: False)
    monkeypatch.setattr(root, "destroy", lambda: destroyed.append(True))

    app._on_close()

    assert destroyed == [True]
    assert "could not save preferences" in app.log_text.get("1.0", "end")


def test_on_close_busy_waits_for_worker_and_can_cancel_decision(monkeypatch, gui_app):
    app, root = gui_app
    monkeypatch.setattr(root, "after", lambda *a, **k: None)
    saved = []
    destroyed = []
    monkeypatch.setattr(eqsl_gui, "save_prefs", lambda prefs: saved.append(prefs) or True)
    monkeypatch.setattr(root, "destroy", lambda: destroyed.append(True))
    calls = _capture_dialogs(monkeypatch)

    app._set_busy(True)
    app._on_close()
    assert app._close_requested is True
    assert app.cancel_event.is_set()
    assert destroyed == []

    # A "No" answer on a subsequent close attempt keeps the window open.
    monkeypatch.setattr(eqsl_gui.messagebox, "askyesno", lambda *a, **k: False)
    app._on_close()
    assert app._close_requested is True

    app.msg_queue.put(("done", "Cancelled", {"kind": "download", "cancelled": True}))
    app._drain_queue()
    assert destroyed == [True]
    assert saved
    assert calls["info"] == []  # no summary dialog while closing


def test_default_dest_is_created_lazily(gui_app, tmp_path):
    _app, _root = gui_app
    assert not (tmp_path / "eQSL-Card-Downloader").exists()


def test_apply_prefs_restores_widgets_and_uses_default_for_bad_geometry(monkeypatch):
    _require_display()
    monkeypatch.setattr(
        eqsl_gui,
        "load_prefs",
        lambda *a, **k: {
            "language": "en",
            "callsign": "LU1ABC",
            "qth": "Home",
            "dest": "/tmp/restored",
            "date_mode": "range",
            "year": "2024",
            "from": "2024-01-01",
            "to": "2024-06-30",
            "geometry": "bad-geometry",
        },
    )
    root = _create_root()
    try:
        app = eqsl_gui.EQSLCardGUI(root)
        assert app.callsign_var.get() == "LU1ABC"
        assert app.qth_var.get() == "Home"
        assert app.dest_var.get() == "/tmp/restored"
        assert app.date_mode_var.get() == "range"
        assert app.from_var.get() == "2024-01-01"
        assert str(app.from_entry["state"]) == "normal"
        root.update_idletasks()
        assert root.geometry().split("+")[0] == "820x720"
    finally:
        root.destroy()


def test_resolve_dates_rejects_unicode_and_out_of_range(monkeypatch, gui_app):
    app, root = gui_app
    errors = []
    monkeypatch.setattr(eqsl_gui.messagebox, "showerror", lambda *a, **k: errors.append((a, k)))
    app.date_mode_var.set("year")
    for raw in ("²²²²", "202", "20245", "abcd", "1899", "2101", "0000"):
        app.year_var.set(raw)
        assert app._resolve_dates() is None
        assert errors[-1][1]["parent"] is root

    app.date_mode_var.set("range")
    for start, end in (
        ("2024-13-01", "2024-12-31"),
        ("2024-06-30", "2024-01-01"),
        ("1899-01-01", "2024-01-01"),
        ("2024-01-01", "2101-01-01"),
    ):
        app.from_var.set(start)
        app.to_var.set(end)
        assert app._resolve_dates() is None


def test_busy_disables_all_inputs_and_date_toggle_respects_busy(gui_app):
    app, _root = gui_app
    app._set_busy(True)
    for widget in (
        app.download_btn,
        app.validate_btn,
        app.normalize_btn,
        app.force_check,
        app.only_missing_check,
        app.preview_check,
        app.callsign_entry,
        app.qth_entry,
        app.pass_entry,
        app.dest_entry,
        app.choose_btn,
        app.open_btn,
        app.year_radio,
        app.range_radio,
        app.year_entry,
        app.from_entry,
        app.to_entry,
    ):
        assert str(widget["state"]) == "disabled"
    app.date_mode_var.set("range")
    app._update_date_mode()
    assert str(app.from_entry["state"]) == "disabled"
    assert str(app.year_entry["state"]) == "disabled"

    app._set_busy(False)
    assert str(app.callsign_entry["state"]) == "normal"
    assert str(app.from_entry["state"]) == "normal"
    assert str(app.year_entry["state"]) == "disabled"


def test_normalize_worker_cancels_between_files(monkeypatch, gui_app, tmp_path):
    app, root = gui_app
    monkeypatch.setattr(root, "after", lambda *a, **k: None)
    stats = {
        "checked": 1,
        "renamed": 1,
        "would_rename": 0,
        "ok": 0,
        "conflicts": 0,
        "unsupported": 0,
        "invalid": 0,
        "unreadable": 0,
        "errors": 0,
    }

    def fake_normalize(dest, dry_run=False, log=None, should_cancel=None):
        assert dry_run is False
        assert callable(should_cancel) and should_cancel() is False
        app.cancel_event.set()
        return stats

    monkeypatch.setattr(eqsl_gui, "normalize_extensions", fake_normalize)
    app._normalize_worker(tmp_path)
    done = [m for m in _drain(app) if m[0] == "done"]
    assert done and done[-1][2]["cancelled"] is True
    assert "cancelled" in eqsl_gui.format_summary(done[-1][2]).lower()


def test_validate_worker_error_is_sanitized(monkeypatch, gui_app, tmp_path):
    app, _root = gui_app

    def boom(*a, **k):
        raise RuntimeError("failure Password=SUPERSECRET&UserName=LU1ABC")

    monkeypatch.setattr(eqsl_gui, "list_local_images", boom)
    app._validate_worker(tmp_path, (eqsl_gui.date(2024, 1, 1), eqsl_gui.date(2024, 12, 31)))
    errors = [m for m in _drain(app) if m[0] == "error"]
    assert errors
    assert "SUPERSECRET" not in errors[-1][1]
    assert "Password=***" in errors[-1][1]


def test_open_dest_missing_and_open_failure_show_parented_errors(monkeypatch, gui_app, tmp_path):
    app, root = gui_app
    calls = _capture_dialogs(monkeypatch)
    app.dest_var.set(str(tmp_path / "missing"))
    app._open_dest()
    assert calls["error"] and calls["error"][-1][1]["parent"] is root

    monkeypatch.setattr(eqsl_gui, "open_path", lambda path: False)
    app.dest_var.set(str(tmp_path))
    app._open_dest()
    assert len(calls["error"]) == 2
    assert "Could not open" in calls["error"][-1][0][1]


def test_open_path_linux_uses_double_dash_and_reports_failure(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(eqsl_gui.os, "name", "posix")
    monkeypatch.setattr(eqsl_gui.sys, "platform", "linux")
    monkeypatch.setattr(eqsl_gui.subprocess, "Popen", lambda args: calls.append(args) or object())
    assert eqsl_gui.open_path(tmp_path) is True
    assert calls == [["xdg-open", "--", str(tmp_path)]]

    def boom(args):
        raise OSError("xdg-open missing")

    monkeypatch.setattr(eqsl_gui.subprocess, "Popen", boom)
    assert eqsl_gui.open_path(tmp_path) is False


def test_choose_dest_uses_parent_and_expanded_initialdir(monkeypatch, gui_app, tmp_path):
    app, root = gui_app
    captured = {}

    def fake_ask(**kwargs):
        captured.update(kwargs)
        return str(tmp_path / "chosen")

    monkeypatch.setattr(eqsl_gui.filedialog, "askdirectory", fake_ask)
    app.dest_var.set("~/cards")
    app._choose_dest()
    assert captured["parent"] is root
    assert "~" not in captured["initialdir"]
    assert app.dest_var.get() == str(tmp_path / "chosen")


def test_main_dispatches_cli_and_gui_only_branch(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["prog", "--version"])
    monkeypatch.setattr(eqsl_gui.eqsl_download, "main", lambda: 7)
    assert eqsl_gui.main() == 7

    monkeypatch.setattr(sys, "argv", ["prog", "--help"])
    monkeypatch.setattr(eqsl_gui.sys, "stdout", None)
    fake_root = type(
        "FakeRoot",
        (),
        {
            "option_add": lambda self, *a: None,
            "withdraw": lambda self: None,
            "destroy": lambda self: None,
        },
    )()
    monkeypatch.setattr(eqsl_gui.tk, "Tk", lambda **kwargs: fake_root)
    calls = []
    monkeypatch.setattr(eqsl_gui.messagebox, "showinfo", lambda *a, **k: calls.append((a, k)))
    assert eqsl_gui.main() == 2
    assert calls and calls[0][1]["parent"] is fake_root


def test_main_starts_gui_when_no_arguments(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["prog"])
    events = []

    class FakeRoot:
        def option_add(self, *a):
            pass

        def mainloop(self):
            events.append("mainloop")

        def destroy(self):
            pass

    fake_root = FakeRoot()
    monkeypatch.setattr(eqsl_gui.tk, "Tk", lambda **kwargs: fake_root)
    monkeypatch.setattr(eqsl_gui, "EQSLCardGUI", lambda root: events.append(("app", root)))
    assert eqsl_gui.main() == 0
    assert events == [("app", fake_root), "mainloop"]


def test_preview_mode_is_passed_to_download_and_normalize(monkeypatch, gui_app, tmp_path):
    app, _root = gui_app
    app.callsign_var.set("LU1ABC")
    app.password_var.set("pw")
    app.dest_var.set(str(tmp_path))
    app.date_mode_var.set("year")
    app.year_var.set("2024")
    app.preview_var.set(True)
    captured = {}
    monkeypatch.setattr(
        app,
        "_start_worker",
        lambda target, *args: captured.setdefault("call", (target, args)),
    )
    app._on_download()
    assert captured["call"][0] == app._download_worker
    assert captured["call"][1][-1] is True

    def fail_ask(*args, **kwargs):
        raise AssertionError("preview must not ask for confirmation")

    monkeypatch.setattr(eqsl_gui.messagebox, "askyesno", fail_ask)
    captured.clear()
    app._on_normalize()
    assert captured["call"][0] == app._normalize_worker
    assert captured["call"][1] == (tmp_path, True)


def test_download_worker_dry_run_emits_preview_summary(monkeypatch, gui_app, tmp_path):
    app, _root = gui_app
    _fake_session(monkeypatch)
    monkeypatch.setattr(eqsl_core, "fetch_inbox_adif", lambda *a, **k: ADIF)

    def fail_download(*args, **kwargs):
        raise AssertionError("download must not run in dry-run")

    monkeypatch.setattr(eqsl_core, "download_card", fail_download)
    app._download_worker(
        "LU1ABC",
        "pw",
        "",
        (eqsl_gui.date(2024, 1, 1), eqsl_gui.date(2024, 12, 31)),
        tmp_path,
        dry_run=True,
    )
    done = [m for m in _drain(app) if m[0] == "done"]
    assert done and "Preview finished" in done[-1][1]
    assert done[-1][2]["dry_run"] is True
    assert "nothing was downloaded" in eqsl_gui.format_summary(done[-1][2]).lower()


def test_normalize_worker_dry_run_preview(monkeypatch, gui_app, tmp_path):
    app, _root = gui_app
    stats = {
        "checked": 2,
        "renamed": 0,
        "would_rename": 2,
        "ok": 0,
        "conflicts": 0,
        "unsupported": 0,
        "invalid": 0,
        "unreadable": 0,
        "errors": 0,
    }
    seen = {}

    def fake_normalize(dest, dry_run=False, log=None, should_cancel=None):
        seen["dry_run"] = dry_run
        return stats

    monkeypatch.setattr(eqsl_gui, "normalize_extensions", fake_normalize)
    app._normalize_worker(tmp_path, dry_run=True)
    done = [m for m in _drain(app) if m[0] == "done"]
    assert seen["dry_run"] is True
    assert done and "Preview finished" in done[-1][1]
    assert done[-1][2]["dry_run"] is True
    assert "preview" in eqsl_gui.format_summary(done[-1][2]).lower()


def test_save_log_writes_file(monkeypatch, gui_app, tmp_path):
    app, _root = gui_app
    target = tmp_path / "gui.log"
    app._log("hello log")
    monkeypatch.setattr(eqsl_gui.filedialog, "asksaveasfilename", lambda **kwargs: str(target))
    app._save_log()
    assert target.read_text(encoding="utf-8") == "hello log\n"
    assert str(target) in app.status_var.get()


def test_save_log_cancel_and_error(monkeypatch, gui_app, tmp_path):
    app, root = gui_app
    monkeypatch.setattr(eqsl_gui.filedialog, "asksaveasfilename", lambda **kwargs: "")
    app._save_log()  # cancel is a no-op

    errors = []
    monkeypatch.setattr(
        eqsl_gui.filedialog,
        "asksaveasfilename",
        lambda **kwargs: str(tmp_path / "gui.log"),
    )
    monkeypatch.setattr(
        Path,
        "write_text",
        lambda self, data, encoding=None: (_ for _ in ()).throw(OSError("disk full")),
    )
    monkeypatch.setattr(
        eqsl_gui.messagebox,
        "showerror",
        lambda *args, **kwargs: errors.append((args, kwargs)),
    )
    app._save_log()
    assert errors and errors[-1][1]["parent"] is root
    assert "disk full" in errors[-1][0][1]


def test_gui_spanish_ui_and_summary(monkeypatch):
    _require_display()
    monkeypatch.setattr(eqsl_gui, "load_prefs", lambda *a, **k: {"language": "es"})
    root = _create_root()
    try:
        app = eqsl_gui.EQSLCardGUI(root)
        assert str(app.download_btn.cget("text")) == "Descargar tarjetas"
        assert str(app.validate_btn.cget("text")) == "Validar carpeta"
        assert app.status_var.get() == "Listo."
        errors = []
        monkeypatch.setattr(
            eqsl_gui.messagebox,
            "showerror",
            lambda *args, **kwargs: errors.append((args, kwargs)),
        )
        app.date_mode_var.set("year")
        app.year_var.set("0000")
        assert app._resolve_dates() is None
        assert "Ingresa un año" in errors[-1][0][1]
        assert errors[-1][1]["parent"] is root
        summary = eqsl_gui.format_summary(
            {
                "kind": "download",
                "downloaded": 1,
                "skipped": 0,
                "corrupt": 0,
                "failed": 0,
                "total": 1,
                "dest": "/tmp/x",
            },
            "es",
        )
        assert "Descarga finalizada" in summary
    finally:
        root.destroy()


def test_language_selector_persists_preference_and_warns(monkeypatch, gui_app):
    app, root = gui_app
    saved = []
    shown = []
    monkeypatch.setattr(eqsl_gui, "save_prefs", lambda prefs: saved.append(prefs) or True)
    monkeypatch.setattr(
        eqsl_gui.messagebox,
        "showinfo",
        lambda *args, **kwargs: shown.append((args, kwargs)),
    )
    app.language_var.set(app._t("Español"))
    app._on_language_change()
    assert app.language_pref == "es"
    assert saved and saved[-1]["language"] == "es"
    assert shown and shown[-1][1]["parent"] is root
    assert "Reinicia" in shown[-1][0][1]


def test_help_dialog_lists_shortcuts(monkeypatch, gui_app):
    app, root = gui_app
    shown = []
    monkeypatch.setattr(
        eqsl_gui.messagebox,
        "showinfo",
        lambda *args, **kwargs: shown.append((args, kwargs)),
    )
    app._show_help()
    assert shown and shown[-1][1]["parent"] is root
    assert "Ctrl+Return" in shown[-1][0][1]


def test_safe_geometry_rejects_tiny_and_offscreen(gui_app):
    app, _root = gui_app
    assert app._safe_geometry("800x600+10+10") == "800x600+10+10"
    assert app._safe_geometry("10x10+0+0") is None
    assert app._safe_geometry("800x600+99999+99999") is None
    assert app._safe_geometry("not-a-geometry") is None
