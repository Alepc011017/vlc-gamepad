"""Tests de validación (espejo de ParseProfile del plugin)."""

from __future__ import annotations

from vlcgamepad_configurador import model


def _ok_profile():
    return {
        "schema_version": 1,
        "name": "t",
        "enabled": True,
        "deadzone": 0.25,
        "trigger_threshold": 0.5,
        "bindings": [
            {"input": "a", "action": "play_pause"},
        ],
    }


def _levels(issues):
    return [i.level for i in issues]


def test_valid_profile_no_errors():
    p, issues = model.profile_from_dict(_ok_profile())
    assert not any(i.level == "error" for i in issues), issues
    assert p.bindings[0].input == "a"


def test_schema_version_missing_or_wrong():
    raw = _ok_profile(); del raw["schema_version"]
    _, issues = model.profile_from_dict(raw)
    assert "error" in _levels(issues)

    raw = _ok_profile(); raw["schema_version"] = 2
    _, issues = model.profile_from_dict(raw)
    assert "error" in _levels(issues)


def test_unknown_input_and_action():
    raw = _ok_profile()
    raw["bindings"] = [{"input": "nope", "action": "play_pause"}]
    _, issues = model.profile_from_dict(raw)
    assert any("input desconocido" in i.message for i in issues)

    raw = _ok_profile()
    raw["bindings"] = [{"input": "a", "action": "volar"}]
    _, issues = model.profile_from_dict(raw)
    assert any("acción desconocida" in i.message for i in issues)


def test_seek_relative_seconds():
    # falta seconds
    raw = _ok_profile()
    raw["bindings"] = [{"input": "dpright", "action": "seek_relative"}]
    _, issues = model.profile_from_dict(raw)
    assert any("seconds" in i.message for i in issues)

    # float -> error (no truncar)
    raw = _ok_profile()
    raw["bindings"] = [{"input": "dpright", "action": "seek_relative",
                        "params": {"seconds": 5.5}}]
    _, issues = model.profile_from_dict(raw)
    assert any("seconds" in i.message for i in issues)

    # fuera de rango
    raw = _ok_profile()
    raw["bindings"] = [{"input": "dpright", "action": "seek_relative",
                        "params": {"seconds": 700}}]
    _, issues = model.profile_from_dict(raw)
    assert any("rango" in i.message for i in issues)

    # válido
    raw = _ok_profile()
    raw["bindings"] = [{"input": "dpright", "action": "seek_relative",
                        "params": {"seconds": -10}}]
    p, issues = model.profile_from_dict(raw)
    assert not any(i.level == "error" for i in issues)
    assert p.bindings[0].seconds == -10


def test_volume_relative_percent():
    raw = _ok_profile()
    raw["bindings"] = [{"input": "rightshoulder", "action": "volume_relative"}]
    _, issues = model.profile_from_dict(raw)
    assert any("percent" in i.message for i in issues)

    raw = _ok_profile()
    raw["bindings"] = [{"input": "rightshoulder", "action": "volume_relative",
                        "params": {"percent": -5}}]
    p, issues = model.profile_from_dict(raw)
    assert not any(i.level == "error" for i in issues)
    assert p.bindings[0].percent == -5


def test_ranges():
    raw = _ok_profile(); raw["deadzone"] = 1.5
    _, issues = model.profile_from_dict(raw)
    assert any("deadzone" in i.message for i in issues)

    raw = _ok_profile(); raw["trigger_threshold"] = -0.1
    _, issues = model.profile_from_dict(raw)
    assert any("trigger_threshold" in i.message for i in issues)

    raw = _ok_profile(); raw["repeat_delay_ms"] = 0
    _, issues = model.profile_from_dict(raw)
    assert any("repeat_delay_ms" in i.message for i in issues)


def test_modifier_rules():
    # modifier == input
    raw = _ok_profile()
    raw["bindings"] = [{"input": "a", "modifier": "a", "action": "stop"}]
    _, issues = model.profile_from_dict(raw)
    assert any("modifier == input" in i.message for i in issues)

    # modifier no botón (gatillo)
    raw = _ok_profile()
    raw["bindings"] = [{"input": "a", "modifier": "lefttrigger", "action": "stop"}]
    _, issues = model.profile_from_dict(raw)
    assert any("no es un botón" in i.message for i in issues)

    # modifier válido
    raw = _ok_profile()
    raw["bindings"] = [{"input": "a", "modifier": "leftshoulder", "action": "stop"}]
    p, issues = model.profile_from_dict(raw)
    assert not any(i.level == "error" for i in issues)
    assert p.bindings[0].modifier == "leftshoulder"


def test_duplicate_input_modifier_warning():
    raw = _ok_profile()
    raw["bindings"] = [
        {"input": "a", "action": "play_pause"},
        {"input": "a", "action": "stop"},
    ]
    _, issues = model.profile_from_dict(raw)
    assert any(i.level == "warning" and "duplicado" in i.message for i in issues)
    assert not any(i.level == "error" for i in issues)


def test_guid_mismatch_warning():
    raw = _ok_profile(); raw["guid"] = "aaaa"
    _, issues = model.profile_from_dict(raw, path="/x/profiles/bbbb.json")
    assert any(i.level == "warning" and "difiere" in i.message for i in issues)


def test_enabled_false_not_error():
    raw = _ok_profile(); raw["enabled"] = False
    p, issues = model.profile_from_dict(raw)
    assert not any(i.level == "error" for i in issues)
    assert p.enabled is False


def test_deadzone_left_right_functional():
    raw = _ok_profile()
    raw["deadzone_left"] = 0.5
    raw["deadzone_right"] = 0.1
    p, issues = model.profile_from_dict(raw)
    assert not any(i.level == "error" for i in issues)
    assert p.deadzone_left == 0.5
    assert p.deadzone_right == 0.1

    # fuera de rango -> error
    raw["deadzone_left"] = 2.0
    _, issues = model.profile_from_dict(raw)
    assert any("deadzone_left" in i.message for i in issues)


def test_non_repeatable_repeat_is_warning():
    raw = _ok_profile()
    raw["bindings"] = [{"input": "a", "action": "play_pause", "repeat": True}]
    _, issues = model.profile_from_dict(raw)
    assert any(i.level == "warning" and "repeat ignorado" in i.message
               for i in issues)