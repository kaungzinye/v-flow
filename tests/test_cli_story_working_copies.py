import json
import os
from pathlib import Path

import yaml
from typer.testing import CliRunner

from vflow import config as vflow_config
from vflow import prompts as vflow_prompts
from vflow import story_archive
from vflow.main import app


runner = CliRunner()
STORY = "2026-06_Iceland"
OLD_STORY = "2025-03_Tokyo"
STORY_FILES = {
    "Iceland.mov": b"finished-video",
    "Iceland.srt": b"captions",
    "Selects/A001.mov": b"graded-select",
    "Drafts/Iceland_v1.mov": b"draft",
}


def _configure(tmp_path: Path, monkeypatch, exports_on_working: bool = True) -> dict[str, Path]:
    archive = tmp_path / "archive"
    working = tmp_path / "t7"
    exports = working / "3 Exports" if exports_on_working else tmp_path / "elsewhere"
    spare = tmp_path / "spare"
    for path in (archive, working, exports, spare):
        path.mkdir(parents=True, exist_ok=True)
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "version": 2,
                "locations": {
                    "archive": str(archive),
                    "exports": str(exports),
                    "working": {"work_ssd": str(working), "spare": str(spare)},
                },
            }
        )
    )
    monkeypatch.setattr(vflow_config, "CONFIG_PATH", config_path)
    monkeypatch.setattr(story_archive, "embedded_creation_time", lambda path: None)
    return {"archive": archive, "working": working, "exports": exports, "spare": spare}


