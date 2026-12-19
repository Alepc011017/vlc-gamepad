# Decisiones de diseño (resumen Q1–Q45)

Este documento registra las decisiones cerradas durante la fase de diseño
(grilling) para `vlc-gamepad`. Es la fuente de verdad del diseño; el código de
la Fase 0 implementa solo una parte mínima. Las decisiones marcadas como
"diferidas" no se implementan todavía.

## Producto y alcance

- Plugin nativo de VLC para controlar reproducción con un mando. Uso personal.
- Licencia GPL-2.0-or-later.
- VLC objetivo: 3.0.x (headers 3.0.23 vía pkg-config). Guards de versión para
  portar a 4.0 más adelante.
- Linux primero; Windows después; macOS/Flatpak en fases posteriores.
- Un solo mando activo; sin selector manual.

## Nombres

- Módulo: `vlcgamepad`; archivo `libvlcgamepad_plugin.so`; capacidad
  `"interface"`, prioridad 0.
- Proyecto y config: `vlc-gamepad`; configurador: `vlc-gamepad-config`.
- Extensión Flatpak: `org.videolan.VLC.Plugin.vlcgamepad`.

## Integración y stack

- Módulo `interface` cargado con `--extraintf=vlcgamepad`, convive con Qt.
- Plugin en C11; build Meson+Ninja; SDL2 (dinámico en desarrollo, estático
  para distribución).
- Configurador en Python + PySide6 + pysdl2, UI en español.
- Distribución: VLC de sistema para desarrollar; extensión Flatpak en fase 2;
  smoke test del mismo `.so` en apt y Flatpak.

## SDL2 y mando

- Hilo dedicado: `SDL_Init(SDL_INIT_GAMECONTROLLER)` → carga DB → bucle de
  eventos → `SDL_Quit` al cierre. Sin ventanas SDL; no hace falta el hint de
  background events (solo aplica si hay ventanas SDL).
- Hotplug: cola FIFO de `{instance_id, guid, SDL_GameController*}`. `ADDED` da
  device index → abrir → `SDL_JoystickInstanceID` → encolar al final.
  `REMOVED` da instance ID → buscar, cerrar, desencolar. El activo es el
  primero de la cola; al reconectar entra al final; sin recuperación de
  prioridad. (Fase 0: solo se rastrea el primer mando, sin cola.)
- DB de mandos: array C incrustado generado en build (con longitud explícita)
  desde `gamecontrollerdb.txt`; se carga con
  `SDL_GameControllerAddMappingsFromRW(SDL_RWFromConstMem(...))` después de
  `SDL_Init`. Prioridad: built-in < incrustada < DB usuario
  (`config.json:user_db_path`) < `sdl_mapping` del perfil.

## Capa de acciones (Fase 1)

- Capa fina propia (no `key-action`), patrón copiado de `hotkeys.c`.
- 8 acciones v1: `play_pause`, `stop`, `next`, `prev`,
  `seek_relative {seconds}`, `volume_relative {percent}`, `mute`,
  `fullscreen`.
- `seek_relative`: `var_SetInteger(input, "time-offset", seconds *
  CLOCK_FREQ)` (µs); VLC acota a `[0, length]`; log debug si no hay input o
  `can-seek`.
- `volume_relative`: `playlist_VolumeGet/Set`, `percent` en puntos porcentuales
  sobre 0.0–1.0, `clamp(current + percent/100.0, 0.0, 1.0)`; `percent` entero
  con signo.
- `fullscreen`: toggle vout si existe, si no playlist; warning si no tiene
  efecto.
- Sin OSD propio en v1; hook preparado para añadirlo después.

## Vocabulario de entradas

- Botones SDL: `a`, `b`, `x`, `y`, `back`, `guide`, `start`, `leftstick`,
  `rightstick`, `leftshoulder`, `rightshoulder`, `dpup`, `dpdown`, `dpleft`,
  `dpright`, `misc1`, `paddle1`–`paddle4`, `touchpad`.
- Gatillos: `lefttrigger`, `righttrigger` (eje con umbral).
- Direcciones de stick: `leftstick_left`, `leftstick_right`, `leftstick_up`,
  `leftstick_down`, e idéntico `rightstick_*`.

## Mapeo y modificadores

- Binding: `input` → `action` + `params` + `repeat` opcional + `modifier`
  opcional.
