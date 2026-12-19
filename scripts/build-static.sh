#!/usr/bin/env bash
#
# build-static.sh — build reproducible del plugin vlcgamepad con SDL2 estático.
#
# Idempotente: puede ejecutarse varias veces.
#  1. Si falta <prefix>/lib/libSDL2.a, descarga y compila SDL2 <version>
#     estático (-fPIC, --disable-shared, subsystems mínimos) en el prefix.
#     Reutiliza un tarball cacheado en $TMPDIR.
#  2. meson setup build-static -Dsdl2_static=true -Dsdl2_static_prefix=<prefix>.
#  3. ninja -C build-static.
#  4. Verifica con ldd que el .so NO enlaza libSDL2 compartido.
#  5. meson test -C build-static.
#
# Uso:  ./scripts/build-static.sh
#       VLCGAMEPAD_SDL2_PREFIX=/ruta/sin/espacios ./scripts/build-static.sh
# Sale 0 si todo OK; !=0 con mensaje claro si falla.
#
# IMPORTANTE: el prefix debe ser una ruta SIN espacios. El `make install` de
# autotools de SDL2 parte la ruta en los espacios y falla (p. ej. un prefix
# bajo este repo, que tiene un espacio en "Proyecto predeterminado"). Por eso
# el default es /tmp/sdl2-static-build (sin espacios), que coincide con el
# default de la opción meson sdl2_static_prefix.
#
# Requisitos: gcc, make, meson, ninja, pkg-config, curl, y (para SDL2) las
# cabeceras de libudev. No requiere autoconf/automake/libtool (usa el
# `configure` pre-generado del tarball de release de SDL2).

set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SDL2_VERSION="2.32.10"
# Prefix sin espacios (default = opción meson sdl2_static_prefix).
PREFIX="${VLCGAMEPAD_SDL2_PREFIX:-/tmp/sdl2-static-build}"
BUILD_DIR="${REPO}/build-static"
CACHE_DIR="${TMPDIR:-/tmp}/vlcgamepad-sdl2-cache"
TARBALL="${CACHE_DIR}/SDL2-${SDL2_VERSION}.tar.gz"
SRC_DIR="${CACHE_DIR}/SDL2-${SDL2_VERSION}"
SDL2_URL="https://github.com/libsdl-org/SDL/releases/download/release-${SDL2_VERSION}/SDL2-${SDL2_VERSION}.tar.gz"

log() { printf '[build-static] %s\n' "$*"; }
err() { printf '[build-static][ERROR] %s\n' "$*" >&2; }

# --- 1. SDL2 estático -------------------------------------------------------
if [[ ! -f "${PREFIX}/lib/libSDL2.a" ]]; then
  log "prefix SDL2 estático ausente; compilando SDL2 ${SDL2_VERSION} (-fPIC, static)"
  mkdir -p "${CACHE_DIR}"

  if [[ ! -f "${TARBALL}" ]]; then
    log "descargando ${SDL2_URL}"
    curl -fsSL -o "${TARBALL}.part" "${SDL2_URL}"
    mv "${TARBALL}.part" "${TARBALL}"
  else
    log "reutilizando tarball cacheado: ${TARBALL}"
  fi

  log "extrayendo fuente en ${CACHE_DIR}"
  rm -rf "${SRC_DIR}"
  tar -xzf "${TARBALL}" -C "${CACHE_DIR}"

  log "configure + make + make install (prefix=${PREFIX})"
  rm -rf "${PREFIX}"
  (
    cd "${SRC_DIR}"
    ./configure \
      --prefix="${PREFIX}" \
      --enable-static --disable-shared \
      --disable-audio --disable-video --disable-render \
      --disable-haptic --disable-sensor \
      CFLAGS="-O2 -fPIC" \
      > "${CACHE_DIR}/configure.log" 2>&1
    make -j"$(nproc)" > "${CACHE_DIR}/make.log" 2>&1
    make install > "${CACHE_DIR}/install.log" 2>&1
  )
else
  log "reutilizando prefix SDL2 estático existente: ${PREFIX}"
fi

if [[ ! -f "${PREFIX}/lib/libSDL2.a" ]]; then
  err "no se encontró ${PREFIX}/lib/libSDL2.a tras el build (mira ${CACHE_DIR}/*.log)"
  exit 1
fi
log "SDL2 estático OK: $(du -h "${PREFIX}/lib/libSDL2.a" | cut -f1)"

# --- 2. meson setup build-static (idempotente) ------------------------------
# Pasar siempre -Dsdl2_static_prefix para que coincida con el prefix usado (y
# con el default de meson). --reconfigure si el dir ya existe, por si cambiara
# una opción.
if [[ -d "${BUILD_DIR}" ]]; then
  log "reconfigurando ${BUILD_DIR} (-Dsdl2_static_prefix=${PREFIX})"
  meson setup --reconfigure "${BUILD_DIR}" \
    -Dsdl2_static=true -Dsdl2_static_prefix="${PREFIX}"
else
  log "meson setup ${BUILD_DIR} -Dsdl2_static=true -Dsdl2_static_prefix=${PREFIX}"
  meson setup "${BUILD_DIR}" \
    -Dsdl2_static=true -Dsdl2_static_prefix="${PREFIX}"
fi

# --- 3. ninja ---------------------------------------------------------------
log "ninja -C ${BUILD_DIR}"
ninja -C "${BUILD_DIR}"

# --- 4. check ldd: no debe enlazar libSDL2 compartido -----------------------
SO="${BUILD_DIR}/libvlcgamepad_plugin.so"
if [[ ! -f "${SO}" ]]; then
  err "no existe ${SO}"
  exit 1
fi
if ldd "${SO}" 2>/dev/null | grep -qE 'libSDL2(-2\.0)?\.so'; then
  err "el plugin aún enlaza libSDL2 compartido:"
  ldd "${SO}" | grep -i sdl2 >&2
  exit 1
fi
log "ldd OK: el .so NO enlaza libSDL2 compartido"
log "tamaño del .so: $(du -h "${SO}" | cut -f1) ($(stat -c%s "${SO}") bytes)"

# --- 5. meson test ----------------------------------------------------------
log "meson test -C ${BUILD_DIR}"
meson test -C "${BUILD_DIR}"

log "OK: build estático completado (${SO})"