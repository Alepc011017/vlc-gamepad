"""Test de integración configurador (Python) <-> plugin (C).

Genera perfiles con la serialización del configurador (``model.save_profile``,
sin UI), arranca el plugin de VLC con ``VLCGAMEPAD_CONFIG_DIR=<tmpdir>`` y un
mando virtual (``scripts/virtual_gamepad.py``), y comprueba que el plugin los
carga SIN warnings de parseo. Detecta divergencias entre la validación Python
y la C.

Se salta si faltan VLC, el ``.so`` del plugin, ``/dev/uinput`` o el script del
mando virtual.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from vlcgamepad_configurador import configdir, model

REPO = Path(__file__).resolve().parents[2]
PLUGIN_SO = REPO / "build" / "libvlcgamepad_plugin.so"
VIRTUAL_PAD = REPO / "scripts" / "virtual_gamepad.py"
WAV = Path("/tmp/test90.wav")

# GUID del mando virtual Xbox 360 (SDL_JoystickGetGUIDString), usado como
# valor por defecto; el test lo descubre dinámicamente cuando puede.
FALLBACK_GUID = "030003f05e0400008e02000014010000"


def _deps_available() -> bool:
    return (shutil.which("vlc") is not None
            and PLUGIN_SO.exists()
            and VIRTUAL_PAD.exists()
            and os.access("/dev/uinput", os.W_OK))


pytestmark = pytest.mark.skipif(
    not _deps_available(),
    reason="requiere vlc, build/libvlcgamepad_plugin.so, scripts/virtual_gamepad.py y /dev/uinput")


def _ensure_wav():
    if WAV.exists():
        return
    try:
        import wave
        with wave.open(str(WAV), "w") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000)
            w.writeframes(b"\x00\x00" * (8000 * 90))
    except OSError:
        pass


def _run_vlc_with_pad(config_dir: Path, timeout: int = 20) -> str:
    """Arranca VLC dummy + plugin + mando virtual; devuelve el log."""
    _ensure_wav()
    env = dict(os.environ)
    env["VLCGAMEPAD_CONFIG_DIR"] = str(config_dir)
    env["VLC_PLUGIN_PATH"] = str(PLUGIN_SO.parent)
    log_path = config_dir / "vlc_run.log"
    with open(log_path, "w", encoding="utf-8") as log:
        vlc = subprocess.Popen(
            ["vlc", "--extraintf=vlcgamepad", "--intf", "dummy", "-vv", str(WAV)],
            stdout=log, stderr=subprocess.STDOUT, env=env)
        try:
            time.sleep(3)  # dejar que VLC cargue el plugin
            subprocess.run([ "python3", str(VIRTUAL_PAD), "buttons"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=15, env=env)
            time.sleep(1)
        finally:
            vlc.terminate()
            try:
                vlc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                vlc.kill()
    return log_path.read_text(encoding="utf-8", errors="replace")


def _discover_guid(config_dir: Path) -> str:
    """Corre una vez con config vacío y extrae el GUID del mando del log."""
    log = _run_vlc_with_pad(config_dir)
    m = re.search(r'profile lookup guid="([0-9a-f]{32})"', log)
    if m:
        return m.group(1)
    return FALLBACK_GUID


def _make_profile(n_bindings: int, name: str) -> model.Profile:
    p = model.Profile(name=name, enabled=True, deadzone=0.25,
                      trigger_threshold=0.5, deadzone_left=0.4,
                      repeat_delay_ms=300, repeat_interval_ms=100)
    p.bindings = [
        model.Binding(input="a", action="play_pause"),
        model.Binding(input="a", modifier="leftshoulder", action="stop"),
        model.Binding(input="dpright", action="seek_relative", seconds=5,
                      repeat=True, repeat_delay_ms=300, repeat_interval_ms=100),
    ][:n_bindings]
    return p


def test_configurator_profile_loaded_by_plugin(tmp_path):
    """El plugin carga un perfil serializado por el configurador sin warnings."""
    cfg = configdir.ensure_config_dir(tmp_path)
    guid = _discover_guid(cfg)

    # default.json con M bindings
    m_prof = _make_profile(2, "default-M")
    model.save_profile(m_prof, configdir.default_profile_path(cfg))

    # perfil por GUID con N bindings (precedencia sobre default)
    n_prof = _make_profile(3, "guid-N")
    n_prof.guid = guid
    guid_path = configdir.profile_path_for_guid(cfg, guid)
    model.save_profile(n_prof, guid_path)

    log = _run_vlc_with_pad(cfg)

    # Sin errores/warnings de parseo
    low = log.lower()
    assert "json parse error" not in low
    assert "profile ignored" not in low
    assert "default profile" not in low or "ignored" not in low

    # El perfil por GUID debe cargarse (precedencia) con N bindings
    assert f"loaded profile {guid_path}" in log or "loaded profile" in log
    m = re.search(r"loaded profile \S*profiles/([0-9a-f]{32})\.json \((\d+) bindings\)",
                  log)
    assert m, f"no se encontró 'loaded profile <guid>.json (N bindings)' en el log:\n{log[-1500:]}"
    assert m.group(1) == guid
    assert int(m.group(2)) == 3


def test_default_profile_fallback_loaded(tmp_path):
    """Sin perfil por GUID, el plugin carga default.json con M bindings."""
    cfg = configdir.ensure_config_dir(tmp_path)
    # Asegurarnos de que no hay perfil por GUID (solo default)
    m_prof = _make_profile(2, "default-only")
    model.save_profile(m_prof, configdir.default_profile_path(cfg))

    log = _run_vlc_with_pad(cfg)
    low = log.lower()
    assert "json parse error" not in low
    assert "profile ignored" not in low
    # carga default con 2 bindings
    assert re.search(r"loaded default profile \S+default\.json \(2 bindings\)", log), \
        f"default profile no cargado con 2 bindings:\n{log[-1500:]}"