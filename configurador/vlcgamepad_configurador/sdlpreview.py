"""Previsualización en vivo de mandos con pysdl2.

Inicializa SDL2 (``SDL_INIT_GAMECONTROLLER``) en el PROCESO del configurador
(independiente del plugin de VLC: procesos separados, no hay captura exclusiva).
Enumera mandos conectados (nombre + GUID de ``SDL_JoystickGetGUIDString``) y
mapea botones/ejes a las etiquetas del vocabulario canónico del plugin.

No se crean ventanas SDL: el render lo hace Qt (``ui.py``) consultando
``ControllerPreview.poll()`` periódicamente.
"""

from __future__ import annotations

import ctypes
import time
from dataclasses import dataclass, field

from sdl2 import (
    SDL_Init, SDL_InitSubSystem, SDL_QuitSubSystem, SDL_Quit,
    SDL_INIT_GAMECONTROLLER, SDL_NumJoysticks, SDL_IsGameController,
    SDL_GameControllerOpen, SDL_GameControllerClose, SDL_GameControllerName,
    SDL_GameControllerGetJoystick, SDL_GameControllerGetStringForButton,
    SDL_JoystickGUID, SDL_JoystickGetGUID, SDL_JoystickGetGUIDString,
    SDL_JoystickInstanceID, SDL_PollEvent, SDL_Event,
    SDL_CONTROLLERDEVICEADDED, SDL_CONTROLLERDEVICEREMOVED,
    SDL_CONTROLLERBUTTONDOWN, SDL_CONTROLLERBUTTONUP, SDL_CONTROLLERAXISMOTION,
    SDL_CONTROLLER_AXIS_TRIGGERLEFT, SDL_CONTROLLER_AXIS_TRIGGERRIGHT,
    SDL_CONTROLLER_AXIS_LEFTX, SDL_CONTROLLER_AXIS_LEFTY,
    SDL_CONTROLLER_AXIS_RIGHTX, SDL_CONTROLLER_AXIS_RIGHTY,
)

# Deadzone por defecto solo para MOSTRAR direcciones en el preview (el real lo
# pone el perfil). 32767 == rango completo de eje SDL.
PREVIEW_AXIS_MAX = 32767

# Mapa botón SDL -> etiqueta canónica. SDL_GameControllerGetStringForButton ya
# devuelve exactamente las etiquetas del vocabulario (a, b, leftshoulder, dpup,
# ...), pero lo dejamos explícito por claridad y para filtrar inválidos.
BUTTON_INPUTS = {
    "a", "b", "x", "y", "back", "guide", "start",
    "leftstick", "rightstick", "leftshoulder", "rightshoulder",
    "dpup", "dpdown", "dpleft", "dpright",
    "misc1", "paddle1", "paddle2", "paddle3", "paddle4", "touchpad",
}

# Eje -> direcciones (nombre canónico, signo) para sticks.
STICK_DIRECTIONS = {
    SDL_CONTROLLER_AXIS_LEFTX: ("leftstick_left", "leftstick_right"),
    SDL_CONTROLLER_AXIS_LEFTY: ("leftstick_up", "leftstick_down"),
    SDL_CONTROLLER_AXIS_RIGHTX: ("rightstick_left", "rightstick_right"),
    SDL_CONTROLLER_AXIS_RIGHTY: ("rightstick_up", "rightstick_down"),
}
TRIGGER_AXIS = {
    SDL_CONTROLLER_AXIS_TRIGGERLEFT: "lefttrigger",
    SDL_CONTROLLER_AXIS_TRIGGERRIGHT: "righttrigger",
}


@dataclass
class PreviewEvent:
    t: float
    kind: str          # "button_down" | "button_up" | "axis"
    name: str          # etiqueta canónica
    value: int = 0     # valor de eje (0 para botones)


