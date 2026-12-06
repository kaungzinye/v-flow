from __future__ import annotations

import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional, Union

import typer

from . import config
from .checkout_service import _copy_verified, _laptop_reserve_bytes
from .cleanup_service import _is_within, _verify_planned_file
from .core.fs_ops import _format_bytes
from .core.patterns import _matches_pattern
from .progress import Progress
from .resolve_adapter import ResolveAdapter
from .shoot_manifest import (
    CHECKSUM_ALGORITHM,
    MANIFEST_NAME,
    PENDING_MANIFEST_NAME,
    Layout,
    checksum,
    place_verified,
    project_assets_directory,
    raw_root,
    read_manifest,
    relative_path,
    safe_identity,
    safe_subpath,
    write_json_atomically,
)


ASSET_MANIFEST_VERSION = 1
ASSET_TIERS = ("kept", "rebuildable")


def new_asset_manifest(project: str) -> dict:
    return {
        "manifest_version": ASSET_MANIFEST_VERSION,
        "checksum_algorithm": CHECKSUM_ALGORITHM,
        "project": project,
        "files": [],
    }


def load_asset_manifest(project_dir: Path, project: str) -> dict:
    """Load a Project Asset manifest, preferring pending progress from an interrupted run."""
    for name in (PENDING_MANIFEST_NAME, MANIFEST_NAME):
        manifest = read_manifest(project_dir / name)
        if manifest is not None:
            return manifest
    return new_asset_manifest(project)


def working_assets_directory(
    working_root: Path, project: str, layout: Optional[Layout] = None
) -> Path:
    """Directory holding a Working Copy of one Project's assets under a Working Location."""
    project = safe_identity(project, "Project identity")
    subpath = (layout or {}).get("project_assets", ("Project Assets",))
    return working_root.joinpath(*subpath) / project


def _validate_asset_entry(entry: object, manifest_path: Path) -> dict:
    if not isinstance(entry, dict):
        raise ValueError(f"Project Asset manifest has an invalid file entry: {manifest_path}")
    rel = relative_path(entry.get("relative_path"))
    tier = entry.get("tier")
    if tier not in ASSET_TIERS:
        raise ValueError(f"Project Asset manifest has an invalid tier: {manifest_path}")
    archived = entry.get("archived")
    if not isinstance(archived, bool):
        raise ValueError(f"Project Asset manifest has an invalid archived flag: {manifest_path}")
    byte_size = entry.get("byte_size")
    expected_checksum = entry.get("checksum")
    if (
        not isinstance(byte_size, int)
        or isinstance(byte_size, bool)
        or byte_size < 0
        or not isinstance(expected_checksum, str)
        or not expected_checksum
    ):
        raise ValueError(f"Project Asset manifest has invalid file metadata: {manifest_path}")
    return {
        "relative_path": rel.as_posix(),
        "path_obj": rel,
        "role": entry.get("role"),
        "tier": tier,
        "archived": archived,
        "byte_size": byte_size,
        "checksum": expected_checksum,
        "source_path": entry.get("source_path"),
        "added_at": entry.get("added_at"),
        "recipe": entry.get("recipe"),
    }


def read_completed_asset_manifest(
    archive: Path, project: str, layout: Optional[Layout] = None
) -> tuple[Path, dict, list[dict]]:
    """Read and validate a completed Project Asset manifest from the Archive."""
    project = safe_identity(project, "Project identity")
    project_dir = project_assets_directory(archive, project, layout)
    if not project_dir.exists() or not project_dir.is_dir():
        raise ValueError(
            f"Project '{project}' has no Project Assets in the Archive: {project_dir}"
        )

    manifest_path = project_dir / MANIFEST_NAME
    if not manifest_path.is_file():
        raise ValueError(f"Project '{project}' has no completed Project Asset manifest")
    manifest = read_manifest(manifest_path)
    if manifest is None:
        raise ValueError(f"Cannot read Project Asset manifest {manifest_path}")
    if manifest.get("project") != project:
        raise ValueError(
            f"Project Asset manifest identity does not match Project '{project}'"
        )

    algorithm = manifest.get("checksum_algorithm")
    if not isinstance(algorithm, str) or not algorithm:
        raise ValueError(f"Project Asset manifest is incomplete: {manifest_path}")

    entries = []
    seen: set[str] = set()
    for raw_entry in manifest["files"]:
        parsed = _validate_asset_entry(raw_entry, manifest_path)
        rel_str = parsed["relative_path"]
        if rel_str in seen:
            raise ValueError(f"Project Asset manifest repeats path: {rel_str}")
        seen.add(rel_str)
        parsed["algorithm"] = algorithm
        parsed["source"] = project_dir / parsed["path_obj"]
        entries.append(parsed)

    return project_dir, manifest, entries


