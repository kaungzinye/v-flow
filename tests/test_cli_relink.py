from pathlib import Path

import yaml
from typer.testing import CliRunner

from vflow import config as vflow_config
from vflow import main as vflow_main
from vflow.main import app
from vflow.resolve_adapter import ResolveUnavailableError


runner = CliRunner()


class FakeRelinkAdapter:
    """Media pools keyed by Resolve project, answering like the Resolve adapter."""

    def __init__(self, pools: dict[str, list[Path]]):
        self.pools = {name: [Path(path) for path in paths] for name, paths in pools.items()}
        self.calls = []

    def list_projects(self) -> list[str]:
        return list(self.pools)

    def validate_project_media(self, project_name, path_map, allow_relink=True):
        self.calls.append((project_name, dict(path_map), allow_relink))
        if project_name not in self.pools:
            raise ValueError(f"Resolve validation failed: Project '{project_name}' is unavailable")
        pool = self.pools[project_name]
        targets = set(path_map.values())
        matched = [path for path in pool if path in path_map]
        confirmed = [path for path in pool if path in targets and path.is_file()]
        relinked = 0
        if allow_relink:
            for index, path in enumerate(pool):
                if path in path_map:
                    pool[index] = path_map[path]
                    relinked += 1
        return {
            "checked": len(matched) + len(confirmed),
            "confirmed": len(confirmed),
            "confirmed_paths": [str(path) for path in confirmed],
            "matched_sources": [str(path) for path in matched],
            "relinked": relinked,
            "pending_relinks": [] if allow_relink else [str(path_map[p]) for p in matched],
            "unresolved": [],
        }


def _configure(tmp_path: Path, monkeypatch) -> None:
    archive = tmp_path / "archive"
    exports = tmp_path / "exports"
    working = tmp_path / "working"
    for path in (archive, exports, working):
        path.mkdir()
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "version": 2,
                "locations": {
                    "archive": str(archive),
                    "exports": str(exports),
                    "working": {"work_ssd": str(working)},
                },
            }
        )
    )
    monkeypatch.setattr(vflow_config, "CONFIG_PATH", config_path)


def _write(path: Path, content: bytes = b"media") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _map(tmp_path: Path, rows: list[tuple[Path, Path]], header: str = "old_path,new_path") -> Path:
    path = tmp_path / "relink.csv"
    lines = [header] + [f"{old},{new}" for old, new in rows]
    path.write_text("\n".join(lines) + "\n")
    return path


def _paths(tmp_path: Path):
    old_a = tmp_path / "drive" / "Video" / "RAW" / "Iceland" / "A001.mov"
    old_b = tmp_path / "drive" / "Video" / "RAW" / "Iceland" / "A002.mov"
    old_c = tmp_path / "drive" / "Video" / "RAW" / "Iceland" / "A003.mov"
    new_a = _write(tmp_path / "drive" / "1 Video" / "Iceland" / "A001.mov")
    new_b = _write(tmp_path / "drive" / "1 Video" / "Iceland" / "A002.mov")
    new_c = _write(tmp_path / "drive" / "1 Video" / "Iceland" / "A003.mov")
    return (old_a, new_a), (old_b, new_b), (old_c, new_c)


def test_relink_dry_run_reports_matched_correct_and_unmatched(tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)
    (old_a, new_a), (old_b, new_b), (old_c, new_c) = _paths(tmp_path)
    csv_path = _map(tmp_path, [(old_a, new_a), (old_b, new_b), (old_c, new_c)])
    adapter = FakeRelinkAdapter({"Iceland": [old_a, new_b]})
    monkeypatch.setattr(vflow_main, "get_resolve_adapter", lambda: adapter)

    result = runner.invoke(
        app, ["relink", "--map", str(csv_path), "--project", "Iceland", "--dry-run"]
    )

    assert result.exit_code == 0, result.output
    assert "Project: Iceland" in result.output
    assert "Items matched: 1" in result.output
    assert "Already correct: 1" in result.output
    assert "Unmatched old paths: 1" in result.output
    assert str(old_c) in result.output
    assert "Dry run: Resolve media was not changed" in result.output
    assert adapter.calls[0][2] is False
    assert adapter.pools["Iceland"] == [old_a, new_b]


