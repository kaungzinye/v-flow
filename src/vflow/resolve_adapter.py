from __future__ import annotations

import os
import sys
from collections import defaultdict
from pathlib import Path
from typing import Protocol


MACOS_RESOLVE_SCRIPT_API = (
    "/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting"
)
MACOS_RESOLVE_SCRIPT_LIB = (
    "/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents/Libraries/Fusion/fusionscript.so"
)


def _configure_resolve_environment() -> None:
    """Populate standard macOS Resolve scripting paths when env vars are missing."""
    if sys.platform == "darwin":
        if not os.environ.get("RESOLVE_SCRIPT_API"):
            os.environ["RESOLVE_SCRIPT_API"] = MACOS_RESOLVE_SCRIPT_API
        if not os.environ.get("RESOLVE_SCRIPT_LIB"):
            os.environ["RESOLVE_SCRIPT_LIB"] = MACOS_RESOLVE_SCRIPT_LIB

    api_path = os.environ.get("RESOLVE_SCRIPT_API")
    if api_path:
        modules_dir = str(Path(api_path) / "Modules")
        if modules_dir not in sys.path:
            sys.path.append(modules_dir)


class ResolveUnavailableError(RuntimeError):
    """DaVinci Resolve or its supported scripting API is unavailable."""


class ResolveAdapter(Protocol):
    def export_project_backup(
        self,
        project_name: str,
        destination: Path,
        include_stills_and_luts: bool = True,
    ) -> bool:
        """Export a portable Resolve Project Backup."""

    def validate_project_media(
        self,
        project_name: str,
        path_map: dict[Path, Path],
        allow_relink: bool = True,
    ) -> dict:
        """Confirm or relink Project media before removing a Working Copy."""

    def list_project_timeline_media(self, project_name: str) -> dict:
        """List media file paths used by any timeline in a Resolve Project."""

    def list_projects(self) -> list[str]:
        """Name every Resolve project in the current Project Library folder."""


