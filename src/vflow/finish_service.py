from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Optional

from .assets_service import read_completed_asset_manifest
from .cleanup_service import _is_within
from .resolve_adapter import ResolveAdapter
from .shoot_manifest import (
    MANIFEST_NAME,
    Layout,
    build_checksum_index,
    checksum as manifest_checksum,
    project_assets_directory,
    project_backups_directory,
    raw_root,
    safe_identity,
)
from .stories import safe_story
from .story_archive import exports_root, story_files


CHECKSUM_ALGORITHM = "sha256"


def _checksum(path: Path) -> str:
    digest = hashlib.new(CHECKSUM_ALGORITHM)
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _verify_retained_outputs(
    exports: Path, archive: Path, story: str, layout: Optional[Layout]
) -> list[dict]:
    local_directory = exports / story
    local_outputs = story_files(local_directory) if local_directory.is_dir() else []
    if not local_outputs:
        raise ValueError(
            f"Retained output verification failed: no local exports found for Story '{story}'"
        )

    archived_directory = exports_root(archive, layout) / story
    verified = []
    for relative_path in local_outputs:
        local_output = local_directory / relative_path
        archived_output = archived_directory / relative_path
        if not archived_output.exists() or not archived_output.is_file():
            raise ValueError(
                f"Retained output verification failed: archived export is missing: {archived_output}. "
                f"Run 'v-flow archive --story {story}' first."
            )
        local_checksum = _checksum(local_output)
        if _checksum(archived_output) != local_checksum:
            raise ValueError(
                f"Retained output verification failed: content differs: {archived_output}"
            )
        verified.append(
            {
                "local": local_output,
                "archive": archived_output,
                "byte_size": local_output.stat().st_size,
                "checksum": local_checksum,
            }
        )
    return verified


def _missing_ancestors(directory: Path) -> list[Path]:
    """The directories that creating this one would add, deepest first."""
    missing = []
    while not directory.exists():
        missing.append(directory)
        if directory.parent == directory:
            break
        directory = directory.parent
    return missing


def _export_backup(
    adapter: ResolveAdapter,
    project: str,
    archived_backup: Path,
) -> tuple[str, str]:
    created = _missing_ancestors(archived_backup.parent)
    archived_backup.parent.mkdir(parents=True, exist_ok=True)
    temporary = archived_backup.with_name(
        f".{archived_backup.stem}.vflow-part.drp"
    )
    try:
        temporary.unlink(missing_ok=True)
        if not adapter.export_project_backup(
            project,
            temporary,
            include_stills_and_luts=True,
        ):
            raise ValueError(
                f"Resolve project export failed for Project '{project}'"
            )
        if not temporary.exists() or not temporary.is_file():
            raise ValueError(
                f"Project Backup verification failed: Resolve did not create {temporary}"
            )
        if temporary.stat().st_size == 0:
            raise ValueError(
                f"Project Backup verification failed: Resolve created an empty backup at {temporary}"
            )
        checksum = _checksum(temporary)
        if archived_backup.exists():
            if archived_backup.is_file() and _checksum(archived_backup) == checksum:
                temporary.unlink()
                return checksum, "skipped"
            raise ValueError(
                f"Project Backup conflict: existing Archive content differs at {archived_backup}"
            )
        os.replace(temporary, archived_backup)
        if _checksum(archived_backup) != checksum:
            raise ValueError(
                f"Project Backup verification failed after publishing {archived_backup}"
            )
        return checksum, "copied"
    except Exception:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        for directory in created:
            try:
                directory.rmdir()
            except OSError:
                pass
        raise