@dataclass
class ControllerPreview:
    """Gestor del ciclo de vida SDL + última entrada detectada."""
    _inited: bool = False
    _gc: object = None                 # SDL_GameController*
    _guid: str = ""
    _instance_id: int = -1
    _last_input: str | None = None
    _last_axis_dirs: set = field(default_factory=set)
    _events: list = field(default_factory=list)

    # --- ciclo de vida SDL ------------------------------------------------
    def init(self) -> bool:
        if self._inited:
            return True
        if SDL_InitSubSystem(SDL_INIT_GAMECONTROLLER) == 0:
            self._inited = True
            return True
        return False

    def quit(self) -> None:
        self.close()
        if self._inited:
            SDL_QuitSubSystem(SDL_INIT_GAMECONTROLLER)
            self._inited = False

    # --- enumeración ------------------------------------------------------
    def list_controllers(self) -> list[tuple[int, str, str]]:
        """[(device_index, name, guid)] para mandos Soportados por SDL."""
        out = []
        if not self._inited:
            return out
        n = SDL_NumJoysticks()
        for i in range(n):
            if SDL_IsGameController(i):
                name = self._name_for_index(i)
                guid = self._guid_for_index(i)
                out.append((i, name, guid))
        return out

    def _name_for_index(self, idx: int) -> str:
        # SDL_GameControllerName requiere el controlador abierto; para la lista
        # usamos el nombre por índice si está disponible, si no "?"
        try:
            from sdl2 import SDL_GameControllerNameForIndex
            nm = SDL_GameControllerNameForIndex(idx)
            return nm.decode() if nm else "?"
        except Exception:
            return "?"

    def _guid_for_index(self, idx: int) -> str:
        from sdl2 import SDL_JoystickGetDeviceGUID
        guid = SDL_JoystickGetDeviceGUID(idx)
        buf = ctypes.create_string_buffer(64)
        SDL_JoystickGetGUIDString(guid, buf, 64)
        return buf.value.decode("ascii", "replace").lower()

    # --- apertura ---------------------------------------------------------
    def open(self, idx: int) -> bool:
        self.close()
        if not self._inited:
            return False
        gc = SDL_GameControllerOpen(idx)
        if not gc:
            return False
        self._gc = gc
        joy = SDL_GameControllerGetJoystick(gc)
        self._instance_id = SDL_JoystickInstanceID(joy)
        guid = SDL_JoystickGetGUID(joy)
        buf = ctypes.create_string_buffer(64)
        SDL_JoystickGetGUIDString(guid, buf, 64)
        self._guid = buf.value.decode("ascii", "replace").lower()
        return True

    def close(self) -> None:
        if self._gc is not None:
            SDL_GameControllerClose(self._gc)
            self._gc = None
            self._instance_id = -1
            self._guid = ""
            self._last_axis_dirs = set()

    @property
    def guid(self) -> str:
        return self._guid

    @property
    def instance_id(self) -> int:
        return self._instance_id

    @property
    def last_input(self) -> str | None:
        return self._last_input

    # --- mapeo puro (testeable sin hardware) ------------------------------
    @staticmethod
    def button_to_input(button_name: str) -> str | None:
        return button_name if button_name in BUTTON_INPUTS else None

    @staticmethod
    def axis_active_directions(axis: int, value: int,
                               deadzone: float = 0.25) -> list[str]:
        """Direcciones canónicas activas para un eje/valor dado."""
        if axis in TRIGGER_AXIS:
            thr = int(deadzone * PREVIEW_AXIS_MAX)  # reutiliza deadzone como umbral preview
            return [TRIGGER_AXIS[axis]] if value >= thr else []
        if axis in STICK_DIRECTIONS:
            neg, pos = STICK_DIRECTIONS[axis]
            dz = int(deadzone * PREVIEW_AXIS_MAX)
            dirs = []
            if value <= -dz:
                dirs.append(neg)
            elif value >= dz:
                dirs.append(pos)
            return dirs
        return []

    # --- polling ----------------------------------------------------------
    def poll(self, deadzone: float = 0.25) -> list[PreviewEvent]:
        """Consume la cola de eventos SDL y devuelve PreviewEvents nuevos."""
        events: list[PreviewEvent] = []
        if self._gc is None or not self._inited:
            return events
        ev = SDL_Event()
        now = time.time()
        while SDL_PollEvent(ev):
            etype = ev.type
            if etype == SDL_CONTROLLERBUTTONDOWN:
                nm = SDL_GameControllerGetStringForButton(ev.cbutton.button)
                name = nm.decode() if nm else ""
                inp = self.button_to_input(name)
                if inp:
                    self._last_input = inp
                    events.append(PreviewEvent(now, "button_down", inp))
            elif etype == SDL_CONTROLLERBUTTONUP:
                nm = SDL_GameControllerGetStringForButton(ev.cbutton.button)
                name = nm.decode() if nm else ""
                inp = self.button_to_input(name)
                if inp:
                    events.append(PreviewEvent(now, "button_up", inp))
            elif etype == SDL_CONTROLLERAXISMOTION:
                axis = ev.caxis.axis
                value = ev.caxis.value
                dirs = self.axis_active_directions(axis, value, deadzone)
                for d in dirs:
                    if d not in self._last_axis_dirs:
                        self._last_input = d
                        events.append(PreviewEvent(now, "axis", d, value))
                # limpiar direcciones que ya no están activas
                self._last_axis_dirs = set(dirs)
                if dirs:
                    events.append(PreviewEvent(now, "axis", dirs[0], value))
        self._events.extend(events)
        if len(self._events) > 200:
            self._events = self._events[-200:]
        return events

    def recent_events(self, n: int = 20) -> list[PreviewEvent]:
        return self._events[-n:]