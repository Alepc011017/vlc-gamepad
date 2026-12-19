"""Pausa por latido: el configurador es el ESCRITOR de ``runtime/pause``.

Mientras el configurador está abierto, escribe ``<config_dir>/runtime/pause``
con ``{"ts": <epoch_ms>}`` de forma atómica (tmp + ``os.replace``) cada ~2 s.
Al cerrar (salida limpia) borra el fichero.

El plugin lo LEE cada ~500 ms y se considera pausado si ``now_ms - ts < 5000``.
Si el configurador muere sin borrar (p. ej. ``kill -9``), el latido caduca a los
5 s y el plugin vuelve a funcionar sin limpieza extra (cubierto en 1B).

El reloj es de PARED (``time.time()`` -> epoch ms), igual que lo que el plugin
espera (``CLOCK_REALTIME``).
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

from . import configdir


def epoch_ms() -> int:
    return int(time.time() * 1000)


def write_pause_atomic(config_dir: Path, ts: int | None = None) -> Path:
    """Escribe runtime/pause de forma atómica. Devuelve la ruta."""
    path = configdir.pause_path(config_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"ts": epoch_ms() if ts is None else ts},
                         ensure_ascii=False)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".",
                              suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(payload)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def clear_pause(config_dir: Path) -> None:
    """Borra runtime/pause si existe."""
    path = configdir.pause_path(config_dir)
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        pass


def read_pause(config_dir: Path) -> int | None:
    """Lee el ts de runtime/pause (para tests/verificación); None si no existe."""
    path = configdir.pause_path(config_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        ts = data.get("ts")
        return int(ts) if isinstance(ts, int) else None
    except (OSError, ValueError, json.JSONDecodeError, TypeError):
        return None


class PauseHeartbeat:
    """Gestor de latido accionable desde un QTimer (GUI) o a mano (tests).

    Uso típico en la UI::

        hb = PauseHeartbeat(config_dir)
        timer = QTimer(); timer.timeout.connect(hb.beat)
        timer.start(2000); hb.beat()      # primer latido inmediato
        # al cerrar: hb.beat(); timer.stop(); hb.stop()
    """

    def __init__(self, config_dir: Path, interval_ms: int = 2000):
        self.config_dir = Path(config_dir)
        self.interval_ms = interval_ms
        self._active = False

    def start(self) -> None:
        self._active = True
        self.beat()

    def stop(self) -> None:
        """Deja de latir y borra el fichero (salida limpia)."""
        self._active = False
        clear_pause(self.config_dir)

    def beat(self) -> None:
        """Un latido: escribe el fichero si está activo."""
        if self._active:
            write_pause_atomic(self.config_dir)