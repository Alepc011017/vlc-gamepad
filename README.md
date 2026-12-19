# vlc-gamepad

Plugin nativo de VLC para controlar la reproducción con un mando (gamepad),
usando SDL2 para reconocer cualquier mando y un configurador externo
(pytest/pySide6) para ajustar los botones. **Estado: Fase 0 (prueba de humo).**

> Este documento describe solo la Fase 0. El diseño completo (acciones,
> perfiles, modificadores, reparto FIFO de mandos, empaquetado Flatpak, etc.)
> está fijado y resumido en `docs/decisions.md`.

## Fase 0 — smoke test

La Fase 0 implementa lo mínimo para validar que:

- el módulo se compila como `libvlcgamepad_plugin.so` y VLC lo carga con
  `--extraintf=vlcgamepad`;
- SDL2 se inicializa **sin** `SDL_INIT_VIDEO` y sin ventanas SDL;
- se carga una base de datos de mandos embebida (array C de prueba);
- se detectan mandos por hotplug y se registran los pulsaciones de botón;
- el módulo convive con la interfaz Qt y con `--intf dummy`.

**No** implementa todavía: capa de acciones, parseo de perfiles JSON dentro
del plugin, configurador, OSD, recarga en caliente, cola FIFO completa,
modificadores, repetición ni pausa por latido.

### Dependencias

- VLC 3.0.x con que de desarrollo: `libvlc-dev`, `libvlccore-dev`
  (aportan `vlc-plugin.pc` y las cabeceras `vlc/plugins/*.h`).
- SDL2: `libsdl2-dev` (en Fase 0 se enlaza dinámicamente).
- `meson`, `ninja`, `python3`.
- `libm` (viene con glibc).

En Ubuntu/Debian:

```sh
sudo apt install meson ninja-build python3 \
                 libvlc-dev libvlccore-dev libsdl2-dev vlc vlc-bin vlc-data vlc-plugin-base
```

> Nota: si tu VLC es Flatpak y no tienes VLC de sistema, la Fase 0 se
> desarrolla contra VLC de sistema (apt). El empaquetado Flatpak como
> `org.videolan.VLC.Plugin.vlcgamepad` es una fase posterior.

### Compilar

```sh
meson setup build
ninja -C build
```

El plugin se genera en `build/libvlcgamepad_plugin.so`.

Para apuntar a un prefijo local de cabeceras/bibliotecas (por ejemplo, si no
puedes instalar los `-dev` del sistema), usa `PKG_CONFIG_PATH` y
`PKG_CONFIG_SYSROOT_DIR` antes de `meson setup`:

```sh
export PKG_CONFIG_SYSROOT_DIR=/ruta/al/prefijo/root
export PKG_CONFIG_PATH=$PKG_CONFIG_SYSROOT_DIR/usr/lib/x86_64-linux-gnu/pkgconfig
meson setup build
ninja -C build
```

### Probar el humo de JSON

```sh
meson test -C build
```

Ejecuta `smoke_json`, que parsea `tests/profile_example.json` con el parser
JSON vendorizado y comprueba su forma, además de verificar que una cadena
inválida devuelve `NULL`.

### Cargar el plugin en VLC

Copia el plugin a un directorio de plugins de VLC, o usa `--plugin-path`. Con
VLC de sistema, una forma sencilla es:

```sh
# Con interfaz dummy (sin ventana), muy útil para logs:
vlc --plugin-path="$PWD/build" --extraintf=vlcgamepad --intf dummy -vvv

# Con la interfaz Qt normal:
vlc --plugin-path="$PWD/build" --extraintf=vlcgamepad -vvv
```

`--plugin-path` añade tu directorio de búsqueda de módulos; VLC carga
`libvlcgamepad_plugin.so` y lo registra como `using interface module
"vlcgamepad"`.

### Checks de aceptación (Fase 0)

1. `meson setup build && ninja -C build` termina sin errores ni warnings en
   código propio.
2. `build/libvlcgamepad_plugin.so` existe.
3. `meson test -C build` pasa (`smoke_json`).
4. `pkg-config --exists vlc-plugin` y `pkg-config --exists sdl2`; el build los
   usa.
5. `vlc --plugin-path=... --extraintf=vlcgamepad --intf dummy -vvv` (sin mando):
   - aparece `using interface module "vlcgamepad"`;
   - aparece `vlcgamepad: added N mappings` con `N > 0`;
   - no hay crashes ni warnings de SDL.
6. `vlc --plugin-path=... --extraintf=vlcgamepad -vvv` (con Qt): igual que el
   anterior y Qt sigue funcionando (ventana abre, reproduce un archivo).
7. Con un mando conectado, al pulsar un botón aparece
   `vlcgamepad: button <name> (instance=<id>)` con el nombre SDL correcto.
8. El plugin aparece en **Herramientas → Preferencias → Mostrar ajustes →
   Todo → Interfaz → Control de interfaz → vlcgamepad** (la ruta real puede
   variar; busca `vlcgamepad` en la lista de módulos de interfaz).
9. Desconectar el mando no rompe el plugin; reconectarlo lo vuelve a detectar
   (log de ADDED/REMOVED).

Comandos concretos para los checks 5 y 6:

```sh
# Check 5 (dummy, sin mando)
vlc --plugin-path="$PWD/build" --extraintf=vlcgamepad --intf dummy -vvv 2>&1 \
  | grep -E 'vlcgamepad|using interface module'

# Check 6 (Qt)
vlc --plugin-path="$PWD/build" --extraintf=vlcgamepad -vvv
```

## Estructura del repo

```
vlc-gamepad/
├── meson.build              # Build Meson+Ninja
├── meson_options.txt        # opciones (sdl2_static reservado, no implementado)
├── LICENSE                  # GPL-2.0-or-later (texto completo)
├── NOTICE                   # avisos de terceros (json BSD-2, SDL2 zlib, DB)
├── README.md
├── modules/
│   └── interface/
│       └── vlcgamepad.c     # módulo interface mínimo (Fase 0)
├── third_party/
│   └── json/
│       ├── json.c           # vendorizado de VLC 3.0.x (udp/json-parser, BSD-2)
│       ├── json.h
│       └── LICENSE
├── scripts/
│   └── gen_gc_db.py         # genera gamecontrollerdb_bin.h desde un .txt
├── tests/
│   ├── smoke_json.c         # prueba de humo del parser JSON
│   ├── profile_example.json # perfil de ejemplo (12 bindings)
│   └── gc_db_small.txt      # DB de prueba (4 entradas reales, Linux)
└── docs/
    └── decisions.md         # decisiones Q1–Q45 (resumen)
```

## Licencia

GPL-2.0-or-later. Ver `LICENSE`. Componentes de terceros y sus licencias en
`NOTICE` y `third_party/json/LICENSE`.