import json
from pathlib import Path

import yaml
from typer.testing import CliRunner

from vflow import config as vflow_config
from vflow import main as vflow_main
from vflow.main import app
from vflow.resolve_adapter import ResolveUnavailableError


runner = CliRunner()


class FakeAssetsResolveAdapter:
    def __init__(
        self,
        *,
        timelines: list[str] | None = None,
        used_paths: set[Path] | None = None,
        usage_by_path: dict[Path, list[str]] | None = None,
        relink_succeeds: bool = True,
        backup_content: bytes = b"portable-project-backup",
    ):
        self.timelines = ["Main Edit"] if timelines is None else list(timelines)
        self.used_paths = set(used_paths or ())
        self.usage_by_path = dict(usage_by_path or {})
        self.relink_succeeds = relink_succeeds
        self.backup_content = backup_content
        self.validate_calls: list[tuple[str, dict[Path, Path], bool]] = []
        self.export_calls: list[tuple[str, Path, bool]] = []

    def export_project_backup(
        self,
        project_name: str,
        destination: Path,
        include_stills_and_luts: bool = True,
    ) -> bool:
        self.export_calls.append((project_name, destination, include_stills_and_luts))
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(self.backup_content)
        return True

    def validate_project_media(
        self,
        project_name: str,
        path_map: dict[Path, Path],
        allow_relink: bool = True,
    ) -> dict:
        self.validate_calls.append((project_name, path_map, allow_relink))
        if not self.relink_succeeds:
            return {
                "checked": len(path_map),
                "confirmed": 0,
                "relinked": 0,
                "pending_relinks": [],
                "unresolved": [str(dest) for dest in path_map.values()],
            }
        if not allow_relink:
            return {
                "checked": len(path_map),
                "confirmed": 0,
                "relinked": 0,
                "pending_relinks": [str(dest) for dest in path_map.values()],
                "unresolved": [],
            }
        return {
            "checked": len(path_map),
            "confirmed": 0,
            "relinked": len(path_map),
            "pending_relinks": [],
            "unresolved": [],
        }

    def list_project_timeline_media(self, project_name: str) -> dict:
        resolved_used = {p.resolve(strict=False) for p in self.used_paths}
        by_path = {}
        for path in resolved_used:
            by_path[path] = self.usage_by_path.get(path, list(self.timelines))
        return {
            "project": project_name,
            "timelines": list(self.timelines),
            "used_paths": resolved_used,
            "usage_by_path": by_path,
        }


def _configure(
    tmp_path: Path, monkeypatch, layout: dict | None = None, reserve_gb: int = 0
) -> dict[str, Path]:
    archive = tmp_path / "archive"
    exports = tmp_path / "exports"
    laptop = tmp_path / "laptop"
    work_ssd = tmp_path / "work_ssd"
    for path in (archive, exports, laptop, work_ssd):
        path.mkdir()
    settings: dict = {
        "version": 2,
        "locations": {
            "archive": str(archive),
            "exports": str(exports),
            "working": {"laptop": str(laptop), "work_ssd": str(work_ssd)},
        },
        "settings": {"laptop_free_space_reserve_gb": reserve_gb},
    }
    if layout is not None:
        settings["layout"] = layout
    config_path = tmp_path / "config.yml"
    config_path.write_text(yaml.safe_dump(settings))
    monkeypatch.setattr(vflow_config, "CONFIG_PATH", config_path)
    return {
        "archive": archive,
        "exports": exports,
        "laptop": laptop,
        "work_ssd": work_ssd,
        "config": config_path,
    }