- `repeat` omitido → `true` solo para `seek_relative` y `volume_relative`;
  `false` en el resto.
- Modificador: mientras el botón X esté mantenido, los bindings con
  `modifier: X` tienen prioridad sobre el mismo `input` sin modificador. El
  modificador no se consume y conserva su propio binding. Si cambias el
  modificador mantenido, se reinicia el temporizador de repeat.
- Desempate: si varios modificadores mantenidos matchean el mismo `input`,
  gana el primero en el array; warning al cargar si hay duplicados
  `input+modifier`.
- Prohibido `modifier == input` (warning y binding ignorado). Modificador debe
  ser botón válido.

## Configuración

- Base: `config_GetUserDir(VLC_CONFIG_DIR)` + `"/vlc-gamepad"`; override
  `VLCGAMEPAD_CONFIG_DIR` si no vacío. Se crea el directorio recursivamente;
  si falla, warning y defaults en memoria. Log info con la ruta resuelta.
- Archivos: `config.json` (global, con `schema_version` y `user_db_path`),
  `profiles/default.json`, `profiles/<GUID>.json`, `runtime/pause`.
- Recarga en caliente; archivo corrupto → se mantiene la última config válida.
- Pause: `runtime/pause` con `{"ts": <epoch_ms>}`, escritura atómica
  (`tmp`+`rename`), plugin lo lee como máx. cada ~500 ms; ignora entradas si
  `now - ts < 5000`; si caduca o no existe, no pausado.
- Perfiles: `schema_version` (ausente/mayor → warning y perfil ignorado; menor
  → intento de carga), `enabled` (ausente = `true`), `name`, `guid`
  (informativo; el nombre del archivo manda; 32 hex minúsculas, mayúsculas se
  normalizan con warning; formato inválido → perfil ignorado), `sdl_mapping`
  (vacío = sin override), `deadzone`, `deadzone_left`/`deadzone_right`
  (parseados y validados, ignorados en v1 con log debug),
  `trigger_threshold`, `repeat_delay_ms`, `repeat_interval_ms`, `bindings`.
- Validación: `input`/acción desconocidos → warning y binding ignorado (no
  aborta el perfil); `seek_relative` exige `seconds` entero
  `0 < |seconds| <= 600` (float → warning, no trunca); `volume_relative` exige
  `percent` entero con signo; rangos `deadzone*`/`trigger_threshold` en
  `[0.0, 1.0]`; `repeat_*_ms` enteros > 0; tipos incorrectos → warning y
  campo/binding ignorado.

## Parser JSON

- Vendorizar `modules/misc/webservices/json.{c,h}` de VLC 3.0.x
  (BSD-2-Clause) a `third_party/json/`, con LICENSE y mención en NOTICE.
- Quitar `config.h`/macros VLC; standalone (solo libc); compilar con
  `-Wall -Wextra` limpio.
- API: `json_parse`, `json_value_free`, acceso por `type`/`u.object`/`u.array`/
  `u.integer`/`u.dbl`/`u.string`/`u.boolean`. JSON estricto (sin comentarios ni
  trailing commas).

## Fases

- **Fase 0 (validación)**: módulo mínimo + SDL2 + DB incrustada (array de
  prueba) + abrir mando + loguear `SDL_CONTROLLERBUTTONDOWN`; build con SDL2
  dinámico de apt; checks de humo.
- **Fase 1 (MVP)**: capa de acciones con las 8, mapeo por archivo, recarga en
  caliente, configurador Python+Qt, pausa por latido.
- **Fase 2 (distribución)**: VLC de sistema + extensión Flatpak
  `org.videolan.VLC.Plugin.vlcgamepad`; smoke test apt/Flatpak; verificar
  `VLCGAMEPAD_CONFIG_DIR` desde el `.sh` del extension point; macOS universal y
  Windows estático según cada plataforma.
- **Fase 3 (UX)**: combos avanzados, `deadzone_left/right` reales, Steam
  Virtual Gamepad, OSD si se echa en falta feedback.
- **Fase 4 (VLC 4)**: port de la capa de acciones a `vlc_player`.

## Diferido (no en v1)

- OSD propio, acciones v2 (`subtitle_toggle`, `audio_track_next`, `rate_*`,
  `quit`), `deadzone_left/right` funcionales, selector manual de mando, volumen
  >100 %, soporte macOS/Windows como build primario.

