"""Tests de serialización: JSON estricto, atómico, round-trip."""

from __future__ import annotations

import json
from pathlib import Path

from vlcgamepad_configurador import model


def _sample() -> model.Profile:
    p = model.Profile(name="Xbox", guid="030003f05e0400008e02000014010000",
                      enabled=True, deadzone=0.25, deadzone_left=0.5,
                      trigger_threshold=0.5, repeat_delay_ms=300,
                      repeat_interval_ms=100)
    p.bindings = [
        model.Binding(input="a", action="play_pause"),
        model.Binding(input="a", modifier="leftshoulder", action="stop"),
        model.Binding(input="dpright", action="seek_relative", seconds=5,
                      repeat=True, repeat_delay_ms=300, repeat_interval_ms=100),
        model.Binding(input="rightshoulder", action="volume_relative", percent=-5),
    ]
    return p


def test_to_dict_shape():
    d = model.profile_to_dict(_sample())
    assert d["schema_version"] == 1
    assert d["name"] == "Xbox"
    assert d["guid"].startswith("030003f0")
    assert d["enabled"] is True
    assert d["deadzone_left"] == 0.5
    assert "deadzone_right" not in d  # 0 -> omitido
    assert len(d["bindings"]) == 4
    # el binding con modificador lleva modifier
    assert d["bindings"][1]["modifier"] == "leftshoulder"
    # seek_relative lleva params.seconds
    assert d["bindings"][2]["params"] == {"seconds": 5}
    assert d["bindings"][2]["repeat"] is True


def test_dumps_strict():
    text = model.dumps_strict(_sample())
    # newline final
    assert text.endswith("\n")
    # indentación 2 espacios
    assert '\n  "schema_version": 1' in text
    # JSON válido y sin trailing commas
    json.loads(text)
    assert ",}" not in text and ",]" not in text and ",\n}" not in text
    # UTF-8 (ensure_ascii=False)
    assert "\\u" not in text


def test_save_atomic_and_reload(tmp_path):
    p = _sample()
    path = tmp_path / "profiles" / "030003f05e0400008e02000014010000.json"
    model.save_profile(p, path)
    assert path.exists()
    # no quedan .tmp
    assert list(tmp_path.rglob("*.tmp")) == []
    # reload round-trip
    p2, issues = model.load_profile(path)
    assert not any(i.level == "error" for i in issues), issues
    assert p2.name == p.name
    assert p2.guid == p.guid
    assert p2.deadzone_left == 0.5
    assert len(p2.bindings) == 4
    assert p2.bindings[1].modifier == "leftshoulder"
    assert p2.bindings[2].seconds == 5
    assert p2.bindings[3].percent == -5


def test_save_overwrites_atomically(tmp_path):
    path = tmp_path / "default.json"
    p = _sample(); p.guid = ""
    model.save_profile(p, path)
    p.name = "Renombrado"
    model.save_profile(p, path)
    data = json.loads(path.read_text())
    assert data["name"] == "Renombrado"


def test_roundtrip_default_profile(tmp_path):
    p = model.Profile(name="default", enabled=True)
    p.bindings = [model.Binding(input="a", action="play_pause")]
    path = tmp_path / "default.json"
    model.save_profile(p, path)
    p2, issues = model.load_profile(path)
    assert not any(i.level == "error" for i in issues)
    assert p2.is_default is True
    assert len(p2.bindings) == 1