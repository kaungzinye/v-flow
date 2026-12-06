import hashlib
import json
import os
from datetime import datetime
from pathlib import Path

import yaml
from typer.testing import CliRunner

from vflow import config as vflow_config
from vflow import story_archive
from vflow.main import app


runner = CliRunner()
STORY = "2026-06_Iceland"


def _configure(tmp_path: Path, monkeypatch, layout: dict | None = None) -> tuple[Path, Path]:
    archive = tmp_path / "archive"
    exports = tmp_path / "local" / "Exports"
    working = tmp_path / "working"
    for path in (archive, exports, working):
        path.mkdir(parents=True)
    settings = {
        "version": 2,
        "locations": {
            "archive": str(archive),
            "exports": str(exports),
            "working": {"work_ssd": str(working)},
        },
    }
    if layout is not None:
        settings["layout"] = layout
    config_path = tmp_path / "config.yml"
    config_path.write_text(yaml.safe_dump(settings))
    monkeypatch.setattr(vflow_config, "CONFIG_PATH", config_path)
    monkeypatch.setattr(story_archive, "embedded_creation_time", lambda path: None)
    return archive, exports


def _write(path: Path, content: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _story_files(exports: Path) -> dict[str, bytes]:
    files = {
        "Iceland.mov": b"finished-video",
        "Iceland.srt": b"captions",
        "Iceland_TikTok.mp4": b"vertical-cut",
        "Iceland.wav": b"mix",
        "Selects/A001.mov": b"graded-select",
        "Photos/Glacier.jpg": b"photo-export",
        "Drafts/Iceland_v1.mov": b"draft",
    }
    for relative, content in files.items():
        _write(exports / STORY / relative, content)
    return files


def _manifest(directory: Path) -> dict:
    return json.loads((directory / ".vflow-manifest.json").read_text())


def test_archive_story_copies_every_file_type_and_keeps_subfolders(tmp_path, monkeypatch):
    archive, exports = _configure(tmp_path, monkeypatch)
    files = _story_files(exports)

    result = runner.invoke(app, ["archive", "--story", STORY])

    assert result.exit_code == 0, result.output
    destination = archive / "3 Exports" / STORY
    for relative, content in files.items():
        assert (destination / relative).read_bytes() == content
        assert (exports / STORY / relative).read_bytes() == content
    assert "Copied: 7" in result.output


def test_archive_story_skips_finder_clutter_and_test_renders(tmp_path, monkeypatch):
    archive, exports = _configure(tmp_path, monkeypatch)
    _write(exports / STORY / "Iceland.mov", b"finished-video")
    _write(exports / STORY / ".DS_Store", b"finder")
    _write(exports / STORY / "._Iceland.mov", b"apple-double")
    _write(exports / STORY / "Selects" / ".DS_Store", b"finder")
    _write(exports / STORY / "Tests" / "render_test.mov", b"test-render")

    result = runner.invoke(app, ["archive", "--story", STORY])

    assert result.exit_code == 0, result.output
    destination = archive / "3 Exports" / STORY
    copied = sorted(
        path.relative_to(destination).as_posix()
        for path in destination.rglob("*")
        if path.is_file()
    )
    assert copied == [".vflow-manifest.json", "Iceland.mov"]


def test_archive_story_writes_a_checksum_manifest(tmp_path, monkeypatch):
    archive, exports = _configure(tmp_path, monkeypatch)
    _story_files(exports)

    result = runner.invoke(app, ["archive", "--story", STORY])

    assert result.exit_code == 0, result.output
    manifest = _manifest(archive / "3 Exports" / STORY)
    assert manifest["story"] == STORY
    assert manifest["checksum_algorithm"] == "sha256"
    entries = {entry["relative_path"]: entry for entry in manifest["files"]}
    select = entries["Selects/A001.mov"]
    assert select["name"] == "A001.mov"
    assert select["size"] == len(b"graded-select")
    assert len(select["sha256"]) == 64
    datetime.fromisoformat(select["archived_at"])
    assert len(entries) == 7


def test_rerunning_archive_reports_already_archived_and_extends_the_manifest(tmp_path, monkeypatch):
    archive, exports = _configure(tmp_path, monkeypatch)
    _write(exports / STORY / "Iceland.mov", b"finished-video")
    assert runner.invoke(app, ["archive", "--story", STORY]).exit_code == 0
    _write(exports / STORY / "Iceland_LinkedIn.mp4", b"linkedin-cut")

    result = runner.invoke(app, ["archive", "--story", STORY])

    assert result.exit_code == 0, result.output
    assert "Copied: 1" in result.output
    assert "Already archived: 1" in result.output
    manifest = _manifest(archive / "3 Exports" / STORY)
    assert sorted(entry["relative_path"] for entry in manifest["files"]) == [
        "Iceland.mov",
        "Iceland_LinkedIn.mp4",
    ]


def test_a_conflicting_archived_file_stops_the_story_and_changes_nothing(tmp_path, monkeypatch):
    archive, exports = _configure(tmp_path, monkeypatch)
    _write(exports / STORY / "A_new.mov", b"new-video")
    _write(exports / STORY / "Iceland.mov", b"local-version")
    archived = _write(archive / "3 Exports" / STORY / "Iceland.mov", b"other-version")

    result = runner.invoke(app, ["archive", "--story", STORY])

    assert result.exit_code == 1
    assert "Changed: Iceland.mov" in result.output
    assert archived.read_bytes() == b"other-version"
    assert not (archive / "3 Exports" / STORY / "A_new.mov").exists()
    assert not (archive / "3 Exports" / STORY / ".vflow-manifest.json").exists()
    assert (exports / STORY / "Iceland.mov").read_bytes() == b"local-version"


def test_archive_dry_run_reports_copy_present_and_conflicts_without_writing(tmp_path, monkeypatch):
    archive, exports = _configure(tmp_path, monkeypatch)
    _write(exports / STORY / "new.mov", b"new")
    _write(exports / STORY / "same.mov", b"same")
    _write(exports / STORY / "clash.mov", b"local")
    destination = archive / "3 Exports" / STORY
    _write(destination / "same.mov", b"same")
    _write(destination / "clash.mov", b"archived")

    result = runner.invoke(app, ["archive", "--story", STORY, "--dry-run"])

    assert "Would copy: new.mov" in result.output
    assert "Already archived: same.mov" in result.output
    assert "Changed: clash.mov" in result.output
    assert "Dry run: no files changed" in result.output
    assert not (destination / "new.mov").exists()
    assert not (destination / ".vflow-manifest.json").exists()


def test_archive_dry_run_without_conflicts_creates_nothing(tmp_path, monkeypatch):
    archive, exports = _configure(tmp_path, monkeypatch)
    _story_files(exports)

    result = runner.invoke(app, ["archive", "--story", STORY, "--dry-run"])

    assert result.exit_code == 0, result.output
    assert "Would copy: Selects/A001.mov" in result.output
    assert not (archive / "3 Exports").exists()


def test_archive_file_selects_named_files_only(tmp_path, monkeypatch):
    archive, exports = _configure(tmp_path, monkeypatch)
    _story_files(exports)

    result = runner.invoke(
        app,
        ["archive", "--story", STORY, "--file", "Iceland.mov", "--file", "Selects/A001.mov"],
    )

    assert result.exit_code == 0, result.output
    destination = archive / "3 Exports" / STORY
    copied = sorted(
        path.relative_to(destination).as_posix()
        for path in destination.rglob("*")
        if path.is_file() and path.name != ".vflow-manifest.json"
    )
    assert copied == ["Iceland.mov", "Selects/A001.mov"]


def test_archive_file_that_matches_nothing_stops(tmp_path, monkeypatch):
    archive, exports = _configure(tmp_path, monkeypatch)
    _story_files(exports)

    result = runner.invoke(app, ["archive", "--story", STORY, "--file", "Missing.mov"])

    assert result.exit_code == 1
    assert "Missing.mov" in result.output
    assert not (archive / "3 Exports").exists()


def test_archive_rejects_a_story_name_outside_the_format(tmp_path, monkeypatch):
    _, exports = _configure(tmp_path, monkeypatch)
    _write(exports / "Iceland" / "Iceland.mov", b"video")

    for name in ("Iceland", "2026_Iceland", "2026-13_Iceland", "2026-06-Iceland", "../2026-06_X"):
        result = runner.invoke(app, ["archive", "--story", name])
        assert result.exit_code == 1, name
        assert "YYYY-MM_Name" in result.output
        assert "YYYY_Misc" in result.output


def test_archive_accepts_a_yearly_misc_story(tmp_path, monkeypatch):
    archive, exports = _configure(tmp_path, monkeypatch)
    _write(exports / "2026_Misc" / "one-off.mov", b"one-off")

    result = runner.invoke(app, ["archive", "--story", "2026_Misc"])

    assert result.exit_code == 0, result.output
    assert (archive / "3 Exports" / "2026_Misc" / "one-off.mov").read_bytes() == b"one-off"


def test_archive_story_follows_the_configured_exports_root(tmp_path, monkeypatch):
    archive, exports = _configure(tmp_path, monkeypatch, {"exports": "Made/Exports"})
    _write(exports / STORY / "Iceland.mov", b"video")

    result = runner.invoke(app, ["archive", "--story", STORY])

    assert result.exit_code == 0, result.output
    assert (archive / "Made" / "Exports" / STORY / "Iceland.mov").is_file()


def test_a_failed_verification_leaves_no_partial_copy_and_the_retry_succeeds(tmp_path, monkeypatch):
    archive, exports = _configure(tmp_path, monkeypatch)
    _write(exports / STORY / "Iceland.mov", b"finished-video")
    real_place = story_archive.place_verified

    def failing_place(source, destination, expected=None, on_bytes=None):
        raise ValueError(f"Checksum verification failed for {destination}")

    monkeypatch.setattr(story_archive, "place_verified", failing_place)
    failed = runner.invoke(app, ["archive", "--story", STORY])

    assert failed.exit_code == 1
    assert "Checksum verification failed" in failed.output
    assert not (archive / "3 Exports" / STORY / "Iceland.mov").exists()

    monkeypatch.setattr(story_archive, "place_verified", real_place)
    retry = runner.invoke(app, ["archive", "--story", STORY])
    assert retry.exit_code == 0, retry.output
    assert (archive / "3 Exports" / STORY / "Iceland.mov").read_bytes() == b"finished-video"


def test_archive_needs_exactly_one_of_story_and_loose(tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)

    neither = runner.invoke(app, ["archive"])
    both = runner.invoke(app, ["archive", "--story", STORY, "--loose"])

    assert neither.exit_code == 1
    assert both.exit_code == 1
    assert "--story" in neither.output and "--loose" in neither.output


def _set_mtime(path: Path, year: int) -> None:
    stamp = datetime(year, 3, 1, 12, 0).timestamp()
    os.utime(path, (stamp, stamp))


def test_loose_exports_archive_into_yearly_misc_stories_by_mtime(tmp_path, monkeypatch):
    archive, exports = _configure(tmp_path, monkeypatch)
    old = _write(exports / "birthday.mov", b"birthday")
    new = _write(exports / "promo.mp4", b"promo")
    _set_mtime(old, 2025)
    _set_mtime(new, 2026)
    _write(exports / ".DS_Store", b"finder")
    _write(exports / STORY / "Iceland.mov", b"inside-a-story")

    result = runner.invoke(app, ["archive", "--loose"])

    assert result.exit_code == 0, result.output
    exports_root = archive / "3 Exports"
    assert (exports_root / "2025_Misc" / "birthday.mov").read_bytes() == b"birthday"
    assert (exports_root / "2026_Misc" / "promo.mp4").read_bytes() == b"promo"
    assert not (exports_root / STORY).exists()
    assert not (exports_root / "2026_Misc" / ".DS_Store").exists()
    assert [entry["name"] for entry in _manifest(exports_root / "2025_Misc")["files"]] == [
        "birthday.mov"
    ]
    assert old.exists() and new.exists()


def test_loose_exports_prefer_the_embedded_creation_time(tmp_path, monkeypatch):
    archive, exports = _configure(tmp_path, monkeypatch)
    clip = _write(exports / "promo.mp4", b"promo")
    _set_mtime(clip, 2026)
    monkeypatch.setattr(
        story_archive, "embedded_creation_time", lambda path: datetime(2024, 12, 31, 23, 0)
    )

    result = runner.invoke(app, ["archive", "--loose"])

    assert result.exit_code == 0, result.output
    assert (archive / "3 Exports" / "2024_Misc" / "promo.mp4").is_file()


def test_loose_dry_run_names_the_misc_story_without_writing(tmp_path, monkeypatch):
    archive, exports = _configure(tmp_path, monkeypatch)
    clip = _write(exports / "promo.mp4", b"promo")
    _set_mtime(clip, 2026)

    result = runner.invoke(app, ["archive", "--loose", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert "Would copy: 2026_Misc/promo.mp4" in result.output
    assert not (archive / "3 Exports").exists()


def test_ffprobe_creation_time_is_read_from_format_tags(monkeypatch, tmp_path):
    class Completed:
        returncode = 0
        stdout = json.dumps({"format": {"tags": {"creation_time": "2023-07-04T10:00:00.000000Z"}}})

    monkeypatch.setattr(story_archive.shutil, "which", lambda name: "/usr/bin/ffprobe")
    monkeypatch.setattr(story_archive.subprocess, "run", lambda *args, **kwargs: Completed())

    assert story_archive.embedded_creation_time(tmp_path / "clip.mov").year == 2023


def test_without_ffprobe_there_is_no_embedded_creation_time(monkeypatch, tmp_path):
    monkeypatch.setattr(story_archive.shutil, "which", lambda name: None)

    assert story_archive.embedded_creation_time(tmp_path / "clip.mov") is None


def _archived_then_changed(tmp_path, monkeypatch):
    archive, exports = _configure(tmp_path, monkeypatch)
    _write(exports / STORY / "Iceland.mov", b"first-cut")
    _write(exports / STORY / "Iceland.srt", b"captions")
    assert runner.invoke(app, ["archive", "--story", STORY]).exit_code == 0
    story_dir = archive / "3 Exports" / STORY
    manifest = _manifest(story_dir)
    for entry in manifest["files"]:
        entry["archived_at"] = "2026-06-02T10:00:00+00:00"
    (story_dir / ".vflow-manifest.json").write_text(json.dumps(manifest))
    _write(exports / STORY / "Iceland.mov", b"final-cut")
    _write(exports / STORY / "Iceland_TikTok.mp4", b"vertical")
    return archive, exports, story_dir


def test_a_changed_export_names_both_on_change_answers(tmp_path, monkeypatch):
    archive, exports, story_dir = _archived_then_changed(tmp_path, monkeypatch)

    result = runner.invoke(app, ["archive", "--story", STORY])

    assert result.exit_code == 1
    assert "Changed: Iceland.mov" in result.output
    assert "Pass --on-change replace or --on-change keep-both." in result.output
    assert (story_dir / "Iceland.mov").read_bytes() == b"first-cut"
    assert not (story_dir / "Iceland_TikTok.mp4").exists()
    assert not (story_dir / "Drafts").exists()


def test_on_change_replace_overwrites_the_archived_version(tmp_path, monkeypatch):
    archive, exports, story_dir = _archived_then_changed(tmp_path, monkeypatch)

    result = runner.invoke(app, ["archive", "--story", STORY, "--on-change", "replace"])

    assert result.exit_code == 0, result.output
    assert "Replaced: Iceland.mov" in result.output
    assert (story_dir / "Iceland.mov").read_bytes() == b"final-cut"
    assert (story_dir / "Iceland_TikTok.mp4").read_bytes() == b"vertical"
    assert not (story_dir / "Drafts").exists()
    entries = {entry["relative_path"]: entry for entry in _manifest(story_dir)["files"]}
    assert entries["Iceland.mov"]["sha256"] == hashlib.sha256(b"final-cut").hexdigest()
    assert entries["Iceland.mov"]["size"] == len(b"final-cut")
    assert entries["Iceland.mov"]["archived_at"] != "2026-06-02T10:00:00+00:00"


def test_on_change_keep_both_dates_the_archived_version_into_drafts(tmp_path, monkeypatch):
    archive, exports, story_dir = _archived_then_changed(tmp_path, monkeypatch)

    result = runner.invoke(app, ["archive", "--story", STORY, "--on-change", "keep-both"])

    assert result.exit_code == 0, result.output
    kept = story_dir / "Drafts" / "Iceland (2026-06-02).mov"
    assert "Kept both: Iceland.mov, archived version in Drafts/Iceland (2026-06-02).mov" in result.output
    assert kept.read_bytes() == b"first-cut"
    assert (story_dir / "Iceland.mov").read_bytes() == b"final-cut"
    entries = {entry["relative_path"]: entry for entry in _manifest(story_dir)["files"]}
    assert entries["Drafts/Iceland (2026-06-02).mov"]["sha256"] == hashlib.sha256(b"first-cut").hexdigest()
    assert entries["Drafts/Iceland (2026-06-02).mov"]["archived_at"] == "2026-06-02T10:00:00+00:00"
    assert entries["Drafts/Iceland (2026-06-02).mov"]["name"] == "Iceland (2026-06-02).mov"
    assert entries["Iceland.mov"]["sha256"] == hashlib.sha256(b"final-cut").hexdigest()


def test_on_change_keep_both_never_overwrites_an_existing_draft(tmp_path, monkeypatch):
    archive, exports, story_dir = _archived_then_changed(tmp_path, monkeypatch)
    _write(story_dir / "Drafts" / "Iceland (2026-06-02).mov", b"other-draft")

    result = runner.invoke(app, ["archive", "--story", STORY, "--on-change", "keep-both"])

    assert result.exit_code == 0, result.output
    assert (story_dir / "Drafts" / "Iceland (2026-06-02).mov").read_bytes() == b"other-draft"
    assert (story_dir / "Drafts" / "Iceland (2026-06-02)_b.mov").read_bytes() == b"first-cut"


def test_on_change_dry_run_changes_nothing(tmp_path, monkeypatch):
    archive, exports, story_dir = _archived_then_changed(tmp_path, monkeypatch)

    result = runner.invoke(
        app, ["archive", "--story", STORY, "--on-change", "keep-both", "--dry-run"]
    )

    assert result.exit_code == 0, result.output
    assert "Would keep both: Iceland.mov, archived version in Drafts/Iceland (2026-06-02).mov" in result.output
    assert (story_dir / "Iceland.mov").read_bytes() == b"first-cut"
    assert not (story_dir / "Drafts").exists()


def test_on_change_keep_both_without_an_archive_time_uses_the_file_time(tmp_path, monkeypatch):
    archive, exports = _configure(tmp_path, monkeypatch)
    story_dir = archive / "3 Exports" / STORY
    archived = _write(story_dir / "Iceland.mov", b"placed-by-hand")
    stamp = datetime(2025, 12, 24, 12, 0).timestamp()
    os.utime(archived, (stamp, stamp))
    _write(exports / STORY / "Iceland.mov", b"final-cut")

    result = runner.invoke(app, ["archive", "--story", STORY, "--on-change", "keep-both"])

    assert result.exit_code == 0, result.output
    assert (story_dir / "Drafts" / "Iceland (2025-12-24).mov").read_bytes() == b"placed-by-hand"


def test_on_change_rejects_an_unknown_answer(tmp_path, monkeypatch):
    archive, exports, story_dir = _archived_then_changed(tmp_path, monkeypatch)

    result = runner.invoke(app, ["archive", "--story", STORY, "--on-change", "merge"])

    assert result.exit_code != 0
    assert (story_dir / "Iceland.mov").read_bytes() == b"first-cut"