def _inspect_project_assets(
    exports: Path,
    archive: Path,
    story: str,
    resolve_project: str,
    adapter: Optional[ResolveAdapter],
    layout: Optional[Layout],
    dry_run: bool,
) -> dict:
    """Summarize archived and recorded Project Assets, checking Resolve timelines when available."""
    assets_dir = project_assets_directory(archive, story, layout)
    manifest_present = (assets_dir / MANIFEST_NAME).is_file()
    entries: list[dict] = []
    verification_failures: list[tuple[str, str]] = []

    if manifest_present:
        _, _, entries = read_completed_asset_manifest(archive, story, layout)
        for entry in entries:
            if not entry["archived"]:
                continue
            archived_file = entry["source"]
            if not archived_file.is_file():
                verification_failures.append((entry["relative_path"], "missing from Archive"))
            elif archived_file.stat().st_size != entry["byte_size"]:
                verification_failures.append((entry["relative_path"], "size mismatch"))
            elif manifest_checksum(archived_file, entry["algorithm"]) != entry["checksum"]:
                verification_failures.append((entry["relative_path"], "checksum mismatch"))

    failed_rel_paths = {rel for rel, _ in verification_failures}
    summary: dict = {
        "manifest_present": manifest_present,
        "total": len(entries),
        "kept": sum(1 for entry in entries if entry["tier"] == "kept"),
        "rebuildable": sum(1 for entry in entries if entry["tier"] == "rebuildable"),
        "archived": sum(1 for entry in entries if entry["archived"]),
        "recipe_only": sum(1 for entry in entries if not entry["archived"]),
        "verification_failures": verification_failures,
        "timeline_checked": False,
        "used_archived": [],
        "used_recorded": [],
        "used_untracked": [],
    }

    if dry_run or adapter is None or not hasattr(adapter, "list_project_timeline_media"):
        return summary

    usage = adapter.list_project_timeline_media(resolve_project)
    used_paths = sorted(
        (Path(path).resolve(strict=False) for path in usage.get("used_paths", set())),
        key=lambda path: str(path),
    )
    summary["timeline_checked"] = True

    entry_by_path: dict[Path, dict] = {}
    entries_by_size: dict[int, dict[str, dict]] = {}
    for entry in entries:
        entry_by_path[entry["source"].resolve(strict=False)] = entry
        if entry.get("source_path"):
            entry_by_path[Path(entry["source_path"]).resolve(strict=False)] = entry
        entries_by_size.setdefault(entry["byte_size"], {})[entry["checksum"]] = entry

    video_root = raw_root(archive, "video", layout)
    photo_root = raw_root(archive, "photo", layout)
    exports_archive_root = exports_root(archive, layout)
    shoot_index = build_checksum_index(archive, "video", layout)
    photo_index = build_checksum_index(archive, "photo", layout)

    for used_path in used_paths:
        matched = entry_by_path.get(used_path)
        file_digest: Optional[str] = None
        file_size: Optional[int] = None

        if matched is None and used_path.is_file():
            try:
                file_size = used_path.stat().st_size
            except OSError:
                file_size = None
            if file_size is not None and file_size in entries_by_size:
                file_digest = _checksum(used_path)
                matched = entries_by_size[file_size].get(file_digest)

        if matched is not None:
            if matched["archived"] and matched["relative_path"] not in failed_rel_paths:
                summary["used_archived"].append(matched["relative_path"])
            elif not matched["archived"]:
                summary["used_recorded"].append(matched["relative_path"])
            else:
                summary["used_untracked"].append(str(used_path))
            continue

        if (
            _is_within(used_path, video_root)
            or _is_within(used_path, photo_root)
            or _is_within(used_path, exports_archive_root)
            or _is_within(used_path, exports)
        ):
            continue

        if used_path.is_file():
            if file_size is None:
                try:
                    file_size = used_path.stat().st_size
                except OSError:
                    file_size = None
            if file_size is not None and (
                file_size in shoot_index or file_size in photo_index
            ):
                if file_digest is None:
                    file_digest = _checksum(used_path)
                if (
                    file_digest in shoot_index.get(file_size, {})
                    or file_digest in photo_index.get(file_size, {})
                ):
                    continue

        summary["used_untracked"].append(str(used_path))

    return summary


def finish_project(
    exports: Path,
    archive: Path,
    story: str,
    adapter: Optional[ResolveAdapter],
    dry_run: bool = False,
    layout: Optional[Layout] = None,
    resolve_project: Optional[str] = None,
) -> dict:
    """Verify a Story's retained outputs and create a portable, verified Project Backup."""
    story = safe_story(story)
    resolve_project = safe_identity(resolve_project or story, "Resolve project name")
    outputs = _verify_retained_outputs(exports, archive, story, layout)
    archived_backup = (
        project_backups_directory(archive, story, layout) / f"{resolve_project}.drp"
    )

    result = {
        "story": story,
        "resolve_project": resolve_project,
        "outputs": outputs,
        "archived_backup": archived_backup,
        "dry_run": dry_run,
        "backup_copied": 0,
        "backup_skipped": 0,
        "retained": len(outputs),
    }
    if dry_run:
        result["assets"] = _inspect_project_assets(
            exports, archive, story, resolve_project, None, layout, dry_run=True
        )
        return result
    if adapter is None:
        raise ValueError("Resolve access failed: no Resolve adapter is available")

    checksum, outcome = _export_backup(adapter, resolve_project, archived_backup)
    assets = _inspect_project_assets(
        exports, archive, story, resolve_project, adapter, layout, dry_run=False
    )
    result.update(
        {
            "backup_checksum": checksum,
            "backup_copied": int(outcome == "copied"),
            "backup_skipped": int(outcome == "skipped"),
            "retained": len(outputs),
            "assets": assets,
        }
    )
    return result


def report_finish(result: dict) -> None:
    import typer

    typer.echo(f"Story: {result['story']}")
    typer.echo(f"Resolve project: {result['resolve_project']}")
    typer.echo(f"Verified retained outputs: {len(result['outputs'])}")
    typer.echo(f"Archive Project Backup: {result['archived_backup']}")
    if result["dry_run"]:
        typer.echo("Dry run: Resolve was not called and no files changed")
        typer.echo("Would export Project Backup with stills and LUTs: 1")
    else:
        typer.echo("Project Backups verified: 1")
        typer.echo(f"Project Backups copied: {result['backup_copied']}")
        typer.echo(f"Project Backups skipped: {result['backup_skipped']}")

    assets = result.get("assets")
    if assets:
        if assets["manifest_present"]:
            typer.echo(
                f"Project Assets manifest: {assets['total']} total "
                f"({assets['kept']} kept, {assets['rebuildable']} rebuildable, "
                f"{assets['archived']} archived, {assets['recipe_only']} recipe-only)"
            )
            if assets["verification_failures"]:
                typer.echo(
                    f"Project Assets archive verification failures: {len(assets['verification_failures'])}"
                )
                for rel, reason in assets["verification_failures"]:
                    typer.echo(f"  - {rel}: {reason}")
        if assets["timeline_checked"]:
            typer.echo(f"Project Assets used and archived: {len(assets['used_archived'])}")
            typer.echo(
                f"Project Assets used and recorded (rebuildable): {len(assets['used_recorded'])}"
            )
            typer.echo(f"Project Assets used but untracked: {len(assets['used_untracked'])}")
            for path in assets["used_untracked"]:
                typer.echo(f"  - {path}")
        elif not assets["manifest_present"]:
            typer.echo("Project Assets: none recorded")

    typer.echo(f"Retained local files: {result['retained']}")