## Bugs conocidos

- ~~**Nombre de la opción `enabled`**~~ — **CORREGIDO en Fase 1A**. El
  descriptor ahora usa `add_bool("vlcgamepad-enabled", ...)` y `Open()` lee
  `var_InheritBool(obj, "vlcgamepad-enabled")`. Verificado: con
  `vlcgamepad-enabled=0` en el `vlcrc` (vía `XDG_CONFIG_HOME`) la interfaz
  reporta `initialization failed` y no arranca el hilo; con `=1` sí arranca.
  Nota: VLC **no** expone las opciones de módulo por línea de comandos
  (`--vlcgamepad-enabled=0` devuelve `unknown option`); se configuran por
  archivo de configuración o por la GUI de Preferencias.

## Fase 1A — decisiones de implementación

Decisiones tomadas al implementar la config dir, la carga de perfiles, la cola
FIFO y la capa de acciones (tajada 1A). NO incluidas en 1A: `modifier`,
`repeat`, recarga en caliente, pausa por latido, configurador, OSD,
`deadzone_left/right` funcionales.

- **Opción `enabled`**: renombrada a `vlcgamepad-enabled` (prefijo del módulo,
  convención VLC). Etiqueta visible sin cambios ("Gamepad control for VLC").
- **Directorio de config**: `config_GetUserDir(VLC_CONFIG_DIR)` +
  `"/vlc-gamepad"`; override `VLCGAMEPAD_CONFIG_DIR` (si está definido y no
  vacío, se usa tal cual). Se crea recursivamente (`mkdir -p`); si falla,
  `msg_Warn` y se sigue con defaults en memoria. Ruta logueada con `msg_Info`.
  En Linux resulta en `~/.config/vlc/vlc-gamepad`.
- **`config.json`** (opcional): `schema_version` (int, ==1 si no defaults) y
  `user_db_path` (string; relativo se resuelve contra el config dir, absoluto
  tal cual). La DB de usuario se carga con
  `SDL_GameControllerAddMappingsFromRW` **después** de la incrustada y
  **antes** de cualquier `sdl_mapping` de perfil.
- **GUID de perfil**: se usa el devuelto por `SDL_JoystickGetGUIDString` en
  `CONTROLLERDEVICEADDED`, normalizado a minúsculas (warning si traía
  mayúsculas). **Ojo**: puede diferir del GUID del string de mapeo de
  `gamecontrollerdb` (p. ej. el mando virtual Xbox 360 da
  `030003f05e0400008e02000014010000`, no `03000000...`); el nombre de fichero
  de perfil usa el GUID de SDL, no el del mapeo.
- **Selección de perfil**: `profiles/<GUID>.json` → si no existe o es
  inválido/deshabilitado, `profiles/default.json` → si no, defaults en memoria
  (sin bindings) con `msg_Info`. Un perfil corrupto genera warning y fallback,
  nunca aborta.
- **Validación de perfil** (todo con warning, nunca aborta): `schema_version`
  ausente/>1 → perfil ignorado; `guid` del JSON ≠ nombre de fichero → warning,
  manda el fichero; `enabled:false` → `msg_Info` "profile disabled"; `input` o
  `action` desconocidos → binding ignorado; `seek_relative` exige `seconds`
  entero con `0<|s|<=600` (float → warning, binding ignorado, no trunca);
  `volume_relative` exige `percent` entero con signo; `deadzone`/
  `trigger_threshold` en `[0,1]`; `repeat_*_ms` enteros >0 (parseados, sin
  usar en 1A); `deadzone_left/right` parseados/validados pero ignorados (log
  debug una vez); tipos incorrectos → campo/binding ignorado.
- **`sdl_mapping` de perfil**: se aplica con `SDL_GameControllerAddMapping`
  **antes** de `SDL_GameControllerOpen`, tras la DB de usuario.
- **Cola FIFO de mandos**: lista enlazada de `{instance_id, guid,
  GameController*, profile}`. `ADDED` (`which`=device index) → GUID → perfil →
  `sdl_mapping` → abrir → instance id → encolar al final. `REMOVED`
  (`which`=instance id) → buscar, cerrar, desencolar. El **activo es la
  cabecera**; si se retira el activo y queda sucesor, este pasa a activo, se
  reinicia la detección de flancos y se recarga su perfil. Sin selector
  manual. El despacho compara `cbutton.which`/`caxis.which` contra el instance
  id del activo.