def _write(path: Path, content: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _manifest(project_dir: Path) -> dict:
    return json.loads((project_dir / ".vflow-manifest.json").read_text())


def test_layout_projects_set_and_locations(tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)

    before = runner.invoke(app, ["locations"])
    assert before.exit_code == 0, before.output
    assert "projects: 4 Projects" in before.output

    updated = runner.invoke(app, ["set", "layout.projects", "Media/Projects"])
    assert updated.exit_code == 0, updated.output
    assert "Set layout.projects = Media/Projects" in updated.output

    after = runner.invoke(app, ["locations"])
    assert after.exit_code == 0, after.output
    assert "projects: Media/Projects" in after.output

    unsafe = runner.invoke(app, ["set", "layout.projects", "../escape"])
    assert unsafe.exit_code == 1
    assert "layout.projects must stay inside the Archive" in unsafe.output


def test_assets_reject_a_story_name_outside_the_format(tmp_path, monkeypatch):
    paths = _configure(tmp_path, monkeypatch)
    source = _write(tmp_path / "local" / "clean.wav", b"clean")

    for name in ("Enso Launch", "Library"):
        result = runner.invoke(
            app,
            ["assets", "add", "--story", name, "-s", str(source), "-t", "kept"],
        )
        assert result.exit_code == 1, name
        assert "YYYY-MM_Name" in result.output
    assert not (paths["archive"] / "4 Projects").exists()


def test_assets_add_kept_dry_run_and_archive_with_role_subfolders(tmp_path, monkeypatch):
    paths = _configure(tmp_path, monkeypatch)
    source = tmp_path / "local_assets"
    cleaned = _write(source / "voice_dehummed.wav", b"clean-audio-data")
    nested = _write(source / "nested" / "censored_cut.mov", b"blurred-video")
    _write(source / ".DS_Store", b"ignored")

    dry = runner.invoke(
        app,
        [
            "assets",
            "add",
            "--story",
            "2026-03_Enso Launch",
            "--source",
            str(source),
            "--role",
            "cleaned",
            "--tier",
            "kept",
            "--dry-run",
        ],
    )
    assert dry.exit_code == 0, dry.output
    assert "Dry run complete" in dry.output
    assert "cleaned/voice_dehummed.wav" in dry.output
    assert not (paths["archive"] / "4 Projects").exists()

    run = runner.invoke(
        app,
        [
            "assets",
            "add",
            "--story",
            "2026-03_Enso Launch",
            "--source",
            str(source),
            "--role",
            "cleaned",
            "--tier",
            "kept",
        ],
    )
    assert run.exit_code == 0, run.output
    assert "2 copied" in run.output
    assert cleaned.read_bytes() == b"clean-audio-data"
    assert nested.read_bytes() == b"blurred-video"

    project_dir = paths["archive"] / "4 Projects" / "2026-03_Enso Launch" / "Assets"
    assert (project_dir / "cleaned" / "voice_dehummed.wav").read_bytes() == b"clean-audio-data"
    assert (project_dir / "cleaned" / "nested" / "censored_cut.mov").read_bytes() == b"blurred-video"

    manifest = _manifest(project_dir)
    assert manifest["story"] == "2026-03_Enso Launch"
    assert manifest["checksum_algorithm"] == "sha256"
    by_rel = {entry["relative_path"]: entry for entry in manifest["files"]}
    assert sorted(by_rel) == [
        "cleaned/nested/censored_cut.mov",
        "cleaned/voice_dehummed.wav",
    ]
    entry = by_rel["cleaned/voice_dehummed.wav"]
    assert entry["tier"] == "kept"
    assert entry["archived"] is True
    assert entry["role"] == "cleaned"
    assert entry["byte_size"] == len(b"clean-audio-data")
    assert len(entry["checksum"]) == 64
    assert entry["source_path"] == str(cleaned.resolve())
    assert entry["added_at"]

    # Re-running on identical content reuses already-verified archive files.
    repeat = runner.invoke(
        app,
        [
            "assets",
            "add",
            "--story",
            "2026-03_Enso Launch",
            "-s",
            str(source),
            "-r",
            "cleaned",
            "-t",
            "kept",
        ],
    )
    assert repeat.exit_code == 0, repeat.output
    assert "0 copied, 2 already verified" in repeat.output

    # Mutating source and adding to same path stops on conflict without overwriting Archive.
    cleaned.write_bytes(b"different-audio")
    conflict = runner.invoke(
        app,
        [
            "assets",
            "add",
            "--story",
            "2026-03_Enso Launch",
            "-s",
            str(source),
            "-r",
            "cleaned",
            "-t",
            "kept",
        ],
    )
    assert conflict.exit_code == 1
    assert "Project Asset conflict" in conflict.output
    assert (project_dir / "cleaned" / "voice_dehummed.wav").read_bytes() == b"clean-audio-data"


def test_assets_add_rebuildable_records_recipe_and_supports_force_archive(
    tmp_path, monkeypatch
):
    paths = _configure(tmp_path, monkeypatch)
    captions = _write(tmp_path / "remotion" / "captions_r13.mov", b"captions-render")
    cta = _write(tmp_path / "remotion" / "cta.mov", b"cta-render")

    # Missing recipe stops and names --recipe.
    missing_recipe = runner.invoke(
        app,
        [
            "assets",
            "add",
            "--story",
            "2026-03_Enso Launch",
            "-s",
            str(captions),
            "-r",
            "renders",
            "-t",
            "rebuildable",
        ],
    )
    assert missing_recipe.exit_code == 1
    assert "--recipe" in missing_recipe.output

    # Passing --recipe without --tier stops and names --tier rebuildable.
    missing_tier = runner.invoke(
        app,
        [
            "assets",
            "add",
            "--story",
            "2026-03_Enso Launch",
            "-s",
            str(captions),
            "-r",
            "renders",
            "--recipe",
            "npx remotion render Captions",
        ],
    )
    assert missing_tier.exit_code == 1
    assert "--tier rebuildable" in missing_tier.output

    # Record rebuildable without copying.
    recorded = runner.invoke(
        app,
        [
            "assets",
            "add",
            "--story",
            "2026-03_Enso Launch",
            "-s",
            str(captions),
            "-r",
            "renders",
            "-t",
            "rebuildable",
            "--recipe",
            "npx remotion render Captions",
            "--tool",
            "remotion",
            "--composition",
            "Captions",
            "--repo",
            "/Users/dev/video-editing",
            "--commit",
            "abc1234",
            "--script",
            "remotion/src/Captions.tsx",
            "--input",
            "remotion/src/captions.json",
        ],
    )
    assert recorded.exit_code == 0, recorded.output
    assert "1 recorded (not copied)" in recorded.output

    project_dir = paths["archive"] / "4 Projects" / "2026-03_Enso Launch" / "Assets"
    assert not (project_dir / "renders" / "captions_r13.mov").exists()
    entry = _manifest(project_dir)["files"][0]
    assert entry["tier"] == "rebuildable"
    assert entry["archived"] is False
    assert entry["recipe"] == {
        "how": "npx remotion render Captions",
        "tool": "remotion",
        "composition": "Captions",
        "repo": "/Users/dev/video-editing",
        "commit": "abc1234",
        "script": "remotion/src/Captions.tsx",
        "inputs": ["remotion/src/captions.json"],
    }

    # Force-archiving a rebuildable file copies and verifies it AND records the recipe.
    forced = runner.invoke(
        app,
        [
            "assets",
            "add",
            "--story",
            "2026-03_Enso Launch",
            "-s",
            str(cta),
            "-r",
            "renders",
            "-t",
            "rebuildable",
            "--recipe",
            "npx remotion render CTA",
            "--tool",
            "remotion",
            "--composition",
            "CTA",
            "--archive",
        ],
    )
    assert forced.exit_code == 0, forced.output
    assert (project_dir / "renders" / "cta.mov").read_bytes() == b"cta-render"
    by_rel = {item["relative_path"]: item for item in _manifest(project_dir)["files"]}
    assert by_rel["renders/cta.mov"]["tier"] == "rebuildable"
    assert by_rel["renders/cta.mov"]["archived"] is True
    assert by_rel["renders/cta.mov"]["recipe"]["composition"] == "CTA"


def test_assets_list_filters_and_verifies_checksums(tmp_path, monkeypatch):
    paths = _configure(tmp_path, monkeypatch)
    cleaned = _write(tmp_path / "src" / "clean.wav", b"audio")
    captions = _write(tmp_path / "src" / "captions.mov", b"overlay")

    assert (
        runner.invoke(
            app,
            ["assets", "add", "--story", "2026-01_Demo", "-s", str(cleaned), "-r", "cleaned", "-t", "kept"],
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(
            app,
            [
                "assets",
                "add",
                "--story",
                "2026-01_Demo",
                "-s",
                str(captions),
                "-r",
                "renders",
                "-t",
                "rebuildable",
                "--recipe",
                "render captions",
            ],
        ).exit_code
        == 0
    )

    listed = runner.invoke(app, ["assets", "list", "--story", "2026-01_Demo", "--verify"])
    assert listed.exit_code == 0, listed.output
    assert "2 total (1 kept, 1 rebuildable, 1 archived, 1 recipe-only" in listed.output
    assert "cleaned/clean.wav" in listed.output
    assert "renders/captions.mov" in listed.output
    assert "recipe: render captions" in listed.output
    assert "Archive checksums verified: 1" in listed.output

    only_renders = runner.invoke(app, ["assets", "list", "--story", "2026-01_Demo", "--role", "renders"])
    assert only_renders.exit_code == 0, only_renders.output
    assert "renders/captions.mov" in only_renders.output
    assert "cleaned/clean.wav" not in only_renders.output

    # Corrupting an archived asset causes --verify to fail.
    (paths["archive"] / "4 Projects" / "2026-01_Demo" / "Assets" / "cleaned" / "clean.wav").write_bytes(
        b"corrupt"
    )
    failed = runner.invoke(app, ["assets", "list", "--story", "2026-01_Demo", "--verify"])
    assert failed.exit_code == 1
    assert "size mismatch" in failed.output or "checksum mismatch" in failed.output


def test_assets_checkout_and_cleanup_safety_gates(tmp_path, monkeypatch):
    paths = _configure(tmp_path, monkeypatch)
    cleaned = _write(tmp_path / "src" / "voice.wav", b"cleaned-voice")
    captions = _write(tmp_path / "src" / "captions.mov", b"rebuildable-captions")

    assert (
        runner.invoke(
            app,
            ["assets", "add", "--story", "2026-02_Film", "-s", str(cleaned), "-r", "cleaned", "-t", "kept"],
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(
            app,
            [
                "assets",
                "add",
                "--story",
                "2026-02_Film",
                "-s",
                str(captions),
                "-r",
                "renders",
                "-t",
                "rebuildable",
                "--recipe",
                "npx remotion render Captions",
            ],
        ).exit_code
        == 0
    )

    # Dry-run checkout creates nothing.
    dry_co = runner.invoke(
        app, ["assets", "checkout", "--story", "2026-02_Film", "-l", "work_ssd", "--dry-run"]
    )
    assert dry_co.exit_code == 0, dry_co.output
    assert "1 files would be copied" in dry_co.output
    assert "Recipe-only rebuildable assets not copied: 1" in dry_co.output
    working_dir = paths["work_ssd"] / "4 Projects" / "2026-02_Film" / "Assets"
    assert not working_dir.exists()

    # Real checkout copies archived asset preserving role subfolder.
    co = runner.invoke(app, ["assets", "checkout", "--story", "2026-02_Film", "-l", "work_ssd"])
    assert co.exit_code == 0, co.output
    assert (working_dir / "cleaned" / "voice.wav").read_bytes() == b"cleaned-voice"
    assert not (working_dir / "renders" / "captions.mov").exists()

    # Place an untracked local file in the Working Copy to verify cleanup leaves it untouched.
    untracked = _write(working_dir / "renders" / "local_scratch.mov", b"scratch")

    # Cleanup dry-run calls Resolve with allow_relink=False and deletes nothing.
    adapter = FakeAssetsResolveAdapter()
    monkeypatch.setattr(vflow_main, "get_resolve_adapter", lambda: adapter)
    dry_clean = runner.invoke(
        app, ["assets", "cleanup", "--story", "2026-02_Film", "-l", "work_ssd", "--dry-run"]
    )
    assert dry_clean.exit_code == 0, dry_clean.output
    assert adapter.validate_calls[-1][2] is False
    assert (working_dir / "cleaned" / "voice.wav").is_file()

    # Cleanup without --confirm stops in non-TTY mode and names --confirm.
    no_confirm = runner.invoke(
        app, ["assets", "cleanup", "--story", "2026-02_Film", "-l", "work_ssd"]
    )
    assert no_confirm.exit_code == 1
    assert "--confirm" in no_confirm.output
    assert (working_dir / "cleaned" / "voice.wav").is_file()

    # Cleanup fails if Resolve reports unresolved media.
    bad_adapter = FakeAssetsResolveAdapter(relink_succeeds=False)
    monkeypatch.setattr(vflow_main, "get_resolve_adapter", lambda: bad_adapter)
    blocked = runner.invoke(
        app, ["assets", "cleanup", "--story", "2026-02_Film", "-l", "work_ssd", "--confirm"]
    )
    assert blocked.exit_code == 1
    assert "Resolve validation gate failed" in blocked.output
    assert (working_dir / "cleaned" / "voice.wav").is_file()

    # Cleanup with --confirm and passing Resolve relinks and deletes only verified files.
    good_adapter = FakeAssetsResolveAdapter()
    monkeypatch.setattr(vflow_main, "get_resolve_adapter", lambda: good_adapter)
    cleaned_up = runner.invoke(
        app, ["assets", "cleanup", "--story", "2026-02_Film", "-l", "work_ssd", "--confirm"]
    )
    assert cleaned_up.exit_code == 0, cleaned_up.output
    assert good_adapter.validate_calls[-1][2] is True
    assert not (working_dir / "cleaned" / "voice.wav").exists()
    assert untracked.read_bytes() == b"scratch"
    assert (
        paths["archive"] / "4 Projects" / "2026-02_Film" / "Assets" / "cleaned" / "voice.wav"
    ).read_bytes() == b"cleaned-voice"


def test_assets_prune_lists_and_deletes_only_unused_local_files(tmp_path, monkeypatch):
    paths = _configure(tmp_path, monkeypatch)
    local_dir = tmp_path / "Project Files" / "enso-launch"
    r4 = _write(local_dir / "remotion" / "captions_r4.mov", b"old-r4")
    r9 = _write(local_dir / "remotion" / "captions_r9.mov", b"old-r9")
    r13 = _write(local_dir / "remotion" / "captions_r13.mov", b"active-r13")

    adapter = FakeAssetsResolveAdapter(
        timelines=["Main Cut"],
        used_paths={r13},
    )
    monkeypatch.setattr(vflow_main, "get_resolve_adapter", lambda: adapter)

    # Default run is read-only listing.
    listed = runner.invoke(
        app, ["assets", "prune", "-p", "Enso Launch", "-s", str(local_dir)]
    )
    assert listed.exit_code == 0, listed.output
    assert "In use by Resolve timelines: 1 file(s)" in listed.output
    assert "Unused by any timeline: 2 file(s)" in listed.output
    assert "captions_r13.mov" in listed.output
    assert "captions_r4.mov" in listed.output
    assert "captions_r9.mov" in listed.output
    assert r4.is_file() and r9.is_file() and r13.is_file()

    # --confirm without --delete fails safely.
    bad_confirm = runner.invoke(
        app, ["assets", "prune", "-p", "Enso Launch", "-s", str(local_dir), "--confirm"]
    )
    assert bad_confirm.exit_code == 1
    assert "--delete" in bad_confirm.output
    assert r4.is_file() and r9.is_file()

    # --delete --dry-run previews without deleting.
    dry_del = runner.invoke(
        app,
        [
            "assets",
            "prune",
            "-p",
            "Enso Launch",
            "-s",
            str(local_dir),
            "--delete",
            "--dry-run",
        ],
    )
    assert dry_del.exit_code == 0, dry_del.output
    assert "2 unused file(s) would be deleted" in dry_del.output
    assert r4.is_file() and r9.is_file()

    # --delete without --confirm stops in non-TTY and names --confirm.
    unconfirmed = runner.invoke(
        app,
        ["assets", "prune", "-p", "Enso Launch", "-s", str(local_dir), "--delete"],
    )
    assert unconfirmed.exit_code == 1
    assert "--confirm" in unconfirmed.output
    assert r4.is_file() and r9.is_file()

    # --delete --confirm refuses when Resolve project has zero timelines.
    empty_adapter = FakeAssetsResolveAdapter(timelines=[], used_paths=set())
    monkeypatch.setattr(vflow_main, "get_resolve_adapter", lambda: empty_adapter)
    empty_project = runner.invoke(
        app,
        [
            "assets",
            "prune",
            "-p",
            "Enso Launch",
            "-s",
            str(local_dir),
            "--delete",
            "--confirm",
        ],
    )
    assert empty_project.exit_code == 1
    assert "has no timelines" in empty_project.output
    assert r4.is_file() and r9.is_file()

    # --delete --confirm deletes only unused files and leaves active file intact.
    monkeypatch.setattr(vflow_main, "get_resolve_adapter", lambda: adapter)
    pruned = runner.invoke(
        app,
        [
            "assets",
            "prune",
            "-p",
            "Enso Launch",
            "-s",
            str(local_dir),
            "--delete",
            "--confirm",
        ],
    )
    assert pruned.exit_code == 0, pruned.output
    assert "Unused files deleted: 2" in pruned.output
    assert not r4.exists()
    assert not r9.exists()
    assert r13.read_bytes() == b"active-r13"

    # Pruning refuses any folder inside the Archive.
    archive_dir = paths["archive"] / "4 Projects" / "2026-03_Enso Launch" / "Assets"
    archive_dir.mkdir(parents=True)
    refused = runner.invoke(
        app, ["assets", "prune", "-p", "Enso Launch", "-s", str(archive_dir)]
    )
    assert refused.exit_code == 1
    assert "Archive safety gate failed" in refused.output


def test_finish_reports_archived_recorded_and_untracked_project_assets(
    tmp_path, monkeypatch
):
    paths = _configure(tmp_path, monkeypatch)
    project = "2026-03_Enso Launch"

    # Archived Story export.
    _write(paths["exports"] / project / "final.mov", b"final-video")
    _write(
        paths["archive"] / "3 Exports" / project / "final.mov",
        b"final-video",
    )

    # Ingest one Camera Original Shoot so finish recognizes it as a Shoot clip.
    card = tmp_path / "CARD"
    _write(card / "C0001.MP4", b"camera-original")
    assert runner.invoke(app, ["ingest", "-s", str(card), "-n", "ShootA"]).exit_code == 0
    camera_clip = paths["archive"] / "1 Video" / "ShootA" / "C0001.MP4"

    # Add one kept asset and one rebuildable asset, plus leave one untracked local asset.
    cleaned_src = _write(tmp_path / "local" / "cleaned.wav", b"cleaned-audio")
    captions_src = _write(tmp_path / "local" / "captions_r13.mov", b"captions-overlay")
    untracked_src = _write(tmp_path / "local" / "forgot_me.mov", b"stray-render")

    assert (
        runner.invoke(
            app,
            ["assets", "add", "--story", project, "-s", str(cleaned_src), "-r", "cleaned", "-t", "kept"],
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(
            app,
            [
                "assets",
                "add",
                "--story",
                project,
                "-s",
                str(captions_src),
                "-r",
                "renders",
                "-t",
                "rebuildable",
                "--recipe",
                "npx remotion render Captions",
            ],
        ).exit_code
        == 0
    )

    archived_cleaned = paths["archive"] / "4 Projects" / project / "Assets" / "cleaned" / "cleaned.wav"

    # Dry-run finish reports manifest without calling Resolve.
    def unexpected_adapter():
        raise AssertionError("dry run called Resolve")

    monkeypatch.setattr(vflow_main, "get_resolve_adapter", unexpected_adapter)
    dry_finish = runner.invoke(app, ["finish", "--story", project, "--dry-run"])
    assert dry_finish.exit_code == 0, dry_finish.output
    assert "Project Assets manifest: 2 total (1 kept, 1 rebuildable" in dry_finish.output

    # Real finish inspects Resolve timelines and classifies archived, recorded, and untracked.
    adapter = FakeAssetsResolveAdapter(
        timelines=["Main Edit"],
        used_paths={camera_clip, archived_cleaned, captions_src, untracked_src},
    )
    monkeypatch.setattr(vflow_main, "get_resolve_adapter", lambda: adapter)
    result = runner.invoke(app, ["finish", "--story", project])

    assert result.exit_code == 0, result.output
    assert "Project Assets used and archived: 1" in result.output
    assert "Project Assets used and recorded (rebuildable): 1" in result.output
    assert "Project Assets used but untracked: 1" in result.output
    assert str(untracked_src.resolve()) in result.output
    assert "C0001.MP4" not in result.output


def test_assets_custom_layout_direct_access_and_skip_resolve_cleanup(tmp_path, monkeypatch):
    paths = _configure(
        tmp_path,
        monkeypatch,
        layout={"projects": "Media/Projects"},
        reserve_gb=10**6,
    )
    source = tmp_path / "conforms"
    _write(source / "clip_30fps.mov", b"conformed-clip")
    _write(source / "ignored_other.mov", b"other-clip")

    added = runner.invoke(
        app,
        [
            "assets",
            "add",
            "--story",
            "2026-04_CustomProj",
            "-s",
            str(source),
            "-r",
            "conforms",
            "-t",
            "kept",
            "--files",
            "clip_30fps",
        ],
    )
    assert added.exit_code == 0, added.output
    archived = paths["archive"] / "Media" / "Projects" / "2026-04_CustomProj" / "Assets" / "conforms" / "clip_30fps.mov"
    assert archived.read_bytes() == b"conformed-clip"
    assert not (archived.parent / "ignored_other.mov").exists()

    # Direct archive access reports the custom layout path and creates no Working Copy.
    direct = runner.invoke(
        app, ["assets", "checkout", "--story", "2026-04_CustomProj", "--direct-archive-access"]
    )
    assert direct.exit_code == 0, direct.output
    assert "Direct Archive Access" in direct.output
    assert str(paths["archive"] / "Media" / "Projects" / "2026-04_CustomProj" / "Assets") in direct.output

    # Laptop checkout respects free-space reserve gate.
    laptop_blocked = runner.invoke(
        app, ["assets", "checkout", "--story", "2026-04_CustomProj", "-l", "laptop"]
    )
    assert laptop_blocked.exit_code == 1
    assert "Laptop capacity gate failed" in laptop_blocked.output

    # SSD checkout uses custom layout subpath and --skip-resolve-validation bypasses Resolve only.
    ssd_co = runner.invoke(
        app, ["assets", "checkout", "--story", "2026-04_CustomProj", "-l", "work_ssd"]
    )
    assert ssd_co.exit_code == 0, ssd_co.output
    working_file = paths["work_ssd"] / "Media" / "Projects" / "2026-04_CustomProj" / "Assets" / "conforms" / "clip_30fps.mov"
    assert working_file.read_bytes() == b"conformed-clip"

    def unavailable():
        raise ResolveUnavailableError("Resolve unavailable in test")

    monkeypatch.setattr(vflow_main, "get_resolve_adapter", unavailable)
    blocked = runner.invoke(
        app, ["assets", "cleanup", "--story", "2026-04_CustomProj", "-l", "work_ssd", "--confirm"]
    )
    assert blocked.exit_code == 1
    assert "Resolve unavailable" in blocked.output

    skipped = runner.invoke(
        app,
        [
            "assets",
            "cleanup",
            "--story",
            "2026-04_CustomProj",
            "-l",
            "work_ssd",
            "--skip-resolve-validation",
            "--confirm",
        ],
    )
    assert skipped.exit_code == 0, skipped.output
    assert not working_file.exists()
    assert archived.read_bytes() == b"conformed-clip"
