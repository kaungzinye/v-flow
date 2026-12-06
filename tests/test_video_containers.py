import json
from pathlib import Path

import yaml
from typer.testing import CliRunner

from vflow import config as vflow_config
from vflow.main import app


runner = CliRunner()


def _configure(tmp_path: Path, monkeypatch) -> Path:
    archive = tmp_path / "archive"
    exports = tmp_path / "exports"
    laptop = tmp_path / "laptop"
    for path in (archive, exports, laptop):
        path.mkdir()
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "version": 2,
                "locations": {
                    "archive": str(archive),
                    "exports": str(exports),
                    "working": {"laptop": str(laptop)},
                },
            }
        )
    )
    monkeypatch.setattr(vflow_config, "CONFIG_PATH", config_path)
    return archive


def _write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def test_ingest_accepts_mkv_webm_and_m4v_containers(tmp_path, monkeypatch):
    archive = _configure(tmp_path, monkeypatch)
    source = tmp_path / "OBS"
    _write(source / "2026-11-24 20-57-34.mkv", b"obs-recording")
    _write(source / "browser_capture.webm", b"webm-capture")
    _write(source / "screen_demo.m4v", b"m4v-demo")

    result = runner.invoke(app, ["ingest", "-s", str(source), "-n", "ScreenCaptures"])

    assert result.exit_code == 0, result.output
    shoot = archive / "Video" / "RAW" / "ScreenCaptures"
    assert (shoot / "2026-11-24 20-57-34.mkv").read_bytes() == b"obs-recording"
    assert (shoot / "browser_capture.webm").read_bytes() == b"webm-capture"
    assert (shoot / "screen_demo.m4v").read_bytes() == b"m4v-demo"
    manifest = json.loads((shoot / ".vflow-manifest.json").read_text())
    assert sorted(entry["name"] for entry in manifest["files"]) == [
        "2026-11-24 20-57-34.mkv",
        "browser_capture.webm",
        "screen_demo.m4v",
    ]


def test_ingest_files_filter_matches_obs_timestamp_mkv_name(tmp_path, monkeypatch):
    archive = _configure(tmp_path, monkeypatch)
    source = tmp_path / "OBS"
    _write(source / "2026-11-24 20-57-34.mkv", b"target-obs")
    _write(source / "2026-11-24 21-15-00.mkv", b"other-obs")

    result = runner.invoke(
        app,
        [
            "ingest",
            "-s",
            str(source),
            "-n",
            "OBS_Select",
            "--files",
            "2026-11-24 20-57-34",
        ],
    )

    assert result.exit_code == 0, result.output
    shoot = archive / "Video" / "RAW" / "OBS_Select"
    assert (shoot / "2026-11-24 20-57-34.mkv").read_bytes() == b"target-obs"
    assert not (shoot / "2026-11-24 21-15-00.mkv").exists()


def test_backup_includes_mkv_and_webm(tmp_path, monkeypatch):
    archive = _configure(tmp_path, monkeypatch)
    source = tmp_path / "OBS"
    _write(source / "2026-11-24 20-57-34.mkv", b"obs-recording")
    _write(source / "clip.webm", b"webm-recording")

    result = runner.invoke(
        app,
        ["backup", "-s", str(source), "-d", "Video/RAW/OBSBackup"],
    )

    assert result.exit_code == 0, result.output
    dest = archive / "Video" / "RAW" / "OBSBackup"
    assert (dest / "2026-11-24 20-57-34.mkv").read_bytes() == b"obs-recording"
    assert (dest / "clip.webm").read_bytes() == b"webm-recording"