def _write(path: Path, content: bytes, mtime: float | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def _archived_story(locations: dict[str, Path], story: str = STORY, files=None) -> Path:
    """Export a Story into its Working Copy and archive it."""
    for relative, content in (files or STORY_FILES).items():
        _write(locations["exports"] / story / relative, content, mtime=1_700_000_000)
    result = runner.invoke(app, ["archive", "--story", story])
    assert result.exit_code == 0, result.output
    return locations["archive"] / "3 Exports" / story


def _files(directory: Path) -> dict[str, bytes]:
    return {
        path.relative_to(directory).as_posix(): path.read_bytes()
        for path in directory.rglob("*")
        if path.is_file() and not path.name.startswith(".")
    }


# Checkout of Story exports


def test_checkout_story_restores_a_missing_working_copy_with_mtimes(tmp_path, monkeypatch):
    locations = _configure(tmp_path, monkeypatch)
    _archived_story(locations)
    working_copy = locations["exports"] / STORY
    for path in sorted(working_copy.rglob("*"), reverse=True):
        path.unlink() if path.is_file() else path.rmdir()
    working_copy.rmdir()

    result = runner.invoke(app, ["checkout", "--story", STORY])

    assert result.exit_code == 0, result.output
    assert "Checkout complete: 4 copied, 0 already verified, 4 total" in result.output
    assert _files(working_copy) == STORY_FILES
    assert int((working_copy / "Iceland.mov").stat().st_mtime) == 1_700_000_000


def test_checkout_story_repairs_only_the_missing_files(tmp_path, monkeypatch):
    locations = _configure(tmp_path, monkeypatch)
    _archived_story(locations)
    working_copy = locations["exports"] / STORY
    (working_copy / "Selects" / "A001.mov").unlink()
    _write(working_copy / "Tests" / "render.mov", b"test-render")

    result = runner.invoke(app, ["checkout", "--story", STORY])

    assert result.exit_code == 0, result.output
    assert "Checkout complete: 1 copied, 3 already verified, 4 total" in result.output
    assert (working_copy / "Selects" / "A001.mov").read_bytes() == b"graded-select"
    assert (working_copy / "Tests" / "render.mov").read_bytes() == b"test-render"


def test_checkout_story_dry_run_copies_nothing(tmp_path, monkeypatch):
    locations = _configure(tmp_path, monkeypatch)
    _archived_story(locations)
    (locations["exports"] / STORY / "Iceland.srt").unlink()

    result = runner.invoke(app, ["checkout", "--story", STORY, "--dry-run"])

    assert result.exit_code == 0, result.output
    assert "Dry run: 1 files would be copied and 3 verified files would be reused." in result.output
    assert not (locations["exports"] / STORY / "Iceland.srt").exists()


def test_checkout_story_into_another_working_location_mirrors_the_layout(tmp_path, monkeypatch):
    locations = _configure(tmp_path, monkeypatch)
    _archived_story(locations)

    result = runner.invoke(
        app, ["checkout", "--story", STORY, "--working-location", "spare"]
    )

    assert result.exit_code == 0, result.output
    assert _files(locations["spare"] / "3 Exports" / STORY) == STORY_FILES


def test_checkout_story_keeps_a_changed_local_export(tmp_path, monkeypatch):
    locations = _configure(tmp_path, monkeypatch)
    _archived_story(locations)
    changed = _write(locations["exports"] / STORY / "Iceland.mov", b"re-export")
    (locations["exports"] / STORY / "Iceland.srt").unlink()

    result = runner.invoke(app, ["checkout", "--story", STORY])

    assert result.exit_code == 0, result.output
    assert changed.read_bytes() == b"re-export"
    assert (locations["exports"] / STORY / "Iceland.srt").read_bytes() == b"captions"
    assert "Differs from the Archive, kept: Iceland.mov" in result.output
    assert "--on-change" in result.output


def test_checkout_story_stops_when_an_archived_file_fails_its_checksum(tmp_path, monkeypatch):
    locations = _configure(tmp_path, monkeypatch)
    archived = _archived_story(locations)
    _write(archived / "Iceland.mov", b"finished-vide0")
    (locations["exports"] / STORY / "Iceland.mov").unlink()

    result = runner.invoke(app, ["checkout", "--story", STORY])

    assert result.exit_code == 1
    assert "failed checksum verification" in result.output
    assert not (locations["exports"] / STORY / "Iceland.mov").exists()


def test_checkout_story_needs_an_archived_story(tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)

    result = runner.invoke(app, ["checkout", "--story", STORY])

    assert result.exit_code == 1
    assert "is not in the Archive" in result.output


def test_checkout_needs_exactly_one_of_shoot_and_story(tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)

    neither = runner.invoke(app, ["checkout", "--working-location", "work_ssd"])
    both = runner.invoke(
        app, ["checkout", "--shoot", "Shoot", "--story", STORY, "-l", "work_ssd"]
    )

    for result in (neither, both):
        assert result.exit_code == 1
        assert "Pass exactly one of --shoot <Shoot> or --story <Story>." in result.output


def test_checkout_story_without_a_working_location_names_the_flag(tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch, exports_on_working=False)

    result = runner.invoke(app, ["checkout", "--story", STORY])

    assert result.exit_code == 1
    assert "--working-location" in result.output


# Cleanup of Story exports


def test_cleanup_story_removes_a_verified_working_copy_after_confirmation(tmp_path, monkeypatch):
    locations = _configure(tmp_path, monkeypatch)
    archived = _archived_story(locations)
    _write(locations["exports"] / STORY / ".DS_Store", b"finder")

    result = runner.invoke(app, ["cleanup", "--story", STORY, "--confirm"])

    assert result.exit_code == 0, result.output
    assert "Archive checksum verified: 4 files" in result.output
    assert "Working Copy files deleted: 4" in result.output
    assert not (locations["exports"] / STORY).exists()
    assert _files(archived) == STORY_FILES


def test_cleanup_story_accepts_yes_for_the_confirmation(tmp_path, monkeypatch):
    locations = _configure(tmp_path, monkeypatch)
    _archived_story(locations)

    result = runner.invoke(app, ["cleanup", "--story", STORY, "--yes"])

    assert result.exit_code == 0, result.output
    assert not (locations["exports"] / STORY).exists()


def test_cleanup_story_asks_and_a_no_keeps_every_file(tmp_path, monkeypatch):
    locations = _configure(tmp_path, monkeypatch)
    _archived_story(locations)
    monkeypatch.setattr(vflow_prompts, "stdin_is_tty", lambda: True)

    result = runner.invoke(app, ["cleanup", "--story", STORY], input="n\n")

    assert result.exit_code == 1
    assert "Delete 4 verified files from this Working Copy?" in result.output
    assert "Confirmation gate declined" in result.output
    assert _files(locations["exports"] / STORY) == STORY_FILES


def test_cleanup_story_without_a_terminal_names_the_flag(tmp_path, monkeypatch):
    locations = _configure(tmp_path, monkeypatch)
    _archived_story(locations)

    result = runner.invoke(app, ["cleanup", "--story", STORY])

    assert result.exit_code == 1
    assert "Pass --confirm." in result.output
    assert _files(locations["exports"] / STORY) == STORY_FILES


def test_cleanup_story_dry_run_deletes_nothing(tmp_path, monkeypatch):
    locations = _configure(tmp_path, monkeypatch)
    _archived_story(locations)

    result = runner.invoke(app, ["cleanup", "--story", STORY, "--dry-run"])

    assert result.exit_code == 0, result.output
    assert "Dry run: 4 files would be deleted" in result.output
    assert _files(locations["exports"] / STORY) == STORY_FILES


def test_cleanup_story_stops_for_an_unarchived_export(tmp_path, monkeypatch):
    locations = _configure(tmp_path, monkeypatch)
    _archived_story(locations)
    _write(locations["exports"] / STORY / "Iceland_LinkedIn.mp4", b"new-cut")

    result = runner.invoke(app, ["cleanup", "--story", STORY, "--confirm"])

    assert result.exit_code == 1
    assert "Archive verification gate failed" in result.output
    assert "Iceland_LinkedIn.mp4" in result.output
    assert len(_files(locations["exports"] / STORY)) == 5


def test_cleanup_story_stops_for_a_changed_export(tmp_path, monkeypatch):
    locations = _configure(tmp_path, monkeypatch)
    _archived_story(locations)
    _write(locations["exports"] / STORY / "Iceland.mov", b"re-export")

    result = runner.invoke(app, ["cleanup", "--story", STORY, "--confirm"])

    assert result.exit_code == 1
    assert "Archive verification gate failed" in result.output
    assert (locations["exports"] / STORY / "Iceland.mov").read_bytes() == b"re-export"


def test_cleanup_story_stops_when_the_archived_copy_is_damaged(tmp_path, monkeypatch):
    locations = _configure(tmp_path, monkeypatch)
    archived = _archived_story(locations)
    _write(archived / "Selects" / "A001.mov", b"bit-rot")

    result = runner.invoke(app, ["cleanup", "--story", STORY, "--confirm"])

    assert result.exit_code == 1
    assert "Archive verification gate failed" in result.output
    assert _files(locations["exports"] / STORY) == STORY_FILES


def test_cleanup_story_verifies_a_file_archived_without_a_manifest_entry(tmp_path, monkeypatch):
    locations = _configure(tmp_path, monkeypatch)
    archived = _archived_story(locations)
    _write(locations["exports"] / STORY / "extra.mov", b"copied-by-hand")
    _write(archived / "extra.mov", b"copied-by-hand")

    result = runner.invoke(app, ["cleanup", "--story", STORY, "--confirm"])

    assert result.exit_code == 0, result.output
    assert "Working Copy files deleted: 5" in result.output


def test_cleanup_story_stops_for_test_renders_that_stay_out_of_the_archive(tmp_path, monkeypatch):
    locations = _configure(tmp_path, monkeypatch)
    _archived_story(locations)
    _write(locations["exports"] / STORY / "Tests" / "render.mov", b"test-render")

    result = runner.invoke(app, ["cleanup", "--story", STORY, "--confirm"])

    assert result.exit_code == 1
    assert "Tests/render.mov" in result.output
    assert (locations["exports"] / STORY / "Tests" / "render.mov").is_file()


def test_cleanup_story_refuses_resolve_options(tmp_path, monkeypatch):
    locations = _configure(tmp_path, monkeypatch)
    _archived_story(locations)

    result = runner.invoke(app, ["cleanup", "--story", STORY, "--project", "P", "--confirm"])

    assert result.exit_code == 1
    assert "--project" in result.output
    assert _files(locations["exports"] / STORY) == STORY_FILES


def test_cleanup_needs_exactly_one_mode(tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)

    neither = runner.invoke(app, ["cleanup"])
    both = runner.invoke(app, ["cleanup", "--story", STORY, "--list"])

    for result in (neither, both):
        assert result.exit_code == 1
        assert "Pass exactly one of --shoot <Shoot>, --story <Story>, or --list." in result.output


# Cleanup listing


def _shoot(locations: dict[str, Path], tmp_path: Path, name: str, mtime: float) -> None:
    card = tmp_path / f"card-{name}"
    _write(card / "CLIP" / "A001.MP4", b"x" * 2048)
    ingest = runner.invoke(app, ["ingest", "-s", str(card), "-n", name, "--import-batch", name])
    assert ingest.exit_code == 0, ingest.output
    checkout = runner.invoke(app, ["checkout", "--shoot", name, "-l", "work_ssd"])
    assert checkout.exit_code == 0, checkout.output
    for path in (locations["working"] / "1 Video" / name).rglob("*"):
        os.utime(path, (mtime, mtime))


def test_cleanup_list_orders_working_copies_oldest_first(tmp_path, monkeypatch):
    locations = _configure(tmp_path, monkeypatch)
    _archived_story(locations)
    for path in (locations["exports"] / STORY).rglob("*"):
        os.utime(path, (1_750_000_000, 1_750_000_000))
    _archived_story(locations, OLD_STORY, {"Tokyo.mov": b"tokyo"})
    for path in (locations["exports"] / OLD_STORY).rglob("*"):
        os.utime(path, (1_600_000_000, 1_600_000_000))
    _shoot(locations, tmp_path, "2025-09_Stockholm", 1_700_000_000)
    _write(locations["exports"] / OLD_STORY / "Tokyo_v2.mov", b"new", mtime=1_600_000_100)

    result = runner.invoke(app, ["cleanup", "--list"])

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    rows = [line for line in lines if OLD_STORY in line or STORY in line or "Stockholm" in line]
    assert len(rows) == 3
    assert OLD_STORY in rows[0] and "Story" in rows[0]
    assert "2025-09_Stockholm" in rows[1] and "Shoot" in rows[1]
    assert STORY in rows[2]
    assert "1 file(s) not archived" in rows[0]
    assert "archived" in rows[1] and "not archived" not in rows[1]
    assert "2.0 KB" in rows[1] or "2.00 KB" in rows[1]
    assert "Working location: work_ssd" in result.output
    assert "Nothing was removed." in result.output
    assert len(_files(locations["exports"] / OLD_STORY)) == 2


def test_cleanup_list_marks_a_story_missing_from_the_archive(tmp_path, monkeypatch):
    locations = _configure(tmp_path, monkeypatch)
    _write(locations["exports"] / STORY / "Iceland.mov", b"never-archived")

    result = runner.invoke(app, ["cleanup", "--list"])

    assert result.exit_code == 0, result.output
    row = next(line for line in result.output.splitlines() if STORY in line)
    assert "not in the Archive" in row


def test_cleanup_list_reads_a_named_working_location(tmp_path, monkeypatch):
    locations = _configure(tmp_path, monkeypatch)
    _archived_story(locations)
    runner.invoke(app, ["checkout", "--story", STORY, "-l", "spare"])

    result = runner.invoke(app, ["cleanup", "--list", "--working-location", "spare"])

    assert result.exit_code == 0, result.output
    assert "Working location: spare" in result.output
    assert STORY in result.output


def test_cleanup_list_with_an_empty_working_location(tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)

    result = runner.invoke(app, ["cleanup", "--list", "-l", "spare"])

    assert result.exit_code == 0, result.output
    assert "No Working Copies" in result.output


def test_archived_story_manifest_is_unchanged_by_checkout_and_cleanup(tmp_path, monkeypatch):
    locations = _configure(tmp_path, monkeypatch)
    archived = _archived_story(locations)
    before = json.loads((archived / ".vflow-manifest.json").read_text())

    runner.invoke(app, ["cleanup", "--story", STORY, "--confirm"])
    runner.invoke(app, ["checkout", "--story", STORY])

    assert json.loads((archived / ".vflow-manifest.json").read_text()) == before