- **Obtención de `playlist_t` e `input_thread_t`**: `pl` se guarda en `sys` en
  `Open` vía `pl_Get(intf)` (estable durante la vida del módulo). El input se
  obtiene por acción con `playlist_CurrentInput(pl)` (devuelve referencia
  retenida; se libera con `vlc_object_release`). El vout con `input_GetVout`
  (también liberar). No se asume que existan.
- **Fórmula de volumen**: `cur = clamp(playlist_VolumeGet(pl), 0, 1)`;
  `v = clamp(cur + percent/100.0, 0, 1)`; `playlist_VolumeSet(pl, v)`.
- **Seek**: `var_SetInteger(input, "time-offset", seconds * CLOCK_FREQ)`
  (`CLOCK_FREQ`=1000000, µs). Si no hay input o `!can-seek`, `msg_Dbg` y no-op.
- **Mute**: `playlist_MuteToggle(pl)` (inline de VLC, equivalente al patrón
  get/bail-if-<0/set de `hotkeys.c`).
- **Fullscreen**: si hay vout, `var_ToggleBool(vout, "fullscreen")`; si no,
  `var_ToggleBool(pl, "fullscreen")`; si no hay medio, `msg_Warn` "no effect".
- **`BUTTONUP`**: no hace nada en 1A (sin repeat).
- **Disparo de entradas** (single-shot por cruce de flanco, sin repeat):
  - Botones: nombre SDL (`SDL_GameControllerGetStringForButton`) = nombre de
    entrada; se busca binding y se ejecuta.
  - Gatillos (`lefttrigger`/`righttrigger`): umbral
    `trigger_threshold*32767`; flanco ascendente (<umbral → ≥umbral) dispara;
    descendente no.
  - Direcciones de stick (`leftstick_*`/`rightstick_*`): deadzone global del
    perfil (`deadzone*32767`); por eje y dirección, flanco de entrada en la
    zona dispara una vez; no repite mientras se mantiene.
- **Acción ejecutada**: siempre `msg_Info(obj, "vlcgamepad: action %s ...")`
  con parámetros, para verificación en log.
- **Build**: `meson.build` añade `third_party/json/json.c` a las fuentes del
  plugin y `third_party/json` a los include dirs (justificado: el plugin ahora
  parsea perfiles con el parser vendorizado). Sin dependencias nuevas.
- **Entorno**: se comentò una línea espuria `control=vlcgamepad` en el
  `vlcrc` del usuario (causaba que VLC cargara el módulo dos veces, al
  combinarse `--extraintf` + `control`). Backup en `vlcrc.bak-fase1a`.
- **Log de depuración**: `LoadProfileForGuid` emite un `msg_Dbg` con el GUID y
  la ruta intentada (útil para diagnosticar el GUID real de SDL).

## Fase 1B — decisiones de implementación

Sobre la base de 1A. NO incluido en 1B (deferido a 1C): configurador
Python+Qt, OSD, `deadzone_left/right` funcionales, acciones v2.

- **`enabled=0` (decisión option b)**: `Open` devuelve `VLC_SUCCESS` **sin
  crear hilo** y loguea `msg_Info "vlcgamepad: disabled by config, inert"`.
  `p_sys` queda NULL; `Close` lo maneja. Evita el alarmante
  `interface "vlcgamepad,none" initialization failed` de 1A (que usaba
  `VLC_EGENERIC`).
- **Modificador (Q42)**:
  - Estado: `sys->modifier_held[SDL_CONTROLLER_BUTTON_MAX]`, bits por botón del
    controlador **activo**. Se marcan en `BUTTONDOWN` y se limpian en
    `BUTTONUP`.
  - Resolución (`ResolveBinding`): para un input `I`, gana el **primer** binding
    con `input==I` cuyo `modifier` esté mantenido; si ninguno, el primer binding
    sin `modifier`; si no, no-op + `msg_Dbg`.
  - Validación al cargar: `modifier==input` → warning y binding ignorado;
    `modifier` que no sea botón válido (no gatillo ni dirección de stick) →
    warning y binding ignorado; duplicado `input+modifier` → warning y gana el
    primero (se ignora la copia).
  - El botón modificador **conserva su propio binding** y no se consume.
