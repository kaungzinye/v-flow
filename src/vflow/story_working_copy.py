from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from . import config
from .checkout_service import apply_capacity_gate, copy_working_copy
from .cleanup_service import _is_within
from .shoot_manifest import (
    CHECKSUM_ALGORITHM,
    MANIFEST_NAME,
    Layout,
    checksum,
    read_manifest,
    relative_path,
)
from .stories import safe_story
from .story_archive import exports_root, is_clutter


def story_working_copy(working_root: Path, story: str, layout: Layout) -> Path:
    """A Story's exports Working Copy, at the same place under the working location as in the Archive."""
    return config.working_exports_root(working_root, layout["exports"]) / story


def archived_story(archive: Path, story: str, layout: Layout) -> tuple[Path, dict[str, dict]]:
    """The archived Story folder and its manifest entries keyed by relative path."""
    story = safe_story(story)
    story_dir = exports_root(archive, layout) / story
    if not story_dir.is_dir():
        raise ValueError(f"Story '{story}' is not in the Archive: {story_dir}")
    manifest = read_manifest(story_dir / MANIFEST_NAME) or {"files": []}
    entries = {}
    for entry in manifest.get("files", []):
        if not isinstance(entry, dict):
            raise ValueError(f"Archived Story manifest has an invalid entry: {story_dir}")
        relative = relative_path(entry.get("relative_path"))
        size = entry.get("size")
        digest = entry.get("sha256")
        if not isinstance(size, int) or isinstance(size, bool) or not isinstance(digest, str):
            raise ValueError(f"Archived Story manifest has invalid file metadata: {story_dir}")
        entries[relative.as_posix()] = {"relative": relative, "size": size, "sha256": digest}
    return story_dir, entries


def _working_root(app_config: dict, working_location: Optional[str]) -> tuple[str, Path]:
    name = config.choose_working_location(app_config, working_location)
    return name, config.get_location(app_config, name)


def checkout_story(
    app_config: dict,
    archive: Path,
    story: str,
    working_location: Optional[str],
    dry_run: bool,
) -> dict:
    """Create or repair a Story's exports Working Copy, restoring every missing file."""
    layout = config.get_layout(app_config)
    name, working_root = _working_root(app_config, working_location)
    story_dir, entries = archived_story(archive, story, layout)
    if not entries:
        raise ValueError(f"Archived Story '{story}' records no files: {story_dir}")
    destination = story_working_copy(working_root, story, layout)

    copy_entries, reused_entries, changed = [], [], []
    for key, entry in sorted(entries.items()):
        source = story_dir / entry["relative"]
        if not source.is_file() or source.stat().st_size != entry["size"]:
            raise ValueError(f"Archived Story Export is missing or has the wrong size: {source}")
        if checksum(source) != entry["sha256"]:
            raise ValueError(f"Archived Story Export failed checksum verification: {source}")
        planned = {
            "name": key,
            "source": source,
            "destination": destination / entry["relative"],
            "byte_size": entry["size"],
            "checksum": entry["sha256"],
            "algorithm": CHECKSUM_ALGORITHM,
        }
        working = planned["destination"]
        if not working.exists():
            copy_entries.append(planned)
        elif working.is_file() and checksum(working) == entry["sha256"]:
            reused_entries.append(planned)
        else:
            changed.append(key)

    plan = {
        "mode": "checkout",
        "label": "Story exports",
        "working_location": name,
        "destination": destination,
        "copy_entries": copy_entries,
        "reused_entries": reused_entries,
        "changed": changed,
        "required_bytes": sum(entry["byte_size"] for entry in copy_entries),
        "total_bytes": sum(entry["size"] for entry in entries.values()),
        "files": len(entries) - len(changed),
        "dry_run": dry_run,
    }
    apply_capacity_gate(app_config, name, working_root, plan)
    if dry_run:
        return plan
    return copy_working_copy(plan)


def _verify(item: dict) -> Optional[str]:
    """Why a Working Copy file is not safely in the Archive, or nothing when it is."""
    working, archived = item["working"], item["archive"]
    if not working.is_file():
        return "missing from the Working Copy"
    if not archived.is_file():
        return "not in the Archive"
    digest = checksum(working)
    if item.get("checksum") is not None and digest != item["checksum"]:
        return "changed since it was verified"
    if item.get("recorded") is not None and digest != item["recorded"]:
        return "differs from the archived Story manifest"
    if checksum(archived) != digest:
        return "differs from the archived copy"
    item["checksum"] = digest
    return None


def prepare_story_cleanup(
    app_config: dict,
    archive: Path,
    story: str,
    working_location: Optional[str],
    dry_run: bool = False,
) -> dict:
    """Verify every file of a Story's exports Working Copy against the Archive."""
    layout = config.get_layout(app_config)
    story = safe_story(story)
    name, working_root = _working_root(app_config, working_location)
    target = story_working_copy(working_root, story, layout)
    if _is_within(target, archive):
        raise ValueError(
            f"Archive safety gate failed: Cleanup refuses targets inside Archive storage: {target}"
        )
    if not target.is_dir():
        raise ValueError(f"Working Copy is unavailable: {target}")
    story_dir, entries = archived_story(archive, story, layout)

    files, problems = [], []
    for path in sorted(target.rglob("*")):
        relative = path.relative_to(target)
        if not path.is_file() or any(is_clutter(part) for part in relative.parts):
            continue
        recorded = entries.get(relative.as_posix())
        item = {
            "relative": relative.as_posix(),
            "working": path,
            "archive": story_dir / relative,
            "recorded": recorded["sha256"] if recorded else None,
            "checksum": None,
            "byte_size": path.stat().st_size,
        }
        problem = _verify(item)
        if problem:
            problems.append(f"  - {item['relative']}: {problem}")
        files.append(item)

    if problems:
        raise ValueError(
            f"Archive verification gate failed: {len(problems)} file(s) in {target} are not "
            "verified in the Archive:\n" + "\n".join(problems) + "\n"
            f"Archive them with 'v-flow archive --story {story}' or move them out of the "
            "Working Copy, then run Cleanup again. Test renders in Tests/ stay out of the Archive."
        )
    return {
        "heading": f"Story: {story}",
        "working_location": name,
        "archive_root": archive,
        "target": target,
        "files": files,
        "bytes": sum(item["byte_size"] for item in files),
        "skip_resolve_validation": False,
        "resolve": None,
        "dry_run": dry_run,
    }


def delete_story_working_copy(plan: dict) -> dict:
    """Delete the verified files of a Story's exports Working Copy, then its empty folders."""
    deleted = 0
    failures = []
    for item in plan["files"]:
        path = item["working"]
        try:
            if _is_within(path, plan["archive_root"]):
                raise ValueError(f"Archive safety gate failed immediately before deletion: {path}")
            problem = _verify(item)
            if problem:
                raise ValueError(f"Archive verification failed immediately before deletion: {problem}")
            path.unlink()
            deleted += 1
        except (OSError, ValueError) as error:
            failures.append((path, str(error)))

    for directory, _, names in os.walk(plan["target"], topdown=False):
        if not failures:
            for name in names:
                if is_clutter(name):
                    try:
                        (Path(directory) / name).unlink()
                    except OSError:
                        pass
        try:
            Path(directory).rmdir()
        except OSError:
            pass
    return dict(plan, deleted=deleted, failures=failures)
