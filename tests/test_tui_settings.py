"""SettingsStore 单元测试。"""

from __future__ import annotations

import json

from tiny_claw.tui.settings import SettingsStore


def test_default_when_file_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "tiny_claw.tui.settings._default_state_path",
        lambda: tmp_path / "nope.json",
    )
    s = SettingsStore.load_or_default()
    assert s.workspace == "."
    assert s.provider == "mock"
    assert s.model == ""
    assert s.max_steps == 30
    assert s.stream is True
    assert s.last_prompts == []


def test_roundtrip(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    monkeypatch.setattr(
        "tiny_claw.tui.settings._default_state_path",
        lambda: state_path,
    )

    s = SettingsStore(
        workspace="D:/code",
        provider="anthropic",
        model="claude-sonnet-4-6",
        max_steps=20,
        stream=False,
        last_prompts=["hello", "world"],
    )
    s.save()

    raw = json.loads(state_path.read_text(encoding="utf-8"))
    assert raw["provider"] == "anthropic"
    assert raw["last_prompts"] == ["hello", "world"]

    loaded = SettingsStore.load_or_default()
    assert loaded.workspace == "D:/code"
    assert loaded.provider == "anthropic"
    assert loaded.max_steps == 20
    assert loaded.stream is False
    assert loaded.last_prompts == ["hello", "world"]


def test_corrupt_file_returns_default(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    state_path.write_text("{not valid json", encoding="utf-8")
    monkeypatch.setattr(
        "tiny_claw.tui.settings._default_state_path",
        lambda: state_path,
    )
    s = SettingsStore.load_or_default()
    assert s.provider == "mock"


def test_unknown_keys_are_ignored(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    state_path.write_text(
        json.dumps({"provider": "anthropic", "secret_key": "leaked"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "tiny_claw.tui.settings._default_state_path",
        lambda: state_path,
    )
    s = SettingsStore.load_or_default()
    assert s.provider == "anthropic"
    assert not hasattr(s, "secret_key")  # 不在 dataclass 字段里的会被过滤掉