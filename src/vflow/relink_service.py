from __future__ import annotations

import csv
from pathlib import Path
from typing import Optional

from .resolve_adapter import ResolveAdapter


MAP_HEADER = ["old_path", "new_path"]


def read_relink_map(path: Path) -> dict[Path, Path]:
    """The old-to-new media paths a relink map CSV names, under its old_path,new_path header."""
    if not path.is_file():
        raise ValueError(f"Relink map not found: {path}")
    with path.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.reader(stream)
        header = next(reader, None)
        if [cell.strip() for cell in header or []] != MAP_HEADER:
            raise ValueError(
                f"Relink map {path} must start with the header line 'old_path,new_path'."
            )
        mapping: dict[Path, Path] = {}
        for line_number, row in enumerate(reader, start=2):
            if not any(cell.strip() for cell in row):
                continue
            if len(row) != 2 or not row[0].strip() or not row[1].strip():
                raise ValueError(
                    f"Relink map line {line_number} needs exactly one old_path and one new_path."
                )
            old = Path(row[0].strip()).expanduser().resolve(strict=False)
            new = Path(row[1].strip()).expanduser().resolve(strict=False)
            if mapping.get(old, new) != new:
                raise ValueError(
                    f"Relink map line {line_number} sends {old} to a second new_path."
                )
            mapping[old] = new
    if not mapping:
        raise ValueError(f"Relink map {path} names no paths.")
    return mapping


def relink_projects(
    adapter: ResolveAdapter,
    mapping: dict[Path, Path],
    project: Optional[str],
    dry_run: bool,
) -> dict:
    """Relink every media-pool item at an old_path to its new_path, project by project."""
    projects = [project] if project else adapter.list_projects()
    results = []
    for name in projects:
        outcome = adapter.validate_project_media(name, mapping, allow_relink=not dry_run)
        matched = set(outcome.get("matched_sources", []))
        confirmed = set(outcome.get("confirmed_paths", []))
        unmatched = [
            str(old)
            for old, new in mapping.items()
            if str(old) not in matched and str(new) not in confirmed
        ]
        results.append(
            {
                "project": name,
                "matched": len(outcome.get("matched_sources", [])),
                "correct": outcome.get("confirmed", 0),
                "unmatched": unmatched,
                "relinked": outcome.get("relinked", 0),
                "unresolved": outcome.get("unresolved", []),
            }
        )
    return {"dry_run": dry_run, "projects": results}


def report_relink(result: dict) -> None:
    import typer

    for project in result["projects"]:
        typer.echo(f"Project: {project['project']}")
        typer.echo(f"  Items matched: {project['matched']}")
        typer.echo(f"  Already correct: {project['correct']}")
        if not result["dry_run"]:
            typer.echo(f"  Relinked: {project['relinked']}")
            typer.echo(f"  Unresolved: {len(project['unresolved'])}")
            for path in project["unresolved"]:
                typer.echo(f"    - {path}")
        typer.echo(f"  Unmatched old paths: {len(project['unmatched'])}")
        for path in project["unmatched"]:
            typer.echo(f"    - {path}")
    if result["dry_run"]:
        typer.echo("Dry run: Resolve media was not changed")