- **Repeat (Q41)**:
  - Default: si el binding no trae `repeat`, es `true` solo para
    `seek_relative` y `volume_relative`; `false` en el resto. Un `repeat`
    explícito pisa el default.
  - `repeat_delay_ms`/`repeat_interval_ms` por binding pisan los del perfil.
  - En acciones **no** repetibles, `repeat` se fuerza a `false` y si venía
    `repeat:true` o `repeat_*_ms` → warning e ignorados.
  - Semántica: botón → en `DOWN` ejecuta y programa repeat; en `UP` cesa.
    Gatillo/dirección de stick → en flanco ascendente ejecuta y programa; al
    volver al reposo cesa. Un solo timer por input (`sys->repeat[MAX_REPEAT]`,
    clave = nombre de input).
  - **Reset al cambiar el binding efectivo** (por modificador):
    `OnModifierChanged` re-resuelve cada slot activo; si cambió acción/params,
    actualiza y **reinicia el timer** (`next_fire = now + delay`), como un DOWN
    nuevo.
  - Base temporal: `clock_gettime(CLOCK_MONOTONIC)` en ms (`NowMs()`). El
    bucle SDL tiene ~10 ms de granularidad (`SDL_Delay(10)`); `RepeatProcess`
    se invoca cada iteración.
- **Recarga en caliente (~1 s polling)**:
  - `UpdateReload` se invoca cada ~1000 ms desde el bucle. Compara firma
    (`stat`: exists + mtime + size) de `config.json`, `profiles/<GUID activo>.json`
    y `profiles/default.json`.
  - `config.json` cambia → recarga `user_db_path` (`LoadUserDb`) y reaplica el
    `sdl_mapping` del activo.
  - Perfil cambia → reparsea GUID primero, luego default. **Si el nuevo falla
    parseo/validación → mantiene el anterior (last-known-good)** con warning;
    nunca rompe el estado. Si el archivo desaparece → fallback a default; si no
    hay ninguno → defaults en memoria con warning. Log `msg_Info "profile
    reloaded <path>"` en éxito.
  - Sin `inotify`: polling en el mismo hilo del plugin.
- **Pausa por latido (`runtime/pause`)**:
  - `UpdatePause` cada ~500 ms lee `<config_dir>/runtime/pause` (JSON
    `{"ts": <epoch_ms>}`, reloj de pared `CLOCK_REALTIME`).
  - Pausado si `now_ms - ts < 5000`. Si el archivo no existe, o `now-ts >=
    5000`, o el JSON no parsea → **no pausado**. Si `now < ts` (reloj hacia
    atrás) → no pausado + `msg_Dbg` una vez.
  - La pausa afecta al **despacho de acciones** (`TriggerInput` y
    `RepeatProcess` no ejecutan); los handlers de hotplug (ADDED/REMOVED)
    **siguen activos** y el bucle SDL no se detiene.
  - Log `msg_Dbg` una vez por transición (`paused (inputs ignored)` /
    `resumed`) y `paused; ignoring input "<x>"` por entrada ignorada.
  - El configurador (1C) escribirá con tmp+rename cada 2 s y borrará al salir;
    si muere, caduca a los 5 s.
- **`virtual_gamepad.py` modo `axes`** (única extensión autorizada del script):
  crea el device con **absinfo explícito** (formato evdev 1.9.3
  `(value, min, max, fuzz, flat, resolution)`): gatillos `ABS_Z/ABS_RZ` 0..32767,
  sticks `ABS_X/Y/RX/RY` -32768..32767, dpad hats -1..1. Recorre gatillos
  (0→30000→0) y sticks (0→+25000→-25000→0) con pausas ~0.3 s. Reintenta la
  creación hasta que `ui.device` aparezca (race de `_find_device`).
  - **Hallazgo corregido**: con absinfo correcto, el **gatillo SÍ** se superficia
    en `SDL_GameControllerGetAxis` y dispara (verificado: `lefttrigger` →
    `volume_relative`). La anomalía previa (`LT=0`) era del arnés de prueba
    `sdl_pump`, no del plugin.
