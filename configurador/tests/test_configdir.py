"""Tests de resolución del config dir (debe replicar al plugin)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from vlcgamepad_configurador import configdir


def test_override_wins(monkeypatch, tmp_path):
    monkeypatch.setenv("VLCGAMEPAD_CONFIG_DIR", str(tmp_path / "custom"))
    # XDG no debe influir si hay override
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert configdir.resolve_config_dir() == tmp_path / "custom"


def test_empty_override_ignored(monkeypatch, tmp_path):
    monkeypatch.setenv("VLCGAMEPAD_CONFIG_DIR", "")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert configdir.resolve_config_dir() == tmp_path / "xdg" / "vlc" / "vlc-gamepad"


def test_xdg_home(monkeypatch, tmp_path):
    monkeypatch.delenv("VLCGAMEPAD_CONFIG_DIR", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert configdir.resolve_config_dir() == tmp_path / "xdg" / "vlc" / "vlc-gamepad"


def test_fallback_home(monkeypatch, tmp_path):
    monkeypatch.delenv("VLCGAMEPAD_CONFIG_DIR", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert configdir.resolve_config_dir() == tmp_path / ".config" / "vlc" / "vlc-gamepad"


def test_ensure_config_dir_creates(tmp_path):
    cfg = tmp_path / "cfg"
    out = configdir.ensure_config_dir(cfg)
    assert out == cfg
    assert (cfg / "profiles").is_dir()
    assert (cfg / "runtime").is_dir()


def test_paths(monkeypatch, tmp_path):
    monkeypatch.setenv("VLCGAMEPAD_CONFIG_DIR", str(tmp_path))
    cfg = configdir.resolve_config_dir()
    assert configdir.profile_path_for_guid(cfg, "abc123") == \
        tmp_path / "profiles" / "abc123.json"
    assert configdir.default_profile_path(cfg) == tmp_path / "profiles" / "default.json"
    assert configdir.config_json_path(cfg) == tmp_path / "config.json"
    assert configdir.pause_path(cfg) == tmp_path / "runtime" / "pause"


def test_matches_plugin_layout():
    """El layout debe ser <base>/vlc/vlc-gamepad con profiles/ y runtime/."""
    # Sanity de la convención documentada (no del entorno real).
    assert configdir.PROFILES_SUBDIR == "profiles"
    assert configdir.RUNTIME_SUBDIR == "runtime"
    assert configdir.DEFAULT_PROFILE == "default.json"