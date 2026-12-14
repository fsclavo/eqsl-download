"""Tests for extension normalisation (content vs filename)."""

from __future__ import annotations

import eqsl_core
from eqsl_core import normalize_extensions

BASE = "LU1-20240315_1423-W1AW-20m-FT8"


def test_renames_png_content_saved_as_jpg(tmp_path, png_bytes):
    original = tmp_path / (BASE + ".jpg")
    original.write_bytes(png_bytes)

    stats = normalize_extensions(tmp_path)

    assert stats["renamed"] == 1
    assert not original.exists()
    assert (tmp_path / (BASE + ".png")).exists()


def test_dry_run_does_not_rename_but_counts_would_rename(tmp_path, png_bytes):
    original = tmp_path / (BASE + ".jpg")
    original.write_bytes(png_bytes)

    stats = normalize_extensions(tmp_path, dry_run=True)

    assert stats["renamed"] == 0
    assert stats["would_rename"] == 1
    assert original.exists()
    assert not (tmp_path / (BASE + ".png")).exists()


def test_matching_extension_is_ok(tmp_path, jpeg_bytes):
    (tmp_path / (BASE + ".jpg")).write_bytes(jpeg_bytes)

    stats = normalize_extensions(tmp_path)

    assert stats["ok"] == 1
    assert stats["renamed"] == 0


def test_conflict_does_not_overwrite(tmp_path, png_bytes):
    jpg = tmp_path / (BASE + ".jpg")
    png = tmp_path / (BASE + ".png")
    jpg.write_bytes(png_bytes)
    png.write_bytes(png_bytes)

    stats = normalize_extensions(tmp_path)

    assert stats["conflicts"] == 1
    assert jpg.exists()
    assert png.exists()


def test_ignores_files_that_do_not_match_the_pattern(tmp_path, png_bytes):
    (tmp_path / "random.jpg").write_bytes(png_bytes)

    stats = normalize_extensions(tmp_path)

    assert stats["checked"] == 0


def test_jpeg_extension_is_accepted(tmp_path, jpeg_bytes):
    (tmp_path / (BASE + ".jpeg")).write_bytes(jpeg_bytes)
    stats = normalize_extensions(tmp_path)
    assert stats["ok"] == 1
    assert stats["renamed"] == 0
    assert (tmp_path / (BASE + ".jpeg")).exists()


def test_png_with_jpeg_content_is_renamed_to_jpg(tmp_path, jpeg_bytes):
    original = tmp_path / (BASE + ".png")
    original.write_bytes(jpeg_bytes)
    stats = normalize_extensions(tmp_path)
    assert stats["renamed"] == 1
    assert (tmp_path / (BASE + ".jpg")).exists()
    assert not original.exists()


def test_corrupt_image_with_matching_extension_is_invalid_not_ok(tmp_path):
    original = tmp_path / (BASE + ".jpg")
    original.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 20)

    stats = normalize_extensions(tmp_path)

    assert stats["checked"] == 1
    assert stats["invalid"] == 1
    assert stats["ok"] == 0


def test_unsupported_image_is_counted(tmp_path):
    (tmp_path / (BASE + ".jpg")).write_bytes(b"GIF89a" + b"\x00" * 200)

    stats = normalize_extensions(tmp_path)

    assert stats["checked"] == 1
    assert stats["unsupported"] == 1


def test_unreadable_file_is_counted(tmp_path):
    (tmp_path / (BASE + ".jpg")).mkdir()

    stats = normalize_extensions(tmp_path)

    assert stats["checked"] == 1
    assert stats["unreadable"] == 1


def test_replace_error_is_reported_not_fatal(tmp_path, png_bytes, monkeypatch):
    original = tmp_path / (BASE + ".jpg")
    original.write_bytes(png_bytes)

    def boom(*args, **kwargs):
        raise OSError("target is locked")

    monkeypatch.setattr(eqsl_core.os, "replace", boom)
    stats = normalize_extensions(tmp_path)

    assert stats["errors"] == 1
    assert stats["renamed"] == 0
    assert original.exists()


def test_counts_accumulate_across_multiple_files(tmp_path, jpeg_bytes, png_bytes):
    # Two renamed PNG-as-JPG, two ok JPEG, two invalid, two unsupported.
    for i in range(2):
        (tmp_path / f"LU1-2024031{i}_0000-A-20m-FT8.jpg").write_bytes(png_bytes)
        (tmp_path / f"LU1-2024032{i}_0000-B-20m-FT8.jpg").write_bytes(jpeg_bytes)
        (tmp_path / f"LU1-2024033{i}_0000-C-20m-FT8.jpg").write_bytes(b"\xff\xd8\xffbroken")
        (tmp_path / f"LU1-2024034{i}_0000-D-20m-FT8.jpg").write_bytes(b"GIF89a" + b"\0" * 20)
    stats = normalize_extensions(tmp_path)
    assert stats["renamed"] == 2
    assert stats["ok"] == 2
    assert stats["invalid"] == 2
    assert stats["unsupported"] == 2
    assert stats["checked"] == 8


def test_cancel_stops_before_processing_second_file(tmp_path, png_bytes):
    files = [tmp_path / f"LU1-2024031{i}_0000-A-20m-FT8.jpg" for i in range(2)]
    for path in files:
        path.write_bytes(png_bytes)
    calls = iter([False, True])
    stats = normalize_extensions(tmp_path, should_cancel=lambda: next(calls))
    assert stats["checked"] == 1
    assert stats["renamed"] == 1