- **Notas de verificación**:
  - Los `msg_Dbg` solo se ven con `vlc -vv`; sin `-vv` solo se ven
    `msg_Info/Warn/Err`. Varios "logs que no salían" en pruebas en background
    eran por omitir `-vv`.
  - El repeat de `seek_relative` con medio necesita un medio **lo bastante
    largo** (se usó un WAV de 90 s); con un WAV de 12 s, los seeks successive
    llevan el medio al final y VLC termina (parecía que el repeat se cortaba).
  - GUID real del mando virtual: `030003f05e0400008e02000014010000` (difiere del
    string de mapeo `03000000...` en los bytes 2-3); el nombre de fichero de
    perfil usa el GUID de SDL.

## Fase 1C — decisiones

Configurador Python+PySide6+pysdl2 (tajada final de Fase 1). NO incluido
(deferido a Fase 2+): Flatpak, packaging macOS/Windows, OSD, acciones v2,
combos multi-botón.

- **Cambio al plugin (único)**: `deadzone_left`/`deadzone_right` ahora son
  **funcionales**. En `profile_t` se añaden `deadzone_left`/`deadzone_right`
  (0 == usar el `deadzone` global). `ParseProfile` los valida `[0,1]` (warning y
  global si inválido) y loguea `msg_Dbg` con el deadzone efectivo por stick.
  `DispatchAxis` usa `dz_l`/`dz_r` (per-stick si >0, si no global) para los
  ejes izquierdo/derecho. El esquema JSON no cambia (los campos ya existían).
- **Estructura**: `configurador/` con paquete `vlcgamepad_configurador/`
  (`configdir.py`, `model.py`, `pause.py`, `sdlpreview.py`, `ui.py`,
  `__main__.py`) + `tests/` + `pyproject.toml` + `README.md`.
- **Packaging**: `pyproject.toml` (PEP 621) en vez de `requirements.txt` +
  `setup.cfg`: estándar moderno, metadatos+deps+entry point+pytest en un fichero,
  instalación editable y script de consola `vlcgamepad-configurador`. Entry
  point también `python -m vlcgamepad_configurador`.
- **Dependencias**: `PySide6` (UI), `pysdl2` (mandos; usa el SDL2 del sistema,
  probado sin `pysdl2-dll`), `pytest` (dev). Instaladas con
  `pip install --user --break-system-packages` (wheels abi3 funcionan en
  Python 3.14; PySide6 6.12.1, pysdl2 0.9.17). Qt se prueba con
  `QT_QPA_PLATFORM=offscreen`.
- **Ruta de config (resuelta)**: `configdir.resolve_config_dir()` replica
  exacto `ConfigDirInit` del plugin: `VLCGAMEPAD_CONFIG_DIR` si no vacío; si no,
  `$XDG_CONFIG_HOME/vlc/vlc-gamepad` o `~/.config/vlc/vlc-gamepad`. **No** se
  usa `QStandardPaths` (en macOS no coincide con VLC). La UI muestra la ruta en
  la barra de estado. `ensure_config_dir` crea `profiles/` y `runtime/`.
- **⚠ Acoplamiento config dir (nota de mantenimiento)**: la resolución de la
  ruta vive en DOS sitios que deben mantenerse sincronizados:
  `ConfigDirInit` en `modules/interface/vlcgamepad.c` (plugin, C) y
  `vlcgamepad_configurador/configdir.py` (configurador, Python). **Si se cambia
  `ConfigDirInit` en el plugin (variables de entorno, subdirectorio, orden de
  fallback), hay que cambiar `configdir.py` en el mismo commit**, o el
  configurador escribirá perfiles/pausa donde el plugin no los lee (y la
  recarga en caliente y la pausa por latido dejarán de funcionar). El test
  `tests/test_configdir.py` fija la convención `<base>/vlc/vlc-gamepad` +
  `profiles/` + `runtime/` como red de seguridad.
- **GUID de perfil**: el del `SDL_JoystickGetGUIDString` (32 hex minúsculas),
  NO el string de mapeo. El test de integración lo **descubre dinámicamente**
  parseando `profile lookup guid="..."` del log del plugin.
- **Modelo/validación Python**: `model.py` es espejo de `ParseProfile` (mismas
  reglas/umbrales). `Issue` con nivel `error` (bloquea Guardar; el plugin lo
  rechazaría/ignoraría) o `warning` (guid≠fichero, duplicado input+modifier).
  Tipos estrictos: `seconds`/`percent`/`repeat_*_ms` enteros (no float/bool).
