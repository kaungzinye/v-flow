from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Optional

from .progress import Progress
from .shoot_manifest import (
    CHECKSUM_ALGORITHM,
    MANIFEST_NAME,
    Layout,
    checksum,
    place_verified,
    raw_root,
    read_manifest,
    suffixed_names,
    write_json_atomically,
)
from .stories import misc_story, safe_story


STORY_MANIFEST_VERSION = 1
# A Story's local subfolder of test renders, which stays out of the Archive.
TEST_RENDERS_FOLDER = "tests"
FFPROBE_TIMEOUT_SECONDS = 30
# The archived Story subfolder that keeps an earlier version under --on-change keep-both.
DRAFTS_FOLDER = "Drafts"
# Answers to a Story Export whose content differs from the version already archived.
ON_CHANGE_REPLACE = "replace"
ON_CHANGE_KEEP_BOTH = "keep-both"
ON_CHANGE_ANSWERS = (ON_CHANGE_REPLACE, ON_CHANGE_KEEP_BOTH)


class OnChange(str, Enum):
    replace = ON_CHANGE_REPLACE
    keep_both = ON_CHANGE_KEEP_BOTH


def is_clutter(name: str) -> bool:
    """Hidden files such as .DS_Store and macOS ._ resource forks, never archived."""
    return name.startswith(".")


def story_files(local_story: Path) -> list[Path]:
    """Every archivable file in a local Story folder, relative to it."""
    found = []
    for path in local_story.rglob("*"):
        relative = path.relative_to(local_story)
        if any(is_clutter(part) for part in relative.parts):
            continue
        if len(relative.parts) > 1 and relative.parts[0].lower() == TEST_RENDERS_FOLDER:
            continue
        if path.is_file():
            found.append(relative)
    return sorted(found, key=lambda relative: relative.as_posix())


def exports_root(archive: Path, layout: Optional[Layout] = None) -> Path:
    return raw_root(archive, "exports", layout)


