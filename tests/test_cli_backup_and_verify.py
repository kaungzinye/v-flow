import os
from pathlib import Path

from typer.testing import CliRunner

from vflow.main import app
from vflow import config as vflow_config


runner = CliRunner()


def _write_file(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def test_backup_and_verify_archive_wide(tmp_path, monkeypatch):
    """
    End-to-end test:
    - creates a fake archive root and a fake ingest folder
    - runs `backup` into a subfolder under the archive
    - runs `verify-backup` in archive-wide mode to confirm coverage
    """
    # Arrange archive + source structure
    archive_root = tmp_path / "archive"
    archive_root.mkdir()

    # Simulate some files already in archive (different shoot folder)
    existing_shoot = archive_root / "1 Video" / "2025-12-23_Ingest_Part2"
    _write_file(existing_shoot / "C4228.MP4", b"already archived")

    # Ingest folder on desktop with mix of already-archived + many new files
    ingest = tmp_path / "Desktop" / "Ingest"
    # duplicate of existing archive file
    _write_file(ingest / "2025-12-23_Ingest_Part2" / "C4228.MP4", b"already archived")
    # create a bunch of new files across a couple of ingest folders
    new_files = []
    for i in range(50):
        folder = "2026-01-01_Ingest" if i < 25 else "2026-01-02_Ingest"
        stem = f"C5{i:03d}"
        path = ingest / folder / f"{stem}.MP4"
        _write_file(path, f"file-{i}".encode("utf-8"))
        new_files.append(path)

    # Point CONFIG_PATH to our fake config
    tmp_config = tmp_path / "config.yml"
    tmp_config.write_text(
        f"locations:\n"
        f"  archive: \"{archive_root}\"\n"
        f"  exports: \"{tmp_path / 'exports'}\"\n"
        f"  working:\n"
        f"    laptop: \"{ingest}\"\n"
        f"    work_ssd: \"{tmp_path / 'work'}\"\n"
    )
    monkeypatch.setattr(vflow_config, "CONFIG_PATH", tmp_config)

    # Act: run backup
    result_backup = runner.invoke(
        app,
        [
            "backup",
            "--source",
            str(ingest),
            "--destination",
            "1 Video/Desktop_Ingest",
        ],
    )

    assert result_backup.exit_code == 0, result_backup.output
    assert "unique files copied" in result_backup.output

    # Verify that all new files are present at the expected destination
    backup_folder = archive_root / "1 Video" / "Desktop_Ingest"
    for nf in new_files:
        rel = nf.relative_to(ingest)
        assert (backup_folder / rel).exists()

    # Act: archive-wide verify that ingest is fully safe in archive
    result_verify = runner.invoke(
        app,
        [
            "verify-backup",
            "--source",
            str(ingest),
            "--destination",
            str(archive_root),
            "--archive-wide",
        ],
    )

    assert result_verify.exit_code == 0, result_verify.output
    assert "Backup verification PASSED" in result_verify.output


def _configure_backup(tmp_path: Path, monkeypatch) -> Path:
    archive_root = tmp_path / "archive"
    archive_root.mkdir()
    tmp_config = tmp_path / "config.yml"
    tmp_config.write_text(
        f"locations:\n"
        f"  archive: \"{archive_root}\"\n"
        f"  exports: \"{tmp_path / 'exports'}\"\n"
        f"  working:\n"
        f"    laptop: \"{tmp_path / 'laptop'}\"\n"
    )
    monkeypatch.setattr(vflow_config, "CONFIG_PATH", tmp_config)
    return archive_root


def test_backup_copies_every_file_type_and_summarises_counts(tmp_path, monkeypatch):
    archive_root = _configure_backup(tmp_path, monkeypatch)
    source = tmp_path / "Personal"
    _write_file(source / "taxes.pdf", b"pdf")
    _write_file(source / "notes" / "ideas.txt", b"ideas")
    _write_file(source / "README", b"no-extension")
    _write_file(source / "clip.MP4", b"video")
    _write_file(source / "photo.jpg", b"already-there")
    _write_file(source / ".DS_Store", b"finder")
    _write_file(source / "._clip.MP4", b"apple-double")
    _write_file(archive_root / "Elsewhere" / "photo.jpg", b"already-there")

    result = runner.invoke(
        app, ["backup", "--source", str(source), "--destination", "5 Personal/Docs"]
    )

    assert result.exit_code == 0, result.output
    destination = archive_root / "5 Personal" / "Docs"
    assert (destination / "taxes.pdf").read_bytes() == b"pdf"
    assert (destination / "notes" / "ideas.txt").read_bytes() == b"ideas"
    assert (destination / "README").read_bytes() == b"no-extension"
    assert (destination / "clip.MP4").read_bytes() == b"video"
    assert not (destination / "photo.jpg").exists()
    assert not (destination / ".DS_Store").exists()
    assert not (destination / "._clip.MP4").exists()
    assert "Summary: 4 copied, 1 already present, 2 skipped" in result.output


def test_backup_dry_run_summarises_what_would_copy(tmp_path, monkeypatch):
    archive_root = _configure_backup(tmp_path, monkeypatch)
    source = tmp_path / "Personal"
    _write_file(source / "taxes.pdf", b"pdf")
    _write_file(source / ".DS_Store", b"finder")

    result = runner.invoke(
        app,
        ["backup", "--source", str(source), "--destination", "5 Personal/Docs", "--dry-run"],
    )

    assert result.exit_code == 0, result.output
    assert "Summary: 1 would copy, 0 already present, 1 skipped" in result.output
    assert not (archive_root / "5 Personal").exists()


def test_verify_backup_checksum_catches_same_size_different_content(tmp_path):
    source = tmp_path / "src"
    dest = tmp_path / "dest"
    _write_file(source / "a.mov", b"AAAA")
    _write_file(dest / "a.mov", b"BBBB")
    _write_file(source / "b.pdf", b"same")
    _write_file(dest / "b.pdf", b"same")

    size_only = runner.invoke(
        app, ["verify-backup", "--source", str(source), "--destination", str(dest)]
    )
    checksummed = runner.invoke(
        app,
        ["verify-backup", "--source", str(source), "--destination", str(dest), "--checksum"],
    )

    assert "Backup verification PASSED" in size_only.output
    assert "Checksum mismatches:     1" in checksummed.output
    assert "a.mov" in checksummed.output
    assert "Backup verification FAILED" in checksummed.output


def test_verify_backup_checksum_passes_identical_copies(tmp_path):
    source = tmp_path / "src"
    dest = tmp_path / "dest"
    _write_file(source / "sub" / "a.mov", b"same-bytes")
    _write_file(dest / "sub" / "a.mov", b"same-bytes")

    result = runner.invoke(
        app,
        ["verify-backup", "--source", str(source), "--destination", str(dest), "--checksum"],
    )

    assert result.exit_code == 0, result.output
    assert "Scope:       by relative path, SHA-256" in result.output
    assert "Backup verification PASSED" in result.output