- **Serialización**: JSON estricto (UTF-8, 2 espacios, newline final, sin
  comentarios/trailing commas). Escritura **atómica** (`tempfile.mkstemp` +
  `os.replace`). `deadzone_left/right` solo se serializan si >0; `guid` solo si
  no vacío. Round-trip probado.
- **Pausa por latido (configurador = escritor)**: `pause.py` + `PauseHeartbeat`.
  Un `QTimer` (2 s) llama `heartbeat.beat()` → `write_pause_atomic`
  (`{"ts": epoch_ms}`, reloj de pared `time.time()`). Al cerrar
  (`closeEvent`) → `heartbeat.stop()` borra `runtime/pause`. Si el configurador
  muere (`kill -9`), el latido caduca a los 5 s (cubierto por 1B, sin limpieza
  extra). Verificado: con la app abierta, pulsar botón → plugin loguea
  `paused; ignoring input`; al cerrar → vuelve a funcionar.
- **Previsualización en vivo (`sdlpreview.py`)**: `ControllerPreview` inicializa
  `SDL_INIT_GAMECONTROLLER` en el **proceso del configurador** (independiente
  del plugin; procesos separados, sin captura exclusiva). Enumera mandos
  (nombre+GUID), abre el primero, y `poll()` mapea eventos a etiquetas
  canónicas: botones vía `SDL_GameControllerGetStringForButton`; gatillos
  (`lefttrigger`/`righttrigger`) por umbral; sticks por dirección con deadzone
  de preview. **No** crea ventanas SDL: Qt renderiza consultando `poll()` cada
  50 ms. Botón "Usar como input del binding seleccionado" volca la última
  entrada al combo `input` del binding actual.
- **UI (`ui.py`)**: `MainWindow` con lista de perfiles (nombre, GUID corto, nº
  bindings, enabled), botones Nuevo/Duplicar/Eliminar/Guardar/Recargar/
  Importar/Exportar, panel de edición (campos + tabla de bindings con combos
  input/modifier/action, params seconds/percent, repeat tri-estado
  heredar/sí/no, repeat_*_ms opcionales), validación en vivo (errores en rojo,
  Guardar deshabilitado), y panel de preview. Tabla de bindings con widgets
  (QComboBox/QSpinBox) por celda.
- **Integración configurador↔plugin (`tests/test_integration.py`)**: genera
  perfiles con `model.save_profile` (sin UI), arranca VLC dummy + plugin +
  `virtual_gamepad.py buttons` con `VLCGAMEPAD_CONFIG_DIR=<tmp>`, y comprueba
  `loaded profile <guid>.json (N bindings)` (precedencia GUID) y
  `loaded default profile default.json (M bindings)` (fallback), **sin**
  `json parse error`/`profile ignored`. Detecta divergencias Python↔C. Se salta
  si faltan VLC/.so/uinput.
- **Tests**: 32 pasan (30 unitarios: configdir, validación, serialización,
  pausa; 2 de integración). `pytest` usa `pythonpath=["."]` de
  `[tool.pytest.ini_options]`.
- **Verificación de la UI**: instanciación offscreen OK (carga perfiles,
  recolección, validación, guardado atómico, latido de pausa creado/borrado al
  cerrar).

## Fase 2A — decisiones

Distribución (tajada 2A): git init + SDL2 estático. NO incluido (2B/2C):
Flatpak, macOS/Windows.

- **Git**: repo inicializado (`git init`, rama `main`), `.gitignore` con
  exclusiones mínimas (`build/`, `build-static/`, `*.o`, `*.so`, `*.a`,
  `*.plugin`, `__pycache__/`, `.venv/`, `venv/`, `.pytest_cache/`, `*.swp`,
  `*~`, `.DS_Store`, `.env`, `*.token`, `*.key`). Commit inicial "Fases 0 y 1
  completas". **SIN remoto** (`origin` lo configura el usuario al crear el repo
  en GitHub). Verificado: no hay tokens/credenciales/configs personales en el
  repo antes de commitear.