class DaVinciResolveAdapter:
    """Use Resolve's supported project-level scripting API."""

    def __init__(self) -> None:
        _configure_resolve_environment()
        try:
            import DaVinciResolveScript as resolve_script
        except (ImportError, OSError) as error:
            api_path = os.environ.get("RESOLVE_SCRIPT_API") or "unset"
            lib_path = os.environ.get("RESOLVE_SCRIPT_LIB") or "unset"
            python_version = (
                f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
            )
            raise ResolveUnavailableError(
                f"Resolve access failed: DaVinciResolveScript is unavailable under Python {python_version} "
                f"({error}). Enable external scripting in Resolve and check RESOLVE_SCRIPT_API ({api_path}) "
                f"and RESOLVE_SCRIPT_LIB ({lib_path})."
            ) from error

        resolve = resolve_script.scriptapp("Resolve")
        if resolve is None:
            raise ResolveUnavailableError(
                "Resolve access failed: DaVinci Resolve is not running or scripting access is disabled."
            )
        project_manager = resolve.GetProjectManager()
        if project_manager is None:
            raise ResolveUnavailableError(
                "Resolve access failed: the current Project Library is unavailable."
            )
        self._project_manager = project_manager

    def _load_project(self, project_name: str, context: str):
        project = self._project_manager.GetCurrentProject()
        if project is None or project.GetName() != project_name:
            project = self._project_manager.LoadProject(project_name)
        if project is None:
            raise ValueError(
                f"{context}: Project '{project_name}' is unavailable"
            )
        return project

    def export_project_backup(
        self,
        project_name: str,
        destination: Path,
        include_stills_and_luts: bool = True,
    ) -> bool:
        destination.parent.mkdir(parents=True, exist_ok=True)
        return bool(
            self._project_manager.ExportProject(
                project_name,
                str(destination),
                include_stills_and_luts,
            )
        )

    @staticmethod
    def _media_pool_items(folder) -> list:
        items = list(folder.GetClipList() or [])
        for child in folder.GetSubFolderList() or []:
            items.extend(DaVinciResolveAdapter._media_pool_items(child))
        return items

    def validate_project_media(
        self,
        project_name: str,
        path_map: dict[Path, Path],
        allow_relink: bool = True,
    ) -> dict:
        project = self._load_project(project_name, "Resolve validation failed")

        media_pool = project.GetMediaPool()
        root = media_pool.GetRootFolder() if media_pool is not None else None
        if media_pool is None or root is None:
            raise ValueError(
                f"Resolve validation failed: Project '{project_name}' has no accessible Media Pool"
            )

        normalized_map = {
            source.resolve(strict=False): destination.resolve(strict=False)
            for source, destination in path_map.items()
        }
        archive_paths = set(normalized_map.values())
        linked_to_working = []
        matched_sources = []
        confirmed_paths = []
        for item in self._media_pool_items(root):
            properties = item.GetClipProperty() or {}
            value = properties.get("File Path") if isinstance(properties, dict) else None
            if not value:
                continue
            current = Path(value).resolve(strict=False)
            if current in normalized_map:
                linked_to_working.append((item, normalized_map[current]))
                matched_sources.append(str(current))
            elif current in archive_paths and current.is_file():
                confirmed_paths.append(str(current))
        confirmed = len(confirmed_paths)

        if linked_to_working and not allow_relink:
            return {
                "checked": confirmed + len(linked_to_working),
                "confirmed": confirmed,
                "confirmed_paths": confirmed_paths,
                "matched_sources": matched_sources,
                "relinked": 0,
                "pending_relinks": [
                    str(destination) for _, destination in linked_to_working
                ],
                "unresolved": [],
            }

        by_directory = defaultdict(list)
        for item, destination in linked_to_working:
            by_directory[destination.parent].append((item, destination))

        unresolved = []
        relinked = 0
        for directory, pairs in by_directory.items():
            if not media_pool.RelinkClips([item for item, _ in pairs], str(directory)):
                unresolved.extend(str(destination) for _, destination in pairs)
                continue
            for item, destination in pairs:
                properties = item.GetClipProperty() or {}
                value = properties.get("File Path") if isinstance(properties, dict) else None
                current = Path(value).resolve(strict=False) if value else None
                if current == destination and destination.is_file():
                    relinked += 1
                else:
                    unresolved.append(str(destination))

        return {
            "checked": confirmed + len(linked_to_working),
            "confirmed": confirmed,
            "confirmed_paths": confirmed_paths,
            "matched_sources": matched_sources,
            "relinked": relinked,
            "pending_relinks": [],
            "unresolved": unresolved,
        }

    def list_project_timeline_media(self, project_name: str) -> dict:
        project = self._load_project(project_name, "Resolve inspection failed")
        timeline_count = int(project.GetTimelineCount() or 0)
        timelines: list[str] = []
        usage_by_path: dict[Path, set[str]] = defaultdict(set)

        for idx in range(1, timeline_count + 1):
            timeline = project.GetTimelineByIndex(idx)
            if timeline is None:
                continue
            timeline_name = timeline.GetName() or f"Timeline {idx}"
            timelines.append(timeline_name)
            for track_type in ("video", "audio", "subtitle"):
                track_count = int(timeline.GetTrackCount(track_type) or 0)
                for track_idx in range(1, track_count + 1):
                    for item in timeline.GetItemListInTrack(track_type, track_idx) or []:
                        media_pool_item = item.GetMediaPoolItem()
                        if media_pool_item is None:
                            continue
                        properties = media_pool_item.GetClipProperty() or {}
                        value = (
                            properties.get("File Path")
                            if isinstance(properties, dict)
                            else None
                        )
                        if not value:
                            continue
                        resolved = Path(value).resolve(strict=False)
                        usage_by_path[resolved].add(timeline_name)

        return {
            "project": project_name,
            "timelines": timelines,
            "used_paths": set(usage_by_path.keys()),
            "usage_by_path": {
                path: sorted(names) for path, names in usage_by_path.items()
            },
        }


    def list_projects(self) -> list[str]:
        return [str(name) for name in self._project_manager.GetProjectListInCurrentFolder() or []]


def get_resolve_adapter() -> ResolveAdapter:
    return DaVinciResolveAdapter()