def _collect_source_files(
    source: Path, files_filter: Optional[list[str]] = None
) -> list[tuple[Path, Path]]:
    if not source.exists():
        raise ValueError(f"Source path not found: {source}")

    if source.is_file():
        if source.name in {MANIFEST_NAME, PENDING_MANIFEST_NAME}:
            raise ValueError(f"Refusing to add manifest file as a Project Asset: {source}")
        candidates = [(Path(source.name), source)]
    elif source.is_dir():
        candidates = []
        for path in sorted(source.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(source)
            if any(part.startswith(".") for part in rel.parts):
                continue
            candidates.append((rel, path))
    else:
        raise ValueError(f"Source path must be a file or directory: {source}")

    if files_filter:
        candidates = [
            (rel, path)
            for rel, path in candidates
            if any(_matches_pattern(pattern, rel.name) for pattern in files_filter)
        ]

    if not candidates:
        raise ValueError("No asset files found in the source path.")
    return candidates


def _resolve_tier_and_recipe(
    tier: Optional[str],
    recipe_how: Optional[str],
    tool: Optional[str],
    composition: Optional[str],
    repo: Optional[str],
    commit: Optional[str],
    script: Optional[str],
    inputs: Optional[list[str]],
    archive_rebuildable: bool,
) -> tuple[str, Optional[dict]]:
    has_recipe_fields = any(
        [recipe_how, tool, composition, repo, commit, script, inputs]
    )
    if tier is None:
        if has_recipe_fields or archive_rebuildable:
            raise ValueError(
                "Tier decision required when recipe or --archive options are supplied. "
                "Pass --tier rebuildable or --tier kept."
            )
        tier = "kept"

    if tier not in ASSET_TIERS:
        raise ValueError(
            f"Unsupported asset tier '{tier}'. Pass --tier kept or --tier rebuildable."
        )

    if tier == "kept":
        if has_recipe_fields:
            raise ValueError(
                "Recipe options apply to rebuildable assets only. Pass --tier rebuildable."
            )
        if archive_rebuildable:
            raise ValueError(
                "--archive applies to rebuildable assets only. Kept assets are always archived."
            )
        return tier, None

    if not recipe_how or not recipe_how.strip():
        raise ValueError(
            "Rebuildable Project Assets require rebuild instructions. Pass --recipe <text>."
        )

    recipe: dict = {"how": recipe_how.strip()}
    if tool:
        recipe["tool"] = tool
    if composition:
        recipe["composition"] = composition
    if repo:
        recipe["repo"] = repo
    if commit:
        recipe["commit"] = commit
    if script:
        recipe["script"] = script
    if inputs:
        recipe["inputs"] = list(inputs)
    return tier, recipe


def add_project_assets(
    archive: Path,
    project: str,
    source: Path,
    role: Optional[str] = None,
    tier: Optional[str] = None,
    recipe_how: Optional[str] = None,
    tool: Optional[str] = None,
    composition: Optional[str] = None,
    repo: Optional[str] = None,
    commit: Optional[str] = None,
    script: Optional[str] = None,
    inputs: Optional[list[str]] = None,
    archive_rebuildable: bool = False,
    files_filter: Optional[list[str]] = None,
    dry_run: bool = False,
    layout: Optional[Layout] = None,
) -> dict:
    """Copy and verify kept Project Assets into the Archive, or record rebuildable recipes."""
    project = safe_identity(project, "Project identity")
    role_parts = safe_subpath(role, "Asset role") if role is not None else ()
    resolved_tier, recipe = _resolve_tier_and_recipe(
        tier,
        recipe_how,
        tool,
        composition,
        repo,
        commit,
        script,
        inputs,
        archive_rebuildable,
    )

    project_dir = project_assets_directory(archive, project, layout)
    if _is_within(source, project_dir):
        raise ValueError(
            f"Source path sits inside the Project's Archive folder: {source}"
        )

    candidates = _collect_source_files(source, files_filter=files_filter)
    should_copy = (resolved_tier == "kept") or archive_rebuildable

    existing_manifest = (
        load_asset_manifest(project_dir, project)
        if project_dir.is_dir()
        else new_asset_manifest(project)
    )
    existing_by_rel = {
        entry["relative_path"]: entry
        for entry in existing_manifest.get("files", [])
        if isinstance(entry, dict) and isinstance(entry.get("relative_path"), str)
    }

    planned: list[dict] = []
    conflicts: list[Path] = []
    for rel_to_source, src_file in candidates:
        dest_rel = Path(*role_parts) / rel_to_source if role_parts else rel_to_source
        dest_rel_posix = relative_path(dest_rel.as_posix()).as_posix()
        entry_role = (
            "/".join(role_parts)
            if role_parts
            else (dest_rel.parts[0] if len(dest_rel.parts) > 1 else None)
        )
        dest_file = project_dir / dest_rel
        byte_size = src_file.stat().st_size
        existing = existing_by_rel.get(dest_rel_posix)

        action = "copy" if should_copy else "record"
        if should_copy and dest_file.exists():
            if dest_file.is_file() and checksum(dest_file) == checksum(src_file):
                action = "reuse"
            else:
                conflicts.append(dest_file)
        elif not should_copy and existing and existing.get("archived") and dest_file.is_file():
            if checksum(dest_file) != checksum(src_file):
                conflicts.append(dest_file)
            else:
                action = "keep-archived"

        planned.append(
            {
                "source": src_file,
                "relative_path": dest_rel_posix,
                "dest_file": dest_file,
                "role": entry_role,
                "byte_size": byte_size,
                "action": action,
            }
        )

    if conflicts:
        listed = "\n".join(f"  - {path}" for path in conflicts)
        raise ValueError(
            "Project Asset conflict: existing Archive content differs:\n" + listed
        )

    copy_bytes_total = sum(
        item["byte_size"] for item in planned if item["action"] == "copy"
    )
    total_bytes = sum(item["byte_size"] for item in planned)
    available_bytes = shutil.disk_usage(archive).free

    if dry_run:
        return {
            "project": project,
            "project_directory": project_dir,
            "tier": resolved_tier,
            "archive_copy": should_copy,
            "recipe": recipe,
            "planned": planned,
            "total_bytes": total_bytes,
            "copy_bytes": copy_bytes_total,
            "available_bytes": available_bytes,
            "dry_run": True,
        }

    project_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = project_dir / MANIFEST_NAME
    pending_path = project_dir / PENDING_MANIFEST_NAME
    manifest = load_asset_manifest(project_dir, project)

    copied = 0
    verified = 0
    recorded = 0
    reporter = Progress(
        "Archiving" if should_copy else "Recording",
        len(planned),
        total_bytes,
    )

    for item in planned:
        src_file = item["source"]
        dest_file = item["dest_file"]
        dest_rel_posix = item["relative_path"]
        byte_size = item["byte_size"]
        reporter.start(dest_rel_posix, byte_size)

        if should_copy:
            if dest_file.exists():
                src_hash = checksum(src_file, on_bytes=reporter.within_file(byte_size))
                if not dest_file.is_file() or checksum(dest_file) != src_hash:
                    raise ValueError(
                        f"Project Asset conflict: existing Archive content differs at {dest_file}"
                    )
                verified += 1
            else:
                src_hash = place_verified(
                    src_file,
                    dest_file,
                    on_bytes=reporter.within_file(byte_size),
                )
                copied += 1
            is_archived = True
        else:
            src_hash = checksum(src_file, on_bytes=reporter.within_file(byte_size))
            is_archived = item["action"] == "keep-archived"
            recorded += 1

        entry: dict = {
            "relative_path": dest_rel_posix,
            "tier": resolved_tier,
            "archived": is_archived,
            "byte_size": byte_size,
            "checksum": src_hash,
            "source_path": str(src_file.resolve(strict=False)),
            "added_at": datetime.now(timezone.utc).isoformat(),
        }
        if item["role"] is not None:
            entry["role"] = item["role"]
        if recipe is not None:
            entry["recipe"] = dict(recipe)

        manifest["files"] = [
            existing
            for existing in manifest["files"]
            if not (
                isinstance(existing, dict)
                and existing.get("relative_path") == dest_rel_posix
            )
        ]
        manifest["files"].append(entry)
        manifest["files"].sort(
            key=lambda row: row.get("relative_path", "") if isinstance(row, dict) else ""
        )
        reporter.settled(byte_size)
        write_json_atomically(pending_path, manifest)

    os.replace(pending_path, manifest_path)

    return {
        "project": project,
        "project_directory": project_dir,
        "manifest_path": manifest_path,
        "tier": resolved_tier,
        "archive_copy": should_copy,
        "recipe": recipe,
        "planned": planned,
        "copied": copied,
        "verified": verified,
        "recorded": recorded,
        "total_bytes": total_bytes,
        "files": len(manifest["files"]),
        "dry_run": False,
    }


def report_assets_add(result: dict) -> None:
    typer.echo(f"Project: {result['project']}")
    typer.echo(f"Archive Project Assets: {result['project_directory']}")
    typer.echo(f"Tier: {result['tier']}")
    if result["recipe"]:
        typer.echo(f"Recipe: {result['recipe']['how']}")

    if result["dry_run"]:
        if result["archive_copy"]:
            typer.echo(
                f"Archive free space: {_format_bytes(result['available_bytes'])}, "
                f"additional copy size: {_format_bytes(result['copy_bytes'])}"
            )
        for item in result["planned"]:
            typer.echo(
                f"  {item['action']}: {item['relative_path']} ({_format_bytes(item['byte_size'])})"
            )
        typer.echo("Dry run complete. No files were copied or changed.")
        return

    if result["archive_copy"]:
        typer.echo(
            f"Project Assets archived: {result['copied']} copied, "
            f"{result['verified']} already verified, {result['files']} total in manifest."
        )
    else:
        typer.echo(
            f"Rebuildable Project Assets recorded: {result['recorded']} recorded (not copied), "
            f"{result['files']} total in manifest."
        )
    typer.echo("Source files remain untouched.")


def list_project_assets(
    archive: Path,
    project: str,
    role: Optional[str] = None,
    tier: Optional[str] = None,
    verify: bool = False,
    layout: Optional[Layout] = None,
) -> dict:
    """List Project Assets recorded in a Project's Archive manifest."""
    if tier is not None and tier not in ASSET_TIERS:
        raise ValueError(
            f"Unsupported asset tier '{tier}'. Pass --tier kept or --tier rebuildable."
        )
    role_prefix = "/".join(safe_subpath(role, "Asset role")) if role is not None else None

    project_dir, _, entries = read_completed_asset_manifest(archive, project, layout)
    filtered = []
    for entry in entries:
        if tier is not None and entry["tier"] != tier:
            continue
        if role_prefix is not None:
            rel = entry["relative_path"]
            if not (rel == role_prefix or rel.startswith(role_prefix + "/")):
                continue
        filtered.append(entry)

    verification_failures: list[tuple[str, str]] = []
    verified_count = 0
    if verify:
        for entry in filtered:
            if not entry["archived"]:
                continue
            archived_file = entry["source"]
            if not archived_file.is_file():
                verification_failures.append((entry["relative_path"], "missing from Archive"))
            elif archived_file.stat().st_size != entry["byte_size"]:
                verification_failures.append((entry["relative_path"], "size mismatch"))
            elif checksum(archived_file, entry["algorithm"]) != entry["checksum"]:
                verification_failures.append((entry["relative_path"], "checksum mismatch"))
            else:
                verified_count += 1

    return {
        "project": project,
        "project_directory": project_dir,
        "entries": filtered,
        "kept": sum(1 for item in filtered if item["tier"] == "kept"),
        "rebuildable": sum(1 for item in filtered if item["tier"] == "rebuildable"),
        "archived": sum(1 for item in filtered if item["archived"]),
        "recipe_only": sum(1 for item in filtered if not item["archived"]),
        "total_bytes": sum(item["byte_size"] for item in filtered),
        "verify": verify,
        "verified_count": verified_count,
        "verification_failures": verification_failures,
    }


def report_assets_list(result: dict) -> None:
    typer.echo(f"Project: {result['project']}")
    typer.echo(f"Archive Project Assets: {result['project_directory']}")
    typer.echo(
        f"Assets: {len(result['entries'])} total "
        f"({result['kept']} kept, {result['rebuildable']} rebuildable, "
        f"{result['archived']} archived, {result['recipe_only']} recipe-only, "
        f"{_format_bytes(result['total_bytes'])})"
    )
    for entry in result["entries"]:
        storage = "archived" if entry["archived"] else "recipe-only"
        typer.echo(
            f"  {entry['relative_path']}  [{entry['tier']}, {storage}]  "
            f"({_format_bytes(entry['byte_size'])})"
        )
        recipe = entry.get("recipe")
        if isinstance(recipe, dict) and recipe.get("how"):
            extras = []
            for field in ("tool", "composition", "repo", "commit", "script"):
                if recipe.get(field):
                    extras.append(f"{field}={recipe[field]}")
            if recipe.get("inputs"):
                extras.append(f"inputs={', '.join(recipe['inputs'])}")
            detail = f" ({', '.join(extras)})" if extras else ""
            typer.echo(f"    recipe: {recipe['how']}{detail}")

    if result["verify"]:
        typer.echo(f"Archive checksums verified: {result['verified_count']}")
        if result["verification_failures"]:
            typer.echo(
                f"Verification failures: {len(result['verification_failures'])}", err=True
            )
            for rel, reason in result["verification_failures"]:
                typer.echo(f"  - {rel}: {reason}", err=True)


def checkout_project_assets(
    app_config: dict,
    archive: Path,
    project: str,
    working_location: Optional[str],
    direct_archive_access: bool,
    dry_run: bool,
) -> dict:
    """Plan or create a checksum-verified Working Copy for one Project's archived assets."""
    if direct_archive_access == bool(working_location):
        raise ValueError(
            "Choose exactly one mode: --working-location <name> or --direct-archive-access"
        )

    layout = config.get_layout(app_config)
    project_dir, _, entries = read_completed_asset_manifest(archive, project, layout)
    archived_entries = [entry for entry in entries if entry["archived"]]
    recipe_only_entries = [entry for entry in entries if not entry["archived"]]

    if not archived_entries:
        raise ValueError(
            f"Project '{project}' contains no archived Project Assets to check out"
        )

    if direct_archive_access:
        return {
            "mode": "direct",
            "project": project,
            "project_directory": project_dir,
            "files": len(archived_entries),
            "recipe_only": recipe_only_entries,
            "total_bytes": sum(entry["byte_size"] for entry in archived_entries),
        }

    assert working_location is not None
    working_root = config.get_location(app_config, working_location)
    destination = working_assets_directory(working_root, project, layout)

    copy_entries = []
    reused_entries = []
    conflicts = []
    for entry in archived_entries:
        source = entry["source"]
        if not source.is_file():
            raise ValueError(f"Archived Project Asset is missing: {source}")
        if source.stat().st_size != entry["byte_size"]:
            raise ValueError(f"Archived Project Asset has the wrong size: {source}")
        if checksum(source, entry["algorithm"]) != entry["checksum"]:
            raise ValueError(
                f"Archived Project Asset failed checksum verification: {source}"
            )

        dest_file = destination / entry["path_obj"]
        planned = dict(entry, name=entry["relative_path"], destination=dest_file)
        if not dest_file.exists():
            copy_entries.append(planned)
        elif dest_file.is_file() and checksum(dest_file, entry["algorithm"]) == entry["checksum"]:
            reused_entries.append(planned)
        else:
            conflicts.append(dest_file)

    if conflicts:
        listed = "\n".join(f"  - {path}" for path in conflicts)
        raise ValueError(
            "Working Copy conflict: existing content differs from the Archive:\n" + listed
        )

    required_bytes = sum(entry["byte_size"] for entry in copy_entries)
    total_bytes = sum(entry["byte_size"] for entry in archived_entries)
    plan: dict = {
        "mode": "checkout",
        "project": project,
        "working_location": working_location,
        "destination": destination,
        "copy_entries": copy_entries,
        "reused_entries": reused_entries,
        "recipe_only": recipe_only_entries,
        "required_bytes": required_bytes,
        "total_bytes": total_bytes,
        "files": len(archived_entries),
        "dry_run": dry_run,
    }

    if working_location == "laptop":
        reserve_bytes = _laptop_reserve_bytes(app_config)
        free_bytes = shutil.disk_usage(working_root).free
        plan.update({"free_bytes": free_bytes, "reserve_bytes": reserve_bytes})
        if free_bytes - required_bytes < reserve_bytes:
            raise ValueError(
                "Laptop capacity preview:\n"
                f"  Additional space required: {_format_bytes(required_bytes)}\n"
                f"  Free space: {_format_bytes(free_bytes)}\n"
                f"  Free-space reserve: {_format_bytes(reserve_bytes)}\n"
                "Laptop capacity gate failed: the Checkout would violate the configured reserve"
            )

    if dry_run:
        return plan

    copied = 0
    reused_during_copy = 0
    reporter = Progress("Copying", len(copy_entries), required_bytes)
    reporter.resuming(len(reused_entries), len(archived_entries))
    try:
        for entry in copy_entries:
            reporter.start(entry["relative_path"], entry["byte_size"])
            outcome = _copy_verified(entry, reporter.within_file(entry["byte_size"]))
            reporter.settled(entry["byte_size"])
            if outcome == "copied":
                copied += 1
            else:
                reused_during_copy += 1
    except (OSError, ValueError) as error:
        raise ValueError(
            f"Checkout failed: {error}. Verified files remain intact. Retry the same Checkout to resume"
        )

    plan["copied"] = copied
    plan["reused"] = len(reused_entries) + reused_during_copy
    return plan


def report_assets_checkout(result: dict) -> None:
    if result["mode"] == "direct":
        typer.echo("Direct Archive Access")
        typer.echo(f"Project: {result['project']}")
        typer.echo(f"Archived Project Assets: {result['project_directory']}")
        typer.echo(
            f"Files available: {result['files']} ({_format_bytes(result['total_bytes'])})"
        )
        typer.echo("Working Copy created: no")
    else:
        typer.echo(f"Project: {result['project']}")
        typer.echo(f"Working location: {result['working_location']}")
        typer.echo(f"Working Copy: {result['destination']}")
        typer.echo(f"Assets size: {_format_bytes(result['total_bytes'])}")
        typer.echo(f"Additional space required: {_format_bytes(result['required_bytes'])}")
        if "reserve_bytes" in result:
            typer.echo(f"Laptop free space: {_format_bytes(result['free_bytes'])}")
            typer.echo(
                f"Laptop free-space reserve: {_format_bytes(result['reserve_bytes'])}"
            )
        if result["dry_run"]:
            typer.echo(
                f"Dry run: {len(result['copy_entries'])} files would be copied and "
                f"{len(result['reused_entries'])} verified files would be reused."
            )
        else:
            typer.echo(
                f"Checkout complete: {result['copied']} copied, "
                f"{result['reused']} already verified, {result['files']} total."
            )

    if result["recipe_only"]:
        typer.echo(
            f"Recipe-only rebuildable assets not copied: {len(result['recipe_only'])}"
        )
        for entry in result["recipe_only"]:
            how = (entry.get("recipe") or {}).get("how", "")
            typer.echo(f"  - {entry['relative_path']}: {how}")


def prepare_assets_cleanup(
    app_config: dict,
    archive: Path,
    project: str,
    working_location: str,
    resolve_project: Optional[str],
    adapter: Optional[Union[ResolveAdapter, Callable[[], ResolveAdapter]]],
    skip_resolve_validation: bool = False,
    dry_run: bool = False,
) -> dict:
    """Pass every Cleanup safety gate and return a deletion plan for a Project Assets Working Copy."""
    layout = config.get_layout(app_config)
    working_root = config.get_location(app_config, working_location)
    target = working_assets_directory(working_root, project, layout)

    if _is_within(target, archive):
        raise ValueError(
            f"Archive safety gate failed: Cleanup refuses targets inside Archive storage: {target}"
        )
    if not target.exists() or not target.is_dir():
        raise ValueError(f"Working Copy is unavailable: {target}")

    _, _, entries = read_completed_asset_manifest(archive, project, layout)
    archived_entries = [entry for entry in entries if entry["archived"]]
    if not archived_entries:
        raise ValueError(f"Project '{project}' contains no archived Project Assets")

    files = []
    planned_working_paths: set[Path] = set()
    for entry in archived_entries:
        working = target / entry["path_obj"]
        planned = {
            "relative_path": entry["relative_path"],
            "working": working,
            "archive": entry["source"],
            "byte_size": entry["byte_size"],
            "checksum": entry["checksum"],
            "algorithm": entry["algorithm"],
        }
        _verify_planned_file(planned)
        files.append(planned)
        planned_working_paths.add(working.resolve(strict=False))

    untouched = [
        path
        for path in sorted(target.rglob("*"))
        if path.is_file()
        and not any(part.startswith(".") for part in path.relative_to(target).parts)
        and path.resolve(strict=False) not in planned_working_paths
    ]

    resolve_name = resolve_project or project
    plan: dict = {
        "project": project,
        "resolve_project": resolve_name,
        "working_location": working_location,
        "archive_root": archive,
        "target": target,
        "files": files,
        "untouched": untouched,
        "bytes": sum(item["working"].stat().st_size for item in files),
        "skip_resolve_validation": skip_resolve_validation,
        "dry_run": dry_run,
        "resolve": None,
    }

    if skip_resolve_validation:
        return plan
    if adapter is None:
        raise ValueError("Resolve validation gate failed: no Resolve adapter is available")
    if callable(adapter):
        adapter = adapter()

    validation = adapter.validate_project_media(
        resolve_name,
        {item["working"]: item["archive"] for item in files},
        allow_relink=not dry_run,
    )
    unresolved = validation.get("unresolved", [])
    if unresolved:
        listed = "\n".join(f"  - {path}" for path in unresolved)
        action = (
            "would require relinking"
            if dry_run
            else "remain offline or linked to the Working Copy"
        )
        raise ValueError(
            f"Resolve validation gate failed: {len(unresolved)} media file(s) {action}:\n{listed}"
        )
    plan["resolve"] = validation
    return plan


def delete_assets_working_copy(plan: dict) -> dict:
    """Delete only the manifest-backed archived files in a prepared Project Assets Cleanup plan."""
    deleted = 0
    failures = []
    for item in plan["files"]:
        path = item["working"]
        try:
            if _is_within(path, plan["archive_root"]):
                raise ValueError(
                    f"Archive safety gate failed immediately before deletion: {path}"
                )
            _verify_planned_file(item)
            path.unlink()
            deleted += 1
        except (OSError, ValueError) as error:
            failures.append((path, str(error)))

    target = plan["target"]
    for directory, _, _ in os.walk(target, topdown=False):
        try:
            Path(directory).rmdir()
        except OSError:
            pass

    return dict(plan, deleted=deleted, failures=failures)


def report_assets_cleanup(plan: dict) -> None:
    typer.echo(f"Project: {plan['project']}")
    typer.echo(f"Working Copy: {plan['target']}")
    typer.echo(f"Archive checksum verified: {len(plan['files'])} files")
    if plan["untouched"]:
        typer.echo(f"Untracked local files left untouched: {len(plan['untouched'])}")
    if plan["skip_resolve_validation"]:
        typer.echo("Resolve validation: explicitly skipped")
    elif plan["resolve"] is not None:
        typer.echo(f"Resolve media confirmed: {plan['resolve'].get('confirmed', 0)}")
        typer.echo(f"Resolve media relinked: {plan['resolve'].get('relinked', 0)}")
        if plan["resolve"].get("pending_relinks"):
            typer.echo(
                f"Resolve media that would be relinked: {len(plan['resolve']['pending_relinks'])}"
            )
    if plan["dry_run"]:
        typer.echo(f"Dry run: {len(plan['files'])} files would be deleted")
    elif "deleted" in plan:
        typer.echo(f"Working Copy files deleted: {plan['deleted']}")
        typer.echo(f"Deletion failures: {len(plan['failures'])}")
        for path, error in plan["failures"]:
            typer.echo(f"  - {path}: {error}", err=True)


def inspect_prunable_assets(
    archive: Path,
    project: str,
    source: Path,
    adapter: ResolveAdapter,
    files_filter: Optional[list[str]] = None,
    delete: bool = False,
    dry_run: bool = False,
) -> dict:
    """List local asset files used or unused across all timelines of a Resolve Project."""
    project = safe_identity(project, "Project identity")
    if _is_within(source, archive):
        raise ValueError(
            f"Archive safety gate failed: pruning refuses folders inside Archive storage: {source}"
        )
    if not source.exists() or not source.is_dir():
        raise ValueError(f"Local asset directory not found: {source}")

    candidates = _collect_source_files(source, files_filter=files_filter)
    usage = adapter.list_project_timeline_media(project)
    used_paths = {
        Path(path).resolve(strict=False) for path in usage.get("used_paths", set())
    }
    usage_by_path = {
        Path(path).resolve(strict=False): list(names)
        for path, names in usage.get("usage_by_path", {}).items()
    }
    timelines = list(usage.get("timelines", []))

    used = []
    unused = []
    for rel, path in candidates:
        resolved = path.resolve(strict=False)
        record = {
            "path": path,
            "relative_path": rel.as_posix(),
            "byte_size": path.stat().st_size,
        }
        if resolved in used_paths:
            record["timelines"] = usage_by_path.get(resolved, [])
            used.append(record)
        else:
            unused.append(record)

    return {
        "project": project,
        "source": source,
        "archive_root": archive,
        "timelines": timelines,
        "used": used,
        "unused": unused,
        "used_bytes": sum(item["byte_size"] for item in used),
        "unused_bytes": sum(item["byte_size"] for item in unused),
        "delete": delete,
        "dry_run": dry_run,
    }


def delete_pruned_assets(plan: dict) -> dict:
    """Delete unused local asset files after Resolve usage inspection and confirmation."""
    if not plan["timelines"]:
        raise ValueError(
            f"Resolve safety gate failed: Project '{plan['project']}' has no timelines. "
            "Refusing to delete files."
        )

    deleted = 0
    reclaimed_bytes = 0
    failures = []
    for item in plan["unused"]:
        path = item["path"]
        try:
            if _is_within(path, plan["archive_root"]):
                raise ValueError(
                    f"Archive safety gate failed immediately before deletion: {path}"
                )
            byte_size = path.stat().st_size
            path.unlink()
            deleted += 1
            reclaimed_bytes += byte_size
        except (OSError, ValueError) as error:
            failures.append((path, str(error)))

    source_root = plan["source"].resolve(strict=False)
    for directory, _, _ in os.walk(plan["source"], topdown=False):
        dir_path = Path(directory)
        if dir_path.resolve(strict=False) == source_root:
            continue
        try:
            dir_path.rmdir()
        except OSError:
            pass

    return dict(
        plan,
        deleted=deleted,
        reclaimed_bytes=reclaimed_bytes,
        failures=failures,
    )


def report_assets_prune(plan: dict) -> None:
    typer.echo(f"Project: {plan['project']}")
    typer.echo(f"Local folder: {plan['source']}")
    timeline_list = ", ".join(plan["timelines"]) if plan["timelines"] else "none"
    typer.echo(f"Timelines inspected: {len(plan['timelines'])} ({timeline_list})")
    typer.echo(
        f"In use by Resolve timelines: {len(plan['used'])} file(s) "
        f"({_format_bytes(plan['used_bytes'])})"
    )
    for item in plan["used"]:
        where = ", ".join(item["timelines"])
        typer.echo(
            f"  used: {item['relative_path']} ({_format_bytes(item['byte_size'])}) [{where}]"
        )
    typer.echo(
        f"Unused by any timeline: {len(plan['unused'])} file(s) "
        f"({_format_bytes(plan['unused_bytes'])})"
    )
    for item in plan["unused"]:
        typer.echo(
            f"  unused: {item['relative_path']} ({_format_bytes(item['byte_size'])})"
        )

    if "deleted" in plan:
        typer.echo(
            f"Unused files deleted: {plan['deleted']} "
            f"({_format_bytes(plan['reclaimed_bytes'])} freed)"
        )
        typer.echo(f"Deletion failures: {len(plan['failures'])}")
        for path, error in plan["failures"]:
            typer.echo(f"  - {path}: {error}", err=True)
    elif plan["dry_run"]:
        typer.echo(
            f"Dry run: {len(plan['unused'])} unused file(s) would be deleted. "
            "No files were removed."
        )
    elif not plan["delete"]:
        if plan["unused"]:
            typer.echo(
                "Read-only listing. To remove unused files, preview with --delete --dry-run "
                "and then run with --delete --confirm."
            )
        else:
            typer.echo("Read-only listing. Every scanned file is used by a timeline.")
