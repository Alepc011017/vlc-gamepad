"""Resolución del directorio de configuración.

Debe replicar EXACTAMENTE la lógica de ``ConfigDirInit`` del plugin
(``modules/interface/vlcgamepad.c``), que es la fuente de verdad: si el
configurador y el plugin discrepan, el configurador escribiría donde el plugin
no lee.

Lógica del plugin (VLC 3.0.x, ``config_GetUserDir(VLC_CONFIG_DIR)`` +
``"/vlc-gamepad"``):

  1. Si ``VLCGAMEPAD_CONFIG_DIR`` está definido y no vacío -> se usa tal cual
     (sin añadir nada).
  2. Si no, ``config_GetUserDir(VLC_CONFIG_DIR)`` devuelve
     ``$XDG_CONFIG_HOME/vlc`` o ``~/.config/vlc`` (en Linux), y se le añade
     ``/vlc-gamepad``.

No se usa ``QStandardPaths`` a propósito: en macOS no coincide con lo que usa
VLC, y aquí replicamos la lógica de VLC tal cual.
"""

from __future__ import annotations

import os
from pathlib import Path

# Subdirectorios que el plugin/configurador usan bajo el config dir.
PROFILES_SUBDIR = "profiles"
RUNTIME_SUBDIR = "runtime"
CONFIG_JSON = "config.json"
DEFAULT_PROFILE = "default.json"
PAUSE_FILE = "pause"


def resolve_config_dir() -> Path:
    """Devuelve el directorio de configuración resuelto (NO lo crea).

    Replica ``ConfigDirInit`` del plugin.
    """
    override = os.environ.get("VLCGAMEPAD_CONFIG_DIR")
    if override:  # definido y no vacío
        return Path(override)

    xdg = os.environ.get("XDG_CONFIG_HOME")
    if not xdg:
        xdg = str(Path.home() / ".config")
    # config_GetUserDir(VLC_CONFIG_DIR) == <XDG_CONFIG_HOME>/vlc  (o ~/.config/vlc)
    vlc_config_dir = Path(xdg) / "vlc"
    return vlc_config_dir / "vlc-gamepad"


def ensure_config_dir(config_dir: Path | None = None) -> Path:
    """Resuelve y crea el config dir y sus subdirectorios (mkdir -p).

    Devuelve el directorio resuelto. Crea ``profiles/`` y ``runtime/``.
    """
    cfg = resolve_config_dir() if config_dir is None else Path(config_dir)
    (cfg / PROFILES_SUBDIR).mkdir(parents=True, exist_ok=True)
    (cfg / RUNTIME_SUBDIR).mkdir(parents=True, exist_ok=True)
    return cfg


def profile_path_for_guid(config_dir: Path, guid: str) -> Path:
    """Ruta del perfil por GUID: ``profiles/<guid>.json``."""
    return Path(config_dir) / PROFILES_SUBDIR / f"{guid}.json"


def default_profile_path(config_dir: Path) -> Path:
    return Path(config_dir) / PROFILES_SUBDIR / DEFAULT_PROFILE


def config_json_path(config_dir: Path) -> Path:
    return Path(config_dir) / CONFIG_JSON


def pause_path(config_dir: Path) -> Path:
    return Path(config_dir) / RUNTIME_SUBDIR / PAUSE_FILE