def test_relink_moves_matched_items_to_their_new_paths(tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)
    (old_a, new_a), (old_b, new_b), _ = _paths(tmp_path)
    csv_path = _map(tmp_path, [(old_a, new_a), (old_b, new_b)])
    adapter = FakeRelinkAdapter({"Iceland": [old_a, old_b]})
    monkeypatch.setattr(vflow_main, "get_resolve_adapter", lambda: adapter)

    result = runner.invoke(app, ["relink", "--map", str(csv_path), "--project", "Iceland"])

    assert result.exit_code == 0, result.output
    assert "Relinked: 2" in result.output
    assert adapter.pools["Iceland"] == [new_a, new_b]
    assert adapter.calls[0][1] == {old_a: new_a, old_b: new_b}


def test_relink_all_projects_reports_each_project(tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)
    (old_a, new_a), (old_b, new_b), _ = _paths(tmp_path)
    csv_path = _map(tmp_path, [(old_a, new_a), (old_b, new_b)])
    adapter = FakeRelinkAdapter({"Iceland": [old_a], "Year End": [old_b], "Empty": []})
    monkeypatch.setattr(vflow_main, "get_resolve_adapter", lambda: adapter)

    result = runner.invoke(app, ["relink", "--map", str(csv_path), "--all-projects", "--dry-run"])

    assert result.exit_code == 0, result.output
    for name in ("Iceland", "Year End", "Empty"):
        assert f"Project: {name}" in result.output
    assert [call[0] for call in adapter.calls] == ["Iceland", "Year End", "Empty"]


def test_relink_needs_exactly_one_project_scope(tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)
    (old_a, new_a), _, _ = _paths(tmp_path)
    csv_path = _map(tmp_path, [(old_a, new_a)])

    def unexpected():
        raise AssertionError("Resolve was opened without a project scope")

    monkeypatch.setattr(vflow_main, "get_resolve_adapter", unexpected)
    neither = runner.invoke(app, ["relink", "--map", str(csv_path)])
    both = runner.invoke(
        app, ["relink", "--map", str(csv_path), "--project", "X", "--all-projects"]
    )

    assert neither.exit_code == 1
    assert both.exit_code == 1
    assert "--project" in neither.output and "--all-projects" in neither.output


def test_relink_rejects_a_map_without_the_expected_header(tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)
    (old_a, new_a), _, _ = _paths(tmp_path)
    csv_path = _map(tmp_path, [(old_a, new_a)], header="from,to")
    monkeypatch.setattr(vflow_main, "get_resolve_adapter", lambda: FakeRelinkAdapter({}))

    result = runner.invoke(app, ["relink", "--map", str(csv_path), "--project", "Iceland"])

    assert result.exit_code == 1
    assert "old_path,new_path" in result.output


def test_relink_reads_quoted_paths_with_commas(tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)
    old = tmp_path / "drive" / "Video, old" / "A001.mov"
    new = _write(tmp_path / "drive" / "1 Video" / "Trip, 2026" / "A001.mov")
    csv_path = tmp_path / "relink.csv"
    csv_path.write_text(f'old_path,new_path\n"{old}","{new}"\n')
    adapter = FakeRelinkAdapter({"Iceland": [old]})
    monkeypatch.setattr(vflow_main, "get_resolve_adapter", lambda: adapter)

    result = runner.invoke(app, ["relink", "--map", str(csv_path), "--project", "Iceland"])

    assert result.exit_code == 0, result.output
    assert adapter.pools["Iceland"] == [new]


def test_relink_stops_when_resolve_is_unavailable(tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)
    (old_a, new_a), _, _ = _paths(tmp_path)
    csv_path = _map(tmp_path, [(old_a, new_a)])

    def unavailable():
        raise ResolveUnavailableError("Resolve access failed: unavailable in test")

    monkeypatch.setattr(vflow_main, "get_resolve_adapter", unavailable)
    result = runner.invoke(app, ["relink", "--map", str(csv_path), "--project", "Iceland"])

    assert result.exit_code == 1
    assert "Resolve access failed" in result.output
