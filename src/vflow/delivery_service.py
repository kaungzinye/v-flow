from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import typer

from .shoot_manifest import VIDEO_EXTENSIONS


def copy_metadata_folder(source_folder: Path, target_folder: Path) -> None:
    """
    Copies metadata from files in source_folder to matching files in target_folder.
    Matches by filename stem (ignoring extension).
    """
    if not target_folder.exists() or not target_folder.is_dir():
        typer.echo(f"Target folder not found: {target_folder}", err=True)
        raise typer.Exit(code=1)

    if not source_folder.exists() or not source_folder.is_dir():
        typer.echo(f"Source folder not found: {source_folder}", err=True)
        raise typer.Exit(code=1)

    video_extensions = VIDEO_EXTENSIONS
    target_files = [
        f
        for f in target_folder.iterdir()
        if f.is_file() and f.suffix.lower() in video_extensions
    ]

    if not target_files:
        typer.echo("No files found in the target directory.")
        return

    success_count = 0
    fail_count = 0

    with typer.progressbar(target_files, label="Processing files") as progress:
        for target_file in progress:
            source_files = list(source_folder.glob(f"{target_file.stem}.*"))

            if not source_files:
                typer.echo(
                    f"\nWarning: No matching source file found for '{target_file.name}'. Skipping.",
                    err=True,
                )
                fail_count += 1
                continue

            source_file = source_files[0]
            temp_output = target_file.with_name(
                f"{target_file.stem}_temp_meta{target_file.suffix}"
            )

            try:
                ffmpeg_cmd = [
                    "ffmpeg",
                    "-i",
                    str(target_file),
                    "-i",
                    str(source_file),
                    "-map",
                    "0:v",
                    "-map",
                    "0:a",
                    "-map_metadata",
                    "1",
                    "-c:v",
                    "copy",
                    "-c:a",
                    "copy",
                    str(temp_output),
                ]
                subprocess.run(
                    ffmpeg_cmd + ["-y"],
                    check=True,
                    capture_output=True,
                    text=True,
                )

                shutil.move(str(temp_output), str(target_file))
                success_count += 1

            except FileNotFoundError:
                typer.echo(
                    "\nError: ffmpeg not found. Please install it and ensure it's in your PATH.",
                    err=True,
                )
                raise typer.Exit(code=1)
            except subprocess.CalledProcessError as e:
                typer.echo(
                    f"\nError processing '{target_file.name}': {e.stderr}",
                    err=True,
                )
                fail_count += 1
                if temp_output.exists():
                    temp_output.unlink()

    typer.echo(
        f"\nMetadata copy complete. {success_count} files updated, {fail_count} files skipped."
    )