- **SDL2 estático — opción A** (compilar desde fuente), NO opción B: el
  `libSDL2.a` del sistema (libsdl2-dev) NO está compilado con `-fPIC`, y al
  enlazarlo en un `.so` falla con `relocation R_X86_64_PC32 against symbol
  stderr ... recompile with -fPIC`. Para incrustar SDL2 en el plugin (un `.so`)
  hace falta un estático `-fPIC`, así que se compila SDL2 2.32.10 (misma versión
  que la dinámica del sistema) desde el tarball de release.
- **Build de SDL2**: el tarball de release trae `configure` pre-generado (GNU
  Autoconf 2.71), así que NO requiere autoconf/automake/libtool instalados
  (estos faltan en el entorno). Configure: `--enable-static --disable-shared
  --disable-audio --disable-video --disable-render --disable-haptic
  --disable-sensor CFLAGS="-O2 -fPIC"` (subsystems mínimos; el plugin solo
  necesita events/joystick/gamecontroller/filesystem; input drivers linuxev/
  linuxkd; libudev se carga vía dlopen, no es deps de enlace). `make && make
  install` a un prefix local.
- **Prefix sin espacios (gotcha clave)**: el `make install` de autotools de
  SDL2 parte la ruta en los espacios y falla (`install: el objetivo
  'predeterminado/...' no es un directorio`). La ruta del repo tiene un espacio
  ("Proyecto predeterminado"), por lo que el prefix NO puede ser repo-relative.
  Default: `/tmp/sdl2-static-build` (sin espacios), expuesto como opción meson
  `sdl2_static_prefix` (default `/tmp/sdl2-static-build`). El tarball se cachea
  en `$TMPDIR/vlcgamepad-sdl2-cache`. Override del prefix con la variable de
  entorno `VLCGAMEPAD_SDL2_PREFIX` (el script pasa `-Dsdl2_static_prefix`).
- **meson.build**: opciones `sdl2_static` (bool, default false) y
  `sdl2_static_prefix` (string). Con `sdl2_static=true`, la dependencia SDL2 se
  declara a mano desde el prefix (`cc.find_library('SDL2', static:true)` +
  `include_directories` + `-D_REENTRANT` + `m_dep` + pthread) para que un bare
  `meson setup build-static -Dsdl2_static=true` funcione SIN necesidad de
  PKG_CONFIG_PATH/--pkg-config-path. Con `sdl2_static=false` (default), SDL2
  dinámica del sistema vía pkg-config (build/), sin cambios respecto a Fase 0/1.
- **Script reproducible**: `scripts/build-static.sh` (idempotente): compila
  SDL2 estático si falta (descarga tarball cacheado), `meson setup build-static
  -Dsdl2_static=true -Dsdl2_static_prefix=<prefix>` (`--reconfigure` si el dir
  ya existe), `ninja -C build-static`, check `ldd` (sale !=0 si enlaza
  libSDL2.so), `meson test -C build-static`. Exit 0 si todo OK.
- **Verificación (todas en verde)**:
  - `ldd build-static/libvlcgamepad_plugin.so`: NO lista libSDL2 (solo
    libvlccore/libm/libc/libidn/libdbus/libsystemd/ld-linux, deps de VLC). ✅
  - Tamaño `.so`: estático **1.7 MB** (1691848 B) vs dinámico ~127 KB (crece
    por SDL2 embebido, como se esperaba). ✅
  - `meson test -C build-static`: smoke_json OK (1/1). ✅
  - Arranque real: `VLC_PLUGIN_PATH=$PWD/build-static vlc --extraintf=vlcgamepad
    --intf dummy -vv` → `using interface module "vlcgamepad"`, `added 1
    mappings`, `gamepad thread started/stopped`, carga/descarga limpia. ✅
  - Bare `meson setup <dir> -Dsdl2_static=true` (prefix default
    `/tmp/sdl2-static-build`): compila, `.so` 1692064 B, ldd sin libSDL2. ✅
  - `build/` (dinámico) sigue limpio: `ninja` no-work, `meson test` OK, ldd con
    `libSDL2-2.0.so.0`. ✅
- **Gotcha del toolchain**: autoconf/automake/libtool NO instalados; cmake
  4.2.3 sí, pero el `cmake_minimum_required(VERSION 3.0.0)` de SDL2 choca con
  CMake 4 (compatibilidad <3.5 eliminada), por eso se usa autotools con el
  `configure` del tarball de release en vez de CMake.