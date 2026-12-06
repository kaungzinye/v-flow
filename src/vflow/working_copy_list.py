from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path
from typing import Optional

import typer

from . import config
from .core.fs_ops import _format_bytes
from .shoot_manifest import MANIFEST_NAME, Layout, raw_root, read_manifest, shoot_directory
from .story_archive import exports_root, is_clutter


def _visible_files(directory: Path) -> list[tuple[str, Path]]:
    found = []
    for path in directory.rglob("*"):
        relative = path.relative_to(directory)
        if path.is_file() and not any(is_clutter(part) for part in relative.parts):
            found.append((relative.as_posix(), path))
    return found


def _recorded_sizes(directory: Path, key: str, size_key: str) -> dict[str, int]:
    manifest = read_manifest(directory / MANIFEST_NAME) or {}
    return {
        entry[key]: entry[size_key]
        for entry in manifest.get("files", [])
        if isinstance(entry, dict) and isinstance(entry.get(key), str)
    }


def _status(files: list[tuple[str, Path]], archived: Optional[Path], recorded: dict[str, int]) -> str:
    """Whether each file sits in the Archive, judged by path and size."""
    if archived is None:
        return "Archive unavailable"
    if not archived.is_dir():
        return "not in the Archive"
    missing = 0
    for relative, path in files:
        size = path.stat().st_size
        archived_file = archived / relative
        if recorded.get(relative) != size and not (
            archived_file.is_file() and archived_file.stat().st_size == size
        ):
            missing += 1
    return f"{missing} file(s) not archived" if missing else "archived"


def _entry(kind: str, name: str, directory: Path, archived: Optional[Path], recorded: dict[str, int]) -> dict:
    files = _visible_files(directory)
    times = [path.stat().st_mtime for _, path in files] or [directory.stat().st_mtime]
    return {
        "kind": kind,
        "name": name,
        "path": directory,
        "files": len(files),
        "bytes": sum(path.stat().st_size for _, path in files),
        "newest": max(times),
        "status": _status(files, archived, recorded),
    }


def _folders(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(path for path in root.iterdir() if path.is_dir() and not is_clutter(path.name))


def list_working_copies(app_config: dict, working_location: Optional[str]) -> dict:
    """Every Shoot and Story exports Working Copy on a working location, oldest first."""
    layout: Layout = config.get_layout(app_config)
    name = config.choose_working_location(app_config, working_location)
    working_root = config.get_location(app_config, name)
    archive_path = config.resolve_location(app_config, "archive")
    archive = (
        Path(archive_path)
        if archive_path and config.location_status(archive_path) == "available"
        else None
    )

    entries = []
    for directory in _folders(raw_root(working_root, "video", layout)):
        archived = shoot_directory(archive, directory.name, layout=layout) if archive else None
        recorded = _recorded_sizes(archived, "name", "byte_size") if archived else {}
        entries.append(_entry("Shoot", directory.name, directory, archived, recorded))
    for directory in _folders(config.working_exports_root(working_root, layout["exports"])):
        archived = exports_root(archive, layout) / directory.name if archive else None
        recorded = _recorded_sizes(archived, "relative_path", "size") if archived else {}
        entries.append(_entry("Story", directory.name, directory, archived, recorded))

    usage = shutil.disk_usage(working_root)
    return {
        "working_location": name,
        "root": working_root,
        "free_bytes": usage.free,
        "total_bytes": usage.total,
        "entries": sorted(entries, key=lambda entry: (entry["newest"], entry["name"])),
    }


def report_working_copies(result: dict) -> None:
    typer.echo(f"Working location: {result['working_location']} ({result['root']})")
    typer.echo(
        f"Free space: {_format_bytes(result['free_bytes'])} of {_format_bytes(result['total_bytes'])}"
    )
    entries = result["entries"]
    if not entries:
        typer.echo("No Working Copies on this working location.")
        return

    typer.echo("Working Copies, oldest first by newest file:")
    typer.echo(f"  {'Newest file':<11}  {'Kind':<5}  {'Size':>10}  {'Files':>5}  Name  [Archive]")
    for entry in entries:
        newest = datetime.fromtimestamp(entry["newest"]).strftime("%Y-%m-%d")
        typer.echo(
            f"  {newest:<11}  {entry['kind']:<5}  {_format_bytes(entry['bytes']):>10}  "
            f"{entry['files']:>5}  {entry['name']}  [{entry['status']}]"
        )
    typer.echo(f"Total: {_format_bytes(sum(entry['bytes'] for entry in entries))}")
    typer.echo("Archive status compares paths and sizes. Cleanup verifies checksums before it deletes.")
    typer.echo(
        "Nothing was removed. Remove one with 'v-flow cleanup --story <Story>' or "
        "'v-flow cleanup --shoot <Shoot> --working-location <name>'."
    )
