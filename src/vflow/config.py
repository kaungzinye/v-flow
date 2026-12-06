from pathlib import Path
from typing import Any, Optional

import typer
import yaml

from .shoot_manifest import safe_subpath


CONFIG_PATH = Path.home() / ".vflow_config.yml"
CONFIG_VERSION = 2
DEFAULT_LAPTOP_FREE_SPACE_RESERVE_GB = 50

# Where each Archive root sits under the Archive. A 'layout' section in the config
# file overrides a key. An absent section or key keeps the default.
DEFAULT_LAYOUT = {
    "video": "1 Video",
    "photos": "2 Photos",
    "exports": "3 Exports",
    "projects": "4 Projects",
    "personal": "5 Personal",
}
# The media kind each layout key places, as the rest of v-flow names it.
LAYOUT_KEYS = {
    "video": "video",
    "photo": "photos",
    "exports": "exports",
    "projects": "projects",
    "personal": "personal",
}


def parse_config() -> tuple[Optional[dict], Optional[str]]:
    """The configuration file's contents, or the one problem that stops it from loading."""
    if not CONFIG_PATH.exists():
        return None, (
            f"Configuration file not found at: {CONFIG_PATH}. "
            "Create it with 'v-flow make-config'."
        )

    try:
        with CONFIG_PATH.open("r") as config_file:
            loaded = yaml.safe_load(config_file)
    except (OSError, yaml.YAMLError) as error:
        return None, f"Error parsing configuration file: {error}"

    if not isinstance(loaded, dict):
        return None, "Configuration file must contain a YAML dictionary."
    return loaded, None


def config_problems(app_config: dict) -> list[str]:
    """What a parsed configuration still needs before any command can run."""
    locations = app_config.get("locations")
    if not isinstance(locations, dict):
        return ["Configuration file must contain a 'locations' dictionary."]

    problems = []
    missing_roles = [role for role in ("archive", "exports") if not locations.get(role)]
    if missing_roles:
        problems.append(
            "Configuration is missing storage role(s): " + ", ".join(missing_roles)
        )

    working = locations.get("working")
    if not isinstance(working, dict) or not working:
        problems.append(
            "Configuration must contain at least one named location under 'locations.working'."
        )
    return problems


def load_config() -> dict:
    """Load role-based storage configuration."""
    loaded, problem = parse_config()
    if problem is not None:
        typer.echo(problem, err=True)
        raise typer.Exit(code=1)

    problems = config_problems(loaded)
    if problems:
        for text in problems:
            typer.echo(text, err=True)
        raise typer.Exit(code=1)

    return loaded


def resolve_location(app_config: dict, name: str) -> Optional[str]:
    """Resolve an Archive, Exports, or named Working Location path."""
    locations = app_config.get("locations", {})
    if name in ("archive", "exports") and isinstance(locations.get(name), str):
        return locations[name]

    working = locations.get("working", {})
    if isinstance(working, dict) and isinstance(working.get(name), str):
        return working[name]
    return None


def get_location(app_config: dict, name: str) -> Path:
    """Get a configured storage role and require its directory."""
    path_str = resolve_location(app_config, name)
    if not path_str:
        typer.echo(f"Location '{name}' is not defined in the configuration.", err=True)
        raise typer.Exit(code=1)

    path = Path(path_str)
    if not path.exists() or not path.is_dir():
        typer.echo(f"Location '{name}' is unavailable: {path}", err=True)
        raise typer.Exit(code=1)
    return path


def configured_layout(app_config: dict) -> dict[str, str]:
    """The layout subpath configured for each layout key, defaults filling the gaps."""
    section = app_config.get("layout") or {}
    if not isinstance(section, dict):
        typer.echo("Configuration 'layout' must be a dictionary.", err=True)
        raise typer.Exit(code=1)
    return {key: section.get(key, default) for key, default in DEFAULT_LAYOUT.items()}


def get_layout(app_config: dict) -> dict[str, tuple[str, ...]]:
    """Archive subpath segments per media kind, validated to stay inside the Archive."""
    configured = configured_layout(app_config)
    layout: dict[str, tuple[str, ...]] = {}
    for kind, key in LAYOUT_KEYS.items():
        try:
            layout[kind] = safe_subpath(configured[key], f"layout.{key}")
        except ValueError as error:
            typer.echo(str(error), err=True)
            raise typer.Exit(code=1)
    return layout


def get_setting(app_config: dict, key: str, default: Any = None) -> Any:
    """Get a setting, returning the supplied default when it is absent."""
    return app_config.get("settings", {}).get(key, default)


def save_config(app_config: dict) -> None:
    """Write configuration to its configured persistent path."""
    with CONFIG_PATH.open("w") as config_file:
        yaml.safe_dump(
            app_config,
            config_file,
            default_flow_style=False,
            sort_keys=False,
            allow_unicode=True,
        )


def location_status(path_str: str) -> str:
    """Describe whether a configured storage path is currently available."""
    path = Path(path_str)
    return "available" if path.exists() and path.is_dir() else "unavailable"


def working_exports_root(working_root: Path, exports_parts: tuple[str, ...]) -> Path:
    """Where a working location holds Story export Working Copies, mirroring the Archive."""
    return working_root.joinpath(*exports_parts)


def working_location_holding_exports(
    app_config: dict, exports_parts: tuple[str, ...]
) -> Optional[str]:
    """The named working location whose exports root is the configured exports folder."""
    exports = resolve_location(app_config, "exports")
    working = app_config.get("locations", {}).get("working", {})
    if not exports or not isinstance(working, dict):
        return None
    target = Path(exports).expanduser().resolve(strict=False)
    for name, path in working.items():
        if not isinstance(path, str):
            continue
        root = working_exports_root(Path(path).expanduser(), exports_parts)
        if root.resolve(strict=False) == target:
            return name
    return None


def choose_working_location(app_config: dict, name: Optional[str]) -> str:
    """The working location a command names, else the one holding the exports folder."""
    if name:
        return name
    holding = working_location_holding_exports(app_config, get_layout(app_config)["exports"])
    if holding is None:
        raise ValueError(
            "The configured exports folder is not the exports root of any working location. "
            "Pass --working-location <name>."
        )
    return holding
