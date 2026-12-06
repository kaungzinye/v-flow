import os
import sys
import types
from pathlib import Path

import pytest

from vflow import resolve_adapter


def test_configure_resolve_environment_sets_macos_defaults_when_missing(monkeypatch):
    monkeypatch.setattr(resolve_adapter.sys, "platform", "darwin")
    monkeypatch.delenv("RESOLVE_SCRIPT_API", raising=False)
    monkeypatch.delenv("RESOLVE_SCRIPT_LIB", raising=False)
    fake_path: list[str] = []
    monkeypatch.setattr(resolve_adapter.sys, "path", fake_path)

    resolve_adapter._configure_resolve_environment()

    assert os.environ["RESOLVE_SCRIPT_API"] == resolve_adapter.MACOS_RESOLVE_SCRIPT_API
    assert os.environ["RESOLVE_SCRIPT_LIB"] == resolve_adapter.MACOS_RESOLVE_SCRIPT_LIB
    expected_modules = str(Path(resolve_adapter.MACOS_RESOLVE_SCRIPT_API) / "Modules")
    assert expected_modules in fake_path


def test_configure_resolve_environment_preserves_existing_env_vars(monkeypatch, tmp_path):
    custom_api = str(tmp_path / "CustomScripting")
    custom_lib = str(tmp_path / "custom.so")
    monkeypatch.setattr(resolve_adapter.sys, "platform", "darwin")
    monkeypatch.setenv("RESOLVE_SCRIPT_API", custom_api)
    monkeypatch.setenv("RESOLVE_SCRIPT_LIB", custom_lib)
    fake_path: list[str] = []
    monkeypatch.setattr(resolve_adapter.sys, "path", fake_path)

    resolve_adapter._configure_resolve_environment()

    assert os.environ["RESOLVE_SCRIPT_API"] == custom_api
    assert os.environ["RESOLVE_SCRIPT_LIB"] == custom_lib
    assert str(Path(custom_api) / "Modules") in fake_path


def test_adapter_reports_helpful_error_when_module_is_unavailable(monkeypatch, tmp_path):
    empty_api = tmp_path / "MissingScripting"
    monkeypatch.setattr(resolve_adapter.sys, "platform", "darwin")
    monkeypatch.setenv("RESOLVE_SCRIPT_API", str(empty_api))
    monkeypatch.setenv("RESOLVE_SCRIPT_LIB", str(tmp_path / "missing.so"))
    monkeypatch.setattr(resolve_adapter.sys, "path", [])
    monkeypatch.delitem(sys.modules, "DaVinciResolveScript", raising=False)

    with pytest.raises(resolve_adapter.ResolveUnavailableError) as exc_info:
        resolve_adapter.DaVinciResolveAdapter()

    message = str(exc_info.value)
    assert "DaVinciResolveScript is unavailable" in message
    assert "Python" in message
    assert str(empty_api) in message


def test_adapter_loads_from_configured_modules_and_lists_timeline_media(monkeypatch, tmp_path):
    class FakeMediaPoolItem:
        def __init__(self, path: str):
            self._path = path

        def GetClipProperty(self):
            return {"File Path": self._path}

    class FakeTimelineItem:
        def __init__(self, pool_item):
            self._pool_item = pool_item

        def GetMediaPoolItem(self):
            return self._pool_item

    class FakeTimeline:
        def __init__(self, name: str, tracks: dict):
            self._name = name
            self._tracks = tracks

        def GetName(self):
            return self._name

        def GetTrackCount(self, track_type: str):
            return len(self._tracks.get(track_type, []))

        def GetItemListInTrack(self, track_type: str, index: int):
            return self._tracks.get(track_type, [])[index - 1]

    class FakeProject:
        def __init__(self, name: str, timelines: list):
            self._name = name
            self._timelines = timelines

        def GetName(self):
            return self._name

        def GetTimelineCount(self):
            return len(self._timelines)

        def GetTimelineByIndex(self, idx: int):
            return self._timelines[idx - 1]

    used_video = tmp_path / "captions_r13.mov"
    used_audio = tmp_path / "cleaned_voice.wav"
    used_video.write_bytes(b"v")
    used_audio.write_bytes(b"a")

    timeline_main = FakeTimeline(
        "Main Edit",
        {
            "video": [[FakeTimelineItem(FakeMediaPoolItem(str(used_video))), FakeTimelineItem(None)]],
            "audio": [[FakeTimelineItem(FakeMediaPoolItem(str(used_audio)))]],
            "subtitle": [],
        },
    )

    class FakeProjectManager:
        def GetCurrentProject(self):
            return FakeProject("Demo Project", [timeline_main])

        def LoadProject(self, name: str):
            return None

    class FakeResolve:
        def GetProjectManager(self):
            return FakeProjectManager()

    fake_module = types.SimpleNamespace(scriptapp=lambda app: FakeResolve())
    monkeypatch.setitem(sys.modules, "DaVinciResolveScript", fake_module)
    monkeypatch.setattr(resolve_adapter, "_configure_resolve_environment", lambda: None)

    adapter = resolve_adapter.DaVinciResolveAdapter()
    usage = adapter.list_project_timeline_media("Demo Project")

    assert usage["timelines"] == ["Main Edit"]
    assert usage["used_paths"] == {
        used_video.resolve(strict=False),
        used_audio.resolve(strict=False),
    }
    assert usage["usage_by_path"][used_video.resolve(strict=False)] == ["Main Edit"]
