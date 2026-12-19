# vlcgamepad configurador

Configurador de perfiles de gamepad para el plugin VLC `vlcgamepad`.
UI en español (PySide6), mandos en vivo con `pysdl2`, perfiles JSON con la
**misma validación** que el plugin (C). Forma parte del repo `vlc-gamepad`
(Fase 1C).

## Requisitos

- Python 3.11+
- `PySide6` (UI), `pysdl2` (lectura de mandos), `pytest` (dev).
- El plugin `vlcgamepad` compilado (`build/libvlcgamepad_plugin.so`) y VLC
  instalados, para la integración en vivo.
- En Linux, acceso a `/dev/uinput` si quieres usar `scripts/virtual_gamepad.py`
  como mando de prueba.

## Instalar

Desde este directorio (`configurador/`):

```sh
python3 -m pip install -e .[dev]
# o, sin instalación editable, sólo dependencias:
python3 -m pip install -r <(python3 -c "import tomllib;print('\n'.join(tomllib.load(open('pyproject.toml','rb'))['project']['dependencies']))" 2>/dev/null) PySide6 pysdl2 pytest
```

> `pyproject.toml` (PEP 621) se eligió frente a `requirements.txt`+`setup.cfg`
> por ser el estándar moderno: metadatos + dependencias + entry point +
> configuración de pytest en un único fichero declarativo, e instalación
> editable con script de consola.

## Ejecutar

Sin instalar (desde `configurador/`):

```sh
python3 -m vlcgamepad_configurador
```

O tras `pip install -e .`:

```sh
vlcgamepad-configurador
```

## Usar

1. Abre la aplicación. La barra de estado muestra el **config dir** resuelto
   (debe coincidir con el del plugin: `VLCGAMEPAD_CONFIG_DIR` o
   `~/.config/vlc/vlc-gamepad`).
2. Se listan los perfiles (`default.json` + uno por GUID). Selecciona uno.
3. Edita campos y bindings. La validación es en vivo: los errores se muestran
   en rojo y **Guardar** se deshabilita hasta que no queden.
4. **Mando en vivo**: conecta un mando; verás su nombre/GUID y la última
   entrada pulsada con la etiqueta canónica. Pulsa
   "Usar como input del binding seleccionado" para volcarla en el binding.
5. **Guardar** escribe de forma atómica (`*.tmp` + `os.replace`) JSON estricto
   (UTF-8, 2 espacios, newline final). El plugin recarga en ~1 s: **no hace
   falta reiniciar VLC**.
6. Mientras la app está abierta, escribe `runtime/pause` cada 2 s (pausa por
   latido): el plugin ignora las entradas del mando. Al cerrarla, borra el
   fichero y el mando vuelve a funcionar.

## Tests

```sh
python3 -m pytest            # 32 tests (unitarios + integración)
```

Incluye un test de **integración** que genera perfiles con la serialización de
Python, arranca el plugin de VLC con `VLCGAMEPAD_CONFIG_DIR=<tmp>` y un mando
virtual, y comprueba que el plugin los carga sin warnings de parseo (detecta
divergencias validación Python ↔ C). Se salta automáticamente si faltan VLC /
el `.so` / `/dev/uinput`.

## Notas

- El GUID de perfil es el de `SDL_JoystickGetGUIDString` (32 hex minúsculas),
  no el string de mapeo de `gamecontrollerdb` (puede diferir en los bytes 2-3).
- La resolución del config dir replica exactamente la del plugin
  (`configurador/vlcgamepad_configurador/configdir.py`).