def embedded_creation_time(path: Path) -> Optional[datetime]:
    """The creation_time a media file carries in its container, read with ffprobe."""
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        return None
    try:
        completed = subprocess.run(
            [
                ffprobe,
                "-v",
                "quiet",
                "-print_format",
                "json",
                "-show_entries",
                "format_tags=creation_time",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=FFPROBE_TIMEOUT_SECONDS,
        )
        stamp = json.loads(completed.stdout)["format"]["tags"]["creation_time"]
        moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return None
    return moment.astimezone() if moment.tzinfo else moment


def export_year(path: Path) -> int:
    """The year a loose export was made: its embedded creation_time, else its mtime."""
    moment = embedded_creation_time(path)
    if moment is None:
        moment = datetime.fromtimestamp(path.stat().st_mtime)
    return moment.year


def new_story_manifest(story: str) -> dict:
    return {
        "manifest_version": STORY_MANIFEST_VERSION,
        "checksum_algorithm": CHECKSUM_ALGORITHM,
        "story": story,
        "files": [],
    }


def load_story_manifest(story_dir: Path, story: str) -> dict:
    manifest = read_manifest(story_dir / MANIFEST_NAME)
    if manifest is None:
        return new_story_manifest(story)
    manifest.pop("excluded", None)
    manifest.pop("deduplicated", None)
    return manifest


def _plan_item(story: str, story_dir: Path, source: Path, relative: Path, label: str) -> dict:
    destination = story_dir / relative
    source_checksum = checksum(source)
    archived_checksum = None
    if not destination.exists():
        action = "copy"
    elif destination.is_file() and (archived_checksum := checksum(destination)) == source_checksum:
        action = "present"
    else:
        action = "changed"
    return {
        "story": story,
        "story_dir": story_dir,
        "source": source,
        "destination": destination,
        "relative_path": relative.as_posix(),
        "label": label,
        "byte_size": source.stat().st_size,
        "checksum": source_checksum,
        "archived_checksum": archived_checksum,
        "action": action,
    }


def _record(manifest: dict, item: dict, archived_at: Optional[str] = None) -> None:
    entry = {
        "name": item["destination"].name,
        "relative_path": item["relative_path"],
        "size": item["byte_size"],
        "sha256": item["checksum"],
        "archived_at": archived_at or datetime.now(timezone.utc).isoformat(),
    }
    files = [
        existing
        for existing in manifest["files"]
        if not (isinstance(existing, dict) and existing.get("relative_path") == item["relative_path"])
    ]
    files.append(entry)
    manifest["files"] = sorted(files, key=lambda existing: str(existing.get("relative_path")))


def _recorded(manifest: dict, item: dict) -> bool:
    return any(
        isinstance(entry, dict)
        and entry.get("relative_path") == item["relative_path"]
        and entry.get("sha256") == item["checksum"]
        for entry in manifest["files"]
    )


def _archive_date(item: dict, recorded: Optional[dict]) -> str:
    """The day the archived version was archived, from its manifest entry or else its file time."""
    if recorded and isinstance(recorded.get("archived_at"), str):
        try:
            return datetime.fromisoformat(recorded["archived_at"]).date().isoformat()
        except ValueError:
            pass
    return datetime.fromtimestamp(item["destination"].stat().st_mtime).date().isoformat()


def _draft_path(item: dict, recorded: Optional[dict], taken: set[str]) -> str:
    """A free Drafts/ path for the archived version, named <stem> (YYYY-MM-DD)<ext>."""
    original = Path(item["relative_path"])
    dated = f"{original.stem} ({_archive_date(item, recorded)}){original.suffix}"
    drafts = item["story_dir"] / DRAFTS_FOLDER
    for name in suffixed_names(dated):
        relative = f"{DRAFTS_FOLDER}/{name}"
        if relative in taken or (drafts / name).exists():
            continue
        taken.add(relative)
        return relative
    raise ValueError(f"No free Drafts name for {item['relative_path']}")


def _answer_changes(plan: list[dict], on_change: Optional[str]) -> None:
    """Turn each changed file into a replace or keep-both step, as --on-change answers."""
    if on_change is None:
        return
    if on_change not in ON_CHANGE_ANSWERS:
        raise ValueError(f"--on-change takes {' or '.join(ON_CHANGE_ANSWERS)}, not '{on_change}'")
    manifests: dict[Path, dict] = {}
    taken = {item["relative_path"] for item in plan}
    for item in plan:
        if item["action"] != "changed":
            continue
        item["action"] = on_change
        if on_change != ON_CHANGE_KEEP_BOTH:
            continue
        story_dir = item["story_dir"]
        if story_dir not in manifests:
            manifests[story_dir] = load_story_manifest(story_dir, item["story"])
        recorded = next(
            (
                entry
                for entry in manifests[story_dir]["files"]
                if isinstance(entry, dict) and entry.get("relative_path") == item["relative_path"]
            ),
            None,
        )
        item["draft_relative_path"] = _draft_path(item, recorded, taken)
        item["draft_archived_at"] = recorded.get("archived_at") if recorded else None


def _keep_archived_version(manifest: dict, item: dict) -> None:
    """Copy the archived version into Drafts/, verified against its own checksum."""
    draft = item["story_dir"] / item["draft_relative_path"]
    place_verified(item["destination"], draft, expected=item["archived_checksum"])
    _record(
        manifest,
        {
            "destination": draft,
            "relative_path": item["draft_relative_path"],
            "byte_size": draft.stat().st_size,
            "checksum": item["archived_checksum"],
        },
        archived_at=item["draft_archived_at"],
    )


def _execute(plan: list[dict], dry_run: bool) -> dict:
    """Copy, verify, and record an answered plan. A plan with an unanswered change changes nothing."""
    writes = ("copy", ON_CHANGE_REPLACE, ON_CHANGE_KEEP_BOTH)
    result = {
        "items": plan,
        "dry_run": dry_run,
        "conflicts": [item for item in plan if item["action"] == "changed"],
        "copied": 0,
        "replaced": 0,
        "kept_both": 0,
        "present": sum(1 for item in plan if item["action"] == "present"),
        "would_copy": sum(1 for item in plan if item["action"] == "copy"),
    }
    if dry_run or result["conflicts"]:
        return result

    manifests: dict[Path, dict] = {}
    for item in plan:
        story_dir = item["story_dir"]
        if story_dir not in manifests:
            manifests[story_dir] = load_story_manifest(story_dir, item["story"])

    copies = [item for item in plan if item["action"] in writes]
    reporter = Progress("Archiving", len(copies), sum(item["byte_size"] for item in copies))
    for item in plan:
        manifest = manifests[item["story_dir"]]
        if item["action"] in writes:
            if item["action"] == ON_CHANGE_KEEP_BOTH:
                _keep_archived_version(manifest, item)
                write_json_atomically(item["story_dir"] / MANIFEST_NAME, manifest)
            reporter.start(item["label"], item["byte_size"])
            place_verified(
                item["source"],
                item["destination"],
                expected=item["checksum"],
                on_bytes=reporter.within_file(item["byte_size"]),
            )
            reporter.settled(item["byte_size"])
            counter = {"copy": "copied", ON_CHANGE_REPLACE: "replaced"}.get(item["action"], "kept_both")
            result[counter] += 1
        elif _recorded(manifest, item):
            continue
        _record(manifest, item)
        write_json_atomically(item["story_dir"] / MANIFEST_NAME, manifest)
    return result


def _select(files: list[Path], wanted: Optional[list[str]], story: str) -> list[Path]:
    if not wanted:
        return files
    selected = []
    unmatched = []
    for name in wanted:
        matches = [
            relative for relative in files if relative.as_posix() == name or relative.name == name
        ]
        if not matches:
            unmatched.append(name)
        selected.extend(matches)
    if unmatched:
        raise ValueError(
            f"No file in Story '{story}' matches: {', '.join(unmatched)}"
        )
    return sorted(dict.fromkeys(selected), key=lambda relative: relative.as_posix())


def archive_story(
    exports: Path,
    archive: Path,
    story: str,
    files: Optional[list[str]] = None,
    dry_run: bool = False,
    layout: Optional[Layout] = None,
    on_change: Optional[str] = None,
) -> dict:
    """Copy and verify one Story's Working Copy into the Archive's exports root."""
    story = safe_story(story)
    local_story = exports / story
    if not local_story.is_dir():
        raise ValueError(f"Local Story folder not found: {local_story}")
    story_dir = exports_root(archive, layout) / story
    selected = _select(story_files(local_story), files, story)
    if not selected:
        raise ValueError(f"Local Story folder holds no files to archive: {local_story}")
    plan = [
        _plan_item(story, story_dir, local_story / relative, relative, relative.as_posix())
        for relative in selected
    ]
    _answer_changes(plan, on_change)
    return {
        **_execute(plan, dry_run),
        "title": f"Story: {story}",
        "source": local_story,
        "destination": story_dir,
    }


def archive_loose(
    exports: Path,
    archive: Path,
    dry_run: bool = False,
    layout: Optional[Layout] = None,
    on_change: Optional[str] = None,
) -> dict:
    """Copy and verify loose top-level exports into their yearly Misc Story."""
    root = exports_root(archive, layout)
    loose = sorted(
        path
        for path in exports.iterdir()
        if path.is_file() and not is_clutter(path.name)
    )
    if not loose:
        raise ValueError(f"No loose exports sit at the top of {exports}")
    plan = []
    for source in loose:
        story = misc_story(export_year(source))
        relative = Path(source.name)
        plan.append(
            _plan_item(story, root / story, source, relative, f"{story}/{source.name}")
        )
    _answer_changes(plan, on_change)
    return {
        **_execute(plan, dry_run),
        "title": "Loose exports",
        "source": exports,
        "destination": root,
    }


def report_story_archive(result: dict) -> None:
    import typer

    typer.echo(result["title"])
    typer.echo(f"Local: {result['source']}")
    typer.echo(f"Archive: {result['destination']}")
    pending = result["dry_run"] or bool(result["conflicts"])
    for item in result["items"]:
        action = item["action"]
        if action == "copy":
            typer.echo(f"  {'Would copy' if pending else 'Copied'}: {item['label']}")
        elif action == "present":
            typer.echo(f"  Already archived: {item['label']}")
        elif action == ON_CHANGE_REPLACE:
            typer.echo(f"  {'Would replace' if pending else 'Replaced'}: {item['label']}")
        elif action == ON_CHANGE_KEEP_BOTH:
            typer.echo(
                f"  {'Would keep both' if pending else 'Kept both'}: {item['label']}, "
                f"archived version in {item['draft_relative_path']}"
            )
        else:
            typer.echo(f"  Changed: {item['label']}")

    if result["dry_run"]:
        typer.echo("Dry run: no files changed")
        typer.echo(f"Would copy: {result['would_copy']}")
    elif result["conflicts"]:
        typer.echo("No files changed.")
    else:
        typer.echo(f"Copied: {result['copied']}")
        if result["replaced"] or result["kept_both"]:
            typer.echo(f"Replaced: {result['replaced']}")
            typer.echo(f"Kept both: {result['kept_both']}")
    typer.echo(f"Already archived: {result['present']}")
    typer.echo(f"Changed and unanswered: {len(result['conflicts'])}")
    typer.echo(f"Retained local files: {len(result['items'])}")
    if result["conflicts"]:
        typer.echo(
            "Archive change: each file marked Changed differs from the version already "
            "archived at the same path. Pass --on-change replace or --on-change keep-both.",
            err=True,
        )
