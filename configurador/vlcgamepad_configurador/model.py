"""Modelo de datos, validación y serialización de perfiles.

La validación de Python es un ESPEJO de la del plugin (``ParseProfile`` en
``modules/interface/vlcgamepad.c``): mismas reglas, mismos umbrales. Si el
configurador acepta un perfil y el plugin lo rechaza (o viceversa), es un bug
(veánse ``tests/test_integration.py``).

Niveles de issue:
  - ``error``: el plugin rechazaría el perfil o ignoraría el binding. Deshabilita
    el botón Guardar en la UI.
  - ``warning``: el plugin carga el perfil pero avisa (p. ej. ``guid`` distinto
    del nombre de fichero, duplicado ``input+modifier`` donde gana el primero).
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import configdir

# --- Vocabulario canónico (idéntico al plugin) -----------------------------
VALID_INPUTS = (
    # botones SDL
    "a", "b", "x", "y", "back", "guide", "start",
    "leftstick", "rightstick", "leftshoulder", "rightshoulder",
    "dpup", "dpdown", "dpleft", "dpright",
    "misc1", "paddle1", "paddle2", "paddle3", "paddle4", "touchpad",
    # gatillos
    "lefttrigger", "righttrigger",
    # direcciones de stick
    "leftstick_left", "leftstick_right", "leftstick_up", "leftstick_down",
    "rightstick_left", "rightstick_right", "rightstick_up", "rightstick_down",
)

# Solo botones son modificadores válidos (no gatillos ni direcciones de stick).
MODIFIER_BUTTONS = (
    "a", "b", "x", "y", "back", "guide", "start",
    "leftstick", "rightstick", "leftshoulder", "rightshoulder",
    "dpup", "dpdown", "dpleft", "dpright",
    "misc1", "paddle1", "paddle2", "paddle3", "paddle4", "touchpad",
)

ACTIONS = (
    "play_pause", "stop", "next", "prev",
    "seek_relative", "volume_relative", "mute", "fullscreen",
)
REPEATABLE_ACTIONS = ("seek_relative", "volume_relative")

SCHEMA_VERSION = 1


@dataclass
class Issue:
    level: str          # "error" | "warning"
    message: str
    field: str = ""

    def __str__(self) -> str:
        loc = f" [{self.field}]" if self.field else ""
        return f"{self.level}: {self.message}{loc}"


@dataclass
class Binding:
    input: str = ""
    action: str = ""
    modifier: str = ""
    seconds: int | None = None
    percent: int | None = None
    repeat: bool | None = None          # None = heredar default
    repeat_delay_ms: int | None = None
    repeat_interval_ms: int | None = None


@dataclass
class Profile:
    name: str = ""
    guid: str = ""
    enabled: bool = True
    sdl_mapping: str = ""
    deadzone: float = 0.25
    deadzone_left: float = 0.0          # 0.0 == usar deadzone global
    deadzone_right: float = 0.0
    trigger_threshold: float = 0.5
    repeat_delay_ms: int = 400
    repeat_interval_ms: int = 150
    bindings: list[Binding] = field(default_factory=list)
    # metadatos (no serializados salvo guid)
    path: Path | None = None
    is_default: bool = False
    schema_version: int = SCHEMA_VERSION

    def effective_repeat(self, b: Binding) -> bool:
        if b.repeat is not None:
            return b.repeat
        return b.action in REPEATABLE_ACTIONS


# --- helpers de tipo (JSON estricto) --------------------------------------
def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


# --- serialización ---------------------------------------------------------
def binding_to_dict(b: Binding) -> dict:
    d: dict = {"input": b.input, "action": b.action}
    if b.modifier:
        d["modifier"] = b.modifier
    if b.action == "seek_relative" and b.seconds is not None:
        d["params"] = {"seconds": b.seconds}
    elif b.action == "volume_relative" and b.percent is not None:
        d["params"] = {"percent": b.percent}
    if b.repeat is not None:
        d["repeat"] = b.repeat
    if b.repeat_delay_ms is not None:
        d["repeat_delay_ms"] = b.repeat_delay_ms
    if b.repeat_interval_ms is not None:
        d["repeat_interval_ms"] = b.repeat_interval_ms
    return d


def profile_to_dict(p: Profile) -> dict:
    """Dict estricto, ordenado, listo para ``json.dumps``."""
    d: dict = {"schema_version": SCHEMA_VERSION}
    if p.name:
        d["name"] = p.name
    if p.guid:
        d["guid"] = p.guid
    d["enabled"] = bool(p.enabled)
    if p.sdl_mapping:
        d["sdl_mapping"] = p.sdl_mapping
    d["deadzone"] = p.deadzone
    if p.deadzone_left > 0:
        d["deadzone_left"] = p.deadzone_left
    if p.deadzone_right > 0:
        d["deadzone_right"] = p.deadzone_right
    d["trigger_threshold"] = p.trigger_threshold
    d["repeat_delay_ms"] = p.repeat_delay_ms
    d["repeat_interval_ms"] = p.repeat_interval_ms
    d["bindings"] = [binding_to_dict(b) for b in p.bindings]
    return d


def dumps_strict(p: Profile) -> str:
    """JSON estricto: UTF-8, 2 espacios de indentación, newline final."""
    return json.dumps(profile_to_dict(p), ensure_ascii=False, indent=2) + "\n"


def save_profile(p: Profile, path: Path | None = None) -> Path:
    """Escritura atómica (tmp + os.replace) de JSON estricto."""
    path = Path(path) if path else p.path
    if path is None:
        raise ValueError("save_profile: no path given")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = dumps_strict(p)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".",
                              suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    p.path = path
    return path


# --- validación -------------------------------------------------------------
def _validate_binding(raw: Any, index: int, issues: list[Issue]) -> Binding | None:
    """Valida un binding crudo; devuelve Binding o None si es un error fatal."""
    loc = f"bindings[{index}]"
    if not isinstance(raw, dict):
        issues.append(Issue("error", f"binding {index} no es un objeto", loc))
        return None

    in_val = raw.get("input")
    if not isinstance(in_val, str) or not in_val:
        issues.append(Issue("error", "binding sin campo 'input' de texto",
                            f"{loc}.input"))
        return None
    if in_val not in VALID_INPUTS:
        issues.append(Issue("error", f"input desconocido \"{in_val}\"",
                            f"{loc}.input"))
        return None

    ac_val = raw.get("action")
    if not isinstance(ac_val, str) or not ac_val:
        issues.append(Issue("error", "binding sin campo 'action' de texto",
                            f"{loc}.action"))
        return None
    if ac_val not in ACTIONS:
        issues.append(Issue("error", f"acción desconocida \"{ac_val}\"",
                            f"{loc}.action"))
        return None

    b = Binding(input=in_val, action=ac_val)

    # modifier
    mod = raw.get("modifier")
    if mod is not None:
        if not isinstance(mod, str):
            issues.append(Issue("error", "modifier no es texto",
                                f"{loc}.modifier"))
            return None
        if mod:
            if mod == in_val:
                issues.append(Issue("error",
                                    "modifier == input (no permitido)",
                                    f"{loc}.modifier"))
                return None
            if mod not in MODIFIER_BUTTONS:
                issues.append(Issue("error",
                                    f"modifier \"{mod}\" no es un botón válido",
                                    f"{loc}.modifier"))
                return None
            b.modifier = mod

    # params
    params = raw.get("params")
    if ac_val == "seek_relative":
        sec = params.get("seconds") if isinstance(params, dict) else None
        if not _is_int(sec):
            issues.append(Issue("error",
                                "seek_relative requiere 'seconds' entero",
                                f"{loc}.params.seconds"))
            return None
        if sec == 0 or abs(sec) > 600:
            issues.append(Issue("error",
                                f"seconds {sec} fuera de rango (0<|s|<=600)",
                                f"{loc}.params.seconds"))
            return None
        b.seconds = sec
    elif ac_val == "volume_relative":
        pc = params.get("percent") if isinstance(params, dict) else None
        if not _is_int(pc):
            issues.append(Issue("error",
                                "volume_relative requiere 'percent' entero",
                                f"{loc}.params.percent"))
            return None
        b.percent = pc

    # repeat
    rp = raw.get("repeat")
    if rp is not None:
        if not isinstance(rp, bool):
            issues.append(Issue("error", "repeat no es booleano",
                                f"{loc}.repeat"))
            return None
        b.repeat = rp

    for key in ("repeat_delay_ms", "repeat_interval_ms"):
        v = raw.get(key)
        if v is not None:
            if not _is_int(v) or v <= 0:
                issues.append(Issue("error", f"{key} debe ser entero > 0",
                                    f"{loc}.{key}"))
                return None
            setattr(b, key, v)

    # acción no repetible con repeat/params -> warning, se ignora
    if ac_val not in REPEATABLE_ACTIONS:
        if b.repeat:
            issues.append(Issue("warning",
                                f"repeat ignorado en acción no repetible "
                                f"\"{ac_val}\"", loc))
            b.repeat = None
        if b.repeat_delay_ms or b.repeat_interval_ms:
            issues.append(Issue("warning",
                                f"repeat_*_ms ignorados en acción no repetible",
                                loc))
            b.repeat_delay_ms = None
            b.repeat_interval_ms = None

    return b


def _validate_range(p: Profile, field_name: str, value: float,
                    issues: list[Issue]) -> None:
    if not (0.0 <= value <= 1.0):
        issues.append(Issue("error",
                            f"{field_name} {value} fuera de [0,1]", field_name))


def validate_profile(p: Profile, expect_guid: str | None = None) -> list[Issue]:
    """Valida un Profile ya construido. Devuelve lista de Issue."""
    issues: list[Issue] = []

    if p.schema_version != SCHEMA_VERSION:
        issues.append(Issue("error",
                            f"schema_version {p.schema_version} != {SCHEMA_VERSION}",
                            "schema_version"))

    # guid vs nombre de fichero (warning; manda el fichero)
    if expect_guid is not None and p.guid and p.guid.lower() != expect_guid.lower():
        issues.append(Issue(
            "warning",
            'guid "%s" difiere del nombre de fichero "%s"; manda el fichero'
            % (p.guid, expect_guid),
            "guid"))

    _validate_range(p, "deadzone", p.deadzone, issues)
    _validate_range(p, "trigger_threshold", p.trigger_threshold, issues)
    if p.deadzone_left > 0:
        _validate_range(p, "deadzone_left", p.deadzone_left, issues)
    if p.deadzone_right > 0:
        _validate_range(p, "deadzone_right", p.deadzone_right, issues)

    for key in ("repeat_delay_ms", "repeat_interval_ms"):
        v = getattr(p, key)
        if not _is_int(v) or v <= 0:
            issues.append(Issue("error", f"{key} debe ser entero > 0", key))

    # duplicados input+modifier (warning; gana el primero)
    seen: set[tuple[str, str]] = set()
    for i, b in enumerate(p.bindings):
        key = (b.input, b.modifier)
        if key in seen:
            issues.append(Issue("warning",
                                f"binding {i} duplicado input+modifier "
                                f"(\"{b.input}\",\"{b.modifier}\"); gana el primero",
                                f"bindings[{i}]"))
        seen.add(key)

    return issues


def profile_from_dict(raw: dict, path: Path | None = None,
                      is_default: bool = False) -> tuple[Profile, list[Issue]]:
    """Construye un Profile desde un dict crudo (json.load) + validación.

    ``expect_guid`` se deduce del nombre de fichero si ``path`` no es default.
    """
    issues: list[Issue] = []
    p = Profile(path=path, is_default=is_default)

    if not isinstance(raw, dict):
        issues.append(Issue("error", "el perfil no es un objeto JSON", ""))
        return p, issues

    sv = raw.get("schema_version")
    if not _is_int(sv):
        issues.append(Issue("error", "schema_version ausente o no entero; "
                                    "perfil ignorado", "schema_version"))
        return p, issues
    p.schema_version = sv
    if sv != SCHEMA_VERSION:
        issues.append(Issue("error",
                            f"schema_version {sv} != {SCHEMA_VERSION}; "
                            f"perfil ignorado", "schema_version"))

    name = raw.get("name")
    if isinstance(name, str):
        p.name = name
    guid = raw.get("guid")
    if isinstance(guid, str):
        p.guid = guid.lower()
    en = raw.get("enabled")
    if isinstance(en, bool):
        p.enabled = en
    sm = raw.get("sdl_mapping")
    if isinstance(sm, str):
        p.sdl_mapping = sm

    for fname, default in (("deadzone", 0.25), ("trigger_threshold", 0.5)):
        v = raw.get(fname)
        if _is_num(v):
            setattr(p, fname, float(v))
        elif v is not None:
            issues.append(Issue("error", f"{fname} no es numérico", fname))

    for fname in ("deadzone_left", "deadzone_right"):
        v = raw.get(fname)
        if v is None:
            continue
        if _is_num(v):
            setattr(p, fname, float(v))
        else:
            issues.append(Issue("error", f"{fname} no es numérico", fname))

    for fname in ("repeat_delay_ms", "repeat_interval_ms"):
        v = raw.get(fname)
        if v is not None:
            if _is_int(v) and v > 0:
                setattr(p, fname, v)
            else:
                issues.append(Issue("error", f"{fname} debe ser entero > 0",
                                    fname))

    raw_bindings = raw.get("bindings")
    if raw_bindings is not None:
        if not isinstance(raw_bindings, list):
            issues.append(Issue("error", "bindings no es una lista", "bindings"))
        else:
            for i, rb in enumerate(raw_bindings):
                b = _validate_binding(rb, i, issues)
                if b is not None:
                    p.bindings.append(b)

    expect_guid = None
    if path is not None and not is_default:
        expect_guid = Path(path).stem  # nombre de fichero sin .json
    issues.extend(validate_profile(p, expect_guid))
    return p, issues


def load_profile(path: Path) -> tuple[Profile, list[Issue]]:
    path = Path(path)
    is_default = path.name == configdir.DEFAULT_PROFILE
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        return Profile(path=path, is_default=is_default), \
            [Issue("error", f"no se puede leer {path}: {e}")]
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as e:
        return Profile(path=path, is_default=is_default), \
            [Issue("error", f"JSON parse error: {e}", "")]
    return profile_from_dict(raw, path, is_default)


def list_profiles(config_dir: Path) -> list[Profile]:
    """Lista default.json + perfiles por GUID (sin validar a fondo)."""
    config_dir = Path(config_dir)
    out: list[Profile] = []
    dpath = configdir.default_profile_path(config_dir)
    if dpath.exists():
        p, _ = load_profile(dpath)
        out.append(p)
    pdir = config_dir / configdir.PROFILES_SUBDIR
    if pdir.exists():
        for f in sorted(pdir.glob("*.json")):
            if f.name == configdir.DEFAULT_PROFILE:
                continue
            p, _ = load_profile(f)
            out.append(p)
    return out


# --- config.json ------------------------------------------------------------
def load_config_json(config_dir: Path) -> tuple[dict, list[Issue]]:
    path = configdir.config_json_path(config_dir)
    issues: list[Issue] = []
    if not path.exists():
        return {}, issues
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        return {}, [Issue("error", f"config.json: {e}")]
    if not isinstance(raw, dict):
        return {}, [Issue("error", "config.json no es un objeto")]
    sv = raw.get("schema_version")
    if not _is_int(sv) or sv != SCHEMA_VERSION:
        issues.append(Issue("warning",
                            "config.json schema_version ausente o != 1",
                            "schema_version"))
    return raw, issues